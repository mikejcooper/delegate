"""Write simulated days straight into real memory, from the steps layer up.

The writer plays the part of the step notes (what Haiku writes from captures): it only
describes what a camera would have seen. Everything above steps is made by the real
pipeline (live review → blocks.tsv, day digest, day views), so the app shows the day
like any other. Each day is marked with SIMULATED.json; labels the run adds are recorded
so --remove takes everything out again.

  python sim/to_memory.py --name cs-week --from 2026-11-23 --to 2026-11-16 --days 1
  python sim/to_memory.py --remove cs-week
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
from pathlib import Path

os.environ.setdefault("DAY_RECORDER_DATA", str(Path.home() / ".day-recorder" / "data"))
APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).parent))

import memory_build as M  # noqa: E402
import review  # noqa: E402
from simulate import OUT_ROOT, COST, write  # noqa: E402

MARK = "SIMULATED.json"

STEPS_WRITER = """You write the step notes an automatic note-taker made of one person's computer work, from
their screen, for one hour of their day. You are given the true story; write the notes as the
note-taker would have, matching these REAL characteristics exactly:

- One line per step. A step is usually ONE MINUTE or less (about 80% of steps), sometimes 2-5
  minutes, rarely longer. An hour of active work is 30-45 steps.
- Times: "HH:MM" for a step within one minute, "HH:MM–HH:MM" otherwise. Now and then two
  steps overlap or repeat almost the same action (notes made from overlapping batches).
- Several pieces of work interleave minute by minute: they reply to one email, glance at
  Slack about another thing, go back to the doc, check a sheet for a third thing. Often in
  the SAME app (one Outlook, one Slack, one Chrome) for different pieces of work.
- App as the note-taker writes it, inconsistently: "Microsoft Outlook", "Outlook",
  "Google Chrome (Google Docs)", "Chrome: Google Sheets", "Slack", "zoom.us", "Asana (Chrome)".
- what: one sentence, concrete, the way it looked on screen: people's names, client and
  company names, email subject lines and document titles in "double quotes", short quotes
  of what they typed. Almost never ID numbers. Not every line names the client: many say
  only "Replied to Sarah", "Scrolled the deck", "Checked the budget tab".
- why: a short GUESSED purpose, the way a note-taker infers it (fill it for ~90% of steps;
  sometimes slightly wrong or vague).
- area: one of the person's areas, given below.
- label: the id of the piece of work in the true story this step belongs to ("w3"), or
  "-" for unrelated glances and personal moments. The label is hidden from everyone else.
- Time away from the computer leaves a gap with no steps.
- Dates in the story are {shift} days off: write every date as if today were {date}.

