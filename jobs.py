"""Pattern agent: reads the look-back agent's PATHS (never blocks or captures) and finds JOBS: the work a person keeps
doing that Claude could take on, as a skill (do it next time) or an agent (keep each case moving).

The model groups the paths into jobs however best fits "one skill or one agent could handle it as a whole" (kinds
are only a hint), lists each job's variations and makes the call. Code gives it the paths with their timings, checks
that every path is in exactly one job, and does the counting.

Writes (judgements, never facts):
  memory/inferred/jobs.md        for agents and people: one section per job, with its paths
  data/inferred_jobs.json        the same, for the /raw page

    python jobs.py [--model opus|sonnet]
"""
import datetime as dt
import json
import re
import statistics
import sys
import threading
import time

import memory_build as M
import review
from workflows import claude

MODEL = "sonnet"
PATHS_JSON = M.DATA_DIR / "inferred_paths.json"
JOBS_JSON = M.DATA_DIR / "inferred_jobs.json"
JOBS_MD = M.MEMORY_DIR / "inferred" / "jobs.md"

PROMPT = """Below are PATHS from one person's recorded work: each is one piece of work, with its title, a kind (a hint at what type of work it is), its links (what happened, step by step) and how it stands.

Find their JOBS: the work they keep doing that Claude could take on. A job is whatever one skill or one agent could handle as a whole, however varied its paths look. Group the paths however best fits that; the kinds are only a hint.

Judge each job by how routine it is: whether its cases follow the same steps and the same decisions each time, or change a lot from one case to the next. That isn't the same as how much time it takes: long work can have no routine at all. Each step says which apps it happened in.

For each job:
- name: what it is, in plain words
- label:
    "routine"            the same steps each time, it clearly recurs, and there is real time to save
    "possible routine"   it looks routine, but there isn't enough evidence yet (e.g. seen once, or weekly work seen once)
    "routine but small"  routine, but so rare and quick that there's little time to save
  Check the time before choosing "routine": add up the minutes of all its paths and divide by the weeks covered. Under about 30 minutes a week in total is "routine but small", however regular and identical the steps are.
    "no routine"         it recurs, but varies a lot from case to case: different steps, different decisions each time
- tracks_over_days: true if each case runs over days waiting on others, so Claude would need to keep track of it, chase and prepare next steps; false if each case is finished in one sitting
- pitch: two or three plain sentences for the person: what sets it off, what Claude would do, and what they would still do ("When a lockout chat comes in, Claude checks who they are, resets MFA and sends the usual reply. You just approve."). Write it for "routine" jobs; empty otherwise.
- why: one or two plain sentences explaining the label, from what the paths show ("the same four steps in all 14 cases; only how identity was checked differed")
- variations: the different ways it went, and what decided each
- same_each_time: the part of the work that is the same in every case, which an agent could take on, in one plain sentence (e.g. "books the room, sends the agenda and files the notes afterwards"); empty if nothing repeats. Write it for every label: a "no routine" job can still have a part that is the same each time.
- varies: the part that changes from case to case and would stay with the person, in one plain sentence; empty if nothing varies

STAGES: sometimes one stage of otherwise varied work is the same every time (for example, the same follow-up steps at the end of cases that are otherwise all different), or the same stage turns up inside several different jobs. Add each such stage as its own job as well: name it after the stage, label it by how routine the stage itself is, set "part_of" to the names of the job(s) it comes from, and list the paths it was seen in. Only do this for a stage that is clearly the same each time; the jobs it comes from stay as they are.

Every path belongs to exactly one job, not counting stage jobs (a stage job lists paths that are also in other jobs).

Reply with ONLY JSON:
{"jobs": [{"name": "", "label": "routine | possible routine | routine but small | no routine", "tracks_over_days": false, "pitch": "", "why": "",
           "variations": [""], "same_each_time": "", "varies": "", "part_of": [], "paths": ["path id", …]}]}"""


def _minutes(path, by_first):
    """Time spent on a path: its blocks' durations (a step link counts 2 minutes). A test case gives "min" itself."""
    if "min" in path:
        return path["min"]
    total = 0.0
    for l in path.get("links", []):
        b = by_first.get((l.get("ids") or [0])[0])
        total += 2 if "step" in str(l.get("evidence", "")) or not b else review.block_minutes(b)
    return round(total)


def describe(paths, by_first):
    return "\n\n".join(
        f"PATH {p['id']}\n  {p.get('title', '')} · kind: {p.get('kind', '')} · bucket: {p.get('bucket', '')} · "
        f"status: {p.get('status', '')} · days: {', '.join(p.get('days', []))} · started {p['links'][0].get('time', '') if p.get('links') else ''} · "
        f"~{_minutes(p, by_first)} min\n"
        + "\n".join(f"  - {l.get('date', '')} {l.get('time', '')} · {l.get('what', '')} · in: {(l.get('where') or '-')[:80]}"
                    for l in p.get("links", []))
        for p in paths)


