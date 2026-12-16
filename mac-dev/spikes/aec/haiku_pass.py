"""Does a Haiku pass over a call's two transcripts clean up your track better than today's echo check?

Today (plugin/mac/audio.py is_echo): a "you" line is an echo when 60% of its words were said on their track
within 2 s. Haiku instead reads both tracks with times and says, for each of your lines, whether it is you,
an echo of them, or both mixed (and then which words are yours).

    ~/.delegate/.venv/bin/python haiku_pass.py fake      the spike's fake call: scored against voices/script.json
    ~/.delegate/.venv/bin/python haiku_pass.py raphael   the 15 Dec Slack huddle: where the two disagree

Runs from plugin/mac (for workflows.claude and audio.is_echo).
"""
import json, re, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAC = HERE.parents[2] / "plugin" / "mac"
sys.path.insert(0, str(MAC))
import audio            # noqa: E402  today's echo check
from workflows import claude   # noqa: E402

PROMPT = """You clean up the transcript of a call recorded on a laptop with no headphones. There are two tracks:
- "them": what the call app played (the other side), recorded cleanly from the app.
- "you": the laptop microphone. It hears the user, but also the other side coming out of the speakers, so
  some "you" lines are echoes of "them" (often garbled: words missing or misheard), and when both talk at
  once one "you" line can hold both people's words.
Times are seconds from the start; an echo arrives at about the same time as the "them" line it repeats.

For every "you" line decide:
- "you": the user's own words (keep).
- "echo": only the other side heard through the speakers (drop).
- "mixed": both; give "mine": only the user's words from it, as they appear in the line.
Judge by meaning and timing, not only by shared words: the user replies to, questions or agrees with the
other side; an echo restates what "them" just said. Short words ("yeah", "okay") said by "them" at the same
moment are echoes; said in a gap, or as a reply, they are the user's.

Reply with ONLY a JSON array, one object per "you" line, in order:
[{"id": 12, "verdict": "you"}, {"id": 13, "verdict": "echo"}, {"id": 14, "verdict": "mixed", "mine": "..."}]"""

WORD = re.compile(r"[a-z0-9']+")
words = lambda t: WORD.findall(t.lower())


def today(lines):
    """Today's check on each "you" line: echo when 60% of its words were played (said by them) within 2 s."""
    played = [(l["start"], l["end"], set(words(l["text"]))) for l in lines if l["who"] == "them"]
    return {l["id"]: ("echo" if audio.is_echo(l["start"], l["end"], l["text"], played) else "you")
            for l in lines if l["who"] == "you"}


def haiku(lines):
    body = "\n".join(f'{l["id"]}\t{l["who"]}\t{l["start"]:.1f}-{l["end"]:.1f}\t{l["text"]}' for l in lines)
    text, tin, tout, cost = claude("haiku", PROMPT, "id\twho\ttime\ttext\n" + body)
    m = re.search(r"\[.*\]", text, re.S)
    got = {d["id"]: d for d in json.loads(m.group(0))}
    print(f"haiku: {tin} tokens in, {tout} out, ${cost:.4f}")
    return got


def kept_text(lines, verdicts, from_haiku):
    """Your track after the clean-up: (start, end, text) of what's kept."""
    out = []
    for l in lines:
        if l["who"] != "you":
            continue
        v = verdicts.get(l["id"])
        v = v if isinstance(v, dict) else {"verdict": v}
        if v.get("verdict") == "you" or v.get("verdict") is None:
            out.append((l["start"], l["end"], l["text"]))
        elif v.get("verdict") == "mixed":
            out.append((l["start"], l["end"], v.get("mine", "")))
    return out


# ---- the fake call: scored against what was really said
def transcribe(wav):
    return json.loads(subprocess.run([str(HERE / "build" / "transcribe"), str(wav)], capture_output=True, text=True,
                                     check=True).stdout or "[]")


