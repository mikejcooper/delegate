"""Takes the call's own sound out of your mic before it's turned into text (AudioRecorder.swift runs it).

On a call without headphones the mic hears the other side from the speakers, so their words land in your track
too. The recorder has their sound on its own (out*.caf, the app's process tap), so this subtracts it from one
mic file with WebRTC's echo canceller (AEC3, from the livekit package), all on this Mac, and writes the result as
a wav for the transcriber. audio.py's text check still runs on the lines afterwards.

It only cleans when it is sure the app's sound is in the mic: it finds where (GCC-PHAT, within MAX_SHIFT_S of
where the files' start times put it) and needs a sharp match (CONFIDENT). With headphones, or a silent app, there
is no match: it says so and the recorder transcribes the mic as it is. Measured (mac-dev/spikes/aec): a real
echo scores 250-360, unrelated sound 6-9.

    python echo_cancel.py SESSION_DIR MIC_FILE OUT_WAV
prints one JSON line: {"cleaned": bool, "why": ..., "shift_s", "match", "cut_db"}; exit 0 either way.
"""
import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

R = 16000
MAX_SHIFT_S = 0.5     # how far from the start times the echo may sit (output and room delay, clock slop)
CONFIDENT = 30.0      # the match's peak against its median: real echo 250-360, none 6-9
FRAME = R // 100      # WebRTC works in 10 ms frames


def read(path, tmp):
    """Any audio file -> 16 kHz mono float32 numpy array (afconvert mixes stereo down)."""
    import numpy as np
    out = Path(tmp) / (Path(path).stem + ".wav")
    subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{R}", "-c", "1", str(path), str(out)],
                   check=True, capture_output=True)
    with wave.open(str(out)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768


def write(path, x):
    import numpy as np
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(R)
        w.writeframes(np.clip(x * 32768, -32768, 32767).astype(np.int16).tobytes())


def reference(dir, meta, mic_at, n, tmp):
    """The app's sound over the mic file's time, on its clock (zeros where nothing was recorded)."""
    import numpy as np
    ref = np.zeros(n, dtype=np.float32)
    for t in meta.get("out") or []:
        at, f = t.get("starts_at_s"), Path(dir) / t["file"]
        if at is None or not f.exists():
            continue
        x = read(f, tmp)
        a = int(round((at - mic_at) * R))           # where it starts in the mic file
        lo, hi = max(0, a), min(n, a + len(x))
        if hi > lo:
            ref[lo:hi] += x[lo - a:hi - a]
    return ref


def find_shift(mic, ref):
    """Seconds the app's sound arrives in the mic after its own start time, and how sharp the match is."""
    import numpy as np
    n = 1 << int(np.ceil(np.log2(len(mic) + len(ref))))
    g = np.fft.rfft(mic, n) * np.conj(np.fft.rfft(ref, n))
    c = np.fft.irfft(g / (np.abs(g) + 1e-12), n)
    m = int(MAX_SHIFT_S * R)
    v = np.abs(np.concatenate([c[-m:], c[:m + 1]]))
    k = int(np.argmax(v))
    return (k - m) / R, float(v[k] / (np.median(v) + 1e-12))


def cancel(mic, ref):
    """WebRTC's AEC3 over the file, 10 ms at a time: what the app played first, then the mic."""
    import numpy as np
    from livekit import rtc
    apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=False, high_pass_filter=True,
                                    auto_gain_control=False)
    n = len(mic) - len(mic) % FRAME
    out = np.zeros(len(mic), dtype=np.float32)
    i16 = lambda x: np.clip(x * 32768, -32768, 32767).astype(np.int16).tobytes()
    for a in range(0, n, FRAME):
        apm.process_reverse_stream(rtc.AudioFrame(i16(ref[a:a + FRAME]), R, 1, FRAME))
        f = rtc.AudioFrame(i16(mic[a:a + FRAME]), R, 1, FRAME)
        apm.process_stream(f)
        out[a:a + FRAME] = np.frombuffer(bytes(f.data), dtype=np.int16).astype(np.float32) / 32768
    return out


def main(dir, mic_file, out_wav):
    import numpy as np
    meta = json.loads((Path(dir) / "meta.json").read_text())
    mic_at = next((t.get("starts_at_s") for t in meta.get("mic") or [] if t["file"] == mic_file), None)
    if mic_at is None:
        return {"cleaned": False, "why": "no start time for the mic file"}
    with tempfile.TemporaryDirectory() as tmp:
        mic = read(Path(dir) / mic_file, tmp)
        ref = reference(dir, meta, mic_at, len(mic), tmp)
    if np.abs(ref).max() < 1e-3:
        return {"cleaned": False, "why": "no app sound over this file"}
    shift, match = find_shift(mic, ref)
    res = {"shift_s": round(shift, 3), "match": round(match, 1)}
    if match < CONFIDENT:
        return {"cleaned": False, "why": "the app's sound isn't in the mic (headphones?)", **res}
    k = int(round(shift * R))   # line the app's sound up with its echo
    ref = np.concatenate([np.zeros(k, np.float32), ref])[:len(mic)] if k >= 0 else np.concatenate([ref[-k:], np.zeros(-k, np.float32)])
    clean = cancel(mic, ref)
    write(out_wav, clean)
    db = lambda x: 10 * np.log10(np.mean(x ** 2) + 1e-12)
    return {"cleaned": True, "why": "", **res, "cut_db": round(float(db(mic) - db(clean)), 1)}


if __name__ == "__main__":
    try:
        r = main(*sys.argv[1:4])
    except Exception as e:   # never stop the transcript: the recorder falls back to the mic as it is
        r = {"cleaned": False, "why": f"error: {type(e).__name__}: {e}"[:300]}
    print(json.dumps(r))
