from dataclasses import dataclass
from . import api_http, constants, crypto_util, proto
from .models import Session


@dataclass
class FollowResult:
    status: int
    decoded: dict
    error: str | None = None

    def http_ok(self) -> bool:
        return self.error is None and 200 <= self.status < 300


def build_body(target_uid: int) -> bytes:
    return crypto_util.aes_enc(
        proto.serialize({1: target_uid}),
        constants.AES_KEY,
        constants.AES_IV,
    )


def follow(session: Session, target_uid: int) -> FollowResult:
    resp = api_http.post(
        constants.FOLLOW_HOST,
        constants.FOLLOW_PATH,
        session.jwt,
        build_body(target_uid),
    )
    return FollowResult(status=resp.status, decoded=proto.parse(resp.body), error=resp.error)
