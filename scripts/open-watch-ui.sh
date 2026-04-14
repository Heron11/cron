#!/usr/bin/env bash
# Open only the live --watch dashboard (no background daemon). Used by cronview and start-background.sh.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_DIR="$REPO_ROOT/.cron"
PYTHON="${PYTHON:-python3}"

mkdir -p "$LOG_DIR"

if [[ "$(uname -s)" == "Darwin" ]]; then
  WATCH_LAUNCHER="$LOG_DIR/open-watch.command"
  cat >"$WATCH_LAUNCHER" <<EOF
#!/bin/bash
cd $(printf %q "$REPO_ROOT")
export PYTHONUNBUFFERED=1
exec $PYTHON cron_scheduler.py --watch
EOF
  chmod +x "$WATCH_LAUNCHER"
  open "$WATCH_LAUNCHER"
  echo "Opened live dashboard (--watch) in a new Terminal window."
else
  echo "Run in a terminal:"
  echo "  cd $(printf %q "$REPO_ROOT") && PYTHONUNBUFFERED=1 $PYTHON cron_scheduler.py --watch"
fi
