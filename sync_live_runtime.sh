#!/bin/zsh
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
LIVE_DIR="$HOME/Library/KaptureReplyUI"
PLIST="$HOME/Library/LaunchAgents/com.kapture.reply.ui.plist"
LABEL="com.kapture.reply.ui"
GUI_DOMAIN="gui/$(id -u)"

mkdir -p "$LIVE_DIR"

rsync -a --delete \
  --exclude 'kapture.env' \
  --exclude '__pycache__' \
  --exclude '.venv' \
  --exclude '*.log' \
  "$PROJECT_DIR/" "$LIVE_DIR/"

if [[ -f "$PLIST" ]]; then
  launchctl bootout "$GUI_DOMAIN" "$PLIST" 2>/dev/null || true
  launchctl bootstrap "$GUI_DOMAIN" "$PLIST"
  launchctl kickstart -k "$GUI_DOMAIN/$LABEL" 2>/dev/null || true
fi

echo "Kapture live runtime updated at $LIVE_DIR"
echo "Open http://127.0.0.1:8765/search.html"
