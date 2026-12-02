#!/bin/sh
# Copy Delegate for Mac (the menu-bar app behind the board's Memory tab) into the plugin, at plugin/mac/, so every
# install has its installer and "delegate set up memory" never has to ask where it is. For whoever releases the
# plugin, before a release; it doesn't ship.
#
#   sh tools/sync-mac.sh [<day-recorder folder>]     default: ~/Coding/day-recorder
#
# Takes only what v2/install.sh builds and copies, from the recorder's last commit (never uncommitted work), and
# writes that commit to plugin/mac/SOURCE. Its tests, simulations and dev scripts stay behind. plugin/mac/ is
# replaced as a whole, so a file the recorder dropped goes here too.
set -e
REPO=$(cd "$(dirname "$0")/.." && pwd)
SRC=$(cd "${1:-$HOME/Coding/day-recorder}" && pwd)
DEST="$REPO/plugin/mac"
git -C "$SRC" rev-parse --verify -q HEAD >/dev/null || { echo "Not a git repository: $SRC"; exit 1; }
[ -n "$(git -C "$SRC" status --porcelain --untracked-files=no)" ] && echo "Note: $SRC has uncommitted changes; they're not copied."

# what v2/install.sh takes from the source: its own folder, the top-level code and pages, three folders, three
# Swift files (the app's other Swift files are in v2/macos)
FILES=$(git -C "$SRC" ls-tree -r --name-only HEAD | grep -E \
  '^[^/]+\.(py|html|js)$|^(vendor|memory_template|ideas_ui)/|^macos/(AudioRecorder|Transcriber|make_icon)\.swift$|^v2/(install|uninstall)\.sh$|^v2/macos/[^/]+\.swift$')
[ -n "$FILES" ] || { echo "Nothing to copy from $SRC"; exit 1; }

TMP=$(mktemp -d)
# shellcheck disable=SC2086
git -C "$SRC" archive --format=tar HEAD $FILES | tar -x -C "$TMP"
for need in v2/install.sh v2/uninstall.sh today.html ai_tasks_page.py recorder.py; do
  [ -f "$TMP/$need" ] || { echo "Missing $need in $SRC: not synced."; rm -rf "$TMP"; exit 1; }
done
{
  echo "Delegate for Mac, copied by tools/sync-mac.sh: don't edit here, change it in its own repo and sync again."
  echo "commit $(git -C "$SRC" rev-parse HEAD)"
  echo "date   $(git -C "$SRC" log -1 --format=%cI HEAD)"
  echo "files  $(echo "$FILES" | wc -l | tr -d ' ')"
} > "$TMP/SOURCE"
rm -rf "$DEST"
mv "$TMP" "$DEST"
chmod 755 "$DEST"
echo "Synced $(echo "$FILES" | wc -l | tr -d ' ') files from $SRC ($(git -C "$SRC" rev-parse --short HEAD)) to plugin/mac/"
