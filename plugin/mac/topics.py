"""Topics: what each stretch of time was about, across days, and the area each topic belongs to.

The time tree (every level is made of whole units of the one below, each unit in exactly one parent):
  area      a short list of broad categories, chosen by what the work serves ("Customer support", "Personal")
  topic     the thing it was about, on any day ("Larkspur invoices", "Memory tab redesign", "News and social")
  stretch   a block: steps in a row with one purpose (review.live_review makes them live)
  step      one thing done or seen
  capture   a screenshot, click or bit of audio

Once a day has ended, one pass gives every block of that day exactly one topic. It sees the whole day and the
topics so far, and either picks an existing topic or makes a new one (and, only if none fits, a new area).
A day is decided once: a day that already has topics is skipped (use --force to redo it). The exception is a day
that hasn't ended: it can be run any time (ad hoc) and is marked provisional, so each run redoes it in full and the
evening pass decides it once more after it ends.

Listening in the background: a video or call playing while they did something else is not a block of its own, so
the same pass also gives each thing heard that day (each source: an app and its tab or window title) a topic, or
none. A source's background time is when it played (its speech lines, gaps under 2 minutes joined) minus the minutes
of its own topic's blocks, which already count. That time is shown on top of the topic's own time, never added to
it: the work owns the minute, so a day still adds up to its active time.

Writes (judgements, never facts):
  data/topics.json      {"areas": [...], "topics": {id: {...}}, "days": {date: {"assigned": {block first: topic id},
                         "listened": [{"app", "title", "topic", "spans": [[start, end] minutes of the day],
                                       "min": background minutes}]}}}

    python topics.py 2026-11-30 [2026-11-29 ...]      these days
    python topics.py today                             today so far (provisional; run it as often as you like)
    python topics.py --pending                         every ended day without topics
    python topics.py 2026-11-30 --force                redo a day
    python topics.py 2026-11-30 --dry out.json         decide, but write only to out.json
"""
import datetime as dt
import json
import re
import sys
import time

import memory_build as M
import review
from workflows import claude, reply_json

MODEL = "sonnet"
TOPICS_JSON = M.DATA_DIR / "topics.json"
UNSORTED = "unsorted"

PROMPT = """Below is one day of a person's recorded time, as BLOCKS: stretches of steps with one purpose, in order \
(#id start–end · title — what was done · where · objects). Also the TOPICS they have so far and their AREAS.

Give every block exactly one topic.
- A topic is the thing the time was about, kept across days: a customer, a case, a project or part of one, a \
document, a chore, a pastime ("Larkspur invoices", "Memory tab redesign", "Christmas planning", "News and social"). \
Name it so the same thing on another day would get the same topic.
- Use an existing topic when the block is about the same thing, even if days apart. Only make a new topic when no \
existing one fits.
- A block that touches several things goes to the one it mostly served.
- Every topic is in one area. Areas are a short list of broad categories, chosen by what the work serves, not the \
kind of task (triaging a support queue is customer support). Use an existing area; add a new one only if none fits.

HEARD lists what played while they worked (a video, a podcast, a call in a tab), by source, when it played and \
for how long. Give each one a topic the same way, by what it was about: usually the topic of the blocks where it \
was on screen, or one about the same thing (a series of interviews on one subject is one topic). Use "none" for \
something that wasn't about anything (an ad, a feed playing by itself).

Reply with ONLY JSON:
{"new_areas": [{"name": "", "about": "one line"}],
 "new_topics": [{"key": "n1", "name": "", "area": "", "about": "one line: what this topic is"}],
 "assign": [{"block": 12345, "topic": "<existing topic id or new key>"}],
 "heard": [{"source": "h1", "topic": "<existing topic id, new key, or none>"}]}"""

HEARD_GAP = 120          # seconds: speech lines closer than this are one stretch of playing
HEARD_MIN = 2            # minutes: shorter sources aren't listed


def _load():
    try:
        d = json.loads(TOPICS_JSON.read_text())
    except Exception:
        d = {}
    d.setdefault("areas", [])
    d.setdefault("topics", {})
    d.setdefault("days", {})
    return d


def _slug(name, taken):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "topic"
    s, n = base, 2
    while s in taken:
        s, n = f"{base}-{n}", n + 1
    return s


