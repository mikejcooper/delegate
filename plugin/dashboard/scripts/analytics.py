#!/usr/bin/env python3
"""The Analytics tab's data: what Delegate cost and what it ran, read fresh from the ledgers (read-only).

    python3 -I analytics.py            prints the same JSON serve_board.py answers at /analytics.json

Costs, per day, in five parts:
    run      chat turns that ran workflows for real (costs.jsonl, kind run: meter.py) + Lean reads (lean-reads.jsonl)
    testing  chat turns that ran tries and tests: a turn's share for each try or test run it started, and a turn
             that started no run when its request says so (test, try, "for real", replay)
    edit     chat turns that created, changed, published or connected workflows (costs.jsonl, kind edit)
    manage   chat turns that shared, renamed or set up memory (costs.jsonl, kind manage)
    memory   the Mac app's memory jobs (~/.delegate/data/spend.jsonl), minus its "test" stage (development)
Runs: one row per item run (run traces), with how it ended, how long it took and its share of its turn's cost.
"""
import datetime as dt
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402

HIST = paths.HISTORY or os.path.join(paths.CODE, "dispatcher-data")
MEMORY_SKIP = {"test"}   # the recorder's own development tests: not use of memory
TESTING = re.compile(r"\b(test|tests|tested|try|tries|for real|replay|debug)\b", re.I)


def _lines(path):
    out = []
    try:
        with open(path, errors="replace") as f:
            for ln in f:
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def _ts(s):
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _names():
    """Workflow skill -> its short name, as the board shows it."""
    try:
        with open(os.path.join(paths.GENERATED, "workflows-data.js")) as f:
            txt = f.read()
        d = json.loads(txt[txt.index("{"):txt.rindex("}") + 1])
        return {k: v.get("short") for k, v in (d.get("skills") or {}).items() if v.get("short")}
    except (OSError, ValueError):
        return {}


ACRONYMS = {"bbc": "BBC", "wsj": "WSJ", "nyt": "NYT", "ai": "AI", "x": "X", "sota": "SOTA", "ko": "KO"}


def _pretty(skill, names):
    """The board's short name for a workflow; a name that is still a slug (or none) is made readable."""
    s = names.get(skill) or ""
    if not s or (" " not in s and "-" in s):
        s = re.sub(r"^workflow-", "", s or skill or "")
        s = re.sub(r"^(new|news|monitoring|research|realestate|finance|social)-", "", s)
    words = s.replace("-", " ").split()
    words = [ACRONYMS.get(w.lower(), w) for w in words]
    if words and words[0] == words[0].lower():
        words[0] = words[0].capitalize()
    return " ".join(words) or "Unknown"


def _ended(end, hdr_ts, now):
    if end:
        st, att = end.get("status"), end.get("attention")
        if st == "needs_user" or st == "action" or att == "action":
            return "needs_you"
        if st == "failed":
            return "failed"
        return "done"
    return "running" if now - (hdr_ts or 0) < 3600 else "failed"   # no end line after an hour: it stopped


def data():
    now = dt.datetime.now().timestamp()
    days = {}

    def add(day, part, usd):
        if day and usd:
            d = days.setdefault(day, {"run": 0.0, "testing": 0.0, "edit": 0.0, "manage": 0.0, "memory": 0.0})
            d[part] += usd

    mode = {}
    for f in glob.glob(os.path.join(paths.RUNS, "*.jsonl")):
        try:
            with open(f) as fh:
                h = json.loads(fh.readline() or "{}")
        except (OSError, ValueError):
            continue
        if h.get("run"):
            mode[h["run"]] = "test" if h.get("test") else "try" if h.get("try") else "real"
    run_cost, edits = {}, []
    chat = _lines(os.path.join(HIST, "costs.jsonl"))
    for x in chat:
        usd, rs, kind = x.get("usd") or 0, x.get("runs") or [], x.get("kind")
        if kind != "run":
            add(x.get("day"), kind if kind in ("edit", "manage") else "manage", usd)
            if x.get("workflows"):   # a workflow's own page shows what changing it cost
                edits.append({"day": x.get("day"), "usd": round(usd, 4), "workflows": x["workflows"], "what": (x.get("what") or "")[:120]})
            continue
        if not rs:   # a trigger that found nothing new is real use; a test or try that started nothing is testing
            add(x.get("day"), "testing" if TESTING.search(x.get("what") or "") else "run", usd)
        for r in rs:   # a turn's cost, shared by the runs it started, each in its own part
            run_cost[r] = run_cost.get(r, 0) + usd / len(rs)
            add(x.get("day"), "run" if mode.get(r, "real") == "real" else "testing", usd / len(rs))
    for x in _lines(os.path.join(HIST, "lean-reads.jsonl")):
        add(x.get("day"), "run", x.get("usd") or 0)
    home = os.path.expanduser(os.environ.get("DELEGATE_HOME") or "~/.delegate")
    for x in _lines(os.path.join(home, "data", "spend.jsonl")):
        if x.get("stage") not in MEMORY_SKIP:
            add(x.get("day"), "memory", x.get("cost") or 0)

    names, runs = _names(), []
    skill_of = {x.get("wf"): x.get("skill") for x in _lines(paths.DONE_LIST) if x.get("wf") and x.get("skill")}
    for f in glob.glob(os.path.join(paths.RUNS, "*.jsonl")):
        L = _lines(f)
        h = next((x for x in L if x.get("header")), None)
        if not h or h.get("kind") == "batch" or not h.get("wf"):
            continue
        end = next((x for x in L if x.get("end")), None)
        t0 = _ts(h.get("started"))
        t1 = _ts(end.get("t")) if end else None
        runs.append({"day": dt.date.fromtimestamp(t0).isoformat() if t0 else "",
                     "at": dt.datetime.fromtimestamp(t0).strftime("%H:%M") if t0 else "",
                     "wf": h.get("wf"), "skill": h.get("skill") or skill_of.get(h.get("wf")), "label": str(h.get("label") or "")[:120],
                     "workflow": _pretty(h.get("skill") or skill_of.get(h.get("wf")), names), "ended": _ended(end, t0, now),
                     "mode": "test" if h.get("test") else "try" if h.get("try") else "real",
                     "secs": round(t1 - t0) if t0 and t1 and t1 >= t0 else None,
                     "usd": round(run_cost[h["run"]], 4) if h.get("run") in run_cost else None})
    first = min([d for d in days] + [r["day"] for r in runs if r["day"]], default=None)
    return {"built": round(now), "first_day": first, "today": dt.date.today().isoformat(),
            "days": [dict(day=k, **{p: round(v, 4) for p, v in d.items()}) for k, d in sorted(days.items())],
            "runs": sorted(runs, key=lambda r: r["day"]), "edits": edits,
            "metered": bool(chat)}


if __name__ == "__main__":
    json.dump(data(), sys.stdout, ensure_ascii=False)
