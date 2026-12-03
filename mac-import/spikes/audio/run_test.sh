#!/bin/sh
# Simulated call: fakecall opens the mic and plays a 440 Hz tone (the participants) while an
# unrelated afplay plays 1000 Hz (music). callrec should record a call for fakecall only:
# others.caf full of 440 Hz and free of 1000 Hz; mic.caf whatever the microphone heard.
set -e
cd "$(dirname "$0")"
mkdir -p build out

PLIST=build/Info.plist
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>com.local.callrec</string>
  <key>NSMicrophoneUsageDescription</key><string>Records your side of calls.</string>
  <key>NSAudioCaptureUsageDescription</key><string>Records the other side of calls.</string>
</dict></plist>
EOF
EMBED="-Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker $PLIST"

echo "== build"
swiftc -O $EMBED -o build/callrec callrec.swift
swiftc -O $EMBED -o build/fakecall fakecall.swift
python3 tools.py tones build

echo "== audio processes before the test"
./build/callrec --list

echo "== simulated call"
rm -rf out/calls
./build/callrec --out out/calls --hangover 3 --exit-after-call > out/callrec.log 2>&1 &
REC=$!
sleep 1
afplay -v 0.3 build/music_1000.wav &
./build/fakecall build/meeting_440.wav 6
# callrec exits by itself after the hangover; don't wait forever
for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 $REC 2>/dev/null || break; sleep 1; done
kill $REC 2>/dev/null || true
wait 2>/dev/null || true

echo "== callrec log"
cat out/callrec.log
echo "== analysis"
python3 tools.py analyze out/calls/*
