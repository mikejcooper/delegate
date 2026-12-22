"""The hourly call that sorts new blocks into topics and sums up the day (review.tag_day, tags.py). No paid calls."""
import datetime as dt
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

os.environ["DAY_RECORDER_DATA"] = tempfile.mkdtemp()
sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "mac"), str(Path(__file__).resolve().parents[1] / "memory")]
import auto  # noqa: E402
import live_status  # noqa: E402
import review as R  # noqa: E402
import tags as T  # noqa: E402

n = 0


def ok(c, what):
    global n
    n += 1
    print(("ok   " if c else "FAIL ") + what)
    if not c:
        sys.exit(1)


DAY = dt.date(2026, 12, 21)
STEP = ("09:00", "Mail", "read an email", "about the order", "-", "1")
R._steps_of = lambda day, a, b: [STEP] * STEPS_EACH
R._step_line = lambda k, s: f"{k}. [looking] " + " | ".join(s[:5])
STEPS_EACH = 2
quiet = lambda m: None
calls, script = [], []


def claude(model, system, text, effort=None, cache_system=False, call=None):
    calls.append({"model": model, "system": system, "text": text, "call": call})
    r = script.pop(0)
    return (r(text) if callable(r) else r), 0, 0, 0.01


R.claude = claude


def block(first, start, end, **k):
    return {"start": start, "end": end, "first": first, "last": first + 5, "title": f"Block {first}", "explainer": f"did {first}", "area": "", "activity": "", **k}


def setup(blocks, **topics):
    R.M.day_dir(DAY).mkdir(parents=True, exist_ok=True)
    R.write_blocks(DAY, blocks)
    R.digest_path(DAY).unlink(missing_ok=True)
    T.TOPICS_JSON.write_text(json.dumps({"areas": [{"name": "Orders", "about": ""}, {"name": "Home", "about": ""}],
        "topics": {"late-orders": {"name": "Late orders", "area": "Orders", "about": "", "first_seen": str(DAY), "last_seen": str(DAY)}}, "days": {}}))
    calls.clear(), script.clear()


def digest(head="Chased late orders", areas=("Orders",)):
    return "SUMMARY\n" + json.dumps({"headline": head, "parts": {"Morning": ["Chased orders"]}, "areas": [{"area": a, "summary": "x"} for a in areas]})


topic_of = lambda: {b["first"]: b.get("topic") for b in R.read_blocks(DAY)}
saved = lambda: json.loads(R.digest_path(DAY).read_text())

# one call: topics and summary
setup([block(100, "09:00", "09:20", topic="late-orders"), block(200, "09:20", "09:40"), block(300, "10:00", "10:30")])
script[:] = ["1\t#200\tLate orders · T1\n2\t#300\tT2=Boiler repair=Home=fixing the boiler\n" + digest(areas=("Orders", "Home", "Travel"))]
R.tag_day(DAY, quiet)
ok(len(calls) == 1 and calls[0]["model"] == "haiku" and calls[0]["call"] == "sort", "1 topics and the summary come in one Haiku call")
ok(topic_of() == {100: "late-orders", 200: "late-orders", 300: "boiler-repair"}, "2 each block has its topic, a new one included")
ok(saved()["headline"] == "Chased late orders" and [a["area"] for a in saved()["areas"]] == ["Orders", "Home"], "3 the summary is saved, without areas that had no activity")
ok("| Orders | did 100 |" in calls[0]["text"] and "(new block" in calls[0]["text"], "4 the day so far names each sorted block's area")
ok("BLOCK 1 · #200" in calls[0]["text"] and "#100" not in calls[0]["text"].split("THE DAY SO FAR")[0], "5 only the new blocks are sent to be sorted")
ok("thread" not in (calls[0]["system"] + calls[0]["text"]).lower(), "6 nothing about threads is asked")
R.day_digest(DAY, quiet)
R.tag_day(DAY, quiet)
ok(len(calls) == 1, "7 nothing new: no call, and the summary isn't paid for twice")
ok(T._load_topics()["days"][str(DAY)]["assigned"]["300"] == "boiler-repair", "8 topics.json has the day")

