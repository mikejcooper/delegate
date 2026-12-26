"""The quick look on trial (mac/quick.py): only with a trial on, every 10 minutes, one find per moment, filed by its
case, the running list, a failed run, and the Raw page's boxes. No model is called.
    ~/.delegate/.venv/bin/python dashboard/tests/test_quick_look.py"""
import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="dl-quick-")) / "data"
TMP.mkdir()
os.environ["DAY_RECORDER_DATA"] = str(TMP)
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "mac"), str(HERE.parent / "memory")]
from describe import ensure_columns  # noqa: E402

con = sqlite3.connect(TMP / "events.db")
con.execute("create table events (id integer primary key, ts real, kind text, app text, title text, url text, detail text)")
ensure_columns(con)
con.commit()
import quick as Q  # noqa: E402
import raw_view as R  # noqa: E402

fails = 0


def ok(c, what):
    global fails
    fails += not c
    print(("ok   " if c else "FAIL ") + what)


assert str(Q.DIR).startswith(str(TMP)), "test data only"
quiet = lambda *a: None  # noqa: E731
NOON = dt.datetime.combine(dt.date.today(), dt.time(12)).timestamp()
TODAY, EVE = str(dt.date.today()), NOON + 7 * 3600


# off unless switched on
import auto  # noqa: E402
steps_waiting = [1]
Q.review.waiting = lambda d: False
Q.review.not_sorted = lambda d: bool(steps_waiting)
due = lambda now: [s for s, d, _ in auto.plan(now) if d and s != "find"]  # noqa: E731
ok(Q.wants(NOON) is None and Q.run("look", quiet) is False and R.trial() == {} and due(NOON) == [] and Q.M.flush_after() == 900,
   "1 with no trial on: nothing runs, blocks stay hourly, no boxes on the diagram")
split = R.calls()["split"]["week_calls"]
Q.start(7)
st = Q.load()
ok(Q.on(st) and Q.wants(NOON) is None, "2 a trial starts from now, with nothing to look at")

# every 10 minutes
ok(due(NOON) == ["blocks"] and Q.M.flush_after() == 780 and R.calls()["split"]["week_calls"] > split, "3 with one on, notes and blocks come every 10 minutes")
auto._save({"blocks": {"last": NOON - 500}})
ok(due(NOON) == [] and due(NOON + 100) == ["blocks"], "4 not sooner")
auto._save({"day": {"last": NOON - 60}})
ok(due(NOON) == [], "5 nor just after the hourly update, which makes them too")
steps_waiting = []
ok(due(NOON + 3000) == [], "6 nor with nothing new")
done = []
make, new, views = Q.review.make_blocks, Q.review.tag_new, Q.M.write_day_views
Q.review.make_blocks, Q.review.tag_new, Q.M.write_day_views = lambda *a: done.append("blocks") or 0, lambda *a: done.append("topics") or 0, lambda *a: None
auto.run_stage("blocks", "", quiet)
up = json.loads(Q.review.UPDATE.read_text())
ok(done == ["blocks", "topics"] and up.get("topics") and "last" not in up, "7 blocks and topics: the summary waits for the hour")
Q.review.make_blocks, Q.review.tag_new, Q.M.write_day_views = make, new, views
import live_status  # noqa: E402
Q.review._update_state(last=NOON - 1800, topics=NOON - 120)
auto._save({})
live = lambda: {k: live_status.live(NOON, Q.M.DATA_DIR)[k] for k in ("updated_at", "next_at")}  # noqa: E731
ok(live() == {"updated_at": NOON - 120, "next_at": NOON + 480}, "7b the Watch page says so")
keep_until = Q.load()
Q.save(dict(keep_until, until=1))
ok(live() == {"updated_at": NOON - 1800, "next_at": NOON + 1800} and "sort" in R.calls() and "topics" not in R.calls(), "7c and is hourly again once the trial ends")
Q.save(keep_until)
Q.review.UPDATE.unlink()
ok("topics" in R.calls() and "summary" in R.calls() and "sort" not in R.calls(), "7d the diagram's topics and summary are calls of their own")

