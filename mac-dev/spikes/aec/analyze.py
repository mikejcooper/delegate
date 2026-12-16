"""Scores the echo-cancellation spike (run.sh first).

Builds the mic versions to compare, each a 16 kHz mono wav in out/:
  raw.wav       run A's mic as recorded now
  webrtc.wav    run A's mic after the call, through WebRTC's echo canceller (AEC3) with the call app's own
                sound (others.caf, the process tap) as the reference, lined up by each file's starts_at_s
  vp.wav        run B's mic with Apple's voice processing on, live
  raw_b.wav     run B's raw mic, recorded while voice processing was on in another process
then transcribes each with the recorder's own on-device transcriber, and for each line of the script says how
much of it the mic's text has. A clean "you" track keeps your lines (near) and drops theirs (far).

    .venv/bin/python analyze.py
"""
import json, re, subprocess
from pathlib import Path
import numpy as np, soundfile as sf

HERE = Path(__file__).parent
OUT = HERE / "out"
R = 16000
script = json.load(open(HERE / "voices" / "script.json"))


def wav(src, dst, channel=None):
    """Any audio file -> 16 kHz mono float (channel: keep only that one, else mix down)."""
    tmp = dst.with_suffix(".tmp.wav")
    subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEF32@{R}", str(src), str(tmp)], check=True)
    x, _ = sf.read(tmp); tmp.unlink()
    if x.ndim > 1:
        x = x[:, channel] if channel is not None else x.mean(axis=1)
    return x


def call_dir(run):
    return next((OUT / run / "calls").iterdir())


def webrtc(mic, ref, mic_at, ref_at):
    """AEC3 over the whole recording, 10 ms at a time: the reference (what the app played) first, then the mic."""
    from livekit import rtc
    # put both on one clock: sample 0 = the earlier of the two starts
    t0 = min(mic_at, ref_at)
    pad = lambda x, at: np.concatenate([np.zeros(int(round((at - t0) * R))), x])
    mic, ref = pad(mic, mic_at), pad(ref, ref_at)
    n = max(len(mic), len(ref)); n += (-n) % (R // 100)
    mic, ref = np.pad(mic, (0, n - len(mic))), np.pad(ref, (0, n - len(ref)))
    apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=False, high_pass_filter=True, auto_gain_control=False)
    out = np.zeros(n)
    step = R // 100
    i16 = lambda x: np.clip(x * 32767, -32768, 32767).astype(np.int16)
    for a in range(0, n, step):
        rf = rtc.AudioFrame(i16(ref[a:a + step]).tobytes(), R, 1, step)
        apm.process_reverse_stream(rf)
        mf = rtc.AudioFrame(i16(mic[a:a + step]).tobytes(), R, 1, step)
        apm.process_stream(mf)
        out[a:a + step] = np.frombuffer(bytes(mf.data), dtype=np.int16) / 32767
    lead = int(round((mic_at - t0) * R))
    return out[lead:]


def meta_start(d, key, name):
    return next(t["starts_at_s"] for t in json.load(open(d / "meta.json"))[key] if t["file"] == name)


def lag_of(mic, ref, maxlag_s=3.0):
    """Where the reference starts on the mic's clock, in seconds: mic[t] holds ref[t - lag] (GCC-PHAT, which
    finds a sharp peak even through a room; a plain correlation or loudness match picked wrong offsets)."""
    n = 1 << int(np.ceil(np.log2(len(mic) + len(ref))))
    g = np.fft.rfft(mic, n) * np.conj(np.fft.rfft(ref, n))
    c = np.fft.irfft(g / (np.abs(g) + 1e-12), n)
    m = int(maxlag_s * R)
    c = np.concatenate([c[-m:], c[:m + 1]])
    return (int(np.argmax(np.abs(c))) - m) / R


def build():
    a, b = call_dir("A"), call_dir("B")
    v = {}
    v["raw"] = wav(a / "mic.caf", OUT / "raw.wav")
    ref = wav(a / "others.caf", OUT / "ref.wav")
    if np.abs(ref).max() < 1e-4:
        # the tap got silence (these spike tools lack macOS's system audio permission; Delegate has it):
        # use what the fake call app played, which is what the tap would have got, lined up by its sound
        ref, _ = sf.read(HERE / "voices" / "far.wav")
        lag = lag_of(v["raw"], ref)
        print(f"reference: voices/far.wav (the tap was silent), starting at {lag:+.3f}s on the mic clock")
        v["webrtc"] = webrtc(v["raw"], ref, 0.0, lag)
    else:
        v["webrtc"] = webrtc(v["raw"], ref, meta_start(a, "mic", "mic.caf"), meta_start(a, "others", "others.caf"))
    v["vp"] = wav(OUT / "B" / "vp.wav", OUT / "vp.wav")
    v["raw_b"] = wav(b / "mic.caf", OUT / "raw_b.wav", channel=0)
    for k, x in v.items():
        sf.write(OUT / f"{k}.wav", x, R)
    return v


WORD = re.compile(r"[a-z0-9]+")
words = lambda t: WORD.findall(t.lower().replace("£500", "five hundred pounds"))


def has(line_words, heard):
    return sum(1 for w in line_words if w in heard) / max(1, len(line_words))


def score(name):
    got = json.loads(subprocess.run([str(HERE / "build" / "transcribe"), str(OUT / f"{name}.wav")],
                                    capture_output=True, text=True, check=True).stdout or "[]")
    text = " ".join(l["text"] for l in got)
    # each script line against the text heard around it (the mic's times can be off by a second or two)
    per = []
    for s in script:
        near = " ".join(l["text"] for l in got if l["end"] > s["start"] - 2 and l["start"] < s["end"] + 2)
        per.append((s["who"], round(has(words(s["text"]), set(words(near))), 2)))
    you = np.mean([p for w, p in per if w == "you"]); them = np.mean([p for w, p in per if w == "them"])
    return text, per, you, them



if __name__ == "__main__":
    v = build()
    rows = []
    for k in ["raw", "webrtc", "vp", "raw_b"]:
        text, per, you, them = score(k)
        rows.append((k, you, them, text, per))
    print(f"{'version':8} {'your words kept':>16} {'their words leaked':>19}")
    for k, you, them, _, _ in rows:
        print(f"{k:8} {you:16.0%} {them:19.0%}")
    for k, _, _, text, per in rows:
        print(f"\n[{k}] {per}\n  {text}")
