#!/bin/zsh
set -e

cd "/Users/obulappagari.naveen/Documents/Codex/2026-07-07/hi-i-want-to-send-an/Automate Kapture Ticket replies"
exec /opt/homebrew/bin/python3 kapture_ui_server.py --host 127.0.0.1 --port 8765
