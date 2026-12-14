#!/usr/bin/env python3
"""Test of the agent finder's link between a built case tracker and the ideas for its kinds (mac/agent_ideas.py
built_into, known_text, settle). Made-up ideas and workflows only; nothing real is read or written.

  1  a tracker built from its idea, with one kind: the kind's job idea is built into that workflow, even when its
     kind is worded differently ("Product fault claims" for "Product faults")
  2  an idea of another case type, or a tracker of its own, is never built into it
  3  with two kinds, only the idea whose kind matches is built into it
  4  the finder's list names the kind's idea under the workflow, not among the earlier ideas
  5  the tracker and the kind's idea both changing the workflow come back as one change, the options and what's
     missing joined, the idea named as taken in, and its goals renamed to the tracker
  6  the kind's idea alone (no tracker this run) still changes the workflow, as it is
  7  a kind's idea that names no target still changes the tracker's workflow

    python3 -I test_built_into.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAC = os.path.join(os.path.dirname(os.path.dirname(HERE)), "mac")
os.environ["DAY_RECORDER_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, MAC)
import agent_ideas as A  # noqa: E402

fails = []


def check(n, cond, what):
    print(("ok  " if cond else "FAIL") + f" {n}  {what}")
    if not cond:
        fails.append(n)


def wf(kinds, **kw):
    return dict({"skill": "workflow-new-warranty-claims", "title": "Warranty claims", "about": "Keeps claims moving.",
                 "runs": 0, "last_run": "", "schedule": "", "changed": "2026-12-14", "published": False, "tries": 0,
                 "from_agent": "warranty-claims", "case_kinds": kinds}, **kw)


def ideas():
    return [{"name": "Warranty claims", "summary": "", "deep": True, "built": True, "slug": "warranty-claims",
             "idea": {"shape": "case", "case": {"type": "Warranty claims"}}},
            {"name": "Answer warranty claims", "summary": "", "deep": False, "built": False,
             "idea": {"shape": "job", "case_type": "Warranty claims", "case_kind": "Product fault claims"}},
            {"name": "Prepare dispute replies", "summary": "", "deep": False, "built": False,
             "idea": {"shape": "job", "case_type": "Disputes", "case_kind": "Demands"}}]


# 1, 2
I, W = ideas(), [wf(["Product faults"])]
A.built_into(I, W)
check(1, I[1].get("built_into") == "workflow-new-warranty-claims" and W[0].get("kind_agents") == ["Answer warranty claims"],
      "the kind's idea is built into the tracker's workflow")
check(2, not I[0].get("built_into") and not I[2].get("built_into"), "the tracker itself and another case type are not")

# 3
I2 = ideas() + [{"name": "Chase supplier claims", "summary": "", "deep": False, "built": False,
                 "idea": {"shape": "job", "case_type": "Warranty claims", "case_kind": "Supplier returns"}}]
A.built_into(I2, [wf(["Product faults", "Late deliveries"])])
check(3, I2[1].get("built_into") and not I2[3].get("built_into"), "two kinds: only the matching idea is built in")

# 4
kn = {"ideas": I, "workflows": W, "outside": [], "looked": []}
t = A.known_text(kn)
early = t.split("WORKFLOWS ALREADY BUILT")[0]
check(4, "Answer warranty claims" not in early and "built from the ideas Answer warranty claims" in t
      and "Product faults" in t, "the list names it under the workflow")

# 5
agents = [{"name": "Warranty claims", "status": "improves", "improves": "workflow-new-warranty-claims", "shape": "case",
           "options": [{"do": "Keep every claim's owner"}], "missing": "Tracking what's owed.", "days": ["2026-12-14"],
           "goals": ["g1"], "covers": [{"tags": ["W2 #7"]}]},
          {"name": "Answer warranty claims", "status": "improves", "improves": "workflow-new-warranty-claims",
           "shape": "job", "options": [{"do": "Check past claims"}, {"do": "keep every claim's owner"}],
           "missing": "Checking past claims.", "days": ["2026-12-13"], "goals": ["g2"], "covers": [{"tags": ["W2 P27"]}]}]
ren = A.settle(agents, kn)
a = agents[0] if len(agents) == 1 else {}
check(5, len(agents) == 1 and a.get("name") == "Warranty claims" and [o["do"] for o in a["options"]] == ["Keep every claim's owner", "Check past claims"]
      and a["missing"] == "Tracking what's owed; Checking past claims." and a["absorbs"] == ["Answer warranty claims"]
      and a["days"] == ["2026-12-13", "2026-12-14"] and ren.get("answer warranty claims") == "Warranty claims",
      "one change to the workflow, the two joined")

# 6
one = [{"name": "Answer warranty claims", "status": "improves",
       "improves": "workflow-new-warranty-claims", "shape": "job", "options": [], "missing": "Checking past claims."}]
A.settle(one, kn)
check(6, len(one) == 1 and one[0]["status"] == "improves" and one[0]["target"]["name"] == "workflow-new-warranty-claims",
      "alone, it still changes the workflow")

# 7
none = [{"name": "Answer warranty claims", "status": "same", "same_as": "Answer warranty claims", "shape": "job",
         "options": [], "missing": ""}]
A.settle(none, kn)
check(7, none[0]["status"] == "improves" and none[0]["target"]["name"] == "workflow-new-warranty-claims",
      "naming no target, it changes the tracker's workflow")

print("all passed" if not fails else f"{len(fails)} failed: {fails}")
sys.exit(1 if fails else 0)
