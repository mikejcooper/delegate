"""DEPRECATED: replaced by discover_agents.py (agents from every block with its thread tags). No longer run on its own:
the Memory page reads inferred_agents.json and auto.py has no stage for it. Kept only to rerun by hand for the raw
page's "Ideas (old)" tab; delete it with that tab.

Pattern agent: reads the THREADS (each block in a thread, one line each, with the thread's topic) and the rest of
the recorded time (the blocks in no thread, one line each, by topic), and finds agent IDEAS: the work a person keeps
doing that Claude could take on, as a skill (do it next time) or an agent (keep each case moving).

The model groups the threads into ideas however best fits "one skill or one agent could handle it as a whole" (kinds
are only a hint), lists each idea's variations and makes the call. Code gives it the threads with their timings,
checks that every thread is in exactly one idea, and does the counting.

Reads data/inferred_threads.json (or the old inferred_paths.json: memory_build.load_threads). Writes (judgements,
never facts):
  memory/inferred/ideas.md        for agents and people: one section per idea, with its threads
  data/inferred_ideas.json        the same, for the Memory tab and the /raw page

    python identify_agent_ideas_deprecated.py [--model opus|sonnet]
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
from workflows import claude, reply_json

MODEL = "sonnet"
IDEAS_JSON = M.IDEAS_JSON
IDEAS_MD = M.MEMORY_DIR / "inferred" / M.IDEAS_MD

PROMPT = """Below are THREADS from one person's recorded work: each is one piece of work, with its title, its topic and area, a kind (a hint at what type of work it is), its links (what happened, step by step) and how it stands. After them, NO THREAD: the rest of their recorded time, by topic, one line per block (browsing, checks, look-ups, quick replies that aren't a piece of work).

Find their IDEAS: the work they keep doing that Claude could take on. An idea is whatever one skill or one agent could handle as a whole, however varied its threads look. Group the threads however best fits that; the kinds are only a hint.

Judge each idea by how routine it is: whether its cases follow the same steps and the same decisions each time, or change a lot from one case to the next. That isn't the same as how much time it takes: long work can have no routine at all. Each step says which apps it happened in.

For each idea:
- name: what it is, in plain words
- label:
    "routine"            the same steps each time, it clearly recurs, and there is real time to save
    "possible routine"   it looks routine, but there isn't enough evidence yet (e.g. seen once, or weekly work seen once)
    "routine but small"  routine, but so rare and quick that there's little time to save
  Check the time before choosing "routine": add up the minutes of all its threads and divide by the weeks covered. Under about 30 minutes a week in total is "routine but small", however regular and identical the steps are.
    "no routine"         it recurs, but varies a lot from case to case: different steps, different decisions each time
- tracks_over_days: true if each case runs over days waiting on others, so Claude would need to keep track of it, chase and prepare next steps; false if each case is finished in one sitting
- pitch: two or three plain sentences for the person: what sets it off, what Claude would do, and what they would still do ("When a lockout chat comes in, Claude checks who they are, resets MFA and sends the usual reply. You just approve."). Write it for "routine" ideas; empty otherwise.
- why: one or two plain sentences explaining the label, from what the threads show ("the same four steps in all 14 cases; only how identity was checked differed")
- variations: the different ways it went, and what decided each
- same_each_time: the part of the work that is the same in every case, which an agent could take on, in one plain sentence (e.g. "books the room, sends the agenda and files the notes afterwards"); empty if nothing repeats. Write it for every label: a "no routine" idea can still have a part that is the same each time.
- varies: the part that changes from case to case and would stay with the person, in one plain sentence; empty if nothing varies
- agent_name: what an agent for it would do, as a short job starting with a verb, 3 to 6 words ("Reset MFA and unlock accounts", "Write end-of-day case notes")
- judgement: how much of the work is the person's own judgement rather than steps an agent could follow:
    "low"   the same inputs lead to the same steps and outcome; it could run on its own (e.g. download new invoices)
    "some"  routine, but it needs the person's call at one or two points, where an agent would ask them
    "high"  deciding what to do is the work itself (taste, reading what someone meant, back-and-forth until it feels right), so little of it can be handed off
  Judge from what the threads show, not from how often it recurs: work can repeat a lot and still be mostly judgement. Look at what happens after the first result: when cases usually go round several times (the person looks, asks for changes, looks again) before they are done, those rounds are where the work is decided, so count them as judgement, not as one approval at the end.