def decide(paths, by_first=None, model=MODEL, prompt=PROMPT):
    """The judgement alone: paths in, jobs out (nothing written). -> (jobs, cost). Used by run() and evals/jobs."""
    by_first = by_first or {}
    byid = {p["id"]: p for p in paths}
    days = sorted({d for p in paths for d in p.get("days", [])})
    body = f"DAYS COVERED: {len(days)} ({days[0]} to {days[-1]})\n\nPATHS:\n" + describe(paths, by_first)
    text, _, _, cost = claude(model, prompt, body)
    LAST_REPLY.text = text
    r = _answer_json(text, byid)
    jobs, placed = [], set()
    for j in r.get("jobs", []):
        if j.get("part_of"):                                                     # a stage taken out of other work:
            ids = list(dict.fromkeys(i for i in j.get("paths", []) if i in byid))  # it may cite paths a main job has
            if ids:
                jobs.append({**_job(j, [byid[i] for i in ids], by_first), "stage": True})
            continue
        ids = [i for i in j.get("paths", []) if i in byid and i not in placed]     # each path in exactly one main job
        if ids:
            placed.update(ids)
            jobs.append(_job(j, [byid[i] for i in ids], by_first))
    for i, p in byid.items():                                                     # any path left out: its own job
        if i not in placed:
            jobs.append(_job({"name": p.get("title", ""), "label": "possible routine", "why": "left out by the pattern agent",
                              "variations": []}, [p], by_first))
    jobs.sort(key=lambda j: (ORDER.get(j["label"], 9), -j["count"], -j["minutes_total"]))
    return jobs, cost


def _answer_json(text, ids=()):
    """The model's answer: of every JSON object in the reply (it sometimes writes a draft or a note before or after
    its answer), the one with a "jobs" list that places the most of these path ids; the first object otherwise."""
    dec, objs, i = json.JSONDecoder(), [], text.find("{")
    while i != -1:
        try:
            o, end = dec.raw_decode(text, i)
            objs.append(o)
            i = text.find("{", end)
        except ValueError:
            i = text.find("{", i + 1)
    placed = lambda o: len({p for j in o.get("jobs", []) if isinstance(j, dict) for p in j.get("paths", []) if p in ids})
    withjobs = [o for o in objs if isinstance(o, dict) and isinstance(o.get("jobs"), list)]
    if withjobs:
        return max(withjobs, key=placed)
    if objs:
        return objs[0]
    raise ValueError("no JSON object in the reply")


LAST_REPLY = threading.local()                    # this thread's last raw reply, for the test bench to keep on a fail


ORDER = {"routine": 0, "possible routine": 1, "routine but small": 2, "no routine": 3}


def run(model=MODEL, log=lambda *a: print(*a, flush=True)):
    try:
        paths = json.loads(PATHS_JSON.read_text()).get("paths", [])
    except Exception:
        raise SystemExit("no paths yet: run lookback.py first")
    by_first = {b["first"]: b for d in M.all_days() for b in review.read_blocks(d) if b.get("first")}
    days = sorted({d for p in paths for d in p.get("days", [])})
    log(f"jobs from {len(paths)} paths over {len(days)} day(s) ({days[0]} to {days[-1]}) · model {model}")
    t0 = time.time()
    jobs, cost = decide(paths, by_first, model)
    order = ORDER
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    JOBS_JSON.write_text(json.dumps({"found": stamp, "model": model, "days": [days[0], days[-1]], "n_days": len(days),
                                     "cost": round(cost, 4), "jobs": jobs}, indent=1, ensure_ascii=False))
    JOBS_MD.parent.mkdir(parents=True, exist_ok=True)
    JOBS_MD.write_text(
        f"# Jobs · judgements, not facts\nWritten by the pattern agent ({model}) from the paths in paths/ ({stamp}, "
        f"{len(days)} day(s): {days[0]} to {days[-1]}). Each job lists its paths; check them before relying on it.\n\n"
        + "\n".join(f"## {j['name']} · {j['label']}\n{j['bucket']} · {j['count']} path(s) on {j['n_days']} day(s) · "
                    f"~{j['minutes_each']} min each, {j['minutes_total']} min in all · {j['rhythm']}\n"
                    + (f"{j['pitch']}\n" if j["pitch"] else "") + f"why: {j['why']}\n"
                    + (f"a stage of: {', '.join(j['part_of'])}\n" if j.get("part_of") else "")
                    + (f"same each time: {j['same_each_time']}\n" if j.get("same_each_time") else "")
                    + (f"varies: {j['varies']}\n" if j.get("varies") else "")
                    + ("variations:\n" + "".join(f"- {v}\n" for v in j["variations"]) if j["variations"] else "")
                    + "paths: " + ", ".join(f"paths/{p}.md" for p in j["paths"]) + "\n" for j in jobs))
    log(f"done · {len(jobs)} job(s) · " + ", ".join(f"{sum(j['label'] == s for j in jobs)} {s}" for s in order)
        + f" · ${cost:.3f} · {time.time() - t0:.0f}s")
    return jobs


def _job(j, ps, by_first):
    days = sorted({d for p in ps for d in p.get("days", [])})
    mins = [_minutes(p, by_first) for p in ps]
    hours = sorted({p["links"][0].get("time", "")[:2] for p in ps if p.get("links") and p["links"][0].get("time")})
    buckets = [p.get("bucket", "") for p in ps if p.get("bucket")]
    rhythm = f"{len(ps)} on {len(days)} day(s)"
    if len(hours) == 1 and len(days) > 1:
        rhythm += f", always around {hours[0]}:00"
    return {"name": j.get("name", ""), "bucket": max(set(buckets), key=buckets.count) if buckets else "",
            "label": j.get("label") or j.get("suggestion", ""), "pitch": j.get("pitch", ""), "why": j.get("why", ""),
            "tracks_over_days": bool(j.get("tracks_over_days")), "variations": j.get("variations", []),
            "kinds": sorted({p.get("kind", "") for p in ps}), "paths": [p["id"] for p in ps], "count": len(ps),
            "n_days": len(days), "days": days, "minutes_each": round(statistics.median(mins)) if mins else 0,
            "minutes_total": sum(mins), "rhythm": rhythm,
            **{k: v for k, v in j.items() if k not in ("name", "label", "suggestion", "pitch", "why", "tracks_over_days",
                                                   "variations", "paths")}}


if __name__ == "__main__":
    a = sys.argv[1:]
    run(a[a.index("--model") + 1] if "--model" in a else MODEL)
