import socket
import struct
import threading
import time
from typing import Callable

from . import constants, crypto_util, proto
from .models import MatchInfo, Session


def region_byte(region: str | None) -> int:
    r = (region or "").upper()
    if r == "BD":
        return 25
    if r == "IND":
        return 20
    return 21


def tcp_frame(opcode_hex: str, payload: bytes, key: bytes, iv: bytes) -> bytes:
    enc = crypto_util.aes_enc(payload, key, iv)
    op = crypto_util.from_hex(opcode_hex)
    return op + struct.pack(">I", len(enc)) + enc


class _FrameReader:
    def __init__(self, sock: socket.socket):
        self._sock = sock
        self._buf = bytearray()

    def _fill(self, need: int, timeout_ms: int) -> bool:
        if len(self._buf) >= need:
            return True
        deadline = time.monotonic() + (timeout_ms / 1000.0)
        while len(self._buf) < need:
            if time.monotonic() >= deadline:
                return False
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                return False
            self._buf.extend(chunk)
        return True

    def next_frame(self, timeout_ms: int) -> tuple[str, bytes] | None:
        if not self._fill(5, timeout_ms):
            return None
        b0, b1, b2, b3, b4 = self._buf[0], self._buf[1], self._buf[2], self._buf[3], self._buf[4]
        length = (b2 << 16) | (b3 << 8) | b4
        if length <= 0 or length > 200000:
            del self._buf[:1]
            return None
        if not self._fill(length + 5, timeout_ms):
            return None
        payload = bytes(self._buf[5 : 5 + length])
        del self._buf[: 5 + length]
        return (f"{b0:02x}{b1:02x}", payload)


def _heartbeat_loop(
    session: Session, stop_hb: threading.Event, sock: socket.socket, send_lock: threading.Lock
) -> None:
    frame = tcp_frame(
        constants.MATCH_OPCODE,
        crypto_util.from_hex(constants.HEARTBEAT_HEX),
        session.key,
        session.iv,
    )
    while not stop_hb.is_set():
        try:
            with send_lock:
                sock.sendall(frame)
            if stop_hb.wait(constants.TCP_HEARTBEAT_MS / 1000.0):
                return
        except Exception:
            return


def run(
    session: Session,
    raw_match_start: bytes,
    stop_check: Callable[[], bool],
) -> MatchInfo | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(constants.CONNECT_TIMEOUT_MS / 1000.0)
    sock.connect((session.host, session.port))
    sock.settimeout(0.4)

    reader = _FrameReader(sock)
    stop_hb = threading.Event()
    send_lock = threading.Lock()
    hb_thread: threading.Thread | None = None

    try:
        enc_jwt = crypto_util.aes_enc(session.jwt.encode("utf-8"), session.key, session.iv)
        handshake = bytearray()
        handshake.append(141)
        handshake.append(region_byte(session.region))
        handshake.extend(struct.pack(">Q", session.acc_id))
        handshake.extend(struct.pack(">I", session.kts & 0xFFFFFFFF))
        handshake.extend(b"\x00\x00\x00\x00")
        handshake.extend(struct.pack(">I", session.kts & 0xFFFFFFFF))
        handshake.extend(struct.pack(">I", len(enc_jwt)))
        handshake.extend(enc_jwt)
        sock.sendall(bytes(handshake))

        drain_until = time.monotonic() + 2.5
        while time.monotonic() < drain_until:
            if stop_check():
                raise InterruptedError("stop requested")
            reader.next_frame(400)

        init_payload = proto.fv(1, 6) + proto.fb(
            2,
            proto.fv(1, 3) + proto.fs(2, "2019121269") + proto.fv(3, 2) + proto.fv(4, 1),
        )
        sock.sendall(tcp_frame("1d14", init_payload, session.key, session.iv))
        time.sleep(0.4)
        sock.sendall(
            tcp_frame(
                constants.MATCH_OPCODE,
                crypto_util.from_hex(constants.PRELOAD_HEX),
                session.key,
                session.iv,
            )
        )

        preload_until = time.monotonic() + (constants.PRELOAD_WAIT_MS / 1000.0)
        while time.monotonic() < preload_until:
            if stop_check():
                raise InterruptedError("stop requested")
            frame = reader.next_frame(400)
            if frame and frame[0] == "0e00":
                parsed = proto.parse(frame[1])
                if proto.to_int(proto.first(parsed, 4), -1) == 32:
                    break

        sock.sendall(tcp_frame(constants.MATCH_OPCODE, raw_match_start, session.key, session.iv))

        hb_thread = threading.Thread(
            target=_heartbeat_loop,
            args=(session, stop_hb, sock, send_lock),
            name="cc-tcp-heartbeat",
            daemon=True,
        )
        hb_thread.start()

        match_until = time.monotonic() + (constants.MATCH_WAIT_MS / 1000.0)
        while time.monotonic() < match_until:
            if stop_check():
                raise InterruptedError("stop requested")
            frame = reader.next_frame(500)
            if not frame or frame[0] != "0e00":
                continue
            parsed = proto.parse(frame[1])
            if proto.to_int(proto.first(parsed, 4), -1) != 16:
                continue

            f5 = proto.first(parsed, 5)
            if isinstance(f5, (bytes, bytearray)):
                info_map = proto.parse(bytes(f5))
            elif isinstance(f5, dict):
                info_map = f5
            else:
                continue

            udp_srv = proto.to_str(proto.first(info_map, 2), "")
            if ":" not in udp_srv:
                udp_srv = proto.find_udp_server(info_map, 0) or ""
            if ":" in udp_srv:
                return MatchInfo(
                    udp_server=udp_srv,
                    udp_key=proto.to_str(proto.first(info_map, 3), ""),
                    match_id=proto.to_int(proto.first(info_map, 1), 0),
                    room_code=proto.to_str(proto.first(info_map, 19), ""),
                    room_name=proto.to_str(proto.first(info_map, 20), ""),
                    mask=proto.resolve_mask(proto.to_str(proto.first(info_map, 42), "")),
                    account_id=session.acc_id,
                )
        return None
    finally:
        stop_hb.set()
        if hb_thread is not None:
            hb_thread.join(timeout=1.0)
        try:
            sock.close()
        except Exception:
            pass
