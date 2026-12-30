import argparse
from datetime import datetime
import json
from pathlib import Path
import signal
import sys
import threading

from stormy_vps.bot_runner import Account, RunConfig, run_season
from stormy_vps.tui import run_tui

_LOG_LOCK = threading.Lock()


def console_log(level: str, uid: str, message: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    tag = f"[{uid}] " if uid else ""
    with _LOG_LOCK:
        print(f"{ts} [{level.upper():4s}] {tag}{message}", flush=True)


def load_accounts(path: Path) -> list[Account]:
    if not path.exists():
        raise FileNotFoundError(f"Accounts file not found: {path}")

    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return []

    if raw.startswith("["):
        data = json.loads(raw)
        return [Account(uid=str(item["uid"]), password=str(item["password"])) for item in data]

    accounts: list[Account] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            uid, pwd = line.split(":", 1)
        elif "," in line:
            uid, pwd = line.split(",", 1)
        else:
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            uid, pwd = parts
        accounts.append(Account(uid=uid.strip(), password=pwd.strip()))
    return accounts


def load_config(path: Path | None) -> RunConfig:
    cfg = RunConfig()
    if path and path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if "map_code" in data:
            cfg.map_code = str(data["map_code"])
        if "match_duration_seconds" in data:
            cfg.match_duration_seconds = int(data["match_duration_seconds"])
        if "delay_between_rounds_seconds" in data:
            cfg.delay_between_rounds_seconds = int(data["delay_between_rounds_seconds"])
        if "rounds_per_account" in data:
            cfg.rounds_per_account = int(data["rounds_per_account"])
        if "parallel_accounts" in data:
            cfg.parallel_accounts = int(data["parallel_accounts"])
        if "follow_target_uid" in data:
            cfg.follow_target_uid = int(data["follow_target_uid"])
        if "follow_after_matches" in data:
            cfg.follow_after_matches = int(data["follow_after_matches"])
    return cfg


def main() -> int:
    parser = argparse.ArgumentParser(description="STORMY-FX Python VPS Runner")
    parser.add_argument("-a", "--accounts", default="accounts.txt", help="Path to accounts file (uid:password)")
    parser.add_argument("-c", "--config", default="config.json", help="Optional JSON config file")
    parser.add_argument("--map", dest="map_code", help="Map code (6-char BR or 36-char Craftland)")
    parser.add_argument("--duration", type=int, help="Match duration in seconds (default 600)")
    parser.add_argument("--delay", type=int, help="Delay between rounds in seconds (default 15)")
    parser.add_argument("--rounds", type=int, help="Rounds per account (default 1)")
    parser.add_argument("--parallel", type=int, help="Parallel join slots (default 5)")
    parser.add_argument("--follow-uid", type=int, help="Target UID to follow (0 = disabled)")
    parser.add_argument("--follow-after", type=int, help="Follow after N matches (default 3)")
    parser.add_argument("--ui", action="store_true", help="Open interactive Terminal UI")
    args = parser.parse_args()

    acc_path = Path(args.accounts)
    cfg_path = Path(args.config) if args.config else Path("config.json")
    cfg = load_config(cfg_path if cfg_path.exists() else None)

    if args.map_code is not None:
        cfg.map_code = args.map_code
    if args.duration is not None:
        cfg.match_duration_seconds = args.duration
    if args.delay is not None:
        cfg.delay_between_rounds_seconds = args.delay
    if args.rounds is not None:
        cfg.rounds_per_account = args.rounds
    if args.parallel is not None:
        cfg.parallel_accounts = args.parallel
    if args.follow_uid is not None:
        cfg.follow_target_uid = args.follow_uid
    if args.follow_after is not None:
        cfg.follow_after_matches = args.follow_after

    # Launch interactive Terminal UI when run with no flags or --ui
    if args.ui or len(sys.argv) == 1:
        accounts = load_accounts(acc_path) if acc_path.exists() else []
        return run_tui(acc_path, cfg_path, accounts, cfg)

    accounts = load_accounts(acc_path)
    if not accounts:
        console_log("warn", "", "No accounts loaded. Add uid:password lines to accounts.txt")
        return 1

    print("==================================================", flush=True)
    print("   STORMY-FX VPS Runner  |  This src by STORMY FX", flush=True)
    print("   Telegram: @storm_fx", flush=True)
    print("==================================================", flush=True)

    stop_event = threading.Event()

    def _handle_sig(signum, _frame) -> None:
        if not stop_event.is_set():
            console_log("info", "", f"Signal {signum} received — stopping gracefully...")
            stop_event.set()

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    shared = run_season(accounts, cfg, console_log, stop_event)
    console_log(
        "info",
        "",
        f"Finished · joins={shared.joins.get()} · like_ok={shared.like_ok.get()} "
        f"like_fail={shared.like_fail.get()} · follow_ok={shared.follow_ok.get()} "
        f"follow_fail={shared.follow_fail.get()}",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
