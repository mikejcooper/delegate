"""Helpers for run_test.sh (stdlib only).

  python3 tools.py tones DIR        write meeting_440.wav and music_1000.wav (8 s sine tones)
  python3 tools.py analyze CALLDIR  per track: length, level, and how much 440 Hz / 1000 Hz it holds
"""
import json
import math
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

RATE = 48000


def tone(path, freq, seconds=8.0, amp=0.25):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        n = int(RATE * seconds)
        w.writeframes(b"".join(struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * freq * i / RATE)))
                               for i in range(n)))


def read_mono(caf):
    """CAF (any format) -> list of floats, via macOS afconvert (16-bit mono 16 kHz)."""
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "x.wav"
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(caf), str(out)],
                       check=True, capture_output=True)
        data = out.read_bytes()
    # Parse the WAV by hand: afconvert may write WAVE_FORMAT_EXTENSIBLE, which `wave` can't read.
    i, rate, raw = 12, 16000, b""
    while i + 8 <= len(data):
        cid, size = data[i:i + 4], struct.unpack("<I", data[i + 4:i + 8])[0]
        if cid == b"fmt ":
            rate = struct.unpack("<I", data[i + 12:i + 16])[0]
        elif cid == b"data":
            raw = data[i + 8:i + 8 + size]
        i += 8 + size + (size & 1)
    return [s / 32768 for (s,) in struct.iter_unpack("<h", raw[:len(raw) // 2 * 2])], rate


def goertzel(x, rate, freq):
    """Amplitude of `freq` in x (a sine of amplitude A gives ~A)."""
    if not x:
        return 0.0
    k = 2 * math.cos(2 * math.pi * freq / rate)
    s1 = s2 = 0.0
    for v in x:
        s1, s2 = v + k * s1 - s2, s1
    return 2 * math.sqrt(max(s1 * s1 + s2 * s2 - k * s1 * s2, 0)) / len(x)


def db(a):
    return "-inf" if a <= 1e-9 else f"{20 * math.log10(a):.0f}"


def analyze(call_dir):
    call_dir = Path(call_dir)
    meta = json.loads((call_dir / "meta.json").read_text()) if (call_dir / "meta.json").exists() else {}
    print(f"\n{call_dir.name}")
    print(f"  app={meta.get('app')} seconds={meta.get('seconds', 0):.1f} "
          f"others_offset_s={meta.get('others_offset_s')} errors={meta.get('errors')}")
    result = {}
    for caf in sorted(call_dir.glob("*.caf")):
        x, rate = read_mono(caf)
        rms = math.sqrt(sum(v * v for v in x) / len(x)) if x else 0
        a440, a1000 = goertzel(x, rate, 440), goertzel(x, rate, 1000)
        result[caf.stem] = (len(x) / rate, rms, a440, a1000)
        print(f"  {caf.name:12} {len(x) / rate:5.1f}s  level {db(rms):>4} dBFS   "
              f"440 Hz (meeting) {db(a440):>4} dB   1000 Hz (music) {db(a1000):>4} dB")
    return result


if __name__ == "__main__":
    if sys.argv[1] == "tones":
        d = Path(sys.argv[2])
        d.mkdir(parents=True, exist_ok=True)
        tone(d / "meeting_440.wav", 440)
        tone(d / "music_1000.wav", 1000)
    else:
        for p in sys.argv[2:]:
            analyze(p)
