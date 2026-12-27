#!/bin/bash
# Installs (or reinstalls) the job that runs `python -m autopublish poll`
# every 30 minutes, on macOS. Run it again after moving this folder or
# installing Claude Code somewhere else.
#
#   bash install_job.sh            install or reinstall
#   bash install_job.sh --remove   stop and remove the job
set -e

ROOT="$(cd "$(dirname "$0")" && pwd)"
LABEL="local.autopublish.$(basename "$ROOT" | tr -c 'A-Za-z0-9\n' '-')"
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"

# The job starts with a bare environment, so it gets an explicit PATH that
# includes wherever the claude CLI is installed.
JOB_PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:$ROOT/venv/bin"
if CLAUDE="$(command -v claude)"; then
    JOB_PATH="$(dirname "$CLAUDE"):$JOB_PATH"
fi

if [ "$(uname)" != "Darwin" ]; then
    echo "This script is for macOS (launchd). On Linux, add a cron line instead:"
    mkdir -p "$ROOT/logs"
    echo "  */30 * * * * cd \"$ROOT\" && PATH=\"$JOB_PATH\" venv/bin/python3 -m autopublish poll >> logs/autopublish.log 2>&1"
    exit 1
fi

launchctl unload "$DEST" 2>/dev/null || true

if [ "$1" = "--remove" ]; then
    rm -f "$DEST"
    echo "Removed. Nothing runs on its own any more."
    exit 0
fi

if [ ! -x "$ROOT/venv/bin/python3" ]; then
    echo "No venv yet. Run: bash setup.sh" >&2
    exit 1
fi
if [ ! -f "$ROOT/config.yaml" ]; then
    echo "No config.yaml yet. Run: python -m autopublish init" >&2
    exit 1
fi

mkdir -p "$ROOT/logs" "$HOME/Library/LaunchAgents"
sed -e "s|__LABEL__|$LABEL|g" -e "s|__ROOT__|$ROOT|g" -e "s|__PATH__|$JOB_PATH|g" \
    "$ROOT/plists/autopublish.plist.template" > "$DEST"
launchctl load "$DEST"

echo "Installed: $DEST"
echo "It runs every 30 minutes while you're logged in. The log is logs/autopublish.log."
echo "To stop it: bash install_job.sh --remove"
