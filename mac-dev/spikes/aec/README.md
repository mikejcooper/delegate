# Echo cancellation on calls taken on the laptop speakers

On a call without headphones the mic hears the other side from the speakers, so their words land in your
track too (the 15 Dec Slack huddle: 72 of 157 "you" lines were echoes, caught only by the text check in
`plugin/mac/audio.py`). This spike tries the two ways to stop it at the sound itself:

- **live**: Apple's voice processing on the recorder's mic (`setVoiceProcessingEnabled`, minimal ducking)
- **after the call**: WebRTC's echo canceller (AEC3, via the `livekit` package's AudioProcessingModule) over
  the saved mic track, with what the call app played (the process tap) as the reference

```bash
sh build.sh                        # vpmic, transcribe (the recorder's own Transcriber.swift), callrec, fakecall
uv venv .venv && uv pip install --python .venv/bin/python livekit numpy soundfile
.venv/bin/python voices.py         # voices/far.wav (them), near.wav (you), script.json
sh run.sh                          # plays a 36 s fake call on the speakers, twice; pauses Delegate meanwhile
.venv/bin/python analyze.py        # transcribes each mic version and scores it against the script
```

## Results, 16 Dec 2026 (MacBook Pro speakers and built-in mic)

| Mic version | Your words kept | Their words leaked |
|---|---|---|
| raw (as recorded now) | 97% | 86% |
| WebRTC after the call | 97% | 27% |
| Apple voice processing, live | 0% | 0% |
| raw, while voice processing was on elsewhere | 67% | 52% |

- **WebRTC after the call works**, once the two tracks are lined up. A loudness or plain correlation match
  picked wrong offsets (and the canceller then did almost nothing); GCC-PHAT finds a sharp peak. In the
  recorder, each file's `starts_at_s` gives the line-up, with GCC-PHAT to correct it.
- **Apple's live processing removed everything here**, your words too: it cancels all sound the speakers
  play, and in this test "you" is played on the speakers as well. It needs a test with a real voice.
- **Apple's live processing changes the mic for other apps**: while it was on, callrec's plain recording of
  the same mic came out 3-channel and ~25x quieter. In a real call that would be Slack's mic too (Slack does
  its own echo cancellation, not Apple's: the 15 Dec mic heard Raphael fully), so turning it on in Delegate
  could make you quieter on your own calls. Not safe to ship without a real-call test.
- The spike's tools lack macOS's system-audio permission, so their tap recorded silence; `analyze.py` then
  uses `voices/far.wav` (what the fake call app played) as the reference. Delegate's own tap has the permission.
