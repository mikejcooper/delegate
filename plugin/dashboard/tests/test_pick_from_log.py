"""Discover picking agents straight from the blocks (mac/agent_ideas.py), and what it keeps of older days. No paid calls."""
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ["DAY_RECORDER_DATA"] = TMP
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "mac"), str(ROOT / "dashboard" / "memory")]
import agent_ideas as A  # noqa: E402

n = 0


def ok(c, what):
    global n
    n += 1
    print(("ok   " if c else "FAIL ") + what)
    if not c:
        sys.exit(1)


T = Path(TMP)
A.IDEAS_DIR, A.KNOWN_WF = T / "agent-ideas", T / "known_workflows"
A.KEPT_JSON, A.REAL_JSON, A.WEEKS_TXT, A.OUT_JSON, A.KNOWN_OUT = (T / f for f in ("kept.json", "real.json", "weeks.json", "out.json", "outside.json"))
A.IDEAS_DIR.mkdir(); A.KNOWN_WF.mkdir()
D = dt.date.fromisoformat
blocks = {}
A.M.all_days = lambda: [D(d) for d in blocks]
A.review.read_blocks = lambda d: blocks.get(str(d), [])
A.review.finish_days = A.review.tag_day = lambda *a: None


def fill(a, z, k=40):
    d = D(a)
    while d <= D(z):
        blocks[str(d)] = [{"first": int(d.strftime("%m%d")) * 100 + i, "start": f"{8 + i // 6:02d}:{i % 6}0", "explainer": f"did {i}"} for i in range(k)]
        d += dt.timedelta(days=1)


fill("2026-11-10", "2026-12-24")
days, bl = A.recent("2026-12-24")
ok(days == [f"2026-12-{d}" for d in range(18, 25)] and len(bl) == 280, "the last seven recorded days, today included")
blocks["2026-12-24"] = blocks["2026-12-24"][:3]
ok(A.recent("2026-12-24")[0] == [f"2026-12-{d}" for d in range(17, 24)], "a morning with a few blocks waits for the next run")
del blocks["2026-12-20"]
ok(A.recent("2026-12-24")[0][0] == "2026-12-16", "a day with nothing recorded is not one of the seven")
only = blocks.pop("2026-12-24"); saved = dict(blocks); blocks.clear(); blocks["2026-12-24"] = only
ok(A.recent("2026-12-24")[0] == ["2026-12-24"], "a first day is read, however short")
blocks.clear(); blocks.update(saved); fill("2026-12-20", "2026-12-20"); fill("2026-12-24", "2026-12-24")

# the reply's own list becomes a weekly list
days, bl = A.recent("2026-12-24")
LIST = {"list": [{"tag": "W1 #1", "goal": "Settle the\nfee", "days": ["2026-12-19", "2026-11-30"], "blocks": ["b121800", "121901", "b7"], "did": "You asked (19 Dec 11:55)", "stands": "open", "stakes": "£5"},
                 {"tag": "W1 P1", "goal": "You read the news early", "days": [], "blocks": ["b122100"], "did": "Catching up"},
                 {"tag": "W1 #1", "goal": "twice"}, {"tag": "x", "goal": "no tag"}, "junk"],
        "left_out": [{"what": "A test | call", "when": "18 Dec 09:00", "why": "says test"}]}
parts, td, bad = A.list_parts(LIST, days, bl)
ok(td == {"W1 #1": {"2026-12-18", "2026-12-19"}, "W1 P1": {"2026-12-21"}}, "days: the ones given that were read, and its blocks' own")
ok(bad == 1 and "b7" not in parts[0] and "**Evidence:** b121800, b121901" in parts[0], "a made-up block number is counted and left out")
nt = A._notes(parts)["W1 #1"]
ok(nt == {"title": "Settle the fee", "did": "You asked (19 Dec 11:55)", "stands": "open"}, "its notes read back")
ok(A._after_built(A._goal_notes(parts, {"W1 #1"}), "2026-12-19 10:00"), "and the recheck finds work done after a workflow was built")
ok([x["what"] for x in A.left_out(parts)] == ["A test / call"], "what it left out as a test")
ok(A.other_patterns(parts, td, [], [])[0]["pattern"] == "You read the news early", "a pattern no agent uses")
ok(A.left_out(A.list_parts({"list": []}, days, bl)[0]) == [], "nothing left out")

