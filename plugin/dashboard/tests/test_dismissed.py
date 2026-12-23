#!/usr/bin/env python3
"""Test of dismissing a suggested update (memory/today.py set_change, past_changes; mac/agent_ideas.py): what is
dismissed is gone from the card and told to the agent finder, can be brought back, and is listed with what was used.
No model is called. Needs the Mac app's Python:

    ~/.delegate/.venv/bin/python dashboard/tests/test_dismissed.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ["DAY_RECORDER_DATA"] = str(TMP / "data")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "mac"), str(HERE.parent / "memory")]
import agent_ideas  # noqa: E402
import today  # noqa: E402

fails = 0


def ok(c, what):
    global fails
    fails += not c
    print(("ok   " if c else "FAIL ") + what)


data, mem = today._roots("")
assert str(data).startswith(str(TMP)) and str(mem).startswith(str(TMP)), "test data only"
SK = "workflow-support-parcels"
(data / "known_workflows").mkdir(parents=True)
(mem / "agent-ideas" / "parcels").mkdir(parents=True)


def put(p, x):
    p.write_text(json.dumps(x))


put(data / "known_workflows" / "a.json", {"workflows": [{"skill": SK, "title": "Parcels", "version": "v2", "was": ["workflow-new-parcels"],
    "starts": [{"name": "Each parcel", "steps": ["Find it", "Chase it"]}]}]})
idea = {"name": "Parcels", "status": "improves", "summary": "Two fixes", "target": {"kind": "workflow", "name": SK},
        "changes": [{"what": "Chase twice", "step": "Chase it", "seen": []}, {"what": "Spot repeats.", "step": "Find it", "seen": []}]}
put(data / "agent_ideas.json", {"found": "2026-12-01 09:00", "agents": [idea]})
rows = lambda: [r["what"] for x in today.improving("", SK) for r in x["update"]["changes"]]   # noqa: E731

ok(rows() == ["Spot repeats.", "Chase twice"], "both changes show at first")
today.set_change("", SK, "spot repeats", "dismissed", "", "Step 1")
ok(rows() == ["Chase twice"], "a dismissed one is gone, whatever its capitals or full stop")
ok(today.improving("", SK)[0]["update"]["changes"][0]["i"] == 1, "the one left keeps its row number")
today.set_change("", SK, "spot repeats", "dismissed", "Not right")
p = today.past_changes("", SK)
ok(len(p) == 1 and p[0]["why"] == "Not right" and p[0]["where"] == "Step 1", "a reason is added to the same entry")
try:
    today.make_start("", "Parcels", {"0": "tick"})
    ok(False, "a dismissed change can't be drafted")
except ValueError:
    ok(True, "a dismissed change can't be drafted")
today.set_change("", SK, "Chase twice", "dismissed")
ok(today.improving("", SK) == [], "all dismissed: nothing is suggested")
ok(today.set_change("", SK, "Spot repeats.", "open")["now"] is True and rows() == ["Spot repeats."], "brought back: suggested again")
ok(today.set_change("", SK, "An older one", "open")["now"] is False, "one Memory no longer suggests says so")
put(mem / "agent-ideas" / "dismissed.json", [{"skill": "workflow-new-parcels", "what": "Chase twice", "at": "2026-12-02T09:00"}])
ok(rows() == ["Spot repeats."], "still dismissed after the workflow is renamed")
d = mem / "agent-ideas" / "parcels"
put(d / "made.json", {"items": [{"skill": SK, "at": "2026-11-01T10:00", "summary": "An early change"}, {"skill": SK, "at": "2026-12-03T10:00", "summary": "Later ones"}]})
put(d / "make.json", {"skill": SK, "status": "done", "started": "2026-12-03T09:50:00",
                      "changes": [{"what": "Ask for a photo", "step": "Find it"}, {"what": "Had it already", "already": "Find it"}]})
p = [(x["what"], x["status"]) for x in today.past_changes("", SK)]
ok(p == [("Ask for a photo", "used"), ("Chase twice", "dismissed"), ("An early change", "used")], f"history, newest first: {p}")
agent_ideas._gone = lambda project: False
w = [x for x in agent_ideas.known_list()["workflows"] if x["skill"] == SK][0]
ok([x["what"] for x in w["dismissed"]] == ["Chase twice"], "the agent finder reads it, under the old name too")
t = agent_ideas.dismissed_text([{"what": "Chase twice", "why": "Already covered"}])
ok("Chase twice (already covered)" in t and "Never suggest them again" in t and agent_ideas.dismissed_text([]) == "", "and is told not to suggest it")
try:
    today.set_change("", SK, " ", "dismissed")
    ok(False, "an empty change is refused")
except ValueError:
    ok(True, "an empty change is refused")
sys.exit(1 if fails else 0)
