import socket
import threading
import time
from typing import Callable

from . import constants, crypto_util, packet_builder
from .models import MatchInfo, Session


def _is_perm_01234(mask: str | None) -> bool:
    return bool(mask) and len(mask) == 5 and "".join(sorted(mask)) == "01234"


def _sleep_stoppable(ms: int, stop_check: Callable[[], bool]) -> None:
    deadline = time.monotonic() + (ms / 1000.0)
    while time.monotonic() < deadline:
        if stop_check():
            raise InterruptedError("stop")
        rem = deadline - time.monotonic()
        if rem > 0:
            time.sleep(min(0.1, rem))


def run(
    match_info: MatchInfo,
    session: Session,
    uid: str,
    nickname: str,
    map_code: str,
    duration_ms: int,
    stop_check: Callable[[], bool],
    log_fn: Callable[[str, str, str], None],
    on_joined: Callable[[], None] | None = None,
) -> bool:
    key = crypto_util.from_hex(match_info.udp_key)
    if len(key) != 16:
        raise RuntimeError("bad udp_key")

    mask = match_info.mask if _is_perm_01234(match_info.mask) else constants.DEFAULT_MASK
    ip_str, port_str = match_info.udp_server.rsplit(":", 1)
    port = int(port_str)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.connect((ip_str, port))
    sock.settimeout(0.4)

    received_orders: set[int] = set()
    next_ack_order = 0
    joined = False
    has_176 = False
    stop_bg = threading.Event()
    start_ms = time.monotonic() * 1000.0
    last_ack_ms = time.monotonic() * 1000.0
    last_force_ack_ms = 0.0
    state_lock = threading.Lock()

    def tx(data: bytes) -> None:
        sock.send(data)

    def rx(timeout_ms: int) -> bytes | None:
        sock.settimeout(max(0.001, timeout_ms / 1000.0))
        try:
            return sock.recv(65536)
        except socket.timeout:
            return None

    def send_ack(oid: int) -> None:
        nonlocal last_ack_ms
        last_ack_ms = time.monotonic() * 1000.0
        tx(packet_builder.pkt_ack(oid, key, mask, 104))

    def force_ack() -> None:
        nonlocal next_ack_order, last_force_ack_ms
        now = time.monotonic() * 1000.0
        with state_lock:
            if (
                received_orders
                and (now - last_ack_ms) > constants.ACK_FORCE_AFTER_MS
                and (now - last_force_ack_ms) > 200
            ):
                last_force_ack_ms = now
                cand = max(received_orders) + 1
                if cand > next_ack_order:
                    next_ack_order = cand
                    send_ack(cand)

    def handle_pkt(pkt: bytes) -> packet_builder.Header | None:
        nonlocal joined, has_176, next_ack_order
        hdr = packet_builder.decode_header(pkt, key, mask)
        if hdr is None:
            return None

        if hdr.cmd == 176 and not joined:
            joined = True
            has_176 = True
            if on_joined is not None:
                on_joined()
            entity_id = 0
            try:
                plain = packet_builder.body_plain(hdr, pkt, key)
                entity_id = packet_builder.parse_player_sync(plain)[0]
            except Exception:
                pass
            suffix = f" · entity id {entity_id}" if entity_id else ""
            log_fn("ok", uid, f"JOINED match{suffix}")

        if hdr.order_id is not None and hdr.cmd != 2:
            with state_lock:
                received_orders.add(hdr.order_id)
                cur = next_ack_order
                while cur in received_orders:
                    cur += 1
                next_ack_order = cur
                if hdr.order_id >= next_ack_order:
                    next_ack_order = hdr.order_id + 1
                ack_id = max(1, next_ack_order)
            send_ack(ack_id)

        return hdr

    def await_hdr(pred: Callable[[packet_builder.Header], bool], timeout_ms: int) -> bool:
        deadline = time.monotonic() + (timeout_ms / 1000.0)
        while time.monotonic() < deadline:
            if stop_check():
                raise InterruptedError("stop")
            pkt = rx(500)
            if pkt is None:
                continue
            if len(pkt) == 0:
                return False
            hdr = handle_pkt(pkt)
            if hdr is not None and pred(hdr):
                return True
        return False

    def ping_loop() -> None:
        while not stop_bg.is_set():
            try:
                elapsed = int((time.monotonic() * 1000.0) - start_ms)
                tick = (constants.PING_TICK_BASE - (elapsed * 2)) & 0xFFFFFFFF
                tx(packet_builder.pkt_ping(tick, key, mask))
                if stop_bg.wait(constants.PING_INTERVAL_MS / 1000.0):
                    return
            except Exception:
                return

    def idle_loop() -> None:
        while not stop_bg.is_set():
            try:
                tx(packet_builder.pkt_idle(key, mask, 100))
                if stop_bg.wait(constants.IDLE_INTERVAL_MS / 1000.0):
                    return
            except Exception:
                return

    ping_t = threading.Thread(target=ping_loop, name="cc-udp-ping", daemon=True)
    idle_t = threading.Thread(target=idle_loop, name="cc-udp-idle", daemon=True)

    try:
        ping_t.start()
        idle_t.start()

        # Step 1: Hello
        hello_ok = False
        for _ in range(3):
            if stop_check():
                raise InterruptedError("stop")
            suffix = str((int(time.time()) % 9000) + 1000)
            tx(packet_builder.pkt_hello(str(match_info.account_id), suffix, key, mask))
            hello_ok = await_hdr(lambda h: h.cmd == 1 and h.msg_key != 94, 8000)
            if hello_ok:
                break
        if not hello_ok:
            return False

        # Step 2: Auth 3043
        auth_ok = False
        for _ in range(2):
            if stop_check():
                raise InterruptedError("stop")
            tx(packet_builder.pkt_auth_3043(1, match_info.account_id, match_info.match_id, key, mask, 0, 96))
            tx(packet_builder.pkt_auth_3043(2, match_info.account_id, match_info.match_id, key, mask, 1, 94))
            auth_ok = await_hdr(lambda h: h.cmd in (3044, 3045), 8000)
            if auth_ok:
                break
        if not auth_ok:
            return False

        # Step 3: Prepare + Join
        _sleep_stoppable(1000, stop_check)
        join_pkts = [
            packet_builder.pkt_prepare_447(key, mask, 2, 94),
            packet_builder.pkt_join_448(
                match_info.account_id,
                match_info.match_id,
                nickname or "",
                map_code,
                match_info.room_name,
                ip_str,
                key,
                mask,
                3,
                96,
            ),
        ]
        join_pkts.extend(packet_builder.pkt_join_extra(key, mask, 4))

        for pkt in join_pkts[:2]:
            tx(pkt)
        for pkt in join_pkts[2:]:
            tx(pkt)
            time.sleep(0.2)

        # Step 4: Wait for cmd=176
        wait_until = time.monotonic() + (constants.ENTITY_WAIT_MS / 1000.0)
        resend_at = time.monotonic() + 15.0
        resent = False
        seen_cmds: list[int] = []

        while time.monotonic() < wait_until and not joined:
            if stop_check():
                raise InterruptedError("stop")
            pkt = rx(400)
            if pkt is None:
                force_ack()
                if not resent and time.monotonic() >= resend_at:
                    resent = True
                    for jp in join_pkts:
                        tx(jp)
                        time.sleep(0.1)
                continue
            if len(pkt) == 0:
                break
            hdr = handle_pkt(pkt)
            if hdr is not None and len(seen_cmds) < 30:
                seen_cmds.append(hdr.cmd)

        if not joined:
            log_fn("warn", uid, f"cmd=176 nahi aaya · server cmds: {seen_cmds}")
            return False

        # Step 5: Stay in match
        stay_until = time.monotonic() + (duration_ms / 1000.0)
        while time.monotonic() < stay_until:
            if stop_check():
                raise InterruptedError("stop")
            pkt = rx(500)
            if pkt is None:
                force_ack()
            elif len(pkt) == 0:
                break
            else:
                handle_pkt(pkt)

        return True
    finally:
        stop_bg.set()
        ping_t.join(timeout=0.5)
        idle_t.join(timeout=0.5)
        try:
            sock.close()
        except Exception:
            pass
