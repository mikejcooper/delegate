#!/usr/bin/env python3
"""A workflow's board definition, looked up for a run: by its skill and the start it ran from, and whether a logged
line carries a step's title. Used by run_item.py, run_brief.py, run_card.py and new_workflow.py; changes nothing.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths  # noqa: E402


def load_defs():
    p = paths.WORKFLOWS_JS
    try:
        with open(p, encoding="utf-8") as fh:
            txt = fh.read()
    except OSError:
        return None
    s, e = txt.find("{"), txt.rstrip().rstrip(";").rfind("}")
    try:
        return json.loads(txt[s:e + 1])
    except ValueError:
        return None


def norm(x):
    return " ".join(str(x or "").replace("If:", "").lower().split()).rstrip(".?:! ")


def same_title(st, s):
    t = norm(st.get("title"))
    return bool(t) and t in (norm(s.get("title")), norm(s.get("step")))


def find_def(W, skill, entry=None):
    """A workflow's board definition by skill. For a workflow with several starts, given the start a run began
    from (its header's entry), only that start's steps, loops and paths: a run of one start runs only those."""
    alias = (W.get("skills", {}).get(skill) or {}).get("alias_of") or skill
    for w in W.get("workflows", []):
        if (w.get("match") or {}).get("skill") in (skill, alias):
            return for_start(w, entry)
    return None


def for_start(w, entry):
    starts = w.get("starts") or []
    if len(starts) < 2 or entry not in starts:
        return w
    steps = [st for st in w.get("steps", []) if st.get("start") == entry]
    keys = {st.get("key") for st in steps}
    return dict(w, steps=steps, start=entry,
                loops=[lp for lp in w.get("loops") or [] if set(lp.get("steps") or []) & keys],
                simulated=[p for p in w.get("simulated") or [] if p.get("start") == entry])
