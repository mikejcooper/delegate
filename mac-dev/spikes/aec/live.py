"""Waits for Delegate to finish the live test's call (live.sh) and shows what it made of it: what the echo
canceller did to each mic file (meta.json echo_cancel), the transcript, and a score against the script.

    .venv/bin/python live.py START_UNIX_TIME
"""
import json, re, sys, time
from pathlib import Path

AUDIO = Path.home() / ".delegate" / "data" / "audio"
HERE = Path(__file__).parent
script = json.load(open(HERE / "voices_live" / "script.json"))
STOP = set("a an the and or but so to of in on at for by with is are was were be it this that i my me you".split())
W = re.compile(r"[a-z0-9']+")
words = lambda t: W.findall(t.lower())


def content(who):
    mine = {w for s in script if s["who"] == who for w in words(s["text"])}
    other = {w for s in script if s["who"] != who for w in words(s["text"])}
    return mine - other - STOP


def find(start, wait_s=300):
    end = time.time() + wait_s
    while time.time() < end:
        for d in sorted(AUDIO.iterdir(), reverse=True):
            m = d / "meta.json"
            if not m.exists():
                continue
            meta = json.loads(m.read_text())
            if meta.get("started_ts", 0) >= start - 5 and "fakecall" in (meta.get("app", "") + d.name).lower() \
                    or meta.get("started_ts", 0) >= start - 5 and "aecspike" in meta.get("bundle", ""):
                if meta.get("transcript"):
                    return d, meta
        time.sleep(2)
    sys.exit("Delegate hasn't finished a fakecall session yet; run again later: .venv/bin/python live.py " + str(start))


if __name__ == "__main__":
    d, meta = find(float(sys.argv[1]))
    print(f"session: {d}\nkind: {meta.get('kind')}, transcript: {meta.get('transcript')}")
    for e in meta.get("echo_cancel") or [{"cleaned": False, "why": "no echo_cancel entry"}]:
        print("echo cancel:", e)
    lines = json.load(open(d / "transcript.json"))["lines"] if (d / "transcript.json").exists() else []
    yours = {w for l in lines if l["who"] == "you" for w in words(l["text"])}
    y, t = content("you"), content("them")
    print(f"\nyour track: {len(y & yours) / len(y):.0%} of your words, {len(t & yours) / len(t):.0%} of the test voice's words")
    for l in lines:
        print(f"  {l['who']:5} {l['start']:5.1f}  {l['text']}")
    json.dump({"dir": str(d)}, open(HERE / "out" / "live_session.json", "w"))