# topics from the notes: a short list, and an answer with the title in it still counts
import tags  # noqa: E402
tags.TOPICS_JSON.write_text(json.dumps({"areas": [{"name": "Home"}], "topics": {f"t{n}": {"name": f"Thing {n}", "area": "Home", "about": f"about number{n}", "last_seen": TODAY} for n in range(60)}, "days": {}}))
b7 = {"first": 7, "title": "Reading", "explainer": "Read about number33", "description": "", "where": ""}
listed, codes, names = tags.topic_list(dt.date.today(), [b7])
code = next(c for c, k in codes.items() if k == "t33")
ok("about number33" in listed and listed.count("about number") <= 25 and listed.count("Thing ") == 60, "7e every topic by name, only the likely ones in full")
ok(tags.read_lines(f"1\t7\tReading\tThing 33 · {code}", [b7], codes, names) == [(b7, f"Thing 33 · {code}")], "7f an answer that repeats the title counts")
real, sent = Q.review.claude, []
Q.review.claude = lambda m, s, t, **k: sent.append(k.get("call")) or (f"1\t7\tThing 33 · {code}", 1, 1, 0.001)
day0 = dt.date.today()
Q.review.read_blocks, was = lambda d: [b7], Q.review.read_blocks
Q.review.write_blocks, wrote = lambda d, bs: saved.append(bs[0]["topic"]), Q.review.write_blocks
saved = []
Q.review.tag_day(day0, quiet)
ok(sent == ["topics"] and saved == ["t33"], "7g with a trial on, topics are a call of their own")
Q.review.claude, Q.review.read_blocks, Q.review.write_blocks = real, was, wrote

# the look: filed by its case, one find per moment, the check's verdict kept
KN = {"workflows": [{"skill": "repairs", "title": "Repairs", "about": "a"}, {"skill": "cases", "title": "Cases", "about": "b"}], "ideas": [{"name": "Chase", "idea": {}}]}
Q.A.known_list = lambda: KN
Q.A._case_keys = lambda kn: {"cases": {"bw-1902"}}
replies, asked = [], []


def model(m, system, text, effort=None, cache_system=False, call=None):
    asked.append((call, text))
    r = replies.pop(0)
    if isinstance(r, Exception):
        raise r
    return json.dumps(r), 100, 10, .01


Q.W.claude = model
Q.A.claude = Q.review.claude = Q.ask
block = lambda n, at="12:00": {"first": n, "last": n + 1, "start": at, "end": at, "_day": TODAY, "explainer": "x", "where": "Slack"}  # noqa: E731
find = lambda a, did, at="12:00", kind="fix": {"kind": kind, "agent": a, "job": "reply to customer", "did": did, "at": at}  # noqa: E731
replies[:] = [{"found": [find("A0", "Offered a free motor for BW-1902"), find("I0", "Chased the late invoice"), find("A9", "Filed a form"), "junk", {"did": ""}]}]
fs = Q.look([block(1)], KN)
ok([(f["skill"], f["idea"]) for f in fs] == [("cases", ""), ("", "Chase"), ("", "")], "8 filed under the agent whose case it names; an agent that isn't there is none")


def check(agents, kn, blocks, log=print):
    for a in agents:
        c = a["changes"][0]
        a["checked"] = True
        a["changes"] = [dict(c, what="Offer a part", now="Refuses")] if "motor" in c["what"] else log("dropped (already): x") or []
    return 0


Q.A.check_changes = check
got = Q.keep(fs, [], KN, log=quiet)
ok(got[0]["verdict"] == "held" and got[0]["change"] == "Offer a part" and "verdict" not in got[1] and "after_min" in Q.rows(Q.FINDS)[0], "9 a find about an agent is checked and kept with how long it took")
later = dict(find("A1", "Sent a motor to the BW-1902 customer", "12:09"), day=TODAY, skill="cases", idea="")
ok(Q.keep([later], [], KN, log=quiet) == [], "10 the same moment found again is not kept twice")
got = Q.keep([dict(later, did="Refunded BW-2000", at="12:09"), dict(later, at="15:00")], [], KN, log=quiet)
ok([f["verdict"] for f in got] == ["dropped", "held"] and "already" in got[0]["why"], "11 another order, or another time, is; a dropped one says why")
replies[:] = [{"found": []}] * 3
asked.clear()
Q.look([block(n) for n in range(12)], KN, [dict(block(99), explainer="before it")])
ok(len(asked) == 3 and all("before it" in t.split("EARLIER NOTES\n")[1].split("NEW NOTES")[0] for _, t in asked), "12 a few blocks a call, each with the notes before")
day_ = [dict(block(1, "09:00")), dict(block(2, "11:30")), dict(block(3, "12:00"))]
ok([b["first"] for b in Q.earlier(day_, day_[2:])] == [2], "12b those of the hour before, not older")

