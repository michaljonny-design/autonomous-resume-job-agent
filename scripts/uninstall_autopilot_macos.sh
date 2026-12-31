#!/bin/bash
set -euo pipefail
[[ "$(uname -s)" == Darwin ]] || { echo "macOS only"; exit 1; }
PLIST="$HOME/Library/LaunchAgents/local.resume-job-agent.autopilot.plist"
if [[ -f "$PLIST" ]]; then
    launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
    rm "$PLIST"
fi
echo "Autopilot background job removed; resume and SQLite tracking retained."
