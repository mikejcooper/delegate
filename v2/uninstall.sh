#!/bin/sh
# Remove Delegate (v1 is left alone).
#   sh uninstall.sh            removes the app and login item; keeps recordings in ~/.delegate/data
#   sh uninstall.sh --all      also deletes ~/.delegate and resets its permissions
LABEL="com.local.delegate"
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
pkill -x Delegate >/dev/null 2>&1 || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
# Permissions first: macOS only resets them while the app still exists.
[ "$1" = "--all" ] && { tccutil reset All "$LABEL" >/dev/null 2>&1 || echo "Couldn't reset its permissions (System Settings › Privacy & Security)."; }
rm -rf "/Applications/Delegate.app" "$HOME/Applications/Delegate.app"
case "$1" in --all)
  rm -rf "$HOME/.delegate"
  echo "Removed Delegate, its data and its permissions." ;;
*) echo "Removed Delegate. Recordings kept in ~/.delegate/data (--all deletes them)." ;;
esac
