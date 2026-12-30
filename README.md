```text
   _____ _______ ____  _____  __  ____     __   ________   __
  / ____|__   __/ __ \|  __ \|  \/  \ \   / /  |  ____\ \ / /
 | (___    | | | |  | | |__) | \  / |\ \_/ /___| |__   \ V / 
  \___ \   | | | |  | |  _  /| |\/| | \   /____|  __|   > <  
  ____) |  | | | |__| | | \ \| |  | |  | |     | |     / . \ 
 |_____/   |_|  \____/|_|  \_\_|  |_|  |_|     |_|    /_/ \_\
```

# STORMY-FX · Headless VPS Runner

> **This src by STORMY FX** · Telegram: **[@storm_fx](https://t.me/storm_fx)**

A clean, headless Python port of the **STORMY-FX** engine, engineered to run natively on **Linux VPS**, **Ubuntu/Debian**, and **WSL** without Android or UI overhead.

---

## Highlights

- **Interactive Terminal UI** — Run `python3 main.py` with no flags to open a full-screen terminal menu (Add Accounts, Delete Accounts, Change Map Code, Settings, Start Bot).
- **Zero Android Overhead** — Pure Python `socket` + `requests` + `pycryptodome` implementation of the full OAuth → MajorLogin → GetLoginData → TCP → UDP pipeline.
- **Multi-Account Concurrency** — Thread pool up to 150 accounts with a semaphore-controlled `parallel_accounts` join gate.
- **Auto Workshop Like & Follow** — Resolves Craftland/BR map targets, dispatches `/SendWorkshopLike` on match join, and triggers `/Follow` after configurable completed rounds.
- **Graceful Shutdown** — Handles `SIGINT` (`Ctrl+C`) and `SIGTERM` cleanly so in-flight rounds finish without corrupting state.

---

## Project Layout

```text
STORMY-FX-VPS/
├── main.py                  # CLI entry point & signal handler
├── setup.sh                 # One-command VPS / WSL installer
├── requirements.txt         # Python dependencies
├── accounts.example.txt     # Sample uid:password list
├── config.example.json      # Sample runtime configuration
└── stormy_vps/
    ├── __init__.py
    ├── obf_string.py        # String/byte de-obfuscation
    ├── constants.py         # Protocol constants & payloads
    ├── crypto_util.py       # AES-CBC, CRC7, custom TEA/UDP cipher
    ├── proto.py             # Lightweight protobuf codec
    ├── packet_builder.py    # UDP/TCP packet encoders & header decoder
    ├── models.py            # Session & MatchInfo dataclasses
    ├── api_http.py          # HTTPS API client
    ├── login_client.py      # OAuth + MajorLogin + GetLoginData
    ├── workshop_client.py   # Map resolution & Workshop like
    ├── follow_client.py     # Account follow client
    ├── tcp_phase.py         # TCP handshake & match server discovery
    ├── udp_phase.py         # UDP ping/idle/auth/join & ACK loop
    ├── bot_runner.py        # Account worker & season orchestrator
    └── tui.py               # Interactive VPS Terminal UI
```

---

## Quick Setup (VPS / WSL)

```bash
unzip STORMY-FX-VPS.zip -d stormy-fx
cd stormy-fx
chmod +x setup.sh
./setup.sh
```

<details>
<summary>Manual Setup (if you prefer step-by-step)</summary>

```bash
sudo apt update && sudo apt install -y python3 python3-pip python3-venv
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp accounts.example.txt accounts.txt
cp config.example.json config.json
```

</details>

---

## Configuration

### 1. `accounts.txt`
One account per line (`uid:password`), or JSON array `[{"uid": "...", "password": "..."}]`:
```text
1234567890:password123
9876543210:password456
```

### 2. `config.json`
```json
{
  "map_code": "#FREEFIRE068B6C8B700BE9C165760D65AED88604Q465/1",
  "match_duration_seconds": 600,
  "delay_between_rounds_seconds": 15,
  "rounds_per_account": 1,
  "parallel_accounts": 5,
  "follow_target_uid": 0,
  "follow_after_matches": 3
}
```

---

## Running on VPS

### Interactive Terminal UI (Recommended)
Simply run without flags (or with `--ui`):
```bash
source .venv/bin/activate
python3 main.py
```
From the terminal menu you can:
1. **Add Accounts** (paste `uid:password` lines directly)
2. **Delete Accounts** (by index, range like `1-3`, or `all`)
3. **Change Map Code** (Craftland `#FREEFIRE.../1` or 6-char BR)
4. **Settings** (Duration, Delay, Rounds, Parallel, Follow UID)
5. **START BOT** (live colored logs + `Ctrl+C` to return to menu)

### Direct CLI Mode
```bash
source .venv/bin/activate
python3 main.py -a accounts.txt -c config.json
```

### CLI Flags (Override `config.json`)

| Flag | Description | Default |
| :--- | :--- | :--- |
| `-a`, `--accounts` | Accounts file path | `accounts.txt` |
| `-c`, `--config` | JSON config file path | `config.json` |
| `--map` | 6-char BR or 36-char Craftland map code | `""` |
| `--duration` | Match stay duration (seconds) | `600` |
| `--delay` | Delay between rounds (seconds) | `15` |
| `--rounds` | Rounds per account | `1` |
| `--parallel` | Concurrent join slots | `5` |
| `--follow-uid` | Target UID to follow (`0` = off) | `0` |
| `--follow-after` | Matches required before follow | `3` |

### Keep Running After SSH Disconnect (`tmux`)
```bash
tmux new -s stormy
source .venv/bin/activate
python3 main.py -a accounts.txt -c config.json
# Detach with: Ctrl+B then D
# Re-attach later: tmux attach -t stormy
```

---

<p align="center">
  <b>This src by STORMY FX</b> · TG: <a href="https://t.me/storm_fx">@storm_fx</a>
</p>
