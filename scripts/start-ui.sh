#!/usr/bin/env bash
# Open the interactive scheduler (banner, colors, spinners) in Terminal.app.
# Background mode (start-background.sh) has no TTY — use this when you want the full UI.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_DIR="$REPO_ROOT/.cron"
PIDFILE="$LOG_DIR/scheduler.pid"
PYTHON="${PYTHON:-python3}"

mkdir -p "$LOG_DIR"

if [[ -f "$PIDFILE" ]]; then
  PID=$(cat "$PIDFILE" 2>/dev/null || true)
  if [[ -n "${PID:-}" ]] && kill -0 "$PID" 2>/dev/null; then
    echo "Note: background scheduler may already be running (wrapper PID ${PID})." >&2
    echo "      Two instances can race on job state — run cronstop first." >&2
    echo "" >&2
  fi
fi

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Run in a terminal for the full UI:"
  echo "  cd $(printf %q "$REPO_ROOT") && PYTHONUNBUFFERED=1 $PYTHON cron_scheduler.py"
  if [[ -t 0 && -t 1 ]]; then
    cd "$REPO_ROOT" && exec env PYTHONUNBUFFERED=1 "$PYTHON" cron_scheduler.py
  fi
  exit 0
fi

# macOS: double-clickable .command file opens Terminal with a TTY → rich UI works
LAUNCHER="$LOG_DIR/open-scheduler-ui.command"
cat >"$LAUNCHER" <<EOF
#!/bin/bash
cd $(printf %q "$REPO_ROOT")
export PYTHONUNBUFFERED=1
exec $PYTHON cron_scheduler.py
EOF
chmod +x "$LAUNCHER"
open "$LAUNCHER"
echo "Opened Terminal with the Cron scheduler UI (close that window to stop)."
