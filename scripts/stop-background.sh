#!/usr/bin/env bash
# Stop the wrapper started by start-background.sh (and usually the child python too).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PIDFILE="$REPO_ROOT/.cron/scheduler.pid"

if [[ ! -f "$PIDFILE" ]]; then
  echo "No PID file at $PIDFILE — not started via start-background.sh?"
  exit 1
fi

PID=$(cat "$PIDFILE")
if kill -0 "$PID" 2>/dev/null; then
  kill "$PID" 2>/dev/null || true
  echo "Sent SIGTERM to wrapper PID $PID"
else
  echo "PID $PID not running; removing stale PID file"
fi
rm -f "$PIDFILE"
echo "If python is still running: pkill -f 'cron_scheduler.py'"