# earlier ideas: details, quiet, carried
CASE = {"type": "Disputes", "key": "who", "ends": "paid", "flow": "handful", "kinds": [{"name": "Fees"}],
        "list": [{"key": "Fee", "what": "surveyor", "kind": "Fees", "status": "open", "waiting_on": "Pat", "owed": "a reply", "since": "2026-11-12"},
                 {"key": "Old", "what": "closed one", "status": "closed"}]}
idea = lambda name, day, **k: dict({"name": name, "summary": f"{name}.", "days": [day], "n_days": 1, "status": "new", "options": [{"do": f"do {name}"}],
                                    "stakes": {"kind": "money", "level": "medium", "why": f"£{len(name)}"}, "covers": [{"tags": ["W1 #1"], "asked": [], "evidence": f"saw {name}"}],
                                    "saved": {day: 5}, "minutes": {day: 9}, "topics": []}, **k)
OLD = [idea("Disputes", "2026-11-12", shape="case", case=CASE), idea("Trips", "2026-11-12"), idea("Wind-downs", "2026-12-09"),
       idea("News", "2026-12-20"), idea("Finished", "2026-12-10"), idea("Forgotten", "2026-12-08")]
A.OUT_JSON.write_text(json.dumps({"agents": OLD}))
A.WEEKS_TXT.write_text(json.dumps({"parts": ["=== WEEK 1: 2026-12-07 to 2026-12-13 ===\n\n# PART 1. GOALS\n\n## [W1 #1] Old goal\n- **What they did:** old work\n- **Where it stands:** waiting\n"]}))
kn = A.known_list(); by = {i["name"]: i for i in kn["ideas"]}
ok({k: bool(v["quiet"]) for k, v in by.items()} == {"Disputes": False, "Trips": True, "Wind-downs": False, "News": False, "Finished": False, "Forgotten": False},
   "quiet: no work for four weeks, unless a case is open")
keep = {d: blocks.pop(d) for d in list(blocks) if "2026-11-13" <= d <= "2026-12-23"}
ok(not any(i["quiet"] for i in A.known_list()["ideas"]), "a long stretch with nothing recorded makes nothing quiet")
blocks.update(keep)
(A.IDEAS_DIR / "trips").mkdir(); (A.IDEAS_DIR / "trips" / "agent.json").write_text(json.dumps({"name": "Trips", "idea": OLD[1]}))
(A.IDEAS_DIR / "trips" / "deep_dive.json").write_text("{}")
os.utime(A.IDEAS_DIR / "trips" / "deep_dive.json", (dt.datetime(2026, 12, 15).timestamp(),) * 2)
ok(not next(i for i in A.known_list()["ideas"] if i["name"] == "Trips")["quiet"], "a deep dive counts as work on it")
os.utime(A.IDEAS_DIR / "trips" / "deep_dive.json", (dt.datetime(2026, 11, 12).timestamp(),) * 2)
kn = A.known_list(); txt = A.known_text(kn, details=True); plain = A.known_text(kn)
ok("open case: Fee: surveyor (Fees); waits on Pat for a reply; since 2026-11-12; last news 2026-11-12" in txt and "closed one" not in txt, "an open case goes in with who owes what")
ok("at stake (money, medium): £10" in txt and "last worked on: 2026-12-09" in txt, "so do the stakes and the last day")
ok(txt.index("- Trips") > txt.index("GONE QUIET") and "GONE QUIET" not in plain and "at stake" not in plain, "quiet ones are apart; the older way in is unchanged")
p = A.log_prompt(days, bl, kn)
ok("last 7 recorded days (2026-12-18 to 2026-12-24)" in p and "{n}" not in p and p.index("WHAT ALREADY EXISTS:\n") < p.index("ACTIVITY LOG, ") < p.index("That is the end of the log"), "the message: instructions, what exists, the log, a reminder")