def _blocks(day):
    return [b for b in review.read_blocks(day) if b.get("first")]


def heard_sources(day):
    """What played on this Mac that day, by source (app and its tab or window title; not the microphone):
    [{"key": "h1", "app", "title", "spans": [[t0, t1] epoch seconds]}], longest first, HEARD_MIN minutes or more."""
    import sqlite3
    import audio_steps as AS
    d0 = dt.datetime.combine(day, dt.time()).timestamp()
    try:
        con = sqlite3.connect(f"file:{M.DB_PATH}?mode=ro", uri=True, timeout=30)
        rows = con.execute("select ts, coalesce(ts_end, ts), app, title from heard where track = 'app' and ts >= ? "
                           "and ts < ? order by ts", (d0, d0 + 86400)).fetchall()
        con.close()
    except sqlite3.Error:
        return []
    by = {}
    for a, z, app, title in rows:
        try:
            a, z = float(a), float(z)
        except (TypeError, ValueError):
            continue
        t = AS.clean_title(title)
        if not t:
            continue
        sp = by.setdefault((app or "", t), [])
        if sp and a - sp[-1][1] <= HEARD_GAP:
            sp[-1][1] = max(sp[-1][1], z)
        else:
            sp.append([a, max(a, z)])
    out = [{"app": app, "title": t, "spans": sp} for (app, t), sp in by.items()
           if sum(z - a for a, z in sp) >= HEARD_MIN * 60]
    out.sort(key=lambda x: -sum(z - a for a, z in x["spans"]))
    for i, x in enumerate(out, 1):
        x["key"] = f"h{i}"
    return out


