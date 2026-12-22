#!/usr/bin/env bash
# Update this machine to the latest code: pull, reinstall Python packages when requirements.txt changed, restart.
# Usage: scripts/update.sh
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PLIST_ID="com.smartlibrary.server"
DOMAIN="gui/$(id -u)"

[ -x .venv/bin/python ] || { echo "ERROR: 没有 .venv，先运行 ./install.sh" >&2; exit 2; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || {
  echo "ERROR: 有未提交的改动，先处理掉再更新：" >&2
  git status --short --untracked-files=no >&2
  exit 3
}

before="$(git rev-parse HEAD)"
git pull --ff-only
if [ "$before" = "$(git rev-parse HEAD)" ]; then
  echo "已是最新：$(git log --oneline -1)"
  exit 0
fi
git log --oneline "$before..HEAD"

if ! git diff --quiet "$before" HEAD -- requirements.txt; then
  echo "requirements.txt 有变化，重新安装依赖..."
  .venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
fi

if launchctl print "$DOMAIN/$PLIST_ID" >/dev/null 2>&1; then
  launchctl kickstart -k "$DOMAIN/$PLIST_ID"
  echo "服务已重启（原生库有变化时会自动重新编译）"
else
  echo "没有装自动启动：请手动重启服务（停掉 ./start.sh 再运行一次）"
fi
