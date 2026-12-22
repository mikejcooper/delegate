"""Discover's weeks (mac/agent_ideas.py): Monday to Sunday, a finished one read once and its goals kept. No paid calls."""
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["DAY_RECORDER_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mac"))
import agent_ideas as A  # noqa: E402

A.GOALS_STEP = True   # the way in that writes goals first: off since 22 Dec 2026, kept so it can be put back

n = 0


def ok(c, what):
    global n
    n += 1
    print(("ok   " if c else "FAIL ") + what)
    if not c:
        sys.exit(1)


T = Path(tempfile.mkdtemp())
A.KEPT_JSON, A.REAL_JSON, A.WEEKS_TXT, A.OUT_JSON = T / "kept.json", T / "real.json", T / "weeks.json", T / "out.json"
D = lambda s: dt.date.fromisoformat(s)
blocks = {}
A.M.all_days = lambda: [D(d) for d in blocks]
A.review.read_blocks = lambda d: blocks[str(d)]
A.review.finish_days = A.review.tag_day = lambda *a: None


def fill(a, z, k=40):
    d = D(a)
    while d <= D(z):
        blocks[str(d)] = [{"first": int(d.strftime("%m%d")) * 100 + i, "start": f"{8 + i // 6:02d}:{i % 6}0", "explainer": f"did {i}"} for i in range(k)]
        d += dt.timedelta(days=1)


span = lambda day: [(w[0][0][5:], w[0][-1][5:]) for w in A.weeks(D(day))]
fill("2026-11-23", "2026-12-24")
ok(span("2026-12-24") == [("12-07", "12-13"), ("12-14", "12-20"), ("12-21", "12-24")], "Thursday: two finished weeks and this one so far")
fill("2026-12-28", "2026-12-28", 3)
ok(span("2026-12-27")[-1] == ("12-21", "12-24"), "Sunday: this week is the last list")
ok(span("2026-12-28")[-1] == ("12-21", "12-24"), "Monday morning with a few blocks: the finished weeks only")
fill("2026-12-28", "2026-12-28", 40)
ok(span("2026-12-28")[-1] == ("12-28", "12-28"), "Monday with a day's work: read too")
del blocks["2026-12-28"]
only = dict(blocks)
blocks.clear(); fill("2026-12-28", "2026-12-28", 3)
ok(span("2026-12-28") == [("12-28", "12-28")], "a first day with nothing before it is still read")
blocks.clear(); blocks.update(only)
ok(all(sum(len(x[0]) for x in A.weeks(D(f"2026-12-{d}"))) >= 14 for d in range(14, 25)), "never fewer than 14 recorded days")

sent = []
REPLY = "# PART 1. GOALS\n\n## 1. A goal\n- **Goal:** x\n- **Days:** 14, 15 Dec\n"


def fake(model, system, text, effort=None, call=None, **k):
    sent.append(text.split("DAYS COVERED: ")[1].split("\n")[0])
    return reply, 1, 1, 1.0


reply, A.claude = REPLY, fake
today = D("2026-12-24")
go = lambda m="m": (sent.clear(), [A.read_week(*w, m, today) for w in A.weeks(today)])[1]
r = go()
ok(len(sent) == 3 and not any(x[2] for x in r), "first run: every week is read")
r = go()
ok(len(sent) == 1 and "12-21" in sent[0] and [x[2] for x in r] == [True, True, False], "next run: only this week is read")
ok([x[1] for x in r] == [0.0, 0.0, 1.0] and r[0][0] == REPLY, "a kept week costs nothing and its goals are the same text")
blocks["2026-12-15"][0]["explainer"] = "changed"
go(); ok(len(sent) == 2 and any("12-14" in s for s in sent), "a finished week whose blocks changed is read again")
A.REAL_JSON.write_text(json.dumps([{"what": "Test calls", "when": "16 Dec 09:02–09:39"}]))
go(); ok(len(sent) == 2 and any("12-14" in s for s in sent), "marked real: only the week it happened in is read again")
A.REAL_JSON.write_text(json.dumps([{"what": "Test calls", "when": "16 Dec 09:02"}, {"what": "Other", "when": ""}]))
go(); ok(len(sent) == 3, "marked real with no day: every week is read again")
go("other"); ok(len(sent) == 3, "another model: read again")
A.KEPT_JSON.write_text("{broken"); go(); ok(len(sent) == 3, "a broken file is read past, and written again")
go(); ok(len(sent) == 1, "and used again after")
A.KEPT_JSON.unlink(); reply = "Sorry, I can't."
go(); go(); ok(len(sent) == 3, "a reply with no goals is not kept")
reply = REPLY
go(); A.WEEK_PROMPT += " "; go(); ok(len(sent) == 3, "changed instructions: read again")

# a whole run: the kept lists reach the pick step, numbered by week, and a failure there doesn't lose what was read
A.KEPT_JSON.unlink(); got = {}
A.build = lambda model, known, parts, tag_days, cost, t0, log: got.update(known=known, parts=parts, tags=tag_days, cost=cost)
real_dt = A.dt.date


class Day(real_dt):
    @classmethod
    def today(cls):
        return real_dt(2026, 12, 24)


A.dt.date = Day
try:
    log = []
    sent.clear(); A.run(log=log.append); first = dict(got)
    sent.clear(); A.run(log=log.append)
finally:
    A.dt.date = real_dt
ok(first["cost"] == 3.0 and got["cost"] == 1.0 and len(sent) == 1, "a second run pays for one week, not three")
ok(first["parts"] == got["parts"] and [p[:10] for p in got["parts"]] == ["=== WEEK 1", "=== WEEK 2", "=== WEEK 3"], "and hands the pick step the same lists")
ok(sum("kept from an earlier run" in x for x in log) == 2, "the log says which weeks were kept")
print(f"{n} checks passed")