# lines that can't be trusted are asked again, for those blocks only
setup([block(200, "09:00", "09:20"), block(300, "09:20", "09:40"), block(400, "10:00", "10:30")])
script[:] = ["1\t#200\tLate orders · T1\n2\t#300\tGarden plans · T7\n3\t#999\tLate orders · T1\n" + digest(),
             "1\t#300\tT2=Garden plans=Home=the garden\n2\t#400\tLate orders · T1\n"]
R.tag_day(DAY, quiet)
ok(len(calls) == 2 and "#300" in calls[1]["text"] and "#400" in calls[1]["text"] and "#200" not in calls[1]["text"], "9 a new topic not written out, or a wrong ID: only those blocks are asked again")
ok("SUMMARY" not in calls[1]["system"] and topic_of() == {200: "late-orders", 300: "garden-plans", 400: "late-orders"}, "10 the second go is topics only, and puts them right")
setup([block(200, "09:00", "09:20")])
script[:] = [digest(), "nothing", "nothing"]
R.tag_day(DAY, quiet)
ok(len(calls) == 3 and topic_of() == {200: "unsorted"}, "11 three goes at most, then Unsorted")

# a summary that can't be read
setup([block(200, "09:00", "09:20")])
R.digest_path(DAY).write_text(json.dumps({"headline": "The old one", "parts": {}}))
os.utime(R.digest_path(DAY), (1, 1))
script[:] = ["1\t#200\tLate orders · T1\nSUMMARY\n{\"headline\": \"half", digest("Second go")]
R.tag_day(DAY, quiet)
ok(saved()["headline"] == "The old one" and topic_of() == {200: "late-orders"}, "12 an unreadable summary leaves the topics right and the old summary there")
R.day_digest(DAY, quiet)
ok(saved()["headline"] == "Second go" and len(calls) == 2, "13 and is asked for again on its own")
os.utime(R.digest_path(DAY), (1, 1))
script[:] = ["no", "no"]
R.day_digest(DAY, quiet)
ok(saved()["headline"] == "Second go", "14 still unreadable: the last one stays")
script[:] = [digest("After it grew")]
R.day_digest(DAY, quiet)
ok(saved()["headline"] == "After it grew", "15 a block grew but none is new: the summary alone is written")

# a long catch-up
STEPS_EACH = 10
setup([block(1000 + 10 * i, f"{8 + i // 6:02d}:{i % 6}0", f"{8 + i // 6:02d}:{i % 6}5") for i in range(70)])
every = lambda text: "".join(f"{a}\t#{b}\tLate orders · T1\n" for a, b in re.findall(r"BLOCK (\d+) · #(\d+)", text))
script[:] = [every, every, lambda t: every(t) + digest()]
R.tag_day(DAY, quiet)
ok(len(calls) == 3 and set(topic_of().values()) == {"late-orders"}, "16 a day's catch-up goes in groups of 30 blocks here")
ok([("SUMMARY" in c["system"]) for c in calls] == [False, False, True], "17 with one summary, in the last group")
setup([block(1000 + 10 * i, "09:00", "09:05") for i in range(40)])


def boom(text):
    raise RuntimeError("no network")


script[:] = [every, boom]
try:
    R.tag_day(DAY, quiet)
except RuntimeError:
    pass
ok(sum(1 for t in topic_of().values() if t) == 30, "18 a call that fails loses nothing: the first group stays sorted")

# old threads stay, and the schedule
setup([block(100, "09:00", "09:20", topic="late-orders", thread="old-thread", thread_now="waiting"), block(200, "09:20", "09:40")])
old = Path(os.environ["DAY_RECORDER_DATA"]) / "inferred_threads.json"
old.write_text('{"threads": [{"id": "old-thread"}]}')
script[:] = ["1\t#200\tLate orders · T1\n" + digest()]
R.tag_day(DAY, quiet)
ok(old.read_text() == '{"threads": [{"id": "old-thread"}]}' and R.read_blocks(DAY)[0]["thread"] == "old-thread", "19 the threads already made are left as they are")

