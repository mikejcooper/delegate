#!/bin/sh
# Checks the recorder's echo-cancel wiring end to end on the read-aloud recording (out/human/mic.wav, from
# human.sh): builds two call folders the way the recorder writes them (AAC .caf files, meta.json with start
# times), runs the recorder's own Transcripts on them (pipeline_main.swift), and prints what came out.
# The folders sit in a stand-in ~/.delegate (its .venv and app/echo_cancel.py linked to the real ones).
set -e
cd "$(dirname "$0")"
SRC=../../../plugin/mac
B=out/pipeline/base; rm -rf out/pipeline; mkdir -p "$B/app" "$B/data/audio"
ln -s ~/.delegate/.venv "$B/.venv"
ln -s "$(cd $SRC && pwd)/echo_cancel.py" "$B/app/echo_cancel.py"
swiftc -O -parse-as-library -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker build/Info.plist \
  -o build/pipeline pipeline_main.swift "$SRC/macos/AudioRecorder.swift" "$SRC/macos/Transcriber.swift"
for mode in ended pieces; do
  D="$B/data/audio/2026-12-16T120000Z_fakecall-$mode"; mkdir -p "$D"
  afconvert -f caff -d aac -b 48000 out/human/mic.wav "$D/mic.caf"
  afconvert -f caff -d aac -b 48000 voices/far.wav "$D/out.caf"
  # the app's sound's start time is put 0.17 s off on purpose: echo_cancel.py has to find it
  cat > "$D/meta.json" <<EOF
{"app": "fakecall", "kind": "call", "started_ts": 1797336000, "ended_ts": 1797336042, "seconds": 42,
 "mic": [{"file": "mic.caf", "device": "MacBook Pro Microphone", "starts_at_s": 0.0}],
 "out": [{"file": "out.caf", "device": "MacBook Pro Speakers", "starts_at_s": 0.85}], "errors": []}
EOF
  echo "== $mode"
  ./build/pipeline $mode "$D"
  python3 - "$D" <<'EOF'
import json, sys
d = sys.argv[1]
m = json.load(open(d + "/meta.json"))
print("transcript:", m.get("transcript"), "| echo_cancel:", m.get("echo_cancel"))
for l in json.load(open(d + "/transcript.json"))["lines"]:
    print(f'  {l["who"]:5} {l["start"]:5.1f}  {l["text"]}')
EOF
done