def _minute(day, ts):
    return int((ts - dt.datetime.combine(day, dt.time()).timestamp()) // 60)


def _hhmm(s):
    h, m = (s or "0:0").split(":")[:2]
    return int(h) * 60 + int(m)


def listened(day, heard, heard_topic, blocks, assigned):
    """Each source's background minutes: when it played, minus the minutes its own topic's blocks cover."""
    own = {}
    for b in blocks:
        tid = assigned.get(b["first"])
        if tid:
            own.setdefault(tid, set()).update(range(_hhmm(b["start"]), max(_hhmm(b["start"]) + 1, _hhmm(b["end"]))))
    out = []
    for h in heard:
        tid = heard_topic.get(h["key"])
        if not tid:
            continue
        spans = [[_minute(day, a), max(_minute(day, a) + 1, _minute(day, z))] for a, z in h["spans"]]
        mins = {m for a, z in spans for m in range(a, z)} - own.get(tid, set())
        if mins:
            out.append({"app": h["app"], "title": h["title"], "topic": tid, "spans": spans, "min": len(mins)})
    return out


def _brief(d, day, blocks, heard=()):
    areas = "\n".join(f"- {a['name']}: {a.get('about', '')}" for a in d["areas"]) or "(none yet)"
    ts = sorted(d["topics"].items(), key=lambda kv: kv[1].get("last_seen", ""), reverse=True)
    topics = "\n".join(f"- {tid} · {t['name']} · area: {t['area']} · last seen {t.get('last_seen', '')} · {t.get('about', '')}"
                       for tid, t in ts if tid != UNSORTED) or "(none yet)"
    lines = "\n".join(f"#{b['first']} {b['start']}–{b['end']} · {b.get('title', '')} — {b['explainer']} · "
                      f"{(b.get('where') or '-')[:120]} · {(b.get('objects') or '-')[:200]}" for b in blocks)
    hm = lambda t: dt.datetime.fromtimestamp(t).strftime("%H:%M")
    heard_lines = "\n".join(f"{h['key']} · {h['app']} · {h['title'][:100]} · "
                             f"{round(sum(z - a for a, z in h['spans']) / 60)} min · "
                             + ", ".join(f"{hm(a)}–{hm(z)}" for a, z in h["spans"][:6]) for h in heard) or "(nothing)"
    return (f"AREAS:\n{areas}\n\nTOPICS:\n{topics}\n\nBLOCKS ({day}, {len(blocks)}):\n{lines}"
            f"\n\nHEARD ({len(heard)}):\n{heard_lines}")


def _parse(text):
    try:
        return reply_json(text)
    except ValueError:
        return {}


def _problems(r, d, firsts, heard=()):
    keys = {str(t.get("key")) for t in r.get("new_topics") or [] if isinstance(t, dict)}
    areas = {a["name"] for a in d["areas"]} | {a.get("name") for a in r.get("new_areas") or [] if isinstance(a, dict)}
    out, seen = [], {}
    for a in r.get("assign") or []:
        try:
            seen.setdefault(int(re.sub(r"\D", "", str(a.get("block")))), []).append(str(a.get("topic")))
        except ValueError:
            continue
    missing = [f for f in firsts if f not in seen]
    twice = [f for f, ts in seen.items() if len(ts) > 1]
    unknown = sorted({t for ts in seen.values() for t in ts if t not in d["topics"] and t not in keys})
    bad_area = [t.get("name") for t in r.get("new_topics") or [] if isinstance(t, dict) and t.get("area") not in areas]
    if missing:
        out.append("These blocks have no topic: " + ", ".join(f"#{f}" for f in missing))
    if twice:
        out.append("Give these blocks one topic each: " + ", ".join(f"#{f}" for f in twice))
    if unknown:
        out.append("These topics are neither existing ids nor new keys: " + ", ".join(unknown))
    if bad_area:
        out.append("These new topics name an area that isn't in AREAS or new_areas: " + ", ".join(map(str, bad_area)))
    given = {str(h.get("source")): str(h.get("topic")) for h in r.get("heard") or [] if isinstance(h, dict)}
    no_topic = [h["key"] for h in heard if h["key"] not in given]
    bad = sorted({t for t in given.values() if t != "none" and t not in d["topics"] and t not in keys})
    if no_topic:
        out.append("These HEARD sources have no topic (give one, or none): " + ", ".join(no_topic))
    if bad:
        out.append("These HEARD topics are neither existing ids, new keys nor none: " + ", ".join(bad))
    return out


def decide(day, d=None, model=MODEL, log=print):
    """Ask once (plus one send-back if the answer has gaps).
    -> (assigned {first: topic id}, new areas, new topics, cost, listened [...])"""
    d = d or _load()
    blocks = _blocks(day)
    if not blocks:
        return {}, [], {}, 0.0, []
    firsts = [b["first"] for b in blocks]
    heard = heard_sources(day)
    body, cost, r = _brief(d, day, blocks, heard), 0.0, {}
    for attempt in range(2):
        text, _, _, c = claude(model, PROMPT, body)
        cost += c
        r = _parse(text)
        probs = _problems(r, d, firsts, heard)
        if not probs:
            break
        log(f"  {day}: sent back · " + " | ".join(p[:80] for p in probs))
        body += "\n\nYOUR ANSWER HAD GAPS. Answer again in full, fixing:\n" + "\n".join(f"- {p}" for p in probs)
    # whatever is still wrong after the send-back: keep what is valid, the rest goes to Unsorted
    new_areas = [{"name": a["name"], "about": a.get("about", "")} for a in r.get("new_areas") or []
                 if isinstance(a, dict) and a.get("name") and a["name"] not in {x["name"] for x in d["areas"]}]
    area_names = {a["name"] for a in d["areas"]} | {a["name"] for a in new_areas}
    taken, key_to_id, new_topics = set(d["topics"]), {}, {}
    for t in r.get("new_topics") or []:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        tid = _slug(t["name"], taken)
        taken.add(tid)
        key_to_id[str(t.get("key"))] = tid
        new_topics[tid] = {"name": t["name"].strip(), "area": t.get("area") if t.get("area") in area_names else "Unsorted",
                           "about": t.get("about", ""), "first_seen": str(day)}
    assigned = {}
    for a in r.get("assign") or []:
        try:
            f = int(re.sub(r"\D", "", str(a.get("block"))))
        except ValueError:
            continue
        tid = key_to_id.get(str(a.get("topic")), str(a.get("topic")))
        if f in firsts and f not in assigned and (tid in d["topics"] or tid in new_topics):
            assigned[f] = tid
    for f in firsts:
        assigned.setdefault(f, UNSORTED)
    heard_topic = {}
    for h in r.get("heard") or []:
        if not isinstance(h, dict):
            continue
        tid = key_to_id.get(str(h.get("topic")), str(h.get("topic")))
        if tid in d["topics"] or tid in new_topics:
            heard_topic[str(h.get("source"))] = tid
    # a new topic made only for something heard, with no block of its own, is kept too (it has listened time)
    return assigned, new_areas, new_topics, cost, listened(day, heard, heard_topic, blocks, assigned)


def save(day, assigned, new_areas, new_topics, cost, model=MODEL, d=None, path=TOPICS_JSON, provisional=False, heard=()):
    d = d or _load()
    d["areas"] += new_areas
    if UNSORTED in assigned.values() and UNSORTED not in d["topics"]:
        d["topics"][UNSORTED] = {"name": "Unsorted", "area": "Unsorted", "about": "Not decided yet", "first_seen": str(day)}
        if "Unsorted" not in {a["name"] for a in d["areas"]}:
            d["areas"].append({"name": "Unsorted", "about": "Not decided yet"})
    d["topics"].update(new_topics)
    for tid in set(assigned.values()) | {h["topic"] for h in heard}:
        t = d["topics"][tid]
        t["last_seen"] = max(t.get("last_seen", ""), str(day))
        t["first_seen"] = min(t.get("first_seen") or str(day), str(day))
    d["days"][str(day)] = {"assigned": {str(k): v for k, v in assigned.items()}, "listened": list(heard),
                           "model": model, "cost": round(cost, 4),
                           "at": time.strftime("%Y-%m-%d %H:%M"), **({"provisional": True} if provisional else {})}
    path.write_text(json.dumps(d, indent=1, ensure_ascii=False))
    return d


def run_day(day, force=False, model=MODEL, log=print, dry=None):
    d = _load()
    provisional = day >= dt.date.today()                 # today (not ended yet): redo it whenever it's run
    if provisional or (d["days"].get(str(day)) or {}).get("provisional"):
        force = True
    if str(day) in d["days"] and not force and not dry:
        log(f"{day}: already has topics (decided once; --force to redo)")
        return 0.0
    if force and str(day) in d["days"]:
        del d["days"][str(day)]
    t0 = time.time()
    assigned, new_areas, new_topics, cost, heard = decide(day, d, model, log)
    if not assigned:
        log(f"{day}: no blocks")
        return cost
    if dry:
        json.dump({"day": str(day), "assigned": {str(k): v for k, v in assigned.items()}, "new_areas": new_areas,
                   "new_topics": new_topics, "listened": heard, "cost": cost}, open(dry, "w"), indent=1, ensure_ascii=False)
    else:
        save(day, assigned, new_areas, new_topics, cost, model, d, provisional=provisional, heard=heard)
    used = set(assigned.values())
    log(f"{day}: {len(assigned)} block(s) → {len(used)} topic(s), {len(new_topics)} new, "
        f"{sum(1 for v in assigned.values() if v == UNSORTED)} unsorted · "
        f"{sum(h['min'] for h in heard)} min heard in the background · ${cost:.3f} · {time.time() - t0:.0f}s"
        + (" · provisional (today so far)" if provisional and not dry else "") + (f" · (dry) {dry}" if dry else ""))
    return cost


def pending(log=print, model=MODEL):
    """Every day that has ended and has blocks but no topics yet, oldest first."""
    days, today, cost = _load()["days"], dt.date.today(), 0.0
    for day in M.all_days():
        done = str(day) in days and not days[str(day)].get("provisional")
        if day < today and not done and _blocks(day):
            cost += run_day(day, model=model, log=log)
    return cost


if __name__ == "__main__":
    a = sys.argv[1:]
    opt = lambda k: a[a.index(k) + 1] if k in a else None
    model = opt("--model") or MODEL
    if "--pending" in a:
        pending(model=model)
    else:
        days = [dt.date.today() if x == "today" else dt.date.fromisoformat(x) for x in a
                if x == "today" or re.match(r"\d{4}-\d\d-\d\d$", x)]
        if not days:
            raise SystemExit(__doc__)
        for day in sorted(days):
            run_day(day, force="--force" in a, model=model, dry=opt("--dry"))
