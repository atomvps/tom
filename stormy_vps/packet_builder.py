import random
import struct
import time
from dataclasses import dataclass

from . import constants, crypto_util, proto


@dataclass
class Header:
    mask: str = "01324"
    header_len: int = 0
    extra: int = 0
    crc_ok: bool = False
    msg_key: int = 0
    order_id: int | None = None
    send_option: int = 0
    cmd: int = 0
    flags: int = 0
    length: int = 0


@dataclass
class MapCode:
    map_id: str | None = None
    craftland: bool = False


def non_reliable(mask: str) -> str:
    return "".join(ch for ch in mask if ch != "2")


def parse_map_code(code: str | None) -> MapCode:
    s = (code or "").strip()
    if not s:
        return MapCode(map_id=None, craftland=False)
    if s.startswith("#"):
        s = s[1:]
    if s.upper().startswith("FREEFIRE"):
        rest = s[len("FREEFIRE") :]
        slash = rest.find("/")
        if slash >= 0:
            rest = rest[:slash]
        return MapCode(map_id=rest, craftland=True)
    if len(s) == 36:
        return MapCode(map_id=s, craftland=True)
    if len(s) == 6:
        return MapCode(map_id=s, craftland=False)
    raise ValueError(f"unrecognised map code: {s}")


def build_match_start(code: str | None) -> bytes:
    mc = parse_map_code(code)
    if mc.map_id is None:
        return crypto_util.from_hex(constants.MATCH_START_HEX_STANDARD)

    if mc.craftland:
        if len(mc.map_id) != 36:
            raise ValueError(f"Craftland map ID must be 36 chars: {mc.map_id}")
        old_id_hex = constants.CRAFTLAND_DEFAULT_ID.encode("utf-8").hex()
        new_id_hex = mc.map_id.encode("utf-8").hex()
        old_full_hex = f"#FREEFIRE{constants.CRAFTLAND_DEFAULT_ID}/1".encode("utf-8").hex()
        new_full_hex = f"#FREEFIRE{mc.map_id}/1".encode("utf-8").hex()
        hex_str = constants.MATCH_START_HEX_CRAFTLAND.replace(old_id_hex, new_id_hex).replace(
            old_full_hex, new_full_hex
        )
        return crypto_util.from_hex(hex_str)

    if len(mc.map_id) != 6:
        raise ValueError(f"BR map code must be 6 chars: {mc.map_id}")
    old_hex = constants.STANDARD_DEFAULT_CODE.encode("utf-8").hex()
    new_hex = mc.map_id.encode("utf-8").hex()
    return crypto_util.from_hex(constants.MATCH_START_HEX_STANDARD.replace(old_hex, new_hex))


def build_pkt(
    cmd: int,
    payload: bytes,
    key: bytes,
    mask: str,
    reliable: bool,
    order_id: int,
    send_option: int,
    flags: int,
    msg_key: int | None = None,
    extra: bytes | None = None,
) -> bytes:
    k0 = key[0] & 0xFF
    if extra is not None and len(extra) > 0:
        flags = flags | 4
    effective_mask = mask if reliable else non_reliable(mask)
    body = crypto_util.udp_enc(payload, key) if (flags & 1) else payload

    fields = [send_option, cmd, order_id, flags, len(body)]
    hdr = bytearray()
    k0_16 = ((k0 << 8) | k0) & 0xFFFF
    for ch in effective_mask:
        idx = int(ch)
        val = fields[idx]
        if constants.FIELD_SIZES[idx] == 1:
            hdr.append((val ^ k0) & 0xFF)
        else:
            enc16 = (val ^ k0_16) & 0xFFFF
            hdr.append(enc16 & 0xFF)
            hdr.append((enc16 >> 8) & 0xFF)

    inner = bytearray(hdr)
    if extra is not None:
        for b in extra:
            inner.append((b ^ k0) & 0xFF)
    inner.extend(body)

    mk = msg_key if msg_key is not None else random.randint(90, 109)
    crc = crypto_util.crc7(bytes(inner))
    return bytes([mk & 0xFF, crc & 0xFF]) + bytes(inner)


def decode_header(pkt: bytes, key: bytes, mask: str) -> Header | None:
    if len(pkt) < 8:
        return None
    k0 = key[0] & 0xFF
    k0_16 = ((k0 << 8) | k0) & 0xFFFF
    crc_ok = (pkt[1] & 127) == crypto_util.crc7(pkt[2:])

    for candidate in (mask, non_reliable(mask)):
        pos = 2
        ok = True
        order_id: int | None = None
        send_option = 0
        cmd = 0
        flags = 0
        length = 0

        for ch in candidate:
            idx = int(ch)
            sz = constants.FIELD_SIZES[idx]
            if pos + sz > len(pkt):
                ok = False
                break
            if sz == 1:
                val = pkt[pos] ^ k0
            else:
                val = ((pkt[pos + 1] << 8) | pkt[pos]) ^ k0_16
                val &= 0xFFFF

            if idx == 0:
                send_option = val
            elif idx == 1:
                cmd = val
            elif idx == 2:
                order_id = val
            elif idx == 3:
                flags = val
            elif idx == 4:
                length = val
            pos += sz

        if not ok or flags > 7 or send_option > 7:
            continue
        extra = 3 if (flags & 4) else 0
        if length == (len(pkt) - pos - extra):
            return Header(
                mask=candidate,
                header_len=pos,
                extra=extra,
                crc_ok=crc_ok,
                msg_key=pkt[0] & 0xFF,
                order_id=order_id,
                send_option=send_option,
                cmd=cmd,
                flags=flags,
                length=length,
            )
    return None


