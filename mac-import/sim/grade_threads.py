"""Mark the thread pass on a simulated day, step by step, against the hidden labels.

  python sim/grade_threads.py 2026-11-16

For every real piece of work: which thread(s) its steps went to (split = spread over several).
For every thread found: which piece(s) of work it holds (mixed = several pieces in one).
"""
import collections
import datetime as dt
import json
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
import memory_build as M  # noqa: E402
import workthreads as W  # noqa: E402


def grade(day):
    ddir = M.day_dir(day)
    mk = json.loads((ddir / "SIMULATED.json").read_text())
    key = Path(mk["answer_key"])
    world = json.loads((key / "world.json").read_text())
    title = {w["id"]: w["title"] for w in world["work"]}
    labels = [l.split("\t")[1] for l in (key / f"{mk['source_day']}.labels.tsv").read_text().splitlines()]
    found = [l.split("\t")[2] if len(l.split("\t")) > 2 else "" for l in (ddir / "step_threads.tsv").read_text().splitlines()]
    threads = W.load_all()
    name = lambda tid: threads[tid]["title"] if tid in threads else "— none"
    assert len(labels) == len(found), f"{len(labels)} labels vs {len(found)} assignments"

    pairs = [(l, f) for l, f in zip(labels, found) if l != "-"]
    by_truth = collections.defaultdict(collections.Counter)
    by_found = collections.defaultdict(collections.Counter)
    for l, f in pairs:
        by_truth[l][f or ""] += 1
        if f:
            by_found[f][l] += 1
    n = len(pairs)
    together = sum(c.most_common(1)[0][1] for c in by_truth.values())       # each piece's biggest share
    pure = sum(c.most_common(1)[0][1] for c in by_found.values())           # each thread's biggest piece
    print(f"# {day} · {len(labels)} steps, {n} belong to a real piece of work · {len(by_truth)} pieces · {len(by_found)} threads found\n")
    print(f"Kept together: {together / n:.0%}   (a piece's steps in its main thread)")
    print(f"Pure:          {pure / max(1, sum(sum(c.values()) for c in by_found.values())):.0%}   (a thread's steps from its main piece)")
    print(f"Unthreaded:    {sum(1 for _, f in pairs if not f) / n:.0%}\n")
    print("REAL WORK → THREADS")
    for wid, c in sorted(by_truth.items(), key=lambda kv: -sum(kv[1].values())):
        tot = sum(c.values())
        parts = ", ".join(f"{name(f)} {k}" for f, k in c.most_common(4))
        print(f"  {'SPLIT ' if len([k for k in c.values() if k / tot >= .2]) > 1 else '      '}{title.get(wid, wid)[:48]:48s} {tot:3d} → {parts}")
    print("\nTHREADS → REAL WORK")
    for f, c in sorted(by_found.items(), key=lambda kv: -sum(kv[1].values())):
        tot = sum(c.values())
        parts = ", ".join(f"{title.get(w, w)[:30]} {k}" for w, k in c.most_common(3))
        print(f"  {'MIXED ' if len([k for k in c.values() if k / tot >= .2]) > 1 else '      '}{name(f)[:48]:48s} {tot:3d} ← {parts}")


if __name__ == "__main__":
    grade(dt.date.fromisoformat(sys.argv[1]))
