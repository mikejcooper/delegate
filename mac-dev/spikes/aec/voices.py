"""Lays the said lines out on one timeline: far.wav (them, played by the fake call app) and near.wav (you,
played in the room by afplay), at 16 kHz mono. Their lines take turns, with the last two overlapping, and
script.json says what each said, for scoring the transcripts."""
import json, numpy as np, soundfile as sf, subprocess, sys
from pathlib import Path
D = Path(__file__).parent / "voices"
R = 16000
def load(n):
    w = D / f"{n}.wav"
    subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{R}", "-c", "1", str(D / f"{n}.aiff"), str(w)], check=True)
    x, _ = sf.read(w); return x
# (who, file, start second)
plan = [("them", "t1", 1.0), ("you", "y1", 7.5), ("them", "t2", 12.0), ("you", "y2", 19.0), ("them", "t3", 24.0), ("you", "y3", 27.0)]
text = {"t1": "So the limiting factor is the mortgage lender. We are waiting for the offers to be issued.",
        "t2": "I had a call with the second charge lenders this morning, and another one this afternoon.",
        "t3": "Once that is agreed, we put the lawyers in funds for five hundred pounds.",
        "y1": "Is the hold up the legal process, or the capital?",
        "y2": "Fine, I just did not want to sound cold in my message.",
        "y3": "And the servicing payments get paid on redemption in January?"}
far, near = np.zeros(R * 36), np.zeros(R * 36)
script = []
for who, n, t in plan:
    x = load(n); a = int(t * R)
    (far if who == "them" else near)[a:a + len(x)] += x
    script.append({"who": who, "start": t, "end": round(t + len(x) / R, 2), "text": text[n]})
sf.write(D / "far.wav", far, R); sf.write(D / "near.wav", near, R)
json.dump(script, open(D / "script.json", "w"), indent=1)
for s in script: print(s)
