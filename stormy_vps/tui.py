from dataclasses import asdict
from datetime import datetime
import json
import os
from pathlib import Path
import signal
import sys
import threading

from . import packet_builder
from .bot_runner import Account, RunConfig, run_season

# ANSI colors (work on Linux, WSL, and modern Windows Terminal)
if os.name == "nt":
    os.system("")

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[96m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
MAGENTA = "\033[95m"
WHITE = "\033[97m"

_LOG_LOCK = threading.Lock()


def _clear() -> None:
    print("\033[2J\033[H", end="", flush=True)


def _pause(msg: str = "Press Enter to continue...") -> None:
    try:
        input(f"\n{DIM}{msg}{RESET}")
    except EOFError:
        pass


def _banner() -> None:
    print(
        f"""{CYAN}{BOLD}
   _____ _______ ____  _____  __  ____     __   ________   __
  / ____|__   __/ __ \\|  __ \\|  \\/  \\ \\   / /  |  ____\\ \\ / /
 | (___    | | | |  | | |__) | \\  / |\\ \\_/ /___| |__   \\ V / 
  \\___ \\   | | | |  | |  _  /| |\\/| | \\   /____|  __|   > <  
  ____) |  | | | |__| | | \\ \\| |  | |  | |     | |     / . \\ 
 |_____/   |_|  \\____/|_|  \\_\\_|  |_|  |_|     |_|    /_/ \\_\\
{RESET}{MAGENTA}{BOLD}      STORMY-FX VPS Terminal UI{RESET}  {DIM}|{RESET}  {WHITE}This src by STORMY FX · TG: @storm_fx{RESET}
"""
    )


def save_accounts(path: Path, accounts: list[Account]) -> None:
    lines = [f"{a.uid}:{a.password}" for a in accounts]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def save_config(path: Path, cfg: RunConfig) -> None:
    path.write_text(json.dumps(asdict(cfg), indent=2) + "\n", encoding="utf-8")


def _tui_log(level: str, uid: str, message: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    lvl = level.upper()
    color = WHITE
    if lvl == "OK":
        color = GREEN
    elif lvl == "WARN":
        color = YELLOW
    elif lvl == "ERR":
        color = RED
    elif lvl == "INFO":
        color = CYAN
    tag = f"[{uid}] " if uid else ""
    with _LOG_LOCK:
        print(f"{DIM}{ts}{RESET} {color}[{lvl:4s}]{RESET} {tag}{message}", flush=True)


def _add_accounts_screen(accounts_path: Path, accounts: list[Account]) -> None:
    _clear()
    _banner()
    print(f"{CYAN}{BOLD}── Add Accounts ──────────────────────────────────────────{RESET}")
    print(f"{DIM}Paste accounts one per line in uid:password format.{RESET}")
    print(f"{DIM}Press Enter on an empty line when finished.{RESET}\n")

    added = 0
    existing = {a.uid for a in accounts}
    while True:
        try:
            line = input(f"{WHITE}> {RESET}").strip()
        except EOFError:
            break
        if not line:
            break
        if ":" in line:
            uid, pwd = line.split(":", 1)
        elif "," in line:
            uid, pwd = line.split(",", 1)
        else:
            parts = line.split(None, 1)
            if len(parts) != 2:
                print(f"{YELLOW}[!] Skipped invalid line (use uid:password){RESET}")
                continue
            uid, pwd = parts
        uid, pwd = uid.strip(), pwd.strip()
        if not uid or not pwd:
            print(f"{YELLOW}[!] Skipped empty uid/password{RESET}")
            continue
        if uid in existing:
            for i, acc in enumerate(accounts):
                if acc.uid == uid:
                    accounts[i] = Account(uid=uid, password=pwd)
            print(f"{CYAN}[~] Updated existing UID: {uid}{RESET}")
        else:
            accounts.append(Account(uid=uid, password=pwd))
            existing.add(uid)
            added += 1
            print(f"{GREEN}[+] Added UID: {uid}{RESET}")

    save_accounts(accounts_path, accounts)
    print(f"\n{GREEN}Saved {len(accounts)} total account(s) to {accounts_path}.{RESET}")
    _pause()


def _delete_accounts_screen(accounts_path: Path, accounts: list[Account]) -> None:
    _clear()
    _banner()
    print(f"{CYAN}{BOLD}── Delete Accounts ───────────────────────────────────────{RESET}")
    if not accounts:
        print(f"{YELLOW}No accounts found in {accounts_path}.{RESET}")
        _pause()
        return

    for idx, acc in enumerate(accounts, 1):
        masked = acc.password[:3] + "***" if len(acc.password) > 3 else "***"
        print(f"  {CYAN}[{idx:2d}]{RESET} {acc.uid}  {DIM}({masked}){RESET}")

    print(f"\n{DIM}Enter number (e.g. 2), range (e.g. 1-3), 'all', or Enter to cancel:{RESET}")
    try:
        choice = input(f"{WHITE}Delete > {RESET}").strip().lower()
    except EOFError:
        return

    if not choice:
        return

    if choice == "all":
        accounts.clear()
        save_accounts(accounts_path, accounts)
        print(f"{GREEN}[✓] All accounts deleted.{RESET}")
        _pause()
        return

    to_delete: set[int] = set()
    for part in choice.split(","):
        part = part.strip()
        if "-" in part:
            try:
                s_str, e_str = part.split("-", 1)
                s, e = int(s_str), int(e_str)
                for n in range(min(s, e), max(s, e) + 1):
                    if 1 <= n <= len(accounts):
                        to_delete.add(n - 1)
            except ValueError:
                pass
        else:
            try:
                n = int(part)
                if 1 <= n <= len(accounts):
                    to_delete.add(n - 1)
            except ValueError:
                pass

    if not to_delete:
        print(f"{YELLOW}[!] No valid indices selected.{RESET}")
        _pause()
        return

    remaining = [acc for i, acc in enumerate(accounts) if i not in to_delete]
    removed = len(accounts) - len(remaining)
    accounts[:] = remaining
    save_accounts(accounts_path, accounts)
    print(f"{GREEN}[✓] Deleted {removed} account(s). {len(accounts)} remaining.{RESET}")
    _pause()


def _change_map_screen(config_path: Path, cfg: RunConfig) -> None:
    _clear()
    _banner()
    print(f"{CYAN}{BOLD}── Change Map Code ───────────────────────────────────────{RESET}")
    cur = cfg.map_code if cfg.map_code else "(default standard)"
    print(f"Current Map Code: {YELLOW}{cur}{RESET}\n")
    print(f"{DIM}Examples:{RESET}")
    print(f"  Craftland : #FREEFIRE068B6C8B700BE9C165760D65AED88604Q465/1")
    print(f"  BR 6-char : Q07D64")
    print(f"  Clear     : type 'clear' to reset\n")

    try:
        val = input(f"{WHITE}New Map Code (Enter to cancel) > {RESET}").strip()
    except EOFError:
        return

    if not val:
        return
    if val.lower() == "clear":
        cfg.map_code = ""
        save_config(config_path, cfg)
        print(f"{GREEN}[✓] Map code cleared.{RESET}")
        _pause()
        return

    try:
        packet_builder.parse_map_code(val)
    except Exception as exc:
        print(f"{RED}[!] Invalid map code: {exc}{RESET}")
        _pause()
        return

    cfg.map_code = val
    save_config(config_path, cfg)
    print(f"{GREEN}[✓] Map code updated to: {val}{RESET}")
    _pause()


def _settings_screen(config_path: Path, cfg: RunConfig) -> None:
    while True:
        _clear()
        _banner()
        print(f"{CYAN}{BOLD}── Run Settings ──────────────────────────────────────────{RESET}")
        print(f"  {CYAN}[1]{RESET} Match Duration (sec)       : {WHITE}{cfg.match_duration_seconds}{RESET}")
        print(f"  {CYAN}[2]{RESET} Delay Between Rounds (sec) : {WHITE}{cfg.delay_between_rounds_seconds}{RESET}")
        print(f"  {CYAN}[3]{RESET} Rounds Per Account         : {WHITE}{cfg.rounds_per_account}{RESET}")
        print(f"  {CYAN}[4]{RESET} Parallel Join Slots        : {WHITE}{cfg.parallel_accounts}{RESET}")
        print(f"  {CYAN}[5]{RESET} Follow Target UID (0=off)  : {WHITE}{cfg.follow_target_uid}{RESET}")
        print(f"  {CYAN}[6]{RESET} Follow After Matches       : {WHITE}{cfg.follow_after_matches}{RESET}")
        print(f"  {CYAN}[0]{RESET} Back")
        print()
        try:
            ch = input(f"{WHITE}Select > {RESET}").strip()
        except EOFError:
            return
        if ch == "0" or not ch:
            return
        prompts = {
            "1": ("match_duration_seconds", "Match Duration (seconds)"),
            "2": ("delay_between_rounds_seconds", "Delay Between Rounds (seconds)"),
            "3": ("rounds_per_account", "Rounds Per Account"),
            "4": ("parallel_accounts", "Parallel Join Slots"),
            "5": ("follow_target_uid", "Follow Target UID (0 to disable)"),
            "6": ("follow_after_matches", "Follow After Matches"),
        }
        if ch not in prompts:
            continue
        attr, label = prompts[ch]
        try:
            raw = input(f"{WHITE}New {label} > {RESET}").strip()
            if not raw:
                continue
            val = int(raw)
            if val < 0 or (attr in ("rounds_per_account", "parallel_accounts", "match_duration_seconds") and val < 1):
                print(f"{RED}[!] Value out of range.{RESET}")
                _pause()
                continue
            setattr(cfg, attr, val)
            save_config(config_path, cfg)
            print(f"{GREEN}[✓] Saved {label} = {val}{RESET}")
            _pause()
        except ValueError:
            print(f"{RED}[!] Please enter a valid integer.{RESET}")
            _pause()


def _start_bot_screen(accounts: list[Account], cfg: RunConfig) -> None:
    _clear()
    _banner()
    if not accounts:
        print(f"{RED}[!] No accounts loaded! Add accounts first from Option [1].{RESET}")
        _pause()
        return

    print(f"{GREEN}{BOLD}── Starting Bot Season ───────────────────────────────────{RESET}")
    print(f"{DIM}Press Ctrl+C anytime to stop gracefully and return to menu.{RESET}\n")

    stop_event = threading.Event()
    prev_handler = signal.getsignal(signal.SIGINT)

    def _on_sigint(_sig, _frame) -> None:
        if not stop_event.is_set():
            _tui_log("info", "", "Ctrl+C detected — stopping in-flight rounds...")
            stop_event.set()

    signal.signal(signal.SIGINT, _on_sigint)
    try:
        shared = run_season(accounts, cfg, _tui_log, stop_event)
        print()
        print(f"{CYAN}{BOLD}── Season Summary ────────────────────────────────────────{RESET}")
        print(
            f"  Joins: {GREEN}{shared.joins.get()}{RESET}  |  "
            f"Likes OK: {GREEN}{shared.like_ok.get()}{RESET}  "
            f"Fail: {YELLOW}{shared.like_fail.get()}{RESET}  |  "
            f"Follow OK: {GREEN}{shared.follow_ok.get()}{RESET}  "
            f"Fail: {YELLOW}{shared.follow_fail.get()}{RESET}"
        )
    finally:
        signal.signal(signal.SIGINT, prev_handler)

    _pause("Press Enter to return to main menu...")


def run_tui(
    accounts_path: Path,
    config_path: Path,
    accounts: list[Account],
    cfg: RunConfig,
) -> int:
    while True:
        _clear()
        _banner()
        map_disp = cfg.map_code if cfg.map_code else f"{DIM}(default standard){RESET}"
        follow_disp = str(cfg.follow_target_uid) if cfg.follow_target_uid > 0 else f"{DIM}Off{RESET}"
        acc_color = GREEN if accounts else RED

        print(f"{CYAN}{BOLD}┌─ Status ────────────────────────────────────────────────┐{RESET}")
        print(f"│  Accounts : {acc_color}{len(accounts)}{RESET} ({accounts_path.name})")
        print(f"│  Map Code : {YELLOW}{map_disp}{RESET}")
        print(
            f"│  Config   : Duration={WHITE}{cfg.match_duration_seconds}s{RESET} | "
            f"Rounds={WHITE}{cfg.rounds_per_account}{RESET} | "
            f"Parallel={WHITE}{cfg.parallel_accounts}{RESET} | "
            f"Follow={WHITE}{follow_disp}{RESET}"
        )
        print(f"{CYAN}{BOLD}└─────────────────────────────────────────────────────────┘{RESET}\n")

        print(f"  {CYAN}[1]{RESET} Add Accounts")
        print(f"  {CYAN}[2]{RESET} Delete Accounts")
        print(f"  {CYAN}[3]{RESET} Change Map Code")
        print(f"  {CYAN}[4]{RESET} Settings (Duration / Rounds / Parallel / Follow)")
        print(f"  {GREEN}{BOLD}[5] START BOT{RESET}")
        print(f"  {RED}[0]{RESET} Exit\n")

        try:
            choice = input(f"{WHITE}Select option > {RESET}").strip()
        except (EOFError, KeyboardInterrupt):
            print(f"\n{DIM}Bye!{RESET}")
            return 0

        if choice == "1":
            _add_accounts_screen(accounts_path, accounts)
        elif choice == "2":
            _delete_accounts_screen(accounts_path, accounts)
        elif choice == "3":
            _change_map_screen(config_path, cfg)
        elif choice == "4":
            _settings_screen(config_path, cfg)
        elif choice == "5":
            _start_bot_screen(accounts, cfg)
        elif choice == "0":
            print(f"{DIM}Bye!{RESET}")
            return 0
