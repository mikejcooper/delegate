#!/usr/bin/env python3
"""Test of the suggested agents' schedule (mac/auto.py): the morning after the third recorded day, then Mondays and Thursdays from 08:00, Run now, one retry, and the
last agents kept when a run goes wrong. No model is called. Needs the Mac app's Python:

    ~/.delegate/.venv/bin/python dashboard/tests/test_find_schedule.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ["DAY_RECORDER_DATA"] = TMP
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "mac"), str(HERE.parent / "memory")]
import auto  # noqa: E402
import today  # noqa: E402

fails = 0


def ok(c, what):
    global fails
    fails += not c
    print(("ok   " if c else "FAIL ") + what)


assert str(auto.STATE).startswith(TMP) and str(auto.FIND_NOW).startswith(TMP), "test data only"
T = lambda s: dt.datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp()   # noqa: E731
ran, result, clock = [], [None], [0.0]
auto.time.time = lambda: clock[0]
auto.review.waiting = lambda day: False
auto.spend.today_total = lambda: 0
day = dt.date
auto.M.all_days = lambda: [day(2026, 12, n) for n in (17, 18, 19, 20)]


def finder(log):
    ran.append(clock[0])
    if result[0]:
        raise RuntimeError(result[0])
    (Path(TMP) / "agent_ideas.json").write_text(json.dumps({"found": dt.datetime.fromtimestamp(clock[0]).strftime("%Y-%m-%d %H:%M")}))


auto.find_agents = finder


def at(s):
    """One tick at this time: did the finder run?"""
    clock[0] = T(s)
    st = auto._load()
    st["day"] = {}                        # the day summary has nothing to do
    auto._save(st)
    n = len(ran)
    auto.tick(log=lambda *a: None)
    return len(ran) > n


ok([dt.datetime.fromtimestamp(t).strftime("%a %d %H:%M") for t in auto._slots(T("2026-12-22 10:00"))]
   == ["Mon 21 08:00", "Thu 24 08:00"], "1 due on Mondays and Thursdays at 08:00")
ok(not at("2026-12-21 22:00"), "2 switched on after Monday's time: Monday's run is not made up")
ok(not at("2026-12-23 12:00") and not at("2026-12-24 07:59"), "3 nothing on other days, or before 08:00")
ok(at("2026-12-24 08:01") and not at("2026-12-24 08:02") and not at("2026-12-27 12:00"), "4 Thursday 08:00: runs once")
ok(at("2026-12-29 14:00"), "5 the Mac was off on Monday: runs the next time you are there")
today.request_find()
s = auto.find_status()
ok(s["state"] == "asked" and at("2026-12-30 18:00") and not auto.FIND_NOW.exists() and not at("2026-12-30 18:01"), "6 Run now: runs at the next check, once")
ok(not at("2026-12-31 09:00") and at("2027-01-04 08:00"), "7 a run the day before stands in for Thursday's; Monday runs")
result[0] = "no internet"
ok(at("2027-01-07 08:00") and auto.find_status()["state"] == "failed" and not at("2027-01-07 08:30"), "8 a failed run says so, and waits an hour")
ok(at("2027-01-07 09:01") and not at("2027-01-07 12:00") and not at("2027-01-08 12:00"), "9 tried once more, then left alone")
result[0] = None
ok(at("2027-01-11 08:00") and auto.find_status()["state"] == "", "10 the next day it is due, it runs again")
st = auto._load()
st["find"]["note"] = "running"
auto._save(st)
ok(auto.find_status()["state"] == "running", "11 a run under way shows as running")
clock[0] += 60
today.request_find()
ok(not auto.FIND_NOW.exists(), "12 Run now while it runs: not run twice")
at("2027-01-11 08:05")
ok(auto.find_status()["state"] == "failed", "13 a run cut off by a restart shows as failed")
auto.M.all_days = lambda: [day(2027, 1, 13)]
ok(not at("2027-01-14 09:00"), "14 too few recorded days: waits")

# a new install: recording since Wed 23 Dec, nothing found yet
recorded = []
auto.M.all_days = lambda: sorted(day(2026, 12, n) for n in recorded)


def fresh(*days):
    (Path(TMP) / "agent_ideas.json").unlink(missing_ok=True)
    auto.STATE.write_text(json.dumps({"find": {"since": T("2026-12-23 09:00")}}))
    recorded[:] = days


def plan(s):
    x = auto.find_status(T(s))
    return [d[-2:] for d in x["plan"]], dt.datetime.fromtimestamp(x["next"]).strftime("%a %d %H:%M")


fresh()
ok(plan("2026-12-23 09:01") == (["23", "24", "25"], "Sat 26 08:00"), "17 nothing recorded yet: today is the first day")
fresh(23)
ok(plan("2026-12-24 07:00") == (["23", "24", "25"], "Sat 26 08:00") and not at("2026-12-24 09:00"), "18 day 2 is a Thursday: too soon, no look")
fresh(23, 24, 28)
ok(plan("2026-12-28 09:00") == (["23", "24", "28"], "Tue 29 08:00") and not at("2026-12-28 09:00"), "19 days off are not counted, and day 3 must be over, even on a Monday")
fresh(23, 24, 25)
ok(not at("2026-12-26 07:59") and at("2026-12-26 08:01") and not at("2026-12-26 08:02") and not at("2026-12-27 12:00"), "20 the morning after day 3: the first look, once")
ok("plan" not in auto.find_status() and dt.datetime.fromtimestamp(auto.find_status()["next"]).strftime("%a %d") == "Mon 28", "21 then the usual days")
fresh(23, 24, 25)
ok(auto.find_status(T("2026-12-26 10:00"))["next"] == T("2026-12-26 10:00"), "22 due and the Mac just opened: today")
result[0] = "no internet"
ok(at("2026-12-26 10:00") and not at("2026-12-26 10:30") and at("2026-12-26 11:01") and not at("2026-12-27 12:00") and at("2026-12-28 08:00"),
   "23 a failed first look is tried once more, then on the next usual day")
result[0] = None
at("2026-12-28 09:01")

import agent_ideas as A  # noqa: E402
A.OUT_JSON.write_text(json.dumps({"agents": [{"name": "Kept"}], "found": "2027-01-11 08:00"}))
A.claude = lambda *a, **k: ('{"agents": [], "coverage": []}', 1, 1, 0.0)
try:
    A.build(A.MODEL, ["2027-01-01"], ["x"], {}, 0.0, 0.0, lambda *a: None)
    ok(False, "15 an empty answer keeps the last agents")
except RuntimeError:
    ok(json.loads(A.OUT_JSON.read_text())["agents"][0]["name"] == "Kept", "15 an empty answer keeps the last agents")
A.OUT_JSON.write_text("{}")
A.KNOWN_WF.mkdir(parents=True, exist_ok=True)
for n, p in (("mine", str(HERE)), ("test-copy", TMP), ("deleted", str(HERE / "no-such-folder"))):
    (A.KNOWN_WF / f"{n}.json").write_text(json.dumps({"project": p, "workflows": [{"skill": n}]}))
ok([w["skill"] for w in A.known_list()["workflows"]] == ["mine"], "16 workflows in a temporary or deleted folder are not among yours")
print("all passed" if not fails else f"{fails} failed")
sys.exit(bool(fails))
