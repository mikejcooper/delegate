#!/bin/sh
# Install Day Recorder: a menu-bar app that records how you work on this Mac,
# so Claude can suggest what to automate.
#
#   sh install.sh          says what it would install and record; installs nothing
#                          (so Claude can show you and ask first)
#   sh install.sh --yes    installs
#
# What it installs:
#   /Applications/Day Recorder.app              menu-bar app; holds the permissions
#   ~/.day-recorder/                            code, Python environment, settings, recordings
#   ~/Library/LaunchAgents/com.local.dayrecorder.plist   starts the app at login
#
# Safe to run again (e.g. to update): recordings are kept, and the app is only
# rebuilt when its code changed, because a rebuilt app has to be approved again
# in Privacy & Security.
set -e

LABEL="com.local.dayrecorder"
SRC=$(cd "$(dirname "$0")" && pwd)
BASE="$HOME/.day-recorder"
# The main Applications folder, where System Settings' "+" button looks; your own if it isn't writable.
if [ -w /Applications ]; then APP_DIR="/Applications"; else APP_DIR="$HOME/Applications"; fi
APP="$APP_DIR/Day Recorder.app"
AGENT="$HOME/Library/LaunchAgents/$LABEL.plist"
DEPS="pyobjc-framework-Quartz pyobjc-framework-Vision pyobjc-framework-Cocoa pyobjc-framework-ApplicationServices pillow pynput"

YES=""
for a in "$@"; do
  case "$a" in --yes|-y) YES=1 ;; esac
done

