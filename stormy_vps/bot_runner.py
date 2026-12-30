from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import threading
import time
from typing import Callable

from . import follow_client, login_client, packet_builder, tcp_phase, udp_phase, workshop_client
from .models import Session

SESSION_TTL_MS = 1800000
MAX_BOT_THREADS = 150


@dataclass
class Account:
    uid: str
    password: str


@dataclass
class RunConfig:
    map_code: str = ""
    match_duration_seconds: int = 600
    delay_between_rounds_seconds: int = 15
    rounds_per_account: int = 1
    parallel_accounts: int = 5
    follow_target_uid: int = 0
    follow_after_matches: int = 3


class AtomicInt:
    def __init__(self, initial: int = 0):
        self._val = initial
        self._lock = threading.Lock()

    def inc(self) -> int:
        with self._lock:
            self._val += 1
            return self._val

    def get(self) -> int:
        with self._lock:
            return self._val


class SeasonShared:
    def __init__(self, parallel_accounts: int):
        self.joins = AtomicInt(0)
        self.follow_ok = AtomicInt(0)
        self.follow_fail = AtomicInt(0)
        self.like_ok = AtomicInt(0)
        self.like_fail = AtomicInt(0)
        self.like_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="cc-like")
        self.join_gate = threading.Semaphore(max(1, parallel_accounts))
        self._target: workshop_client.Target | None = None
        self._target_ts = 0.0
        self._target_lock = threading.Lock()

    def like_target(self, jwt: str, map_code: str) -> workshop_client.Target:
        with self._target_lock:
            now_ms = time.time() * 1000.0
            if self._target is None or (
                self._target.author <= 0 and (now_ms - self._target_ts) >= 60000
            ):
                self._target = workshop_client.resolve(jwt, map_code)
                self._target_ts = now_ms
            return self._target