# the hourly update: steps wait, then become blocks where the last one ended, whatever wrote it
steps = [(f"{9 + k // 60:02d}:{k % 60:02d}", "Mail", f"did {k}", "", "-", str(1000 + k)) for k in range(100)]
have, split = [], []
R._steps_of = lambda day, a, b: [s for s in have if a <= int(s[5]) <= b] if day == DAY else []
R.seed_types = lambda log: None
R.finish_days = lambda log: None
R.M.write_day_views = lambda day: None
R.describe_blocks = lambda blocks: 0.0


def fake_split(new, last=None, before=None):
    split.append((len(new), last["first"] if last else None))
    if fail and len(split) == fail:
        raise RuntimeError("no network")
    return [R._fill({"title": "Work", "steps": new})], False, 0.01


R.split_blocks, fail = fake_split, 0
topics = lambda text: "".join(f"{a}\t#{b}\tLate orders · T1\n" for a, b in re.findall(r"BLOCK (\d+) · #(\d+)", text)) + digest()
setup([])
ok(not R.waiting(DAY), "20 nothing recorded: nothing to update")
have = steps[:30]
ok(R.waiting(DAY) and not split, "21 new steps wait for the update: no call as they come in")
script[:] = [topics]
R.update_day(DAY, quiet)
ok(split == [(30, None)] and [(b["first"], b["last"], b["topic"]) for b in R.read_blocks(DAY)] == [(1000, 1029, "late-orders")],
   "22 one update makes the blocks and their topics")
ok(not R.waiting(DAY) and json.loads(R.UPDATE.read_text()).keys() == {"last"}, "23 then nothing waits, and when it finished is kept")
R.update_day(DAY, quiet)
ok(len(split) == 1 and len(calls) == 1, "24 asked again with nothing new: no paid call")
have, split[:] = steps, []
script[:] = [topics]
R.update_day(DAY, quiet)
ok([n for n, _ in split] == [35, 35] and split[0][1] == 1000, "25 a busy hour is split in even groups of 40 at most, carrying on from the last block")
caps = [k for b in R.read_blocks(DAY) for k in range(b["first"], b["last"] + 1)]
ok(caps == list(range(1000, 1100)), "26 every step is in exactly one block")
setup([])
split[:], fail = [], 2
try:
    R.update_day(DAY, quiet)
except RuntimeError:
    pass
ok(len(R.read_blocks(DAY)) == 1 and "failed" in json.loads(R.UPDATE.read_text()) and "running" not in json.loads(R.UPDATE.read_text()),
   "27 a call that fails: the group before it is kept, and the page can say it didn't finish")
split[:], fail = [], 0
script[:] = [topics]
R.update_day(DAY, quiet)
ok([k for b in R.read_blocks(DAY) for k in range(b["first"], b["last"] + 1)] == list(range(1000, 1100))
   and json.loads(R.UPDATE.read_text()).keys() == {"last"}, "28 the next one picks up the rest")

# when it runs
due = lambda now: next(x for x in auto.plan(now) if x[0] == "day")
now = time.time()
R.waiting = lambda day: True
R.UPDATE.write_text(json.dumps({"last": now - 1200}))
ok(due(now)[1:] == (False, "ran 20 min ago"), "29 within the hour of the last update, asked for or not: it waits")
R.UPDATE.write_text(json.dumps({"last": now - 3700}))
ok(due(now)[1], "30 an hour on, with something new: due")
R.waiting = lambda day: False
ok(due(now)[1:] == (False, "no new activity"), "31 an hour on with nothing new: no run")

# what the Memory page says
data = Path(os.environ["DAY_RECORDER_DATA"])
live = lambda: live_status.live(now, data)
ok(live()["updated_at"] == now - 3700 and live()["update"] == "", "32 the page has the last update's time")
(data / "catchup").write_text("1")
ok(live()["update"] == "asked", "33 Update now pressed: asked")
R.UPDATE.write_text(json.dumps({"last": now - 3700, "running": now - 5}))
ok(live()["update"] == "running", "34 while it runs: running")
(data / "catchup").unlink()
R.UPDATE.write_text(json.dumps({"last": now - 3700, "running": now - 3000}))
ok(live()["update"] == "", "35 cut off by a restart: not shown as running for ever")
R.UPDATE.write_text(json.dumps({"last": now - 3700, "failed": now - 60}))
ok(live()["update"] == "failed", "36 the last one failed: it says so")