- judgement_why: the calls the person makes, in one short plain line ("which board, what counts as a difference, the sign-off"); empty when "low"

STAGES: sometimes one stage of otherwise varied work is the same every time (for example, the same follow-up steps at the end of cases that are otherwise all different), or the same stage turns up inside several different ideas. Add each such stage as its own idea as well: name it after the stage, label it by how routine the stage itself is, set "part_of" to the names of the idea(s) it comes from, list the threads it was seen in, and in "blocks" list the [b…] numbers of the steps where this stage happened (only those steps, not the rest of the thread: its time is counted from them). Only do this for a stage that is clearly the same each time; the ideas it comes from stay as they are.

FROM NO THREAD: repeated activity there can be an idea too (a daily check, looking up the people and companies they come across, answering the same kind of message), but only when Claude could do or prepare it: pastimes are not ideas. Give such an idea "topics": the TOPIC ids it comes from, and "blocks": the [b…] numbers of the blocks that are this work (only those: its time is counted from them). It can have threads as well, or none. Most of NO THREAD is in no idea.

Every thread belongs to exactly one idea, not counting stage ideas (a stage idea lists threads that are also in other ideas).

Reply with ONLY JSON:
{"ideas": [{"name": "", "label": "routine | possible routine | routine but small | no routine", "tracks_over_days": false, "pitch": "", "why": "",
           "variations": [""], "same_each_time": "", "varies": "", "agent_name": "", "judgement": "low | some | high", "judgement_why": "", "part_of": [], "blocks": [], "topics": [], "threads": ["thread id", …]}]}"""


def _minutes(thread, by_first):
    """Time spent on a thread: its blocks' durations (a step link counts 2 minutes). A test case gives "min" itself."""
    if "min" in thread:
        return thread["min"]
    total = 0.0
    for l in thread.get("links", []):
        b = by_first.get((l.get("ids") or [0])[0])
        total += 2 if "step" in str(l.get("evidence", "")) or not b else review.block_minutes(b)
    return round(total)


def describe(threads, by_first):
    return "\n\n".join(
        f"THREAD {p['id']}\n  {p.get('title', '')}" + (f" · topic: {p['_topic']}" if p.get("_topic") else "") + f" · kind: {p.get('kind', '')} · bucket: {p.get('bucket', '')} · "
        f"status: {p.get('status', '')} · days: {', '.join(p.get('days', []))} · started {p['links'][0].get('time', '') if p.get('links') else ''} · "
        f"~{_minutes(p, by_first)} min\n"
        + "\n".join(f"  - [b{(l.get('ids') or [0])[0]}] {l.get('date', '')} {l.get('time', '')} · {l.get('what', '')} · in: {(l.get('where') or '-')[:80]}"
                    for l in p.get("links", []))
        for p in threads)


def _block_line(b):
    return (f"  - [b{b['first']}] {b.get('_day', '')} {b.get('start', '')} · {(b.get('explainer') or '')[:220]} · "
            f"in: {(b.get('where') or '-')[:80]}")


def loose_by_topic(threads, by_first, topics):
    """The blocks in no thread, by topic: {topic id: [block, …]} (oldest first). by_first's blocks carry "_day"."""
    ids = {p["id"] for p in threads}
    out = {}
    for b in sorted(by_first.values(), key=lambda b: (b.get("_day", ""), b.get("start", ""))):
        if b.get("thread") not in ids:
            out.setdefault(b.get("topic") or "unsorted", []).append(b)
    return out


