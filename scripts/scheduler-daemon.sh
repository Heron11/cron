#!/usr/bin/env bash
# Run from start-background.sh via nohup. Restarts cron_scheduler.py if it ever exits.
set -u
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PYTHON="${PYTHON:-python3}"
export PYTHONUNBUFFERED=1

cd "$REPO_ROOT"

while true; do
  echo "[$(date "+%Y-%m-%d %H:%M:%S")] starting cron_scheduler.py"
  # Rich UI only when stdout is a TTY (e.g. manual run). nohup/background → plain logs.
  if [[ -t 1 ]]; then
    "$PYTHON" "$REPO_ROOT/cron_scheduler.py"
  else
    "$PYTHON" "$REPO_ROOT/cron_scheduler.py" --no-ui
  fi
  ec=$?
  echo "[$(date "+%Y-%m-%d %H:%M:%S")] cron_scheduler.py exited (${ec}) — restarting in 15s"
  sleep 15
done
