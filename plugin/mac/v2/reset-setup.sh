#!/bin/sh
# For testing: forget every permission Delegate was given and run its setup again
# from the start, as on a new Mac. Needs no password. Recordings are kept.
LABEL="com.local.delegate"
BASE="$HOME/.delegate"
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
pkill -x Delegate >/dev/null 2>&1 || true
tccutil reset All "$LABEL" >/dev/null
rm -f "$BASE/setup-done" "$BASE/setup-step" "$BASE"/asked-*
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "Reset: Delegate has no permissions and its setup window is open again."
