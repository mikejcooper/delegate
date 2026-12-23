#!/bin/sh
# Install Delegate: the same recorder as v1, with a step-by-step setup window.
# Runs alongside v1 without touching it (own app, app ID, data folder and login item).
#
#   sh v2/install.sh          installs, then opens the setup window
#   sh v2/install.sh --plan   says what it would install; installs nothing
#
# What it installs:
#   /Applications/Delegate.app                       menu-bar app + setup window; holds the permissions
#   ~/.delegate/                                     code, Python environment, settings, recordings
#   ~/Library/LaunchAgents/com.local.delegate.plist    opens it at every login, restarts it if it crashes
#
# Safe to run again: recordings are kept, and the app is only rebuilt when its code changed.
set -e

NAME="Delegate"
LABEL="com.local.delegate"
V2=$(cd "$(dirname "$0")" && pwd)
SRC=$(cd "$V2/.." && pwd)
BASE="$HOME/.delegate"
if [ -w /Applications ]; then APP_DIR="/Applications"; else APP_DIR="$HOME/Applications"; fi
APP="$APP_DIR/$NAME.app"
AGENT="$HOME/Library/LaunchAgents/$LABEL.plist"
DEPS="pyobjc-framework-Quartz pyobjc-framework-Vision pyobjc-framework-Cocoa pyobjc-framework-ApplicationServices pillow pynput numpy livekit"   # numpy, livekit: echo_cancel.py (WebRTC echo canceller)

PLAN=""
for a in "$@"; do case "$a" in --plan) PLAN=1 ;; esac; done

say() { printf '%s\n' "$*"; }
step() { printf '  \033[32m✓\033[0m %s\n' "$*"; }

