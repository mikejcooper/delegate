#!/bin/sh
# Device tests (needs a second audio device; here "Microsoft Teams Audio", a virtual in+out device).
#   A: switch output and mic mid-call (like putting AirPods in) -> new segment files, recording carries on
#   B: the meeting app uses a mic that isn't the system default  -> we record the app's mic
# Restores the original default devices at the end.
#   sh run_device_test.sh OTHER_DEVICE_ID
set -e
cd "$(dirname "$0")"
OTHER=${1:?usage: run_device_test.sh OTHER_DEVICE_ID}
REC=./build/callrec
pkill -f "build/(callrec|fakecall)" 2>/dev/null || true
swiftc -O -o build/callrec callrec.swift
swiftc -O -o build/fakecall fakecall.swift

ORIG_IN=$($REC --devices | awk -F'\t' '/default input/ {print $1}')
ORIG_OUT=$($REC --devices | awk -F'\t' '/default output/ {print $1}')
restore() { $REC --set-default input "$ORIG_IN" >/dev/null; $REC --set-default output "$ORIG_OUT" >/dev/null; }
trap 'pkill -f "build/(callrec|fakecall)" 2>/dev/null; restore' EXIT
echo "defaults now: input $ORIG_IN, output $ORIG_OUT; other device $OTHER"

run_call() {  # $1 = name, rest = fakecall args; $SWITCH = commands to run mid-call
  NAME=$1; shift
  rm -rf "out/$NAME"
  $REC --out "out/$NAME" --hangover 2 --exit-after-call > "out/$NAME.log" 2>&1 &
  R=$!
  sleep 1
  ./build/fakecall "$@" &
  F=$!
  sleep 4
  if [ -n "$SWITCH" ]; then eval "$SWITCH"; fi
  wait $F
  for i in 1 2 3 4 5 6 7 8; do kill -0 $R 2>/dev/null || break; sleep 1; done
  kill $R 2>/dev/null || true
  echo "--- callrec"; cat "out/$NAME.log"
  echo "--- meta.json"; cat out/$NAME/*/meta.json
  python3 tools.py analyze out/$NAME/*
}

echo; echo "===== A: switch output + mic to device $OTHER mid-call"
SWITCH="$REC --set-default output $OTHER; $REC --set-default input $OTHER"
run_call devA build/meeting_440.wav 9
restore

echo; echo "===== B: meeting app on mic $OTHER while the default mic is $ORIG_IN"
SWITCH=""
run_call devB build/meeting_440.wav 6 "$OTHER"
