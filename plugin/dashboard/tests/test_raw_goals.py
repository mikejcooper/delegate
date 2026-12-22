"""The Raw page's goals (raw_view.goals): Discover's weekly text read into goals, patterns and what it left out, each
linked to the right blocks. Made-up data in a temporary folder.   python test_raw_goals.py"""
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TMP = tempfile.mkdtemp(prefix="dl-raw-")
os.environ["DAY_RECORDER_DATA"] = TMP
sys.path[:0] = [str(HERE.parent / "memory"), str(HERE.parents[1] / "mac")]
import memory_build as M  # noqa: E402
import raw_view as R  # noqa: E402

fails = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


assert str(M.DATA_DIR) == TMP or os.path.realpath(M.DATA_DIR) == os.path.realpath(TMP), M.DATA_DIR
row = lambda a, z, first, last, title: "\t".join([a, z, "", "", title + ".", f"#{first}-#{last}", "", title, "", "", "", "", "", ""])
for day, rows in {"2026-12-14": [row("16:09", "16:13", 100, 110, "Marcus cash refusal"), row("16:13", "16:14", 111, 115, "Job posting")],
                  "2026-12-15": [row("09:00", "09:30", 200, 240, "Lamb recipes")]}.items():
    (M.DAYS_DATA / day).mkdir(parents=True, exist_ok=True)
    (M.DAYS_DATA / day / "blocks.tsv").write_text("# Time blocks\n" + "\n".join(rows) + "\n")
part = """=== WEEK 1: 2026-12-13 to 2026-12-19 ===

# PART 1. GOALS

## [W1 #1] Settle the cash gap with Marcus
- **What they did:** On 14 Dec 16:13 you declined to add cash.

## [W1 #2] Find lamb meals
- **What they did:** You searched (15 Dec 09:10) and again on 20 Dec 09:10.

# PART 2. PATTERNS ACROSS DAYS

[W1 P1] **Pattern:** You check job postings.
- **Evidence:** b113, b999

# PART 3. LEFT OUT

- **Left out:** A test run | 14 Dec 10:00 | made up
"""
(M.DATA_DIR / "agent_ideas_weeks.json").write_text(json.dumps({"parts": [part], "tag_days": {"W1 #1": ["2026-12-14"]}}))
w = R.goals()["weeks"][0]
got = {i["tag"]: i for i in w["items"]}
ok(list(got) == ["W1 #1", "W1 #2", "W1 P1"] and got["W1 P1"]["kind"] == "pattern", "1 goals and patterns are read, in order")
ok([b["first"] for b in got["W1 #1"]["blocks"]] == [100], "2 of two blocks at 16:13, the one the goal is about")
ok([b["first"] for b in got["W1 #2"]["blocks"]] == [200], "3 a time finds its block; a day outside the week is left alone")
ok([b["first"] for b in got["W1 P1"]["blocks"]] == [111], "4 a capture inside a block finds it; an unknown one is left out")
ok(w["left_out"] == ["A test run | 14 Dec 10:00 | made up"], "5 what was left out")
ok(R.agents()["agents"] == [] and R.summary("2026-12-14") == {}, "6 no Discover run and no summary yet: empty, no error")
print("all passed" if not fails else f"{len(fails)} failed")
sys.exit(bool(fails))