class BotRunner:
    def __init__(
        self,
        account: Account,
        config: RunConfig,
        raw_match_start: bytes,
        log_fn: Callable[[str, str, str], None],
        stop_event: threading.Event,
        shared: SeasonShared,
    ):
        self.account = account
        self.config = config
        self.raw_match_start = raw_match_start
        self.log = log_fn
        self.stop_event = stop_event
        self.shared = shared
        self.session: Session | None = None
        self.finished_matches = 0
        self.follow_sent = False

    def _sleep_stoppable(self, ms: int) -> None:
        deadline = time.monotonic() + (ms / 1000.0)
        while time.monotonic() < deadline and not self.stop_event.is_set():
            rem = deadline - time.monotonic()
            if rem > 0:
                self.stop_event.wait(min(0.25, rem))

    def _acquire_join_slot(self) -> bool:
        while not self.stop_event.is_set():
            if self.shared.join_gate.acquire(timeout=0.25):
                return True
        return False

    def _ensure_session(self, round_num: int, force: bool = False) -> None:
        expired = (
            self.session is None
            or (int(time.time() * 1000) - self.session.login_ts) > SESSION_TTL_MS
        )
        if force or expired:
            self.session = login_client.login(self.account.uid, self.account.password)
            self.log(
                "info",
                self.account.uid,
                f"Round {round_num}: logged in · nick={self.session.nickname} region={self.session.region}",
            )

    def _try_tcp_with_retries(self):
        assert self.session is not None
        for attempt in range(2):
            if self.stop_event.is_set():
                raise InterruptedError("stop")
            try:
                info = tcp_phase.run(
                    self.session, self.raw_match_start, self.stop_event.is_set
                )
                if info is not None:
                    return info
            except InterruptedError:
                raise
            except Exception as exc:
                self.log("warn", self.account.uid, f"tcp phase: {exc}")
            if attempt == 0 and not self.stop_event.is_set():
                self._sleep_stoppable(1500)
        return None

    def _send_like(self, session: Session, map_code: str) -> None:
        last_err = ""
        for _ in range(2):
            target = self.shared.like_target(session.jwt, map_code)
            resp = workshop_client.send_like(session.jwt, target)
            if resp.ok():
                self.shared.like_ok.inc()
                author_txt = f" · author {target.author}" if target.author > 0 else " · no author id"
                self.log("ok", self.account.uid, f"LIKE SENT · {target.bare}{author_txt}")
                return
            if resp.error is not None:
                last_err = resp.error
            else:
                hint = resp.server_hint()
                hint_txt = f" · server: {hint}" if hint else ""
                last_err = f"HTTP {resp.status}{hint_txt}"
            retryable = resp.error is not None or resp.status >= 500
            if not retryable:
                break
            self._sleep_stoppable(1000)

        self.shared.like_fail.inc()
        self.log("warn", self.account.uid, f"LIKE failed: {last_err}")

    def _fire_like(self, session: Session) -> None:
        code = (self.config.map_code or "").strip()
        if code and not self.stop_event.is_set():
            try:
                self.shared.like_pool.submit(self._send_like, session, code)
            except RuntimeError:
                pass

    def _send_follow(self, round_num: int) -> None:
        target_uid = self.config.follow_target_uid
        for attempt in range(2):
            if self.stop_event.is_set():
                return
            try:
                self._ensure_session(round_num, force=(attempt > 0))
                assert self.session is not None
                res = follow_client.follow(self.session, target_uid)
            except Exception as exc:
                self.log("warn", self.account.uid, f"follow: login failed: {exc}")
                self.shared.follow_fail.inc()
                return

            if res.error is not None:
                self.log("warn", self.account.uid, f"follow {target_uid} network error: {res.error}")
                self.shared.follow_fail.inc()
                return

            if res.http_ok():
                self.follow_sent = True
                self.shared.follow_ok.inc()
                self.log(
                    "info",
                    self.account.uid,
                    f"follow {target_uid} sent after {self.finished_matches} match(es) · HTTP {res.status} · {res.decoded}",
                )
                return

            self.log(
                "warn",
                self.account.uid,
                f"follow {target_uid} HTTP {res.status} · {res.decoded}",
            )
            if res.status in (401, 403):
                self.session = None
                if attempt == 1:
                    self.shared.follow_fail.inc()
            else:
                self.shared.follow_fail.inc()
                return

    def _play_round(self, round_num: int) -> bool:
        if not self._acquire_join_slot():
            return False

        gate_released = threading.Event()

        def release_gate() -> None:
            if not gate_released.is_set():
                gate_released.set()
                self.shared.join_gate.release()

        try:
            self._ensure_session(round_num, force=False)
            match_info = self._try_tcp_with_retries()
            if match_info is None:
                self.session = None
                self._ensure_session(round_num, force=True)
                match_info = self._try_tcp_with_retries()

            if match_info is None:
                self.session = None
                raise RuntimeError("no UDP server received")

            if self.stop_event.is_set():
                return False

            assert self.session is not None
            sess = self.session

            def on_joined() -> None:
                release_gate()
                self.shared.joins.inc()
                self._fire_like(sess)

            joined = udp_phase.run(
                match_info=match_info,
                session=sess,
                uid=self.account.uid,
                nickname=sess.nickname,
                map_code=self.config.map_code,
                duration_ms=self.config.match_duration_seconds * 1000,
                stop_check=self.stop_event.is_set,
                log_fn=self.log,
                on_joined=on_joined,
            )
            if not joined:
                self.session = None
                raise RuntimeError("join timeout (no cmd=176)")
            return not self.stop_event.is_set()
        finally:
            release_gate()

    def run(self) -> None:
        has_follow = self.config.follow_target_uid > 0
        if has_follow and self.config.rounds_per_account < self.config.follow_after_matches:
            self.log(
                "warn",
                self.account.uid,
                f"follow gated: rounds per account ({self.config.rounds_per_account}) < "
                f"follow-after matches ({self.config.follow_after_matches}) so it will never fire",
            )

        r = 1
        while r <= self.config.rounds_per_account and not self.stop_event.is_set():
            try:
                if self._play_round(r):
                    self.finished_matches += 1
                    if (
                        has_follow
                        and not self.follow_sent
                        and self.finished_matches >= self.config.follow_after_matches
                    ):
                        self._send_follow(r)
                if self.stop_event.is_set():
                    return
                self._sleep_stoppable(self.config.delay_between_rounds_seconds * 1000)
                r += 1
            except InterruptedError:
                return
            except Exception as exc:
                self.log("warn", self.account.uid, f"round {r} failed: {exc}")


def run_season(
    accounts: list[Account],
    config: RunConfig,
    log_fn: Callable[[str, str, str], None],
    stop_event: threading.Event | None = None,
) -> SeasonShared:
    stop = stop_event or threading.Event()
    shared = SeasonShared(config.parallel_accounts)

    try:
        raw_match_start = packet_builder.build_match_start(config.map_code)
    except Exception as exc:
        log_fn("warn", "", f"map code rejected: {exc}")
        raw_match_start = packet_builder.build_match_start("")

    log_fn(
        "info",
        "",
        f"Season started · map {config.map_code} · {len(accounts)} accounts · "
        f"parallel {config.parallel_accounts} · {config.rounds_per_account} round(s)",
    )

    workers = max(1, min(len(accounts), MAX_BOT_THREADS))

    def _run_account(acc: Account) -> None:
        try:
            BotRunner(acc, config, raw_match_start, log_fn, stop, shared).run()
        except Exception as exc:
            log_fn("warn", acc.uid, f"fatal: {exc}")

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="cc-bot") as pool:
        futures = [pool.submit(_run_account, acc) for acc in accounts]
        for f in futures:
            f.result()

    shared.like_pool.shutdown(wait=True)
    return shared