def body_plain(hdr: Header, pkt: bytes, key: bytes) -> bytes:
    start = hdr.header_len + hdr.extra
    raw = pkt[start : start + hdr.length]
    if hdr.flags & 1:
        dec = crypto_util.udp_dec(raw, key)
        return crypto_util.strip_tea_pad(dec)
    return raw


def parse_player_sync(data: bytes) -> tuple[int, int]:
    if not data:
        return (0, 0)
    parsed = proto.parse(data)
    if parsed:
        f1 = proto.first(parsed, 1)
        f2 = proto.first(parsed, 2)
        entity_id = proto.to_int(f1, 0)
        if 0 < entity_id < 100000:
            val2 = proto.to_int(f2, 0) if isinstance(f2, int) else 0
            return (entity_id, val2)
    if len(data) >= 24:
        v1, v2 = struct.unpack_from("<2I", data, 0)
        if 0 < v1 < 100000:
            return (v1, v2)
    if len(data) >= 8:
        v1, v2 = struct.unpack_from("<2I", data, 0)
        if 0 < v1 < 100000:
            return (v1, v2)
    return (0, 0)


def _write_str(buf: bytearray, text: str) -> None:
    raw = text.encode("utf-8")
    buf.extend(proto.wv(len(raw) << 1))
    buf.extend(raw)


def pkt_ack(order_id: int, key: bytes, mask: str, msg_key: int) -> bytes:
    oid = order_id & 0xFFFF
    payload = bytes([oid & 0xFF, (oid >> 8) & 0xFF])
    return build_pkt(2, payload, key, mask, False, 0, 0, 1, msg_key, None)


def pkt_hello(acc_id: str, suffix: str, key: bytes, mask: str) -> bytes:
    tag = f"{acc_id}_{suffix}".encode("utf-8")[:16]
    buf = bytearray([16, 0, 0, 0])
    buf.extend(tag.ljust(16, b"\x00"))
    buf.extend(b"\x00" * 10)
    return build_pkt(1, bytes(buf), key, mask, True, 0, 1, 1, 94, None)


def pkt_ping(tick: int, key: bytes, mask: str, msg_key: int | None = None) -> bytes:
    mk = msg_key if msg_key is not None else random.choice(constants.PING_MSG_KEYS)
    payload = proto.wv(tick & 0xFFFFFFFF) + b"\x00\x00\x00"
    return build_pkt(3, payload, key, mask, False, 0, 0, 0, mk, None)


def pkt_idle(key: bytes, mask: str, msg_key: int) -> bytes:
    ms = int(time.time() * 1000) & 0xFFFFFFFF
    payload = struct.pack("<2I", ms, 0)
    return build_pkt(4, payload, key, mask, False, 0, 0, 1, msg_key, None)


def pkt_auth_3043(
    slot: int,
    account_id: int,
    match_id: int,
    key: bytes,
    mask: str,
    order_id: int,
    msg_key: int,
) -> bytes:
    payload = bytes([slot & 0xFF]) + proto.wv(account_id) + proto.wv(match_id)
    return build_pkt(3043, payload, key, mask, True, order_id, 2, 1, msg_key, None)


def pkt_prepare_447(key: bytes, mask: str, order_id: int, msg_key: int) -> bytes:
    return build_pkt(
        447,
        crypto_util.from_hex(constants.PREPARE447_HEX),
        key,
        mask,
        True,
        order_id,
        2,
        1,
        msg_key,
        None,
    )


def pkt_join_448(
    account_id: int,
    match_id: int,
    nickname: str,
    map_code: str,
    room_name: str,
    udp_ip: str,
    key: bytes,
    mask: str,
    order_id: int,
    msg_key: int,
) -> bytes:
    buf = bytearray()
    buf.extend(proto.wv(account_id))
    buf.extend(proto.wv(match_id))
    buf.extend(crypto_util.from_hex("0135"))
    buf.extend(proto.wv(match_id))
    buf.extend(crypto_util.from_hex("2000e90700000100010202010104494e0002030001000004"))
    _write_str(buf, constants.CLIENT_VERSION)
    _write_str(buf, constants.JOIN448_VERSION_CODE)
    buf.extend(crypto_util.from_hex("0000000000"))
    buf.extend(proto.wv(account_id))
    _write_str(buf, nickname or "")
    buf.append(0)
    _write_str(buf, map_code or "")
    _write_str(buf, room_name or "")
    buf.extend(
        crypto_util.from_hex("0000000000000000000100003a00000100000000010c00bcbcc6faaae3addf110200")
    )
    _write_str(buf, udp_ip or "")
    buf.append(0)
    return build_pkt(448, bytes(buf), key, mask, True, order_id, 2, 1, msg_key, None)


def pkt_join_extra(key: bytes, mask: str, start_order_id: int) -> list[bytes]:
    out = []
    oid = start_order_id
    for cmd, msg_key, hex_payload in constants.JOIN_EXTRA:
        payload = crypto_util.from_hex(hex_payload) if hex_payload else b""
        out.append(build_pkt(cmd, payload, key, mask, True, oid, 2, 1, msg_key, None))
        oid += 1
    return out