def describe_loose(loose, topics):
    tp = topics.get("topics", {})
    return "\n\n".join(
        f"TOPIC {t} · {tp.get(t, {}).get('name', t)} · {tp.get(t, {}).get('area', '')} · {len(bs)} block(s) on "
        f"{len({b.get('_day') for b in bs})} day(s)\n" + "\n".join(_block_line(b) for b in bs)
        for t, bs in sorted(loose.items(), key=lambda kv: -len(kv[1])))


def _thread_topics(threads, by_first, topics):
    """Each thread's topic (the one most of its blocks have) as "name (area)", on p["_topic"] for describe()."""
    tp = topics.get("topics", {})
    for p in threads:
        ts = [by_first[(l.get("ids") or [0])[0]].get("topic") for l in p.get("links", []) if (l.get("ids") or [0])[0] in by_first]
        ts = [t for t in ts if t]
        if ts:
            t = max(set(ts), key=ts.count)
            p["_topic"] = f"{tp.get(t, {}).get('name', t)} ({tp.get(t, {}).get('area', '')})"


def _with_blocks(idea, bs, by_first, topic_ids):
    """An idea made (partly) from blocks in no thread: its blocks, topics and the time and days they add."""
    mins = [round(review.block_minutes(by_first[n])) if n in by_first else 2 for n in bs]
    bdays = {by_first[n].get("_day") for n in bs if n in by_first}
    days = sorted(set(idea["days"]) | {d for d in bdays if d})
    idea.update(blocks=bs, topics=topic_ids, days=days, n_days=len(days), minutes_total=idea["minutes_total"] + sum(mins))
    idea.update(count=idea["count"] + len(bs), rhythm=f"{idea['count'] + len(bs)} time(s) on {len(days)} day(s)")
    if not idea["threads"]:
        idea["minutes_each"] = round(statistics.median(mins)) if mins else 0
    return idea


def decide(threads, by_first=None, model=MODEL, prompt=PROMPT, topics=None):
    """The judgement alone: threads (and, with topics, the blocks in no thread) in, ideas out (nothing written).
    -> (ideas, cost). Used by run() and evals/ideas."""
    by_first = by_first or {}
    byid = {p["id"]: p for p in threads}
    days = sorted({d for p in threads for d in p.get("days", [])})
    loose = {}
    if topics:
        _thread_topics(threads, by_first, topics)
        loose = loose_by_topic(threads, by_first, topics)
    body = f"DAYS COVERED: {len(days)} ({days[0]} to {days[-1]})\n\nTHREADS:\n" + describe(threads, by_first)
    if loose:
        body += "\n\nNO THREAD (by topic):\n" + describe_loose(loose, topics)
    text, _, _, cost = claude(model, prompt, body)
    LAST_REPLY.text = text
    r = _answer_json(text, byid)
    ideas, placed = [], set()
    for j in _ideas_of(r):
        if j.get("part_of"):                                                     # a stage taken out of other work:
            ids = list(dict.fromkeys(i for i in _threads_of(j) if i in byid))      # it may cite threads a main idea has
            if ids:
                idea = {**_idea(j, [byid[i] for i in ids], by_first), "stage": True}
                # its own steps: the [b…] it named, kept only if they are steps of its threads; its time is theirs
                own = {(l.get("ids") or [0])[0] for i in ids for l in byid[i].get("links", [])}
                bs = []
                for x in j.get("blocks") or []:
                    n = _num(x)
                    if n in own and n not in bs:
                        bs.append(n)
                idea["blocks"] = bs
                if bs:
                    mins = [round(review.block_minutes(by_first[n])) if n in by_first else 2 for n in bs]
                    idea.update(count=len(bs), minutes_total=sum(mins), minutes_each=round(statistics.median(mins)))
                ideas.append(idea)
            continue
        ids = [i for i in _threads_of(j) if i in byid and i not in placed]         # each thread in exactly one main idea
        tids = [t for t in (j.get("topics") or []) if t in loose]                  # and blocks in no thread, by topic
        mine = {b["first"]: b for t in tids for b in loose[t]}
        bs = list(dict.fromkeys(n for n in (_num(x) for x in j.get("blocks") or []) if n in mine)) if tids else []
        if tids and not bs:
            bs = list(mine)
        if ids or bs:
            placed.update(ids)
            idea = _idea(j, [byid[i] for i in ids], by_first)
            ideas.append(_with_blocks(idea, bs, by_first, tids) if bs else idea)
    for i, p in byid.items():                                                     # any thread left out: its own idea
        if i not in placed:
            ideas.append(_idea({"name": p.get("title", ""), "label": "possible routine", "why": "left out by the pattern agent",
                                "variations": []}, [p], by_first))
    ideas.sort(key=lambda j: (ORDER.get(j["label"], 9), -j["count"], -j["minutes_total"]))
    return ideas, cost