# the running list
lst = Q.update_list([], {"add": [{"job": "Chase invoices", "does": "d", "moments": ["a"]}, {"job": "", "moments": ["b"]}, {"job": "Empty", "moments": []}]}, "2026-12-20")
Q.update_list(lst, {"add": [{"job": "chase invoices", "moments": ["again"]}], "update": [{"n": 0, "moments": ["b", "a"]}, {"n": 7, "moments": ["z"]}, {"n": "0"}]}, "2026-12-21")
ok(len(lst) == 1 and Q._seen(lst[0]) == (2, 2), "13 new times join their job; no second entry, no unknown number")
st = dict(Q.load(), list=lst)
asked.clear()
Q.pick_ready(st, KN, "2026-12-21", quiet)
ok(not asked and not lst[0].get("ready"), "14 a job seen twice isn't put forward, and costs no call")
lst[0]["moments"].append("c")
replies[:] = [{"ready": [{"n": 0, "why": "w"}, {"n": 5}]}]
Q.pick_ready(st, KN, "2026-12-22", quiet)
Q.pick_ready(st, KN, "2026-12-23", quiet)
ok(lst[0]["ready"] == "2026-12-22" and len(asked) == 1, "15 three times on two days is; once chosen it isn't asked again")

# the evening
Q.M.all_days = lambda: [dt.date.today() - dt.timedelta(days=n) for n in (2, 1, 0)]
Q.review.read_blocks = lambda d: [dict(block(d.toordinal() * 1000 + i)) for i in range(40 if d != dt.date.today() - dt.timedelta(days=1) else 3)]
u = Q.unread({"daily_to": 0})
ok([len(b) for _, b in u] == [40, 43] and u[1][0] == TODAY, "16 every unread day, a short one with the next")
ok(Q.unread({"daily_to": u[1][1][-1]["first"]}) == [], "17 nothing is read twice")
ok(Q.wants(EVE, st) == "daily" and Q.wants(EVE, dict(st, daily=TODAY)) is None, "18 once an evening")
replies[:] = [{"add": [{"job": "J1", "does": "", "moments": ["m"]}]}, RuntimeError("limit")]
Q.save(dict(st, list=[], daily_to=0))
Q.run("daily", quiet)
s = Q.load()
ok([x["job"] for x in s["list"]] == ["J1"] and s["daily_to"] == u[0][1][-1]["first"] and "daily" not in s and s["tried"]["daily"]["n"] == 1, "19 a day that fails keeps the days before it")
ok(Q.wants(EVE, dict(s, tried={"daily": {"at": EVE - 60}})) is None, "20 and is tried again later, not at once")

# new blocks: looked at once; a failed look is tried again, then passed over
f = Q.review.blocks_path(dt.date.today())
f.parent.mkdir(parents=True, exist_ok=True)
f.write_text("x")
Q.review.read_blocks = lambda d: [dict(block(50)), dict(block(60))]
Q.save(dict(s, block_to=51, daily=TODAY, tried={}))
ok(Q.wants() == "look" and [b["first"] for b in Q.new_blocks(Q.load(), dt.date.today())] == [60], "21 new blocks are looked at, not the ones before")
for n in range(Q.TRIES):
    replies[:] = [RuntimeError("x")]
    Q.run("look", quiet)
    if not n:
        ok(Q.load()["block_to"] == 51 and Q.wants() is None and Q.wants(time.time() + Q.RETRY_S + 1, dict(Q.load(), daily=str(dt.date.fromtimestamp(time.time() + 901)))) == "look", "22 a failed look is tried again later")
ok(Q.load()["block_to"] == 61, "22b and passed over after a few times")

# the Raw page
t = R.trial()
ok(set(t) == {"trial"} | set(R.TRIAL) and t["trial"]["until"] == str(dt.date.today() + dt.timedelta(days=7)) and t["check"]["n"] == 0, "23 the diagram gets the trial's boxes, estimated until there are a few runs")
Q.RUNS.unlink()
for _ in range(5):
    Q._append(Q.RUNS, {"ts": time.time(), "kind": "check", "in": 200, "out": 20, "cost": .02, "calls": 2})
t = R.trial()
ok((t["check"]["in"], t["check"]["cost"]) == (100, .01), "24 then the real average of one call")
ok(not set(R.TRIAL) & set(R.calls()), "25 the trial's calls stay out of the other averages")
Q.save(dict(Q.load(), until=time.time() - 1))
ok(R.trial() == {}, "26 gone when the trial ends")
sys.exit(bool(fails))