# a whole run
SENT = []
AG = lambda name, **k: dict({"name": name, "status": "same", "same_as": name, "options": [{"do": "x"}], "covers": [], "stakes": {}, "summary": "s"}, **k)
OUT = dict(LIST, agents=[AG("News", days=["2026-12-20"]), AG("News", covers=[{"tags": ["W1 P1"], "asked": [], "evidence": "e"}]), AG("Wind-downs", options=[]), AG("Disputes", shape="case", case={}),
                         AG("Fees", status="new", same_as="", covers=[{"tags": ["W1 #1"]}])],
           dropped=[{"name": "Finished", "why": "it is done"}, {"name": "Forgotten", "why": ""}],
           coverage=[{"goal": "Settle the fee", "tags": ["W1 #1"], "agent": "Fees", "why": ""}, {"goal": "News", "tags": ["W1 P1"], "agent": "News", "why": ""}], outside=[])
reply = json.dumps(OUT)


def fake(model, system, text, effort=None, call=None, **k):
    SENT.append((call, text))
    return (reply if call == "pick" else "{}"), 1, 1, 1.0


A.claude = fake
real_dt = A.dt.date


class Day(real_dt):
    @classmethod
    def today(cls):
        return real_dt(2026, 12, 24)


def run():
    log = []
    SENT.clear(); A.dt.date = Day
    try:
        A.run(log=log.append)
    finally:
        A.dt.date = real_dt
    return log


log = run(); d = json.loads(A.OUT_JSON.read_text()); got = {a["name"]: a for a in d["agents"]}
ok([c for c, _ in SENT].count("pick") == 1 and not any(c == "goals" for c, _ in SENT), "one call picks the agents; no goals call")
ok(set(got) == {"News", "Wind-downs", "Disputes", "Fees", "Forgotten"}, "dropped with a reason: gone; left out without one: back; quiet: gone, deep dive or not")
ok([a["name"] for a in d["agents"]].count("News") == 1 and got["News"]["covers"], "an agent given twice is one, the one with work in it")
ok(got["Forgotten"].get("carried") and got["Forgotten"]["last_seen"] == "2026-12-08", "the one brought back is marked, with its last day")
w = got["Wind-downs"]
ok(w["stakes"]["why"] == "£10" and w["options"] == [{"do": "do Wind-downs"}] and w["days"] == ["2026-12-09"] and w["last_seen"] == "2026-12-09", "no work on it: its stakes, options and days stay")
ok(w["notes"] == [{"title": "Old goal", "did": "old work", "stands": "waiting"}], "and what was seen before")
ok(got["Disputes"]["case"]["list"][0]["key"] == "Fee" and got["Disputes"]["last_seen"] == "2026-11-12", "its open cases too")
ok(got["News"]["days"] == ["2026-12-20", "2026-12-21"] and "notes" not in got["News"] and got["News"]["last_seen"] == "2026-12-21", "work in the log: its days are added")
ok(d["read"] == ["2026-12-18", "2026-12-24"] and d["days"][0] < "2026-12-12" and d["missing"] == [], "seven days read, the time still counted over the weeks")
ok(json.loads(A.WEEKS_TXT.read_text())["tag_days"]["W1 P1"] == ["2026-12-21"], "its list is saved beside them")

log = run(); w = {a["name"]: a for a in json.loads(A.OUT_JSON.read_text())["agents"]}["Wind-downs"]
ok(w["stakes"]["why"] == "£10" and w["notes"][0]["did"] == "old work" and w["last_seen"] == "2026-12-09", "a second run later, they are still there")
before = A.OUT_JSON.read_text(), A.WEEKS_TXT.read_text()
for reply, what in ((json.dumps(dict(OUT, list=[])), "a reply with no list"), (json.dumps(dict(OUT, agents=[])), "a reply with no agents"), ("sorry", "a reply that isn't JSON")):
    try:
        run(); bad = False
    except Exception:
        bad = True
    ok(bad and before == (A.OUT_JSON.read_text(), A.WEEKS_TXT.read_text()), what + " leaves the last run as it was")

import today  # noqa: E402
x = today.with_deep({"agents": [{"name": "Wind-downs", "covers": [], "notes": w["notes"]}]}, T, {"parts": []})["agents"][0]
ok(x["seen"] == w["notes"], "the agent's page still says what was seen")
print(f"{n} checks passed")
