#!/bin/sh
# Remove Delegate (v1 is left alone).
#   sh uninstall.sh            removes the app and login item; keeps recordings in ~/.delegate/data
#   sh uninstall.sh --all      also deletes the app's files in ~/.delegate and resets its permissions
#
# ~/.delegate is shared: the Delegate plugin (installed from GitHub) keeps its own copy in a folder there
# (~/.delegate/delegate), which every project using the plugin runs from. --all never deletes that: any folder in
# ~/.delegate that is a copy of the plugin (it has .claude-plugin/marketplace.json) is kept.
LABEL="com.local.delegate"
BASE="$HOME/.delegate"
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
pkill -x Delegate >/dev/null 2>&1 || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
# Permissions first: macOS only resets them while the app still exists.
[ "$1" = "--all" ] && { tccutil reset All "$LABEL" >/dev/null 2>&1 || echo "Couldn't reset its permissions (System Settings › Privacy & Security)."; }
rm -rf "/Applications/Delegate.app" "$HOME/Applications/Delegate.app"

# The app's own files in ~/.delegate: everything there but a copy of the plugin.
remove_app_files() {
  [ -d "$BASE" ] || return 0
  for f in "$BASE"/* "$BASE"/.[!.]* "$BASE"/..?*; do
    [ -e "$f" ] || [ -L "$f" ] || continue
    if [ -d "$f" ] && [ ! -L "$f" ] && [ -f "$f/.claude-plugin/marketplace.json" ]; then
      KEPT="$KEPT $(basename "$f")"
      continue
    fi
    rm -rf "$f"
  done
  rmdir "$BASE" 2>/dev/null || true
}

case "$1" in --all)
  KEPT=""
  remove_app_files
  if [ -n "$KEPT" ]; then
    echo "Removed Delegate, its data and its permissions. Kept the Delegate plugin in ~/.delegate/${KEPT# }."
  else
    echo "Removed Delegate, its data and its permissions."
  fi ;;
*) echo "Removed Delegate. Recordings kept in ~/.delegate/data (--all deletes them)." ;;
esac
