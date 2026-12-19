"""Examples for a suggested agent's page (its deep dive): for each time the person did it, the moment that matches
each part of its map (Goes in, each stage, Comes out), with the screenshot from that moment and one line on what the
person did, and where the pointer was (the page circles it). The agent page's Examples switch shows them on its steps.

Reads the agent's folder (agent.json: the idea and its topics; deep_dive.json: its map), the finder's blocks on those
topics (agent_ideas.weeks()) and the steps behind each block (days/<date>/steps.tsv). One Haiku call picks the
moments; each pick is moved to the nearest capture that has a screenshot. Writes examples.json in the folder.

    python idea_examples.py --deep <folder>    an agent idea's deep dive (its folder's deep_dive.json map)
"""
import datetime as dt
import json
import sqlite3
import sys
import time

import memory_build as M
import shots
from workflows import claude, reply_json

MODEL = "haiku"
MAX_STEPS = 40          # per example, sent to the model

PROMPT = """Below is an AGENT someone could build (what sets it off, its stages, how it ends) and EXAMPLES: times the \
person did this work themselves, each as recorded steps (number | time | app or page | what was done | what was on \
screen | captures).

For each example, find the moment that best shows each part of the agent, in the person's own work:
- "in": what set it off, shown on screen: the step where the thing it starts from is in view (e.g. the design \
being looked at or chosen), just before or as it was asked for
- each stage key: the step where that stage happened or was asked for
- "out": the moment it ended (what the agent would hand back)
First say which of ROUTES the example follows ("route": its label exactly; "" when it follows none, e.g. another \
kind of case): the parts below are then that route's. Pick a step number for each, or null when the example doesn't \
show it. Use a different step for each part where the \
example has one, and keep them in time order: each part's step after the one before.

Reply with JSON only:
{"examples": [{"id": "<example id>", "route": "<a route's label, or ''>", "title": "<3-6 words: which design or page, e.g. 'Day view: B2'>",
  "quote": "<the person's own short go-ahead, exactly as typed, if a step shows it, else ''>",
  "moments": {"<key>": {"step": <n or null>, "did": "<3-7 words, past tense, starting with the verb, no 'you': e.g. 'Picked board 4a', 'Checked the live page'>"}}}]}"""


def _ts(con, cid):
    r = con.execute("select ts from events where id=?", (cid,)).fetchone()
    return float(r[0]) if r else None


def _range(caps):
    """A captures field ("42592-42601", "#1-#9" or "1,2,5") as (first, last)."""
    ids = [int(x) for x in str(caps or "").replace("#", "").replace("-", ",").split(",") if x.strip().isdigit()]
    return (min(ids), max(ids)) if ids else None


def _blocks(day):
    """The day's blocks (blocks.tsv, captures in its 6th column) as {first capture: (first, last)}."""
    p = M.day_dir(day) / "blocks.tsv"
    out = {}
    if p.exists():
        for ln in p.read_text().splitlines():
            c = ln.split("\t")
            r = _range(c[5]) if len(c) > 5 and not ln.startswith("#") else None
            if r:
                out[r[0]] = r
    return out


def _shot_near(con, cid, lo, hi):
    """The capture nearest cid, inside lo..hi, that has a screenshot."""
    ids = [r[0] for r in con.execute("select id from events where id between ? and ? order by abs(id - ?)", (lo, hi, cid))]
    return next((i for i in ids if shots.exists(M.DATA_DIR / "shots", i)), None)


def mark_of(cap):
    """Where the pointer was on capture `cap`, as fractions of the screen [x, y, height / width], or None."""
    try:
        meta = json.loads((M.DATA_DIR / "shots" / f"{cap}.json").read_text())
        (x, y), (w, h) = meta["mark"], meta["size"]
        return [round(x / w, 4), round(y / h, 4), round(h / w, 4)]     # x, y, and the screen's height / width
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return None


def example_steps(con, first):
    """One example (a block, by its first capture): its day, capture range and steps."""
    t = _ts(con, first)
    if t is None:
        return None
    day = dt.datetime.fromtimestamp(t).date()
    lo, hi = _blocks(day).get(first) or (first, first)
    steps = []
    for s in M.read_steps_tsv(M.day_dir(day) / "steps.tsv"):
        r = _range(s.get("captures"))
        if r and r[1] >= lo and r[0] <= hi:
            steps.append(dict(s, lo=max(r[0], lo), hi=min(r[1], hi)))
    return {"id": str(first), "day": day.isoformat(), "lo": lo, "hi": hi, "steps": steps[:MAX_STEPS]}


def keys_of(m):
    return ["in"] + [f"s{i}" for i in range(len(m.get("stages") or []))] + ["out"]


