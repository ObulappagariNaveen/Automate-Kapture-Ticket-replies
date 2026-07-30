#!/bin/zsh
set -e

cd "$(dirname "$0")"
exec /opt/homebrew/bin/python3 kapture_ui_server.py --host 127.0.0.1 --port 8765