def fake(mic_name):
    out = HERE / "out"
    # their track: what the fake call app played, on the mic's clock (analyze.py found it 0.579 s earlier)
    shift = float(json.load(open(out / "lag.json"))["far_on_mic_clock"])
    them = [{"who": "them", "start": l["start"] + shift, "end": l["end"] + shift, "text": l["text"]}
            for l in transcribe(HERE / "voices" / "far.wav")]
    you = [{"who": "you", **l} for l in transcribe(out / f"{mic_name}.wav")]
    lines = sorted(them + you, key=lambda l: l["start"])
    for i, l in enumerate(lines):
        l["id"] = i
    script = [{**s, "start": s["start"] + shift, "end": s["end"] + shift} for s in json.load(open(HERE / "voices" / "script.json"))]

    def score(kept):
        res = {}
        for who in ("you", "them"):
            shares = []
            for s in (s for s in script if s["who"] == who):
                heard = set(w for a, b, t in kept if b > s["start"] - 2 and a < s["end"] + 2 for w in words(t))
                sw = words(s["text"])
                shares.append(sum(w in heard for w in sw) / len(sw))
            res[who] = sum(shares) / len(shares)
        return res

    t, h = today(lines), haiku(lines)
    print(f"\n[{mic_name}] your track: {len(you)} lines, their track: {len(them)} lines")
    print(f"{'clean-up':10} {'your words kept':>16} {'their words leaked':>19}")
    for name, kept in [("none", kept_text(lines, {}, False)), ("today", kept_text(lines, t, False)),
                       ("haiku", kept_text(lines, h, True))]:
        s = score(kept)
        print(f"{name:10} {s['you']:16.0%} {s['them']:19.0%}")
    for l in lines:
        if l["who"] == "you":
            hv = h.get(l["id"], {})
            print(f'  {l["start"]:5.1f} today={t[l["id"]]:4} haiku={hv.get("verdict", "?"):5} {l["text"]}'
                  + (f'  -> mine: {hv.get("mine")}' if hv.get("verdict") == "mixed" else ""))


# ---- the 15 Dec huddle: no audio left, so no answer key; show where the two disagree
def raphael():
    d = Path.home() / ".delegate/data/audio/2026-12-15T110523Z_Slack"
    lines = sorted(json.load(open(d / "transcript.json"))["lines"], key=lambda l: l["start"])
    for i, l in enumerate(lines):
        l["id"] = i
    t, h = today(lines), haiku(lines)
    hv = lambda i: h.get(i, {}).get("verdict", "?")
    yous = [l for l in lines if l["who"] == "you"]
    from collections import Counter
    print(f"your lines: {len(yous)}; today keeps {sum(t[l['id']] == 'you' for l in yous)}, "
          f"haiku keeps {sum(hv(l['id']) == 'you' for l in yous)} whole and {sum(hv(l['id']) == 'mixed' for l in yous)} in part")
    print("agreement:", Counter((t[l["id"]], hv(l["id"])) for l in yous))
    json.dump({"today": t, "haiku": h}, open(HERE / "out" / "raphael_verdicts.json", "w"), indent=1)
    print("\nwhere they disagree (with the them lines around it):")
    for l in yous:
        if (t[l["id"]] == "you") != (hv(l["id"]) in ("you", "mixed")) or hv(l["id"]) == "mixed":
            ctx = [x for x in lines if x["who"] == "them" and x["end"] > l["start"] - 3 and x["start"] < l["end"] + 3]
            print(f'\n#{l["id"]} {l["start"]:.0f}s today={t[l["id"]]} haiku={hv(l["id"])}: {l["text"]}'
                  + (f'\n    mine: {h[l["id"]].get("mine")}' if hv(l["id"]) == "mixed" else ""))
            for x in ctx:
                print(f'    them {x["start"]:.0f}s: {x["text"]}')


if __name__ == "__main__":
    if sys.argv[1] == "fake":
        for m in sys.argv[2:] or ["raw", "webrtc"]:
            fake(m)
    else:
        raphael()
