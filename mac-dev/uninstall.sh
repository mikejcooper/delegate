#!/bin/sh
# Remove Day Recorder.
#   sh uninstall.sh                 removes the app, login item and code; keeps recordings
#   sh uninstall.sh --delete-data   also deletes all recordings (~/.day-recorder/data)
LABEL="com.local.dayrecorder"
BASE="$HOME/.day-recorder"

launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
pkill -f "$BASE/app/recorder.py" >/dev/null 2>&1 || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
# Forget the permissions given to the app (tccutil needs the app to still exist, so before deleting it)
for service in ScreenCapture Accessibility ListenEvent AppleEvents; do
  tccutil reset "$service" "$LABEL" >/dev/null 2>&1 || true
done
rm -rf "/Applications/Day Recorder.app" "$HOME/Applications/Day Recorder.app"
rm -f "$BASE/asked-screen-recording"
rm -rf "$BASE/app" "$BASE/.venv" "$BASE/env" "$BASE/digest" "$BASE/logs"

if [ "$1" = "--delete-data" ]; then
  rm -rf "$BASE"
  echo "Day Recorder and all its recordings are removed."
else
  rm -f "$BASE/uninstall.sh"
  echo "Day Recorder is removed. Recordings are kept in $BASE/data (delete with: rm -rf $BASE)."
fi
