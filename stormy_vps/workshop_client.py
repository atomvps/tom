import threading
import time
from dataclasses import dataclass

from . import api_http, constants, crypto_util, proto

LIKE_PATH = "/SendWorkshopLike"
_AUTHOR_CACHE: dict[str, int] = {}
_AUTHOR_CACHE_TS = 0.0
_CACHE_LOCK = threading.Lock()


@dataclass
class Target:
    bare: str
    author: int = 0


def bare_code(code: str | None) -> str:
    s = (code or "").strip()
    upper = s.upper()
    if upper.startswith("#FREEFIRE"):
        s = s[9:]
    elif upper.startswith("FREEFIRE"):
        s = s[8:]
    slash = s.find("/")
    if slash >= 0:
        s = s[:slash]
    s = s.strip()
    if s.startswith("#"):
        s = s[1:].strip()
    return s


def _entries(obj) -> list[dict]:
    if isinstance(obj, dict):
        return [obj]
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    return []


def _entry_of(item: dict) -> dict:
    inner = proto.first(item, 1)
    return inner if isinstance(inner, dict) else item


def _search(jwt: str, code6: str) -> dict | None:
    body = crypto_util.aes_enc(proto.serialize({1: code6}), constants.AES_KEY, constants.AES_IV)
    resp = api_http.post(constants.GETLOGIN_HOST, "/SearchWorkshopCode", jwt, body)
    if not resp.ok():
        return None
    parsed = proto.parse(resp.body)
    for item in _entries(parsed.get(2)):
        entry = _entry_of(item)
        if entry.get(56) is not None:
            return entry
    return None


def _author_lookup(jwt: str, bare_id: str) -> int:
    global _AUTHOR_CACHE_TS
    with _CACHE_LOCK:
        now = time.time() * 1000
        if (now - _AUTHOR_CACHE_TS) > 600000 or not _AUTHOR_CACHE:
            found: dict[str, int] = {}
            empty_body = crypto_util.aes_enc(
                proto.serialize({}), constants.AES_KEY, constants.AES_IV
            )
            for path in ("/GetWorkshopLatestInfo", "/GetWorkshopRecommendationInfo"):
                resp = api_http.post(constants.GETLOGIN_HOST, path, jwt, empty_body)
                if not resp.ok():
                    continue
                parsed = proto.parse(resp.body)
                for item in _entries(parsed.get(1)):
                    entry = _entry_of(item)
                    code_val = proto.to_str(proto.first(entry, 56), "")
                    author_id = proto.to_int(proto.first(entry, 2), 0)
                    if code_val and author_id > 0:
                        found[code_val] = author_id
            if found:
                _AUTHOR_CACHE.clear()
                _AUTHOR_CACHE.update(found)
                _AUTHOR_CACHE_TS = now
        return _AUTHOR_CACHE.get(bare_id, 0)


def resolve(jwt: str, map_code: str) -> Target:
    bare = bare_code(map_code)
    author = 0
    if len(bare) == 6:
        entry = _search(jwt, bare)
        if entry is not None:
            code36 = proto.to_str(proto.first(entry, 56), "")
            if code36:
                bare = code36
            author = proto.to_int(proto.first(entry, 2), 0)
    if len(bare) == 36 and author <= 0:
        author = _author_lookup(jwt, bare)
    return Target(bare=bare, author=max(0, author))


def build_like_body(target: Target) -> bytes:
    fields: dict[int, object] = {1: target.bare}
    if target.author > 0:
        fields[2] = target.author
    return crypto_util.aes_enc(proto.serialize(fields), constants.AES_KEY, constants.AES_IV)


def send_like(jwt: str, target: Target) -> api_http.ApiResponse:
    return api_http.post(constants.GETLOGIN_HOST, LIKE_PATH, jwt, build_like_body(target))
