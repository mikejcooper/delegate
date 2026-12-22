"""Tokens and cost kept for each kind of AI call, and the Raw page's averages of them (raw_view.calls). No model is
called: the claude command is a stand-in.   ~/.delegate/.venv/bin/python test_call_averages.py"""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="dl-calls-"))
os.environ["DAY_RECORDER_DATA"] = str(TMP)
sys.path[:0] = [str(HERE.parent / "memory"), str(HERE.parents[1] / "mac")]
import raw_view as R  # noqa: E402
import spend  # noqa: E402
import workflows as W  # noqa: E402

fails = 0


def ok(c, what):
    global fails
    fails += not c
    print(("ok   " if c else "FAIL ") + what)


assert os.path.realpath(spend.LEDGER.parent) == os.path.realpath(TMP), "test data only"
con = sqlite3.connect(TMP / "events.db")
W.ensure_tables(con)
con.executemany("insert into steps (input_tokens, output_tokens, cost_usd) values (?,?,?)", [(100, 10, .01)] * 5 + [(0, 0, 0)])
con.commit()
stub = TMP / "claude"
stub.write_text("#!/bin/sh\ncat >/dev/null\necho '" + json.dumps({"result": "hi", "total_cost_usd": .02, "usage": {
    "input_tokens": 5, "cache_read_input_tokens": 95, "output_tokens": 7}}) + "'\n")
stub.chmod(0o755)
W.CLAUDE_BIN = str(stub)
for _ in range(5):
    r = W.claude("sonnet", "s", "t", call="split")
W.claude("sonnet", "s", "t")                                  # a call with no kind: its cost only, as before
with spend.stage("test"):
    W.claude("sonnet", "s", "t", call="pick")
spend.record(.5, "describe")
lines = [json.loads(x) for x in spend.LEDGER.read_text().splitlines()]
c = R.calls()
ok(r == ("hi", 100, 7, .02), "1 the call answers as before")
ok(lines[0]["in"] == 100 and lines[0]["out"] == 7 and "call" not in lines[5] and "call" not in lines[-1], "2 kind and tokens kept, only where given")
ok({k: c["split"][k] for k in ("in", "out", "cost", "n")} == {"in": 100, "out": 7, "cost": .02, "n": 5}, "3 the average of real calls, cached tokens counted")
ok({k: c["steps"][k] for k in ("in", "out", "cost", "n")} == {"in": 100, "out": 10, "cost": .01, "n": 5}, "4 step notes from their own table")
ok(c["pick"]["n"] == 0 and c["pick"]["in"] == R.CALLS["pick"][0], "5 too few calls (tests aside): the estimate")
ok(round(spend.today_total(), 2) == .64, "6 the day's total still counts every call")
e = R.call_example("split")
ok((e["system"], e["input"], e["reply"], e["in"]) == ("s", "t", "hi", 100) and R.call_example("pick") == {} == R.call_example("../spend"), "7 the last real call is kept as the example, a test never")
W.claude("sonnet", "s", "x" * 90000, call="split")
W.claude("sonnet", "s", "tiny", call="split")
e = R.call_example("split")
ok(e["input_chars"] == 90000 and len(e["input"]) < 45000, "8 long ones are cut, and a tiny call doesn't replace a full one")
# the cost a week
ok((c["split"]["week"], c["split"]["week_calls"], c["split"]["week_real"]) == (round(143 * .02, 4), 143, False), "9 no whole week on record: usual calls times the average")
now = R.dt.datetime(2026, 12, 22, 10)
at = lambda d, h=12: R.dt.datetime(2026, 12, d, h).timestamp()
with spend.LEDGER.open("a") as f:
    for d, h, cost, st in ((14, 12, 9, "x"), (15, 0, 1, "x"), (21, 23, 2, "x"), (22, 9, 9, "x"), (18, 12, 9, "test")):
        f.write(json.dumps({"ts": at(d, h), "day": "", "stage": st, "cost": cost, "call": "sort", "in": 1, "out": 1}) + "\n")
    f.write(json.dumps({"ts": at(17), "day": "", "stage": "x", "cost": 1, "call": "pick", "in": 1, "out": 1}) + "\n")
con.execute("update steps set ts=?", (at(20),)); con.execute("update steps set ts=? where id=1", (at(10),)); con.commit()
c = R.calls(now)
ok((c["sort"]["week"], c["sort"]["week_calls"], c["sort"]["week_real"]) == (3, 2, True), "10 a whole week on record: its real cost, not today's, older or a test's")
ok(not c["pick"]["week_real"] and c["pick"]["week_calls"] == 2, "11 recorded for under a week: still the estimate")
ok((c["steps"]["week"], c["steps"]["week_calls"], c["steps"]["week_real"]) == (.04, 4, True), "12 step notes from their own table")
ok(set(R.CALLS_WEEK) == set(R.CALLS), "13 every kind has a weekly estimate")
with spend.LEDGER.open("a") as f:
    f.write(json.dumps({"ts": R.CALLS_SINCE["split"] - 60, "day": "", "stage": "x", "cost": 50, "call": "split", "in": 1, "out": 1}) + "\n")
ok(R.calls()["split"]["cost"] < 1, "14 a split from when they ran every 15 minutes isn't counted")
sys.exit(bool(fails))