# ---- 0. requirements, checked before anything is installed -----------------
MISSING=""
need() { MISSING="$MISSING
- $1"; }
[ "$(uname -s)" = "Darwin" ] || need "A Mac. This version is macOS only (Windows is planned)."
if ! xcode-select -p >/dev/null 2>&1 || ! command -v swiftc >/dev/null 2>&1; then
  need "Apple's Command Line Tools (to build the app). Install with: xcode-select --install"
fi
UV=$(command -v uv 2>/dev/null || true)
[ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ] && UV="$HOME/.local/bin/uv"
if [ -z "$UV" ] && ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
  need "Python 3.9+ or uv. Install uv with: curl -LsSf https://astral.sh/uv/install.sh | sh"
fi
CLAUDE_BIN=$(command -v claude 2>/dev/null || true)
[ -z "$CLAUDE_BIN" ] && [ -x "$HOME/.local/bin/claude" ] && CLAUDE_BIN="$HOME/.local/bin/claude"
if [ -n "$MISSING" ]; then
  echo "Nothing installed. Day Recorder needs:$MISSING"
  echo
  echo "Once that's done, run the install again."
  exit 1
fi

# ---- 1. without --yes: say what will happen, install nothing ---------------
if [ -z "$YES" ]; then
  cat <<EOF
Day Recorder is ready to install. Nothing has been installed yet.

It adds:
- Day Recorder.app in $APP_DIR: a menu-bar icon that starts at login
- ~/.day-recorder: its code, settings and recordings (they stay on this Mac)

What it records, while recording is on:
- Which app, window and website you're using, and for how long
- On each click, pause in typing, scroll, window switch, paste or save: a
  screenshot of the whole desktop, turned into text on this Mac (the text near
  where you clicked or typed, the control you clicked, and new text on screen).
  The screenshot is then deleted.
- How many keys you type and shortcuts like copy and paste. Never which keys.
- Audio: the sound each app plays (videos, Looms, calls, music) and your
  microphone while an app is using it. When it stops, it's turned into text on
  this Mac (who said what, when) and the audio is deleted. Kept per app in
  ~/.day-recorder/data/audio. System sounds aren't recorded. Switch off with the
  menu's "Record audio". Check people you call are fine with it.

What it never records:
- Password fields, password managers, Messages, WhatsApp and Signal
- Anything while paused (menu-bar icon → Pause) or while you're away
  (audio keeps recording while you're away from the keyboard, but not when paused)
- Audio from Messages, WhatsApp and Signal, and Siri / dictation listening

Nothing is sent anywhere unless you turn on "Describe screens with Claude" in
its menu (screenshots then go to Claude via your own Claude Code login, and are
deleted after), or you run its digest with --analyze.

macOS will ask you to allow Screen Recording, Accessibility and Input
Monitoring for Day Recorder, and for audio Microphone and System Audio Recording.

To install, run: sh "$SRC/install.sh" --yes
EOF
  [ -z "$CLAUDE_BIN" ] && echo "(Note: the claude command wasn't found, so describing and --analyze won't work until it's installed.)"
  exit 0
fi

echo "Installing Day Recorder…"

# ---- 2. code ----------------------------------------------------------------
mkdir -p "$BASE/app" "$BASE/data" "$BASE/logs" "$APP_DIR" "$HOME/Library/LaunchAgents"
for f in recorder.py describe.py digest.py audio.py; do
  # After `sh dev.sh link` these are links to the source: nothing to copy.
  [ -L "$BASE/app/$f" ] || cp "$SRC/$f" "$BASE/app/"
done

# ---- 3. Python environment --------------------------------------------------
if [ -n "$UV" ]; then
  [ -x "$BASE/.venv/bin/python" ] || "$UV" venv --quiet --python 3.12 "$BASE/.venv"
  "$UV" pip install --quiet --python "$BASE/.venv/bin/python" $DEPS
else
  [ -x "$BASE/.venv/bin/python" ] || python3 -m venv "$BASE/.venv"
  "$BASE/.venv/bin/pip" install --quiet --upgrade pip
  "$BASE/.venv/bin/pip" install --quiet $DEPS
fi
echo "- Python environment ready"

# ---- 4. settings the app passes to the recorder ------------------------------
{
  echo "# Read by Day Recorder.app at start. KEY=VALUE, no quotes."
  echo "PATH=$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
  [ -n "$CLAUDE_BIN" ] && echo "CLAUDE_BIN=$CLAUDE_BIN"
} > "$BASE/env"

# ---- 5. the app: rebuilt only when its code changed ---------------------------
# Signed with a local certificate (made once, kept in the login keychain), so macOS keeps the
# app's permissions across rebuilds. Without it (ad hoc), every rebuild means allowing them again.
SIGN_NAME="Day Recorder Local Signing"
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
    echo "- Made a local signing certificate (\"$SIGN_NAME\" in your login keychain)"
  fi
  rm -rf "$CERT_DIR"
fi
SIGN_WITH=-
security find-certificate -c "$SIGN_NAME" >/dev/null 2>&1 && SIGN_WITH="$SIGN_NAME"
APP_VERSION="0.1.6"
HASH=$( (cat "$SRC/macos/DayRecorder.swift" "$SRC/macos/AudioRecorder.swift" "$SRC/macos/Transcriber.swift" "$SRC/macos/make_icon.swift"; echo "$APP_VERSION") | shasum | cut -d' ' -f1)
OLD_HASH=$(cat "$BASE/app/.app-hash" 2>/dev/null || true)
REBUILT=""
if [ ! -x "$APP/Contents/MacOS/DayRecorder" ] || [ "$HASH" != "$OLD_HASH" ]; then
  BUILD=$(mktemp -d)
  mkdir -p "$BUILD/Day Recorder.app/Contents/MacOS" "$BUILD/Day Recorder.app/Contents/Resources"
  swift "$SRC/macos/make_icon.swift" "$BUILD/AppIcon.iconset"
  iconutil -c icns -o "$BUILD/Day Recorder.app/Contents/Resources/AppIcon.icns" "$BUILD/AppIcon.iconset"
  swiftc -O -swift-version 5 -parse-as-library -o "$BUILD/Day Recorder.app/Contents/MacOS/DayRecorder" \
    "$SRC/macos/DayRecorder.swift" "$SRC/macos/AudioRecorder.swift" "$SRC/macos/Transcriber.swift"
  cat > "$BUILD/Day Recorder.app/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>$LABEL</string>
  <key>CFBundleName</key><string>Day Recorder</string>
  <key>CFBundleDisplayName</key><string>Day Recorder</string>
  <key>CFBundleExecutable</key><string>DayRecorder</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$APP_VERSION</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSUIElement</key><true/>
  <key>NSAppleEventsUsageDescription</key>
  <string>Day Recorder reads the address of your current browser tab, to know which website you're using.</string>
  <key>NSMicrophoneUsageDescription</key>
  <string>Day Recorder records your microphone while an app is using it (calls, recording a Loom).</string>
  <key>NSAudioCaptureUsageDescription</key>
  <string>Day Recorder records the sound each app plays (videos, Looms, calls), each app separately.</string>
  <key>NSSpeechRecognitionUsageDescription</key>
  <string>Day Recorder turns recorded audio into text on this Mac, then deletes the audio.</string>
</dict>
</plist>
EOF
  codesign --force --sign "$SIGN_WITH" --identifier "$LABEL" "$BUILD/Day Recorder.app" >/dev/null 2>&1 ||
    codesign --force --sign - --identifier "$LABEL" "$BUILD/Day Recorder.app" >/dev/null 2>&1
  [ -n "$OLD_HASH" ] && REBUILT=1
  launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
  rm -rf "$APP"
  mv "$BUILD/Day Recorder.app" "$APP"
  rm -rf "$BUILD"
  echo "$HASH" > "$BASE/app/.app-hash"
  echo "- Built $APP"
fi

# ---- 6b. command to ask the memory a question (a lean agent: search + read only)
cat > "$BASE/ask" <<EOF
#!/bin/sh
# Ask a question about your recorded memory, e.g.  ~/.day-recorder/ask "what did Sarah and I agree?"
cd "$BASE/app" && DAY_RECORDER_DATA="$BASE/data" exec "$BASE/.venv/bin/python" ask.py "\$@"
EOF
chmod +x "$BASE/ask"

# ---- 6. command for the digest ------------------------------------------------
cat > "$BASE/digest" <<EOF
#!/bin/sh
# Build today's digest (and with --analyze, ask Claude for automation ideas).
set -a; . "$BASE/env"; set +a
export DAY_RECORDER_DATA="$BASE/data"
exec "$BASE/.venv/bin/python" "$BASE/app/digest.py" "\$@"
EOF
chmod +x "$BASE/digest"
cp "$SRC/uninstall.sh" "$BASE/uninstall.sh"

# ---- 7. start at login, restart if it crashes (not after Quit) ---------------
cat > "$AGENT" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$APP/Contents/MacOS/DayRecorder</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>LimitLoadToSessionType</key><string>Aqua</string>
  <key>ProcessType</key><string>Interactive</string>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$BASE/logs/app.log</string>
  <key>StandardErrorPath</key><string>$BASE/logs/app.log</string>
</dict>
</plist>
EOF
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$AGENT"
echo "- Day Recorder started, and will start at every login"

cat <<EOF

Done. Day Recorder's icon is in the menu bar (top right of the screen).

Next:
1. Day Recorder's setup window walks you through allowing Screen Recording,
   Accessibility and Input Monitoring. Each step opens the right Settings page
   and a Finder window with Day Recorder selected: if it isn't in the list,
   drag it in, and make sure its switch is on.
2. When the window says so, click Restart.
3. Optional: turn on "Describe screens with Claude" in the menu for richer results.

At the end of a day:
  $BASE/digest              builds the day's digest for you to read
  $BASE/digest --analyze    then asks Claude for automation ideas

Pause any time from the menu. To remove it: sh $BASE/uninstall.sh
EOF
[ -n "$REBUILT" ] && echo "
(The app was rebuilt. Signed with the local certificate, it keeps its permissions; the first
time it's signed that way, or without the certificate, macOS asks for them again.)"
exit 0
