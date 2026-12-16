#!/bin/sh
# Read-aloud test: the fake call plays "them" (voices/far.wav) on the laptop speakers while you read your three
# lines when told. The mic is recorded raw (no processing) to out/human/mic.wav; then human.py scores it with
# and without WebRTC's echo canceller. Delegate's recorder is paused meanwhile, so none of it reaches memory.
# Use the laptop speakers (no headphones) at a normal call volume.
set -e
cd "$(dirname "$0")"
OUT=out/human; rm -rf "$OUT"; mkdir -p "$OUT"

cat <<'EOF'

  Echo test: about 40 seconds. Laptop speakers, no headphones, normal call volume.
  A voice will talk about a mortgage. When a line below says SAY, read it out at a normal pace.
  The third one comes while the voice is still talking: talk over it, as you would on a call.

    1  "Is the hold up the legal process, or the capital?"
    2  "Fine, I just did not want to sound cold in my message."
    3  "And the servicing payments get paid on redemption in January?"

EOF
printf "  Press Enter to start... "; read _

PAUSE=~/.delegate/data/paused
HAD_PAUSE=0; [ -e "$PAUSE" ] && HAD_PAUSE=1
[ $HAD_PAUSE = 1 ] || echo $(( $(date +%s) + 300 )) > "$PAUSE"
trap '[ $HAD_PAUSE = 1 ] || rm -f "$PAUSE"' EXIT
sleep 3

./build/vpmic "$OUT/mic.wav" 42 --no-vp > "$OUT/vpmic.log" 2>&1 &
REC=$!
sleep 1
./build/fakecall voices/far.wav 37 > "$OUT/fakecall.log" 2>&1 &
CALL=$!
T0=$(date +%s)

cue() {   # $1 = second to say it at (on far.wav's clock), $2 = the line
  now=$(( $(date +%s) - T0 ))
  wait_s=$(( $1 - now - 3 )); [ $wait_s -gt 0 ] && sleep $wait_s
  printf "\n  get ready: %s\n" "$2"
  sleep 2; printf "  SAY >>>  %s\n" "$2"
}
printf "\n  ...the call has started (listen)\n"
cue 8  '"Is the hold up the legal process, or the capital?"'
cue 19 '"Fine, I just did not want to sound cold in my message."'
cue 26 '"And the servicing payments get paid on redemption in January?"   (talk over them)'
wait $CALL
wait $REC
printf "\n  Done, thanks. Scoring it now (a minute or so)...\n\n"
.venv/bin/python human.py