def brief(idea, m, exs):
    main = (m.get("routes") or [{}])[0]
    t = m.get("trigger") or {}
    lines = [f"AGENT: {idea['name']}", f"in: what sets it off: {t.get('label', '')}: {t.get('what', '')}"]
    for i, st in enumerate(m.get("stages") or []):
        lines.append(f"s{i}: stage '{st.get('title')}' (starts with '{st.get('first')}', achieves {st.get('achieves')})")
    lines.append(f"out: how it ends: {main.get('ends', '')}")
    lines.append("ROUTES (each kind of case, or way it goes, with its steps):")
    for r in m.get("routes") or []:
        lines.append(f"- {r.get('label', '')}: " + " → ".join(s.get("label", "") for s in r.get("steps") or [])
                     + (f" (ends: {r['ends']})" if r.get("ends") else ""))
    for e in exs:
        lines.append(f"\nEXAMPLE {e['id']} ({e['day']})")
        for n, s in enumerate(e["steps"], 1):
            lines.append(f"{n} | {s.get('time')} | {s.get('where')} | {s.get('action_description')} | "
                         f"{str(s.get('content_description') or '')[:160]} | {s.get('captures')}")
    return "\n".join(lines)


MAX_EXAMPLES = 12       # an agent's most recent times, sent to the model


def make(idea, m, model=MODEL, log=print):
    """The examples for one idea ({"name", "blocks": first captures}) on one map: (examples, keys, cost)."""
    name = idea["name"]
    con = sqlite3.connect(M.DB_PATH)
    exs = [e for e in (example_steps(con, b) for b in idea["blocks"]) if e and e["steps"]]
    keys = keys_of(m)
    log(f"examples for '{name}' · {len(exs)} time(s) · model {model}")
    text, _, _, cost = claude(model, PROMPT, brief(idea, m, exs))
    got = {str(x.get("id")): x for x in reply_json(text).get("examples", []) if isinstance(x, dict)}
    out = []
    for e in exs:
        g = got.get(e["id"]) or {}
        moments = []
        for k in keys:
            mo = (g.get("moments") or {}).get(k) or {}
            n = mo.get("step")
            if not isinstance(n, int) or not 1 <= n <= len(e["steps"]):
                moments.append(None)
                continue
            s = e["steps"][n - 1]
            cap = _shot_near(con, s["hi"] if k != "in" else s["lo"], s["lo"], s["hi"]) or _shot_near(con, s["lo"], e["lo"], e["hi"])
            ts = _ts(con, cap) if cap else None
            moments.append({"cap": cap, "t": dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S") if ts else str(s.get("time", ""))[:5],
                            "did": str(mo.get("did") or "")[:200], "where": str(s.get("where") or "").split(" · ")[0],
                            "mark": mark_of(cap) if cap else None})
        t0, t1 = _ts(con, e["lo"]), _ts(con, e["hi"])
        out.append({"block": int(e["id"]), "day": e["day"],
                    "start": dt.datetime.fromtimestamp(t0).strftime("%H:%M") if t0 else "",
                    "minutes": max(1, round((t1 - t0) / 60)) if t0 and t1 else None,
                    "route": str(g.get("route") or "")[:60], "title": str(g.get("title") or "")[:60], "quote": str(g.get("quote") or "")[:120], "moments": moments})
    out.sort(key=lambda x: (x["day"], x["start"]), reverse=True)
    return out, keys, cost


def build_deep(folder, model=MODEL, log=print):
    """Examples for an agent idea's deep dive (dashboard/memory/prompts/deep-dive.md): its map is deep_dive.json's
    "map", its times are the finder's blocks on its topics (agent.json's idea), most recent first. Writes
    examples.json in the folder; the agent page shows them on its steps."""
    import os
    from pathlib import Path
    import agent_ideas
    d = Path(os.path.expanduser(folder))
    idea = json.loads((d / "agent.json").read_text()).get("idea") or {}
    m = (json.loads((d / "deep_dive.json").read_text()) or {}).get("map")
    if not m or not (m.get("routes") or [{}])[0].get("steps"):
        raise SystemExit("deep_dive.json has no map with steps yet")
    tops = set(idea.get("topics") or [])
    firsts = sorted({int(b["first"]) for _, bl in agent_ideas.weeks() for b in bl
                     if b.get("topic") in tops and str(b.get("first") or "").isdigit()})[-MAX_EXAMPLES:]
    if not firsts:
        raise SystemExit("no recorded times for this idea's topics")
    out, keys, cost = make({"name": idea.get("name", ""), "blocks": firsts}, m, model, log)
    tmp = d / "examples.tmp"
    tmp.write_text(json.dumps({"keys": keys, "at": time.time(), "cost": round(cost, 4), "examples": out}, indent=1, ensure_ascii=False))
    tmp.replace(d / "examples.json")
    log(f"examples · {len(out)} time(s) · {sum(1 for x in out for y in x['moments'] if y)} moments · ${cost:.3f}")
    return cost


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    if a[0] != "--deep" or len(a) < 2:
        sys.exit(__doc__)
    build_deep(a[1])
