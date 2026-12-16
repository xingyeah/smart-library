#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLIST_ID="com.smartlibrary.dailybriefing"
PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_ID}.plist"
VENV_PY="$REPO_DIR/.venv/bin/python"
TARGET_SCRIPT="$REPO_DIR/backend/briefing/run_daily.py"

AUTO_YES=0
UNINSTALL=0

for arg in "$@"; do
  case "$arg" in
    --yes|-y) AUTO_YES=1 ;;
    --uninstall) UNINSTALL=1 ;;
    *)
      echo "ERROR: unknown flag '$arg'. Usage: $0 [--yes] [--uninstall]" >&2
      exit 2
      ;;
  esac
done

if [ "$(uname -s)" != "Darwin" ]; then
  echo "ERROR: launchd helper is macOS (Darwin) only; on Linux use cron or systemd timers." >&2
  exit 2
fi

if [ "$UNINSTALL" -eq 1 ]; then
  launchctl unload "$PLIST_PATH" 2>/dev/null || true
  rm -f "$PLIST_PATH"
  echo "Removed LaunchAgent: $PLIST_PATH"
  exit 0
fi

if [ ! -x "$VENV_PY" ]; then
  echo "ERROR: missing executable $VENV_PY — create .venv before installing schedule." >&2
  exit 2
fi

if [ ! -f "$TARGET_SCRIPT" ]; then
  echo "ERROR: missing $TARGET_SCRIPT" >&2
  exit 2
fi

if [ -f "$PLIST_PATH" ] && [ "$AUTO_YES" -ne 1 ]; then
  echo "ERROR: $PLIST_PATH already exists. Re-run with --yes to overwrite." >&2
  exit 3
fi

mkdir -p "$HOME/Library/LaunchAgents" "$REPO_DIR/data/logs"
"$VENV_PY" - "$PLIST_PATH" "$PLIST_ID" "$VENV_PY" "$TARGET_SCRIPT" "$REPO_DIR" <<'PY'
import plistlib
import sys
from pathlib import Path

plist_path, plist_id, venv_py, target_script, repo_dir = sys.argv[1:6]
payload = {
    "Label": plist_id,
    "ProgramArguments": [venv_py, target_script],
    "WorkingDirectory": repo_dir,
    "StartCalendarInterval": {"Hour": 6, "Minute": 30},
    "StandardOutPath": f"{repo_dir}/data/logs/briefing-launchd.log",
    "StandardErrorPath": f"{repo_dir}/data/logs/briefing-launchd.log",
}
Path(plist_path).write_bytes(plistlib.dumps(payload))
PY

launchctl unload "$PLIST_PATH" 2>/dev/null || true
launchctl load "$PLIST_PATH"
echo "Installed 06:30 LaunchAgent: $PLIST_PATH"
