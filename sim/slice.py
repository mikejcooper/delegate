"""The light test: one made-up 15-minute segment → threads → grade. About $0.05.

One Sonnet call invents what's going on (a few pieces of work, hidden) and writes 15 minutes of
step notes shaped like real ones, each with a hidden label. The segment goes into memory as a
simulated day, the real thread pass runs on it, and the result is marked step by step.

  python sim/slice.py --day 2026-11-16 --start 10:00
  python sim/to_memory.py --remove slice          # take it out again
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("DAY_RECORDER_DATA", str(Path.home() / ".day-recorder" / "data"))
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import memory_build as M  # noqa: E402
import workthreads as W  # noqa: E402
from simulate import OUT_ROOT, COST, write  # noqa: E402
from to_memory import MARK, parse_steps  # noqa: E402

WRITER = """You write test data: the step notes an automatic note-taker made of 15 minutes of one
person's computer work. Everything is invented (people, companies); real software names are fine.

First invent what's going on, then write the notes. Output exactly this, nothing else:

AREAS: 3-5 broad areas of their work, comma-separated
WORK:
w1 | short title | people / organisations involved | what is going on and what they want
(4-6 pieces of work in flight; at least two involve the SAME contact person; one is a routine
or chore; nothing has a ticket number)
STEPS:
HH:MM[–HH:MM] | app | what | why | area | label

Rules for STEPS, matching real notes:
- 30-45 steps covering {start}–{end}. ~80% are one minute or less ("HH:MM"), some 2-5 minutes.
  Now and then two steps overlap or repeat almost the same action.
- 3-4 pieces of work interleave minute by minute, often in the SAME app (one Outlook, one Slack,
  one Chrome) for different pieces.
- app written inconsistently: "Microsoft Outlook", "Outlook", "Google Chrome (Google Docs)",
  "Chrome: Google Sheets", "Slack", "zoom.us".
- what: one concrete sentence as it looked on screen: names, companies, email subjects and
  document titles in "double quotes", short quotes of typed text. No ID numbers. Many lines
  don't name the client ("Replied to Sarah", "Scrolled the deck", "Checked the budget tab").
- why: a short guessed purpose (~90% of steps; sometimes vague or slightly wrong).
- area: one of AREAS.
- label: the w-id the step belongs to, or "-" for an unrelated glance or personal moment.

The person: {brief}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default="2026-11-16")
    ap.add_argument("--start", default="10:00")
    ap.add_argument("--brief", default=str(HERE / "briefs" / "account_manager.txt"))
    ap.add_argument("--name", default="slice")
    ap.add_argument("--model", default="sonnet")
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.day)
    s0 = int(a.start[:2]) * 60 + int(a.start[3:5])
    end = f"{(s0 + 14) // 60:02d}:{(s0 + 14) % 60:02d}"
    brief = Path(a.brief).read_text() if Path(a.brief).exists() else a.brief

    ddir = M.day_dir(day)
    if ddir.exists() and not (ddir / MARK).exists():
        sys.exit(f"{day} has real memory — pick another day")
    key = OUT_ROOT / a.name / "answer_key"
    key.mkdir(parents=True, exist_ok=True)

    print(f"writing {a.start}–{end} on {day} · {a.model}…", flush=True)
    text = write("Write it now.", a.model, system=WRITER.format(start=a.start, end=end, brief=brief), raw=True)
    areas = [x.strip() for x in (re.search(r"AREAS:\s*(.+)", text) or [None, ""])[1].split(",") if x.strip()]
    work = []
    for m in re.finditer(r"^(w\d+)\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*(.+)$", text.split("STEPS:")[0], re.M):
        work.append({"id": m[1], "title": m[2].strip(), "who": m[3].strip(), "what_happened": m[4].strip()})
    steps, labels = parse_steps(text.split("STEPS:", 1)[-1], 1)
    order = sorted(range(len(steps)), key=lambda k: steps[k][0])
    steps, labels = [steps[k] for k in order], [labels[k] for k in order]

    # answer key outside memory; the segment into memory as a simulated day
    (key / "world.json").write_text(json.dumps({"areas": areas, "work": work}, indent=1, ensure_ascii=False))
    (key / f"{day}.labels.tsv").write_text("".join(f"{s[0]}\t{l}\n" for s, l in zip(steps, labels)))
    (key / f"{day}.raw.txt").write_text(text)
    ddir.mkdir(parents=True, exist_ok=True)
    for f in ("steps.tsv", "step_threads.tsv", "blocks.tsv"):
        (ddir / f).unlink(missing_ok=True)
    (ddir / MARK).write_text(json.dumps({"simulated": True, "sim": a.name, "source_day": str(day), "areas": areas,
                                         "answer_key": str(key)}, indent=1))
    (ddir / "steps.tsv").write_text("".join("\t".join(s) + "\n" for s in steps))
    print(f"  {len(steps)} steps · {len(work)} hidden pieces of work · areas: {', '.join(areas)} · ${COST['usd']:.3f}")
    for w in work:
        print(f"  {w['id']}  {w['title']}  ({w['who']})")

    cost = W.run_day(day, log=lambda m: print("  " + m, flush=True))
    M.write_week_and_root(M.MEMORY_DIR)
    print(f"\ntotal ${COST['usd'] + cost:.3f}\n")
    from grade_threads import grade
    grade(day)


if __name__ == "__main__":
    main()