def _num(x):
    x = str(x).lstrip("[b").rstrip("]")
    return int(x) if x.isdigit() else None


def _ideas_of(r):
    """The answer's list of ideas: "ideas", or "jobs" if the model used the old word."""
    xs = r.get("ideas") if isinstance(r.get("ideas"), list) else r.get("jobs")
    return [x for x in xs if isinstance(x, dict)] if isinstance(xs, list) else []


def _threads_of(j):
    """An idea's thread ids: "threads", or "paths" if the model used the old word."""
    xs = j.get("threads") if isinstance(j.get("threads"), list) else j.get("paths")
    return xs if isinstance(xs, list) else []


def _answer_json(text, ids=()):
    """The model's answer: of every JSON object in the reply (it sometimes writes a draft or a note before or after
    its answer), the one with an "ideas" list (or "jobs": the old word) that places the most of these thread ids; the
    first object otherwise."""
    dec, objs, i = json.JSONDecoder(), [], text.find("{")
    while i != -1:
        try:
            o, end = dec.raw_decode(text, i)
            objs.append(o)
            i = text.find("{", end)
        except ValueError:
            i = text.find("{", i + 1)
    placed = lambda o: len({p for j in _ideas_of(o) for p in _threads_of(j) if p in ids})
    withideas = [o for o in objs if isinstance(o, dict) and (isinstance(o.get("ideas"), list) or isinstance(o.get("jobs"), list))]
    if withideas:
        return max(withideas, key=placed)
    if objs:
        return objs[0]
    raise ValueError("no JSON object in the reply")


LAST_REPLY = threading.local()                    # this thread's last raw reply, for the test bench to keep on a fail


ORDER = {"routine": 0, "possible routine": 1, "routine but small": 2, "no routine": 3}


