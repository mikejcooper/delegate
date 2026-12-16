#!/bin/sh
# Live test of Delegate's echo cancellation: the real recorder records this fake call (fakecall is one of its call
# apps), on the laptop speakers, while you read three lines. The lines are neutral test sentences, so the session is
# easy to recognise in memory (remove_session.py takes it out afterwards). live.py waits for Delegate to finish the
# session and shows what it made of it.
set -e
cd "$(dirname "$0")"
cat <<'EOF'

  Live echo test: about 35 seconds, then a minute or so while Delegate finishes the call.
  Laptop speakers, no headphones, normal call volume. A voice reads test sentences.
  When a line says SAY, read it out. The third one comes while the voice is talking: talk over it.

    1  "I can hear the orange bicycle clearly."
    2  "Testing my own voice, number two."
    3  "This is my third line, spoken over the test voice."

EOF
AUTO=0; [ "$1" = "--auto" ] && AUTO=1   # --auto: a second voice reads your lines in the room (afplay, not tapped)
[ $AUTO = 1 ] || { printf "  Press Enter to start... "; read _; }
START=$(date +%s)
./build/fakecall voices_live/far.wav 35 > /dev/null 2>&1 &
[ $AUTO = 1 ] && afplay -v 0.3 voices_live/near.wav &
printf "\n  ...the call has started (listen)\n"
sleep 5.5; printf "\n  get ready: \"I can hear the orange bicycle clearly.\"\n"
sleep 2;   printf "  SAY >>>  \"I can hear the orange bicycle clearly.\"\n"
sleep 10.5; printf "\n  get ready: \"Testing my own voice, number two.\"\n"
sleep 2;   printf "  SAY >>>  \"Testing my own voice, number two.\"\n"
sleep 5.5; printf "\n  get ready: \"This is my third line, spoken over the test voice.\"   (talk over it)\n"
sleep 2;   printf "  SAY >>>  \"This is my third line, spoken over the test voice.\"\n"
wait
printf "\n  Done, thanks. Waiting for Delegate to finish the call (it ends 15 s after the sound stops)...\n\n"
.venv/bin/python live.py "$START"
