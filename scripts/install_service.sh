#!/usr/bin/env bash
# Run the library server as a LaunchAgent: it starts when you log in and restarts if it crashes.
# Usage: scripts/install_service.sh [--uninstall]
# Restart it (after an update):  launchctl kickstart -k "gui/$(id -u)/com.smartlibrary.server"
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLIST_ID="com.smartlibrary.server"
PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_ID}.plist"
LOG_PATH="$REPO_DIR/data/server.log"
DOMAIN="gui/$(id -u)"

[ "$(uname -s)" = "Darwin" ] || { echo "ERROR: LaunchAgents are macOS only" >&2; exit 2; }

if [ "${1:-}" = "--uninstall" ]; then
  launchctl bootout "$DOMAIN/$PLIST_ID" 2>/dev/null || true
  rm -f "$PLIST_PATH"
  echo "已停止并移除自动启动：$PLIST_PATH"
  exit 0
fi
[ -z "${1:-}" ] || { echo "ERROR: unknown flag '$1'. Usage: $0 [--uninstall]" >&2; exit 2; }
[ -x "$REPO_DIR/.venv/bin/python" ] || { echo "ERROR: 没有 .venv，先运行 ./install.sh" >&2; exit 2; }

if lsof -nP -iTCP:8765 -sTCP:LISTEN -t >/dev/null 2>&1 && ! launchctl print "$DOMAIN/$PLIST_ID" >/dev/null 2>&1; then
  echo "ERROR: 8765 端口已有一个手动启动的服务。先停掉它（Ctrl-C 或 kill -TERM），再运行本脚本。" >&2
  exit 3
fi

mkdir -p "$HOME/Library/LaunchAgents" "$REPO_DIR/data"
/usr/bin/python3 - "$PLIST_PATH" "$PLIST_ID" "$REPO_DIR" "$LOG_PATH" <<'PY'
import plistlib
import sys
from pathlib import Path

plist_path, plist_id, repo_dir, log_path = sys.argv[1:5]
payload = {
    "Label": plist_id,
    "ProgramArguments": ["/bin/bash", f"{repo_dir}/start.sh"],
    "WorkingDirectory": repo_dir,
    "RunAtLoad": True,
    "KeepAlive": True,
    "ThrottleInterval": 10,  # a server that dies at once (disk not mounted yet) retries every 10 s, not in a tight loop
    "StandardOutPath": log_path,
    "StandardErrorPath": log_path,
}
Path(plist_path).write_bytes(plistlib.dumps(payload))
PY

launchctl bootout "$DOMAIN/$PLIST_ID" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST_PATH"
echo "已安装自动启动：$PLIST_PATH"
echo "日志：$LOG_PATH"
echo "重启：launchctl kickstart -k $DOMAIN/$PLIST_ID"
