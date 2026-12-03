"""Find threads in a simulated day, blind, then mark the result against the answer key.

The finder only sees events.db (what the recorder would have captured). It never
sees the answer key. The marking step compares its threads with the truth by time
overlap (no LLM), then lays out goals and reasons side by side for reading.

  python sim/threads.py --name cs-test
  python sim/threads.py --name cs-test --mark-only     # re-mark without calling the finder
"""
import argparse
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from simulate import OUT_ROOT, COST, write  # noqa: E402

FINDER = """You read a screen-capture log of one person's working day on their Mac. Each line is
a moment: time, app, window title, then the text on screen (long numbers and emails
are masked as [num] and [email]).

Group the day into THREADS: one thread is one piece of work with its own goal that
the person keeps coming back to (a customer case, an email chain, a project, a report,
a chore). A thread may have several visits spread across the day. Leave short
unrelated glances out.

For each thread work out:
- what the person is trying to achieve (the goal, in plain words) and the steps
  toward it, marking each step done / now / next as of the end of the day
- the decisions they made, and WHY. For every why, say how you know:
  "known" = the reason is on screen (a policy, a message, a rule they quoted)
  "guess" = you are inferring it from the pattern
  "unknown" = you can't tell; then write the one short question you would ask them
- whether the data would let someone handle the next case like this without asking

Return JSON only:
{"threads": [{"title": "", "kind": "support case | email chain | project | report | chore | meeting | other",
  "who": [""], "ref": "case/ticket number if visible",
  "visits": [["HH:MM", "HH:MM"]],
  "status": "short, e.g. waiting on customer, refund approved, escalated",
  "intent": {"goal": "", "steps": [["label", "done|now|next"]]},
  "decisions": [{"what": "", "why": "", "basis": "known|guess|unknown", "question": ""}],
  "repeatable": "yes | partly | no, and what's missing"}],
 "unassigned_minutes": 0}"""


def timeline(db_path, day):
    con = sqlite3.connect(db_path)
    d0 = dt.datetime.combine(day, dt.time()).timestamp()
    out = []
    for ts, kind, app, title, trigger, layout in con.execute(
            "select ts, kind, app, title, trigger, layout from events where ts>=? and ts<? and kind in ('capture','idle_start','idle_end') order by ts",
            (d0, d0 + 86400)):
        t = dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S")
        if kind != "capture":
            out.append(f"{t} [{kind.replace('_', ' ')}]")
            continue
        text = " / ".join(ln.strip() for ln in (json.loads(layout)[0]["text"] or "").splitlines() if ln.strip())
        out.append(f"{t} {app} | {title} | ({trigger}) {text[:500]}")
    return "\n".join(out)


def days_of(root):
    return sorted(dt.date.fromisoformat(p.name.split(".")[0]) for p in (root / "answer_key").glob("*.plan.json"))


def mins(hhmm):
    h, m = hhmm.split(":")[:2]
    return int(h) * 60 + int(m)


def minute_set(spans):
    s = set()
    for a, b in spans:
        s.update(range(mins(a), max(mins(a) + 1, mins(b))))
    return s


def mark(root, day, found):
    world = json.loads((root / "answer_key" / "world.json").read_text())
    plan = json.loads((root / "answer_key" / f"{day}.plan.json").read_text())
    work = {w["id"]: w for w in world["work"]}
    truth = {}
    for s in plan["segments"]:
        if s.get("work") and not s.get("away"):
            truth.setdefault(s["work"], []).append((s["start"], s["end"]))
    tm = {k: minute_set(v) for k, v in truth.items()}
    fm = [minute_set(t.get("visits") or []) for t in found]

    rows, used = [], set()
    for wid, ms in sorted(tm.items(), key=lambda kv: -len(kv[1])):
        best, score = None, 0
        for i, f in enumerate(fm):
            ov = len(ms & f)
            if ov and ov / len(ms | f) > score:
                best, score = i, ov / len(ms | f)
        if best is not None and score >= 0.2:
            used.add(best)
        rows.append((wid, ms, best if score >= 0.2 else None, score))

    found_ok = len([r for r in rows if r[2] is not None])
    lines = [f"## {day}", "",
             f"**{found_ok} of {len(rows)} real pieces of work found** · "
             f"{len(found)} threads proposed · {len(found) - len(used)} with no real match", "",
             "| Real work | Minutes | Found as | Overlap |", "|---|---|---|---|"]
    for wid, ms, best, score in rows:
        name = found[best]["title"] if best is not None else "—  missed"
        lines.append(f"| {work[wid]['title']} | {len(ms)} | {name} | {score:.0%} |")
    extra = [found[i]["title"] for i in range(len(found)) if i not in used]
    if extra:
        lines += ["", "Proposed but not real (or merged/split wrong): " + "; ".join(extra)]

    basis = {"known": 0, "guess": 0, "unknown": 0}
    for t in found:
        for d in t.get("decisions") or []:
            basis[d.get("basis", "guess")] = basis.get(d.get("basis", "guess"), 0) + 1
    lines += ["", f"Reasons given: {basis['known']} known · {basis['guess']} guessed · {basis['unknown']} unknown (asked)", ""]

    for wid, ms, best, score in rows:
        if best is None:
            continue
        w, f = work[wid], found[best]
        lines += [f"### {w['title']}",
                  f"- **Really wanted:** {w.get('what_they_want', '')}",
                  f"- **Finder thinks:** {f.get('intent', {}).get('goal', '')} — "
                  + " → ".join(f"{s[0]} ({s[1]})" for s in f.get('intent', {}).get('steps', [])),
                  f"- **Real why:** {w.get('why', '')}"]
        for d in f.get("decisions") or []:
            q = f" — asks: *{d['question']}*" if d.get("question") else ""
            lines.append(f"- **Finder's why [{d.get('basis')}]:** {d.get('what')}: {d.get('why')}{q}")
        lines += [f"- **Repeatable?** {f.get('repeatable', '')}", ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="cs-test")
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--mark-only", action="store_true")
    a = ap.parse_args()
    root = OUT_ROOT / a.name
    out = root / "found"
    out.mkdir(exist_ok=True)
    report = [f"# Threads found blind · {a.name}", ""]
    for day in days_of(root):
        p = out / f"{day}.threads.json"
        if not a.mark_only or not p.exists():
            tl = timeline(root / "data" / "events.db", day)
            print(f"{day} · {len(tl.splitlines())} lines (~{len(tl) // 4:,} tokens) · finding with {a.model}…", flush=True)
            found = write("LOG:\n" + tl, a.model, system=FINDER)
            p.write_text(json.dumps(found, indent=1, ensure_ascii=False))
        found = json.loads(p.read_text())["threads"]
        report.append(mark(root, day, found))
    (root / "report.md").write_text("\n".join(report))
    print("\n".join(report))
    print(f"\n{COST['calls']} finder calls · ${COST['usd']:.2f} · report → {root / 'report.md'}")


if __name__ == "__main__":
    main()