def run(model=MODEL, log=lambda *a: print(*a, flush=True)):
    threads = [p for p in M.load_threads().get("threads", []) if isinstance(p, dict)]
    if not threads:
        raise SystemExit("no threads yet: they come from the blocks' tags (review.py)")
    by_first = {b["first"]: dict(b, _day=str(d)) for d in M.all_days() for b in review.read_blocks(d) if b.get("first")}
    try:
        topics = json.loads((M.DATA_DIR / "topics.json").read_text())
    except (OSError, ValueError):
        topics = {}
    days = sorted({d for p in threads for d in p.get("days", [])})
    log(f"ideas from {len(threads)} threads and the blocks in no thread over {len(days)} day(s) ({days[0]} to {days[-1]}) · model {model}")
    t0 = time.time()
    ideas, cost = decide(threads, by_first, model, topics=topics)
    order = ORDER
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    IDEAS_JSON.write_text(json.dumps({"found": stamp, "model": model, "days": [days[0], days[-1]], "n_days": len(days),
                                      "cost": round(cost, 4), "ideas": ideas}, indent=1, ensure_ascii=False))
    IDEAS_MD.parent.mkdir(parents=True, exist_ok=True)
    IDEAS_MD.write_text(
        f"# Agent ideas · judgements, not facts\nWritten by the pattern agent ({model}) from the threads in "
        f"{M.THREADS_MD_DIR}/ ({stamp}, {len(days)} day(s): {days[0]} to {days[-1]}). Each idea lists its threads; check "
        f"them before relying on it.\n\n"
        + "\n".join(f"## {j['name']} · {j['label']}\n{j['bucket']} · {j['count']} thread(s) on {j['n_days']} day(s) · "
                    f"~{j['minutes_each']} min each, {j['minutes_total']} min in all · {j['rhythm']}\n"
                    + (f"{j['pitch']}\n" if j["pitch"] else "") + f"why: {j['why']}\n"
                    + (f"a stage of: {', '.join(j['part_of'])}\n" if j.get("part_of") else "")
                    + (f"same each time: {j['same_each_time']}\n" if j.get("same_each_time") else "")
                    + (f"varies: {j['varies']}\n" if j.get("varies") else "")
                    + ("variations:\n" + "".join(f"- {v}\n" for v in j["variations"]) if j["variations"] else "")
                    + "threads: " + ", ".join(f"{M.THREADS_MD_DIR}/{p}.md" for p in j["threads"]) + "\n" for j in ideas))
    log(f"done · {len(ideas)} idea(s) · " + ", ".join(f"{sum(j['label'] == s for j in ideas)} {s}" for s in order)
        + f" · ${cost:.3f} · {time.time() - t0:.0f}s")
    return ideas


def _idea(j, ps, by_first):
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
            "kinds": sorted({p.get("kind", "") for p in ps}), "threads": [p["id"] for p in ps], "count": len(ps),
            "n_days": len(days), "days": days, "minutes_each": round(statistics.median(mins)) if mins else 0,
            "minutes_total": sum(mins), "rhythm": rhythm,
            **{k: v for k, v in j.items() if k not in ("name", "label", "suggestion", "pitch", "why", "tracks_over_days",
                                                   "variations", "threads", "paths")}}


NAMES_PROMPT = """Below are IDEAS found in one person's recorded work: each is a kind of work they keep doing, with what is the same each time.
For each, write agent_name: what an agent for it would do, as a short job starting with a verb, 3 to 6 words ("Reset MFA and unlock accounts", "Write end-of-day case notes").
Reply with ONLY JSON: {"names": [{"name": "the idea's name, exactly as given", "agent_name": ""}]}"""


def name_agents(model=MODEL, log=lambda *a: print(*a, flush=True)):
    """Fill in agent_name on the ideas already found, without grouping them again (so their maps still match)."""
    data = M.load_ideas()
    ideas = data.get("ideas", [])
    body = "\n\n".join(f"IDEA: {i['name']} · {i.get('label', '')}\n  same each time: {i.get('same_each_time') or i.get('pitch') or ''}"
                        for i in ideas)
    text, _, _, cost = claude(model, NAMES_PROMPT, body)
    got = {n.get("name"): n.get("agent_name", "") for n in reply_json(text).get("names", []) if isinstance(n, dict)}
    for i in ideas:
        if got.get(i["name"]):
            i["agent_name"] = got[i["name"]]
    M.IDEAS_JSON.write_text(json.dumps({**data, "ideas": ideas}, indent=1, ensure_ascii=False))
    log(f"named {sum(1 for i in ideas if i.get('agent_name'))} of {len(ideas)} idea(s) · ${cost:.3f}")


if __name__ == "__main__":
    a = sys.argv[1:]
    if "--names" in a:                   # python identify_agent_ideas_deprecated.py --names   only add agent names to the ideas already found
        name_agents()
        raise SystemExit
    run(a[a.index("--model") + 1] if "--model" in a else MODEL)