# ---- 0. requirements --------------------------------------------------------
MISSING=""
need() { MISSING="$MISSING
  - $1"; }
[ "$(uname -s)" = "Darwin" ] || need "A Mac."
if ! xcode-select -p >/dev/null 2>&1 || ! command -v swiftc >/dev/null 2>&1; then
  need "Apple's Command Line Tools. Install with: xcode-select --install"
fi
UV=$(command -v uv 2>/dev/null || true)
[ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ] && UV="$HOME/.local/bin/uv"
if [ -z "$UV" ] && ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
  need "Python 3.9+ or uv. Install uv with: curl -LsSf https://astral.sh/uv/install.sh | sh"
fi
CLAUDE_BIN=$(command -v claude 2>/dev/null || true)
[ -z "$CLAUDE_BIN" ] && [ -x "$HOME/.local/bin/claude" ] && CLAUDE_BIN="$HOME/.local/bin/claude"
if [ -n "$MISSING" ]; then
  say "Nothing installed. $NAME needs:$MISSING"
  say ""
  say "Once that's done, paste the install command again."
  exit 1
fi

if [ -n "$PLAN" ]; then
  cat <<EOF
$NAME would install:
  - $APP (menu-bar app + setup window)
  - $BASE (code, settings and recordings, kept on this Mac; screenshots of
    what you click are kept for 21 days)
  - a login item, so it opens every time your Mac starts

What it notes is sent as text to Claude, through your own Claude Code, to find
your topics and routines. There is no daily limit: a few dollars of Claude on a
typical day, more on a busy one; the Memory tab shows what each day cost. Audio
is turned into text on this Mac and then deleted.

Then a setup window walks you through Accessibility, Input Monitoring and
Screen Recording (and, optionally, audio). Nothing is recorded until that's done.

To install: sh "$V2/install.sh"
EOF
  exit 0
fi

say ""
say "Installing $NAME…"

# ---- 1. code ----------------------------------------------------------------
mkdir -p "$BASE/app" "$BASE/data" "$BASE/logs" "$APP_DIR" "$HOME/Library/LaunchAgents"
# Every module the recorder may import (it has grown beyond recorder.py), not a hand-kept list, and the memory guide
# its folders link to. The Memory tab's pages and their data code are the board's own (the plugin's dashboard/memory/),
# run from the plugin: an app from before 0.16.1 served them, so its copies and its server's files go.
cp "$SRC"/*.py "$BASE/app/"
rm -rf "$BASE/app/memory_template" && cp -R "$SRC/memory_template" "$BASE/app/memory_template"
( cd "$BASE/app" && rm -rf vendor ideas_ui prompts ./*.html ./*.js \
    ai_tasks_page.py surface.py tasks_page.py today.py raw_view.py devtools.py live_status.py memory_api.py )
rm -f "$BASE/dashboard.json"
step "Copied the recorder"

# ---- 2. Python environment --------------------------------------------------
if [ -n "$UV" ]; then
  [ -x "$BASE/.venv/bin/python" ] || "$UV" venv --quiet --python 3.12 "$BASE/.venv"
  "$UV" pip install --quiet --python "$BASE/.venv/bin/python" $DEPS
else
  [ -x "$BASE/.venv/bin/python" ] || python3 -m venv "$BASE/.venv"
  "$BASE/.venv/bin/pip" install --quiet --upgrade pip
  "$BASE/.venv/bin/pip" install --quiet $DEPS
fi
step "Python environment ready"

{
  echo "# Read by $NAME.app at start. KEY=VALUE, no quotes."
  echo "PATH=$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
  [ -n "$CLAUDE_BIN" ] && echo "CLAUDE_BIN=$CLAUDE_BIN"
} > "$BASE/env"

# ---- 3. the app: rebuilt only when its code changed ---------------------------
# A local signing certificate (made once, in the login keychain), so macOS keeps the app's permissions
# across rebuilds. A Mac that already has v1's certificate keeps using it: signing with a new one would
# make macOS see a different app and ask for every permission again.
SIGN_NAME="Delegate Local Signing"
security find-certificate -c "Day Recorder Local Signing" >/dev/null 2>&1 && SIGN_NAME="Day Recorder Local Signing"
if ! security find-certificate -c "$SIGN_NAME" >/dev/null 2>&1; then
  CERT_DIR=$(mktemp -d)
  printf '%s\n' "[req]" "distinguished_name = dn" "x509_extensions = ext" "prompt = no" \
    "[dn]" "CN = $SIGN_NAME" "[ext]" "basicConstraints = critical,CA:false" \
    "keyUsage = critical,digitalSignature" "extendedKeyUsage = critical,codeSigning" > "$CERT_DIR/cert.cnf"
  CERT_PASS=$(/usr/bin/openssl rand -hex 16)
  if /usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -config "$CERT_DIR/cert.cnf" \
       -keyout "$CERT_DIR/key.pem" -out "$CERT_DIR/cert.pem" 2>/dev/null &&
     /usr/bin/openssl pkcs12 -export -inkey "$CERT_DIR/key.pem" -in "$CERT_DIR/cert.pem" -name "$SIGN_NAME" \
       -out "$CERT_DIR/id.p12" -passout "pass:$CERT_PASS" 2>/dev/null &&
     security import "$CERT_DIR/id.p12" -k "$HOME/Library/Keychains/login.keychain-db" -P "$CERT_PASS" \
       -T /usr/bin/codesign >/dev/null; then
    step "Made a local signing certificate"
  fi
  rm -rf "$CERT_DIR"
fi
SIGN_WITH=-
security find-certificate -c "$SIGN_NAME" >/dev/null 2>&1 && SIGN_WITH="$SIGN_NAME"
APP_VERSION="2.1.0"
SWIFT_FILES="$V2/macos/DayRecorder2.swift $V2/macos/SetupWindow.swift $V2/macos/SetupGuide.swift $V2/macos/Notices.swift $SRC/macos/AudioRecorder.swift $SRC/macos/Transcriber.swift"
HASH=$( (cat $SWIFT_FILES "$SRC/macos/ObjCCatch.m" "$SRC/macos/make_icon.swift"; echo "$APP_VERSION") | shasum | cut -d' ' -f1)
OLD_HASH=$(cat "$BASE/app/.app-hash" 2>/dev/null || true)
if [ ! -x "$APP/Contents/MacOS/Delegate" ] || [ "$HASH" != "$OLD_HASH" ]; then
  say "  … building the app (about a minute)"
  BUILD=$(mktemp -d)
  B="$BUILD/$NAME.app"
  mkdir -p "$B/Contents/MacOS" "$B/Contents/Resources"
  swift "$SRC/macos/make_icon.swift" "$BUILD/AppIcon.iconset" >/dev/null
  iconutil -c icns -o "$B/Contents/Resources/AppIcon.icns" "$BUILD/AppIcon.iconset"
  clang -c -O2 -fobjc-arc -o "$BUILD/ObjCCatch.o" "$SRC/macos/ObjCCatch.m"
  # shellcheck disable=SC2086
  swiftc -O -swift-version 5 -parse-as-library -o "$B/Contents/MacOS/Delegate" \
    "$V2/macos/DayRecorder2.swift" "$V2/macos/SetupWindow.swift" "$V2/macos/SetupGuide.swift" "$V2/macos/Notices.swift" "$SRC/macos/AudioRecorder.swift" "$SRC/macos/Transcriber.swift" "$BUILD/ObjCCatch.o"
  cat > "$B/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>$LABEL</string>
  <key>CFBundleName</key><string>$NAME</string>
  <key>CFBundleDisplayName</key><string>$NAME</string>
  <key>CFBundleExecutable</key><string>Delegate</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$APP_VERSION</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
  <key>NSAppleEventsUsageDescription</key>
  <string>Delegate reads the address of your current browser tab, to know which website you're using.</string>
  <key>NSMicrophoneUsageDescription</key>
  <string>Delegate records your microphone while an app is using it (calls, recording a Loom).</string>
  <key>NSAudioCaptureUsageDescription</key>
  <string>Delegate records the sound each app plays (videos, Looms, calls), each app separately.</string>
  <key>NSSpeechRecognitionUsageDescription</key>
  <string>Delegate turns recorded audio into text on this Mac, then deletes the audio.</string>
</dict>
</plist>
EOF
  codesign --force --sign "$SIGN_WITH" --identifier "$LABEL" "$B" >/dev/null 2>&1 ||
    codesign --force --sign - --identifier "$LABEL" "$B" >/dev/null 2>&1
  pkill -x Delegate >/dev/null 2>&1 || true   # it exits cleanly, so its login item doesn't bring it back; step 5 does
  i=0; while pgrep -x Delegate >/dev/null 2>&1 && [ $i -lt 20 ]; do sleep 0.25; i=$((i+1)); done
  rm -rf "$APP"
  mv "$B" "$APP"
  rm -rf "$BUILD"
  echo "$HASH" > "$BASE/app/.app-hash"
  # So Spotlight (and Launchpad) find it straight away.
  mdimport "$APP" >/dev/null 2>&1 || true
  step "Built $APP"
else
  step "App already up to date"
fi

# ---- 4. commands ------------------------------------------------------------
cat > "$BASE/digest" <<EOF
#!/bin/sh
set -a; . "$BASE/env"; set +a
export DAY_RECORDER_DATA="$BASE/data"
exec "$BASE/.venv/bin/python" "$BASE/app/digest.py" "\$@"
EOF
chmod +x "$BASE/digest"
# Ask a question about your recorded memory, e.g.  ~/.delegate/ask "what did Sarah and I agree?"
cat > "$BASE/ask" <<EOF
#!/bin/sh
set -a; . "$BASE/env"; set +a
cd "$BASE/app" && DAY_RECORDER_DATA="$BASE/data" exec "$BASE/.venv/bin/python" ask.py "\$@"
EOF
chmod +x "$BASE/ask"
cp "$V2/uninstall.sh" "$BASE/uninstall.sh"

# ---- 5. open at every login, restart if it crashes (not after Quit) ----------
# Rewriting or registering the login item again makes macOS say "Delegate can run in the background" again, on every
# update. So one that is the same and already registered is left alone, and the app is only restarted.
cat > "$BASE/agent.new" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$APP/Contents/MacOS/Delegate</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>LimitLoadToSessionType</key><string>Aqua</string>
  <key>ProcessType</key><string>Interactive</string>
  <key>ThrottleInterval</key><integer>5</integer>
  <key>StandardOutPath</key><string>$BASE/logs/app.log</string>
  <key>StandardErrorPath</key><string>$BASE/logs/app.log</string>
</dict>
</plist>
EOF
SERVICE="gui/$(id -u)/$LABEL"
launchctl enable "$SERVICE" >/dev/null 2>&1 || true
if cmp -s "$BASE/agent.new" "$AGENT" && launchctl print "$SERVICE" >/dev/null 2>&1 &&
   launchctl kickstart -k "$SERVICE" >/dev/null 2>&1; then
  rm -f "$BASE/agent.new"
else
  mv -f "$BASE/agent.new" "$AGENT"
  launchctl bootout "$SERVICE" >/dev/null 2>&1 || true
  # bootout finishes in the background: wait until it's gone, and retry, or an update can leave the app stopped.
  i=0; while launchctl print "$SERVICE" >/dev/null 2>&1 && [ $i -lt 20 ]; do sleep 0.25; i=$((i+1)); done
  i=0; until launchctl bootstrap "gui/$(id -u)" "$AGENT" 2>/dev/null; do
    i=$((i+1)); [ $i -ge 10 ] && { echo "Couldn't start $NAME's login item. Run this again."; exit 1; }; sleep 0.5
  done
fi
step "Opens at every login"

cat <<EOF

Done. The $NAME setup window is opening now: it walks you through each
permission and moves on by itself as soon as each one is on.

(If you don't see it: open "$NAME" from Applications.)
EOF
exit 0
