"""The quick look on trial (mac/quick.py): only with a trial on, what counts as a Send, one find per moment, filed by its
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


def ev(kind, app="Slack", ts=NOON, **k):
    k = dict({"title": "", "url": "", "detail": ""}, **k, kind=kind, app=app, ts=ts)
    i = con.execute(f"insert into events ({', '.join(k)}) values ({', '.join('?' * len(k))})", list(k.values())).lastrowid
    con.commit()
    return i


# off unless switched on
ok(Q.wants(NOON) is None and Q.run("send", quiet) is False and "trial" not in R.trial(), "1 with no trial on, nothing runs and the diagram has no trial")
ev("capture", trigger="enter")
Q.start(7)
st = Q.load()
ok(Q.on(st) and Q.wants(NOON + 60) is None, "2 a trial starts from now: an earlier Send is not read")

# what a Send is
yes = [dict(kind="click", app="Microsoft Outlook", target="button Send"), dict(kind="shortcut", app="Microsoft Outlook", detail="cmd+enter"),
       dict(kind="capture", trigger="typed 40 keys; enter"), dict(kind="capture", app="Google Chrome", url="https://x.com/messages/1", trigger="enter")]
no = [dict(kind="capture", app="Claude", trigger="enter"), dict(kind="shortcut", app="Claude", detail="cmd+enter"), dict(kind="click", app="Mail", target="text Send"),
      dict(kind="click", app="Mail", target="button Resend later"), dict(kind="capture", app="Google Chrome", url="https://x.com/search?q=a", trigger="enter"),
      dict(kind="capture", app="Google Chrome", url="https://claude.ai/chat/1", trigger="enter"), dict(kind="capture", trigger="scroll")]
full = lambda r: dict({"app": "Slack", "title": "", "url": "", "detail": "", "target": "", "trigger": ""}, **r)  # noqa: E731
ok(all(Q.is_send(full(r)) for r in yes), "3 a Send button, cmd+enter, enter in a chat")
ok(not any(Q.is_send(full(r)) for r in no), "4 not a message to Claude, a search, or a word that only looks like it")
ev("capture", trigger="enter")
ok(Q.wants(NOON + 2) is None and Q.wants(NOON + 7) == "send", "5 a Send is taken once its own capture has had time to be saved")
ok(Q.wants(NOON + 7, dict(st, sends={TODAY: Q.SENDS_A_DAY})) is None, "6 past the day's most, the hourly look does the rest")
ok(Q.wants(NOON + 7, dict(st, until=NOON)) is None, "7 a trial that has ended does nothing")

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
fs = Q.look([block(1)], KN, "send")
ok([(f["skill"], f["idea"]) for f in fs] == [("cases", ""), ("", "Chase"), ("", "")], "8 filed under the agent whose case it names; an agent that isn't there is none")


def check(agents, kn, blocks, log=print):
    for a in agents:
        c = a["changes"][0]
        a["checked"] = True
        a["changes"] = [dict(c, what="Offer a part", now="Refuses")] if "motor" in c["what"] else log("dropped (already): x") or []
    return 0


Q.A.check_changes = check
got = Q.keep(fs, [], KN, sent=time.time() - 30, log=quiet)
ok(got[0]["verdict"] == "held" and got[0]["change"] == "Offer a part" and "verdict" not in got[1] and Q.rows(Q.FINDS)[0]["after_s"] == 30, "9 a find about an agent is checked and kept with how long it took")
later = dict(find("A1", "Sent a motor to the BW-1902 customer", "12:09"), day=TODAY, skill="cases", idea="", src="hour")
ok(Q.keep([later], [], KN, log=quiet) == [], "10 the same moment found again by the hourly look is not kept twice")
got = Q.keep([dict(later, did="Refunded BW-2000", at="12:09"), dict(later, at="15:00")], [], KN, log=quiet)
ok([f["verdict"] for f in got] == ["dropped", "held"] and "already" in got[0]["why"], "11 another order, or another time, is; a dropped one says why")
replies[:] = [{"found": []}] * 3
asked.clear()
Q.look([block(n) for n in range(12)], KN, "hour")
ok(len(asked) == 3, "12 a few blocks a call")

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
ok(Q.wants(EVE, dict(st, send_to=1 << 40)) == "daily" and Q.wants(EVE, dict(st, send_to=1 << 40, daily=TODAY)) is None, "18 once an evening")
replies[:] = [{"add": [{"job": "J1", "does": "", "moments": ["m"]}]}, RuntimeError("limit")]
Q.save(dict(st, list=[], daily_to=0))
Q.run("daily", quiet)
s = Q.load()
ok([x["job"] for x in s["list"]] == ["J1"] and s["daily_to"] == u[0][1][-1]["first"] and "daily" not in s and s["tried"]["daily"]["n"] == 1, "19 a day that fails keeps the days before it")
ok(Q.wants(time.time(), dict(s, send_to=1 << 40, blocks_at=1 << 40)) is None, "20 and is tried again later, not at once")

# a failed Send run is passed on to the hourly look
Q.notes = lambda *a: (_ for _ in ()).throw(RuntimeError("x"))
con.execute("update events set layout='x', ts=?", (time.time() - 20,)); con.commit()
Q.save(dict(s, send_to=0, cap_to=0))
Q.run("send", quiet)
s = Q.load()
ok(s["tried"]["send"]["n"] == 1 and s["send_to"] > 0 and not Q.sends(con_ := Q.db(), s["send_to"]), "21 a failed Send run isn't tried for ever")
try:
    con_.execute("delete from events")
    ok(False, "22 the recordings can't be written to")
except sqlite3.OperationalError:
    ok(True, "22 the recordings can't be written to")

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
