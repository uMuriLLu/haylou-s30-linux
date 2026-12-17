#!/usr/bin/env bash
# Gera dist/haylou-s30-linux (binário único) com PyInstaller.
set -euo pipefail
cd "$(dirname "$0")"

python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt pyinstaller

pyinstaller --onefile --noconsole --name haylou-s30-linux app.py

echo "Pronto: dist/haylou-s30-linux"
