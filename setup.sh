#!/usr/bin/env bash
set -euo pipefail

echo "=================================================="
echo "   STORMY-FX VPS Setup  |  TG: @storm_fx"
echo "   This src by STORMY FX"
echo "=================================================="

if command -v apt-get >/dev/null 2>&1; then
    echo "[*] Updating apt & installing Python3 venv/pip..."
    sudo apt-get update -y
    sudo apt-get install -y python3 python3-pip python3-venv
elif command -v dnf >/dev/null 2>&1; then
    echo "[*] Installing Python3 via dnf..."
    sudo dnf install -y python3 python3-pip
elif command -v yum >/dev/null 2>&1; then
    echo "[*] Installing Python3 via yum..."
    sudo yum install -y python3 python3-pip
fi

if [ ! -d ".venv" ]; then
    echo "[*] Creating virtual environment (.venv)..."
    python3 -m venv .venv
fi

echo "[*] Activating .venv & installing dependencies..."
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

if [ ! -f "accounts.txt" ] && [ -f "accounts.example.txt" ]; then
    cp accounts.example.txt accounts.txt
    echo "[+] Created accounts.txt from accounts.example.txt"
fi

if [ ! -f "config.json" ] && [ -f "config.example.json" ]; then
    cp config.example.json config.json
    echo "[+] Created config.json from config.example.json"
fi

echo ""
echo "[✓] Setup complete!"
echo "    1. Add your accounts (uid:password) in: accounts.txt"
echo "    2. Edit settings in: config.json"
echo "    3. Run:"
echo "       source .venv/bin/activate"
echo "       python3 main.py -a accounts.txt -c config.json"
echo "=================================================="
