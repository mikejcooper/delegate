"""Scores the read-aloud test (human.sh): your real voice over the fake call, on the laptop speakers.

Four versions of your track, each transcribed with the recorder's own transcriber:
  raw             the mic as recorded today
  raw + filter    then today's text check (plugin/mac/audio.py is_echo: a line is dropped when 60% of its words
                  were said on their track within 2 s)
  webrtc          the mic through WebRTC's echo canceller, their sound (voices/far.wav) as the reference
  webrtc + filter then the same text check
Scored on content words only (no "the", "and", ...; nor words both scripts use), anywhere in the track: how
many of your words are there, and how many of theirs got in. Timing is left out: you read at your own pace.

    .venv/bin/python human.py [out/human]
"""
import json, re, subprocess, sys
from pathlib import Path
import numpy as np, soundfile as sf
import analyze as A

HERE = Path(__file__).parent
D = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "out" / "human"
R = A.R
script = json.load(open(HERE / "voices" / "script.json"))

STOP = set("""a an the and or but so to of in on at for by with is are was were be been it its this that i you we
they he she me my our your do did does not no yes just get got if as from into about what when then than there
one""".split())
W = re.compile(r"[a-z0-9']+")
words = lambda t: W.findall(t.lower())


def content(who):
    mine = {w for s in script if s["who"] == who for w in words(s["text"])}
    other = {w for s in script if s["who"] != who for w in words(s["text"])}
    return mine - other - STOP


def transcribe(path):
    return json.loads(subprocess.run([str(HERE / "build" / "transcribe"), str(path)], capture_output=True, text=True,
                                     check=True).stdout or "[]")


def is_echo(a, b, text, played, window=2.0, share=0.6):   # as plugin/mac/audio.py is_echo
    mine = set(words(text))
    if not mine:
        return False
    heard = set().union(*[w for x, y, w in played if x < b + window and y > a - window] or [set()])
    return len(mine & heard) / len(mine) >= share


def main():
    mic = A.wav(D / "mic.wav", D / "mic16.wav")
    far, _ = sf.read(HERE / "voices" / "far.wav")
    lag = A.lag_of(mic, far)
    print(f"their voice found at {lag:+.3f}s on the mic's clock")
    clean = A.webrtc(mic, far, 0.0, lag)
    sf.write(D / "raw.wav", mic, R)
    sf.write(D / "webrtc.wav", clean, R)
    them = [(l["start"] + lag, l["end"] + lag, set(words(l["text"]))) for l in transcribe(HERE / "voices" / "far.wav")]
    yours, theirs = content("you"), content("them")
    rows = []
    for name in ("raw", "webrtc"):
        lines = transcribe(D / f"{name}.wav")
        kept = [l for l in lines if not is_echo(l["start"], l["end"], l["text"], them)]
        for label, ls in ((name, lines), (name + " + filter", kept)):
            got = {w for l in ls for w in words(l["text"])}
            rows.append((label, len(yours & got) / len(yours), len(theirs & got) / len(theirs), ls))
    json.dump({r[0]: r[3] for r in rows}, open(D / "transcripts.json", "w"), indent=1)
    print(f"\n{'your track':16} {'your words kept':>16} {'their words leaked in':>22}")
    for label, y, t, _ in rows:
        print(f"{label:16} {y:16.0%} {t:22.0%}")
    for label, _, _, ls in rows:
        print(f"\n[{label}]")
        for l in ls:
            print(f"  {l['start']:5.1f}  {l['text']}")


if __name__ == "__main__":
    main()