Format, one step per line, nothing else:
HH:MM[–HH:MM] | app | what | why | area | label"""


def chunk_lines(lines, minutes=60):
    out, cur, start = [], [], None
    for ln in lines:
        t = ln[0].split("–")[0]
        mins = int(t[:2]) * 60 + int(t[3:5])
        if start is None:
            start = mins
        if mins - start >= minutes and cur:
            out.append(cur)
            cur, start = [], mins
        cur.append(ln)
    if cur:
        out.append(cur)
    return out


def parse_steps(text, first_id):
    """→ (steps rows for steps.tsv, hidden labels in the same order)."""
    steps, labels, cid = [], [], first_id
    for raw in text.splitlines():
        parts = [p.strip() for p in raw.split("|")]
        if len(parts) < 3 or not parts[0][:2].isdigit():
            continue
        parts += [""] * (6 - len(parts))
        t, app, what, why, area, label = parts[:6]
        t = t.replace("-", "–")
        steps.append((t, app, what, "" if why in ("—", "-") else why, area, "", f"{cid}-{cid + 2}"))
        labels.append(label if re.fullmatch(r"w\d+", label or "") else "-")
        cid += 3
    return steps, labels


def read_steps(day):
    out = []
    for line in (M.day_dir(day) / "steps.tsv").read_text().splitlines():
        f = line.split("\t")
        if len(f) >= 3:
            out.append(tuple((f + [""] * 7)[:7]))
    return out


def sim_areas(world):
    return world.get("areas") or sorted({(w.get("kind") or "Other").split("/")[0].strip().capitalize() for w in world["work"]})


def sim_steps(day, model="sonnet"):
    """(Re)write a simulated day's steps.tsv from its answer key, one hour per writer call, all at once.
    The hidden label of each step goes to answer_key/<day>.labels.tsv (same order). Returns (steps, cost)."""
    import concurrent.futures as cf
    mp = M.day_dir(day) / MARK
    mk = json.loads(mp.read_text())
    key = Path(mk["answer_key"])
    world = json.loads((key / "world.json").read_text())
    plan = json.loads((key / f"{mk['source_day']}.plan.json").read_text())
    shift = (day - dt.date.fromisoformat(mk["source_day"])).days
    areas = sim_areas(world)
    mk["areas"] = areas
    mp.write_text(json.dumps(mk, indent=1))
    hm = lambda x: int(x[:2]) * 60 + int(x[3:5])
    hours = sorted({h for sg in plan["segments"] if not sg.get("away") for h in range(hm(sg["start"]) // 60, (hm(sg["end"]) - 1) // 60 + 1)})
    head = (f"THE PERSON:\n{json.dumps(world['person'])}\n\nTHEIR AREAS: {', '.join(areas)}\n\nPEOPLE AND ACCOUNTS:\n"
            f"{json.dumps({k: world.get(k) for k in ('people', 'accounts')}, ensure_ascii=False)}\n\n"
            f"WORK (true story):\n{json.dumps([{k: w.get(k) for k in ('id', 'title', 'kind', 'who', 'facts', 'how_it_goes')} for w in world['work']], ensure_ascii=False)}\n\n")
    def hour(h):
        segs = [sg for sg in plan["segments"] if hm(sg["start"]) < (h + 1) * 60 and hm(sg["end"]) > h * 60]
        return write(head + f"THE DAY ({day}). Write ONLY the steps from {h:02d}:00 to {h:02d}:59. Timetable around it:\n"
                     + json.dumps(segs, ensure_ascii=False), model,
                     system=STEPS_WRITER.format(shift=shift, date=day.isoformat()), raw=True)
    before = COST["usd"]
    with cf.ThreadPoolExecutor(len(hours) or 1) as pool:
        texts = list(pool.map(hour, hours))
    steps, labels = parse_steps("\n".join(texts), 1)
    order = sorted(range(len(steps)), key=lambda k: steps[k][0])
    steps, labels = [steps[k] for k in order], [labels[k] for k in order]
    (M.day_dir(day) / "steps.tsv").write_text("".join("\t".join(s) + "\n" for s in steps))
    (key / f"{mk['source_day']}.labels.tsv").write_text("".join(f"{s[0]}\t{l}\n" for s, l in zip(steps, labels)))
    return len(steps), COST["usd"] - before


def run(a):
    root = OUT_ROOT / a.name
    world = json.loads((root / "answer_key" / "world.json").read_text())
    src0, dst0 = dt.date.fromisoformat(a.src), dt.date.fromisoformat(a.to)
    shift = (dst0 - src0).days
    plans = sorted((root / "answer_key").glob("*.plan.json"))
    types_before = {k: {t["name"] for t in M.load_types()[k]} for k in ("areas", "activities")}
    todo = []
    for p in plans:
        src = dt.date.fromisoformat(p.name.split(".")[0])
        if src < src0 or len(todo) >= a.days:
            continue
        day = src + dt.timedelta(days=shift)
        ddir = M.day_dir(day)
        if ddir.exists() and not (ddir / MARK).exists():
            sys.exit(f"{day} already has real memory — not touching it")
        if ddir.exists():
            shutil.rmtree(ddir)
        ddir.mkdir(parents=True)
        (ddir / MARK).write_text(json.dumps({"simulated": True, "sim": a.name, "source_day": str(src),
                                             "person": world["person"], "answer_key": str(root / "answer_key")}, indent=1))
        todo.append(day)

    # 1 · steps for every day at once
    print(f"steps · {len(todo)} day(s) at once · {a.model}…", flush=True)
    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(len(todo) or 1) as pool:
        for day, (n, _) in zip(todo, pool.map(lambda d: sim_steps(d, a.model), todo)):
            print(f"  {day} · {n} steps", flush=True)
    print(f"  ${COST['usd']:.2f} so far", flush=True)

    # 2-4 · threads (in date order, so threads carry over), digest, day views
    import workthreads
    done = 0
    for day in todo:
        cost = workthreads.run_day(day, log=lambda m: print("  " + m, flush=True))
        cost += review.day_digest(day, log=lambda m: print("  " + m, flush=True), force=True)
        COST["usd"] += cost
        M.write_day_views(day)
        idx = M.day_dir(day) / "INDEX.md"
        idx.write_text(f"> SIMULATED DAY ({a.name}): made-up data for testing, not this person's real work. See {MARK}.\n\n"
                       + idx.read_text())
        done += 1
    M.write_week_and_root(M.MEMORY_DIR)

    types_after = M.load_types()
    added = {k: sorted({t["name"] for t in types_after[k]} - types_before[k]) for k in ("areas", "activities")}
    reg = root / "in_memory.json"
    prev = json.loads(reg.read_text()) if reg.exists() else {"days": [], "labels": {"areas": [], "activities": []}}
    prev["days"] = sorted(set(prev["days"]) | {str(dt.date.fromisoformat(p.name.split('.')[0]) + dt.timedelta(days=shift))
                                                 for p in plans if dt.date.fromisoformat(p.name.split('.')[0]) >= src0}
                          & {d.name for d in (M.MEMORY_DIR / "timeline").glob("*/????-??-??") if (d / MARK).exists()})
    for k in added:
        prev["labels"][k] = sorted(set(prev["labels"][k]) | set(added[k]))
    reg.write_text(json.dumps(prev, indent=1))
    print(f"\nlabels added: {added}\n{done} day(s) in memory · total ${COST['usd']:.2f}")


def remove(name):
    root = OUT_ROOT / name
    reg = root / "in_memory.json"
    info = json.loads(reg.read_text()) if reg.exists() else {"labels": {"areas": [], "activities": []}}
    import workthreads
    print(f"removed {workthreads.remove_sim(name)} simulated thread(s)")
    gone = 0
    for d in (M.MEMORY_DIR / "timeline").glob("*/????-??-??"):
        mk = d / MARK
        info_day = json.loads(mk.read_text()) if mk.exists() else {}
        if info_day.get("sim") == name:
            info["labels"]["areas"] = sorted(set(info["labels"].get("areas", [])) | set(info_day.get("labels", [])))
            for iid in info_day.get("registry_items", []):     # items the evening review found on this made-up day
                review.remove_item(iid)
            shutil.rmtree(d)
            gone += 1
    for w in (M.MEMORY_DIR / "timeline").glob("*-W*"):
        if w.is_dir() and not any(w.glob("????-??-??")):
            shutil.rmtree(w)
    types = M.load_types()
    for k in ("areas", "activities"):
        types[k] = [t for t in types[k] if t["name"] not in set(info["labels"].get(k, []))]
    M.save_types(types)
    M.write_week_and_root(M.MEMORY_DIR)
    reg.unlink(missing_ok=True)
    print(f"removed {gone} simulated day(s) and labels {info['labels']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="cs-week")
    ap.add_argument("--from", dest="src", default="2026-11-23", help="first answer-key day to use")
    ap.add_argument("--to", default="2026-11-16", help="memory date for that first day")
    ap.add_argument("--days", type=int, default=1)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--remove", metavar="NAME")
    a = ap.parse_args()
    remove(a.remove) if a.remove else run(a)
