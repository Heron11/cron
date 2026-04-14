#!/usr/bin/env bash
# Detach the scheduler from this terminal (survives closing the window).
# Restarts the Python process if it exits. On macOS, opens a live --watch UI by default.
# Set CRON_OPEN_WATCH=0 to skip opening the dashboard window.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_DIR="$REPO_ROOT/.cron"
LOG="$LOG_DIR/scheduler.log"
PIDFILE="$LOG_DIR/scheduler.pid"
PYTHON="${PYTHON:-python3}"

mkdir -p "$LOG_DIR"

if [[ -f "$PIDFILE" ]]; then
  PID=$(cat "$PIDFILE" 2>/dev/null || true)
  if [[ -n "${PID:-}" ]] && kill -0 "$PID" 2>/dev/null; then
    echo "Already running (PID ${PID}). Stop with: scripts/stop-background.sh"
    exit 1
  fi
fi

export PYTHONUNBUFFERED=1
nohup "$SCRIPT_DIR/scheduler-daemon.sh" >>"$LOG" 2>&1 &
echo $! >"$PIDFILE"
echo "Started background wrapper PID $(cat "$PIDFILE")"
echo "Log file: $LOG"
echo "Stop with: $REPO_ROOT/scripts/stop-background.sh"

if [[ "${CRON_OPEN_WATCH:-1}" == "0" ]]; then
  echo "Live UI skipped (CRON_OPEN_WATCH=0). Run manually: $PYTHON $REPO_ROOT/cron_scheduler.py --watch"
  exit 0
fi

bash "$SCRIPT_DIR/open-watch-ui.sh"
