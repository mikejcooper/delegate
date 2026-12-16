#!/bin/sh
# Echo-cancellation spike: a fake call played on the laptop speakers, recorded three ways.
#   run A: callrec only                 -> raw mic + the call app's own sound (process tap), as the recorder does now
#   run B: callrec + vpmic at once      -> the same, plus the mic with Apple's voice processing on (live AEC)
# "them" (voices/far.wav) is played by fakecall, which also opens the mic like a meeting app; "you"
# (voices/near.wav) is played by afplay, standing in for you talking in the room.
# Delegate's own recorder is paused for the test (~/.delegate/data/paused), so none of it reaches memory.
set -e
cd "$(dirname "$0")"
OUT=out; rm -rf "$OUT"; mkdir -p "$OUT"
PAUSE=~/.delegate/data/paused
HAD_PAUSE=0; [ -e "$PAUSE" ] && HAD_PAUSE=1
[ $HAD_PAUSE = 1 ] || echo $(( $(date +%s) + 600 )) > "$PAUSE"
sleep 3   # let the recorder see the pause

call() {   # $1 = run name, $2 = 1 to also record with voice processing
  mkdir -p "$OUT/$1"
  ./build/callrec --out "$OUT/$1/calls" --hangover 2 --exit-after-call > "$OUT/$1/callrec.log" 2>&1 &
  REC=$!
  if [ "$2" = 1 ]; then ./build/vpmic "$OUT/$1/vp.wav" 40 > "$OUT/$1/vpmic.log" 2>&1 & VP=$!; fi
  sleep 1.5
  afplay -v 0.3 voices/near.wav &
  ./build/fakecall voices/far.wav 37 > "$OUT/$1/fakecall.log" 2>&1
  for i in 1 2 3 4 5 6 7 8; do kill -0 $REC 2>/dev/null || break; sleep 1; done
  kill $REC 2>/dev/null || true
  [ "$2" = 1 ] && wait $VP 2>/dev/null || true
  wait 2>/dev/null || true
}

echo "== run A: raw"; call A 0
sleep 2
echo "== run B: raw + voice processing"; call B 1

[ $HAD_PAUSE = 1 ] || rm -f "$PAUSE"
echo "== done"; for r in A B; do echo "-- $r"; cat "$OUT/$r"/*.log; find "$OUT/$r" -type f | sort; done