auto.STATE.write_text(json.dumps({"day": {"last": now - 900}}))
R.UPDATE.write_text(json.dumps({"running": now - 5}))
ok(live()["updated_at"] == now - 900, "36b the very first update keeps showing the time before it")

# Update now, through the recorder's own minute tick, and a day that ended with captures not noted yet
import memory_build as M  # noqa: E402
import sqlite3  # noqa: E402
con = sqlite3.connect(M.DB_PATH)
con.execute("create table events (id integer primary key, ts real, kind text, layout text)")
con.commit()
con = M._open()
sent = []
M._open = lambda: con
M.build = lambda *a, **k: None
M.day_rows = lambda c, day: []
M.done_to_of = lambda c, rows: 0
M.flush = lambda c, day, log=None, final=False: (sent.append((day, final)), (1, 0))[1]
sys.modules["audio_steps"] = type(sys)("audio_steps")
sys.modules["audio_steps"].update = lambda *a: None
did = []
R.update_day = lambda day, log=None: did.append((M.LOCK.locked(), (data / "catchup").exists()))
M.live_tick(quiet)
ok(not did and sent[-1][1] is False, "37 an ordinary minute: step notes only, no blocks")
(data / "catchup").write_text("1")
M.live_tick(quiet)
ok(did == [(False, True)] and sent[-1][1] is True and not (data / "catchup").exists(), "38 Update now: everything waiting is noted, then the update runs, and the request is cleared")
d0 = time.mktime((2026, 12, 21, 20, 0, 0, 0, 0, -1))
con.executemany("insert into events (id, ts, kind, layout) values (?, ?, 'capture', 'x')", [(1, d0), (2, d0 + 60)])
con.execute("insert into steps (ts, first_id, last_id, log) values (?, 1, 1, '')", (d0,))
sent.clear()
ok(M.send_rest(DAY, quiet) == 1 and sent == [(DAY, True)], "39 a finished day's last captures get their step notes")
con.execute("insert into steps (ts, first_id, last_id, log) values (?, 2, 2, '')", (d0,))
sent.clear()
ok(M.send_rest(DAY, quiet) == 0 and not sent, "40 and only once")

# the page's time: work done since the last update isn't spread over the topics from before it
import today as P  # noqa: E402
day = dt.date.today()
d0 = dt.datetime.combine(day, dt.time()).timestamp()
con.execute("delete from events")
con.executemany("insert into events (id, ts, kind, layout) values (?, ?, 'capture', 'x')", [(100 + i, d0 + 60 * i) for i in range(50)])
con.commit()
mem = data / "mem"
(mem / "days").mkdir(parents=True)
(mem / "days" / f"{day}.md").write_text(f"# Tue · active 50m · 50 captures\n\nBlocks at a glance:\n00:00–00:30  Orders — chased · #100–#129\n")
T.TOPICS_JSON.write_text(json.dumps({"areas": [], "topics": {"late-orders": {"name": "Late orders", "area": "Orders"}},
                                     "days": {str(day): {"assigned": {"100": "late-orders"}}}}))
P._roots = lambda src="": (data, mem)
tper = lambda: P.view()["days"][str(day)]["tper"]
ok(tper() == {"": 20, "late-orders": 30}, "40b half an hour in a block and 20 minutes since: 30 and 20, not 50")
os.utime(mem / "days" / f"{day}.md", (d0 + 60 * 29.5,) * 2)
ok(tper() == {"late-orders": 50}, "40c only minutes the day's active time already counts")
(mem / "days" / f"{day}.md").write_text(f"# Tue · active 30m\n\nBlocks at a glance:\n00:00–00:30  Old — chased · #None–#None\n")
ok(tper() == {"unsorted": 30}, "40d a block with no capture can never be sorted: Unsorted, not waiting")
ok(auto.EVERY["day"] == live_status.TOPICS_EVERY == 3600, "41 every hour, and the board says so")
print(f"\n{n} checks passed")
