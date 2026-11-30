"""Write made-up recorder data for a fictional person, in isolation.

The writers are told they are drafting a realistic work week for a novel or
training film. They are never told about Day Recorder, memory, threads, agents or
delegation, so the data isn't shaped to fit what the app looks for.

Three stages:
  1. world   (LLM)  the person, their company, colleagues, customers and the
                    pieces of work that run across the days (with the hidden truth).
  2. day     (LLM)  for each day, a timetable of what they actually did and why.
  3. screen  (LLM)  for each stretch of the day, what was on their screen moment
                    by moment: app, window title, URL, visible text, what they did.
  then compile (no LLM) turns the moments into rows in the recorder's events table.

Output (never inside ~/.day-recorder):
  ~/.day-recorder-sim/<name>/data/events.db     what the pipeline would see
  ~/.day-recorder-sim/<name>/answer_key/*.json  the truth, for grading later

  python sim/simulate.py --brief sim/briefs/cs_support.txt --start 2026-11-23 --days 3 --name cs-week
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

CLAUDE_BIN = os.environ.get("CLAUDE_BIN") or shutil.which("claude") or "claude"
OUT_ROOT = Path.home() / ".day-recorder-sim"
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
LONG_NUMBER_RE = re.compile(r"\b(?:\d[ -]?){8,}\b")
COST = {"usd": 0.0, "calls": 0}

WRITER = """You are a careful fiction writer who drafts realistic, mundane workplace material
for a training film about office work. Everything is invented: invent all people,
companies and numbers (no real companies or public figures). Real software products
(Outlook, Slack, Salesforce, Intercom, Jira, Chrome, Excel, Zoom...) are fine.
Write like real work: messy, interrupted, repetitive, with small detours, waiting,
lunch, chit-chat and dead ends, not a tidy story. Reply with JSON only, no prose."""

WORLD_PROMPT = """Draft the world for this person:

{brief}

The film covers {days} working days starting {start} ({weekdays}).

Return JSON:
{{
 "person": {{"name": "", "role": "", "company": "", "what_company_sells": "", "team": "", "manager": ""}},
 "apps": [{{"app": "exact macOS app name e.g. Microsoft Outlook, Google Chrome, Slack", "used_for": "",
           "sites": ["for browsers: the web apps and their URLs, e.g. Salesforce https://acme.lightning.force.com"]}}],
 "people": [{{"name": "", "role": "", "where": "colleague / customer at X / vendor", "how_they_talk": ""}}],
 "accounts": [{{"name": "", "plan": "", "size": "", "notes": ""}}],
 "work": [{{"id": "w1", "title": "", "kind": "e.g. support case, internal project, email chain, admin, report",
           "who": [""], "ref": "ticket / case / doc number if any",
           "facts": {{"key": "value: every number, amount, date, ID, product name the work involves, fixed once"}},
           "what_happened": "the real story across the days, including twists",
           "what_they_want": "what the person is actually trying to achieve",
           "how_it_goes": "day by day: what they do, what they wait on, how it ends (or doesn't)",
           "why": "why they make the choices they make, including unwritten rules and judgement calls",
           "days": ["{start}"]}}],
 "areas": ["4-7 broad areas their work falls into, as they'd name them, e.g. Client accounts, New business, Admin"],
 "habits": ["recurring things they do every day or week, with times"],
 "background": ["small non-work detours that happen, e.g. checking the news, a lunch order (nothing private)"]
}}
Aim for 10-16 pieces of work of mixed size: several quick ones, a few that span days,
one or two that go wrong or stall, and some routine chores that repeat."""

DAY_PROMPT = """Here is the world:
{world}

What happened on earlier days:
{earlier}

Now write the timetable for {date} ({weekday}). Cover the whole working day from when
they sit down to when they leave, minute-accurate, every stretch accounted for
(including breaks, meetings, idle time and switching back and forth). Pieces of work
are often interleaved: they start one, get pulled into another, come back.

Return JSON:
{{
 "date": "{date}",
 "summary": "two sentences on how the day went",
 "segments": [{{"start": "HH:MM", "end": "HH:MM", "work": "w-id or null",
               "doing": "concretely what they do, in which app(s), with which person/record",
               "apps": ["Microsoft Outlook"], "away": false,
               "why": "why they do it this way / now"}}]
}}
Set "away": true for stretches away from the computer (lunch, in-person meeting, coffee).
Use 25-45 segments."""

SCREEN_PROMPT = """Here is the world (people, accounts and work):
{world}

Today is {date}. Here is part of the day's timetable:
{segments}

For this stretch, write what was on the person's Mac screen, moment by moment, as a
screen-capture log. Include a moment only when something changes: they switch
window, type something, click something meaningful, scroll to new content, or copy
text. Don't repeat a moment where nothing changed (quiet reading is filled in
later). Typically 2-5 moments per 10 minutes of work.

For each moment give the frontmost window and the text a screen reader would see in
it right then: menu labels, list rows, the email or ticket they are reading, the
fields they are filling, what they are typing (as it appears). Include realistic
details: names, case numbers, dates, amounts, timestamps, sidebar items, unrelated
inbox rows. Use the "facts" of each piece of work exactly (same numbers, amounts,
dates and IDs every time); invent new details only where none are given. Keep it to what is on screen, 3-25 lines per moment, no narration.

Return JSON:
{{"moments": [{{"t": "HH:MM:SS", "app": "exact app name", "title": "window title",
  "url": "browser URL or empty", "screen": "visible text, lines separated by \\n",
  "also_visible": {{"app": "", "title": ""}},
  "action": "type | click | scroll | copy | read", "keys": 0, "enter": false}}]}}
Use "also_visible" for a second window that is open beside it (or null). For "type"
give roughly how many keys were pressed. Skip segments marked away."""


# ---- calling the writer ----------------------------------------------------
def write(prompt, model, tries=2, system=None, raw=False):
    """One isolated call: no tools, no MCP, our own system prompt, an empty working dir."""
    with tempfile.TemporaryDirectory() as cwd:
        for attempt in range(tries):
            res = subprocess.run(
                [CLAUDE_BIN, "-p", "--model", model, "--output-format", "json", "--tools", "",
                 "--strict-mcp-config", "--no-session-persistence", "--system-prompt", system or WRITER],
                input=prompt, capture_output=True, text=True, timeout=900, cwd=cwd)
            if res.returncode != 0:
                err = (res.stderr or res.stdout).strip()[-300:]
                if attempt + 1 == tries:
                    raise RuntimeError(f"claude failed: {err}")
                continue
            out = json.loads(res.stdout)
            COST["usd"] += out.get("total_cost_usd", 0) or 0
            COST["calls"] += 1
            if raw:
                return out.get("result", "")
            try:
                return parse_json(out.get("result", ""))
            except ValueError:
                if attempt + 1 == tries:
                    raise
                prompt += "\n\nYour last reply was not valid JSON. Reply with the JSON object only."


def parse_json(text):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("no JSON object")
    return json.loads(text[start:end + 1])


# ---- stages ------------------------------------------------------------------
def workdays(start, n):
    d, out = dt.date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def world_brief(world):
    """What the screen writer needs: everything except the hidden truth fields."""
    keep = {k: world[k] for k in ("person", "apps", "people", "accounts")}
    keep["work"] = [{k: w.get(k) for k in ("id", "title", "kind", "who", "ref", "facts", "what_happened")} for w in world["work"]]
    return json.dumps(keep, ensure_ascii=False)


def chunks(segments, minutes=40):
    cur, cur_min = [], 0
    for s in segments:
        if s.get("away"):
            continue
        cur.append(s)
        cur_min += max(1, mins(s["end"]) - mins(s["start"]))
        if cur_min >= minutes:
            yield cur
            cur, cur_min = [], 0
    if cur:
        yield cur


def mins(hhmm):
    h, m = hhmm.split(":")[:2]
    return int(h) * 60 + int(m)


def run(args):
    root = OUT_ROOT / args.name
    key, data = root / "answer_key", root / "data"
    if root.exists() and not args.keep:
        shutil.rmtree(root)
    key.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    brief = Path(args.brief).read_text() if Path(args.brief).exists() else args.brief
    days = workdays(args.start, args.days)

    wpath = key / "world.json"
    if wpath.exists():
        world = json.loads(wpath.read_text())
    else:
        print(f"world · {args.world_model}…", flush=True)
        world = write(WORLD_PROMPT.format(brief=brief, days=len(days), start=days[0].isoformat(),
                                          weekdays=", ".join(d.strftime("%a %d %b") for d in days)), args.world_model)
        wpath.write_text(json.dumps(world, indent=1, ensure_ascii=False))
    print(f"  {world['person']['name']} · {world['person']['role']} at {world['person']['company']}"
          f" · {len(world['work'])} pieces of work", flush=True)

    # every day at once: each day's story is already in the world ("how_it_goes")
    def plan_for(d):
        p = key / f"{d}.plan.json"
        if not p.exists():
            plan = write(DAY_PROMPT.format(world=json.dumps(world, ensure_ascii=False),
                                           earlier="(see how_it_goes in the world for what happens on each day)",
                                           date=d, weekday=d.strftime("%A")), args.world_model)
            p.write_text(json.dumps(plan, indent=1, ensure_ascii=False))
        return d, json.loads(p.read_text())
    print(f"days · {len(days)} at once · {args.world_model}…", flush=True)
    with cf.ThreadPoolExecutor(len(days)) as pool:
        plans = list(pool.map(plan_for, days))
    for d, plan in plans:
        print(f"  {d} · {len(plan['segments'])} segments · {plan['segments'][0]['start']}–{plan['segments'][-1]['end']}", flush=True)

    # every stretch of every day at once
    if args.stop_after == "plans":
        print(f"world and timetables written → {key} · ${COST['usd']:.2f}")
        return
    brief_world = world_brief(world)
    todo = [(d, list(chunks(plan["segments"]))) for d, plan in plans if not (key / f"{d}.screen.json").exists()]
    if todo:
        n = sum(len(parts) for _, parts in todo)
        t0 = time.time()
        print(f"screen · {n} stretches over {len(todo)} days, all at once · {args.screen_model}…", flush=True)
        with cf.ThreadPoolExecutor(min(args.workers, n)) as pool:
            jobs = [(d, [pool.submit(write, SCREEN_PROMPT.format(world=brief_world, date=d,
                                                                 segments=json.dumps(c, ensure_ascii=False)), args.screen_model)
                         for c in parts]) for d, parts in todo]
            for d, js in jobs:
                moments = [m for j in js for m in (j.result().get("moments") or [])]
                (key / f"{d}.screen.json").write_text(json.dumps({"date": str(d), "moments": moments}, indent=1, ensure_ascii=False))
                print(f"  {d} · {len(moments)} moments", flush=True)
        print(f"  {time.time() - t0:.0f}s", flush=True)

    n = compile_db(data / "events.db", [(d, plan, json.loads((key / f"{d}.screen.json").read_text())["moments"])
                                         for d, plan in plans])
    print(f"\n{n} events → {data / 'events.db'}")
    print(f"answer key → {key}")
    print(f"{COST['calls']} writer calls · ${COST['usd']:.2f}")


# ---- compile moments into recorder events --------------------------------------
SCHEMA = """create table if not exists events (
    id integer primary key, ts real, kind text, app text, title text, url text, detail text,
    n_lines integer, raw_chars integer, img text, description text, trigger text, target text,
    near_text text, visible text, screen text, layout text)"""


def redact(text):
    return LONG_NUMBER_RE.sub("[num]", EMAIL_RE.sub("[email]", text or ""))


def at(day, hhmmss):
    parts = [int(x) for x in hhmmss.split(":")] + [0, 0]
    return dt.datetime(day.year, day.month, day.day, parts[0], parts[1], parts[2]).timestamp()


def compile_db(path, days):
    if path.exists():
        path.unlink()
    db = sqlite3.connect(path)
    db.execute(SCHEMA)
    rows = []

    def add(ts, kind, app="", title="", url="", detail="", **extra):
        rows.append(dict(ts=ts, kind=kind, app=app, title=title, url=url, detail=detail, **extra))

    for day, plan, moments in days:
        moments = sorted((m for m in moments if m.get("t") and m.get("app")), key=lambda m: m["t"])
        if not moments:
            continue
        away = [(at(day, s["start"]), at(day, s["end"])) for s in plan["segments"] if s.get("away")]
        add(at(day, moments[0]["t"]) - 30, "start")
        prev, prev_ts = None, None
        for m in moments:
            ts = at(day, m["t"])
            if prev_ts is not None and ts - prev_ts > 300:      # nothing on screen for 5+ min
                gap_start = prev_ts + 120
                for a, b in away:
                    if a <= ts and b >= prev_ts:
                        gap_start = max(prev_ts + 5, a)
                add(gap_start, "idle_start")
                add(ts - 2, "idle_end")
            if prev_ts is not None and 90 < ts - prev_ts <= 300:   # quiet reading: the recorder's periodic checks
                for k in range(1, int((ts - prev_ts) // 75) + 1):
                    if prev_ts + k * 75 < ts - 20:
                        add(prev_ts + k * 75, "capture", **{f: v for f, v in last.items() if f not in ("trigger",)}, trigger="check")
            app, title, url = m["app"], redact(m.get("title", "")), m.get("url") or ""
            if prev is None or (prev["app"], prev.get("title")) != (app, m.get("title")):
                if prev is not None and prev["app"] != app and int(m["t"][-2:] or 0) % 3 == 0:
                    add(ts - 1, "shortcut", prev["app"], redact(prev.get("title", "")), prev.get("url") or "", detail="cmd+tab")
                add(ts - 0.5, "switch", app, title, url)
            text = redact(m.get("screen", ""))
            layout = [{"app": app, "title": title, "text": text}]
            also = m.get("also_visible") or {}
            visible = f"{app}: {title}"
            if isinstance(also, dict) and also.get("app"):
                layout.append({"app": also["app"], "title": redact(also.get("title", "")), "text": ""})
                visible += f" | {also['app']}: {redact(also.get('title', ''))}"
            action = (m.get("action") or "read").lower()
            if action == "copy":
                add(ts - 0.2, "copy", app, title, url, detail=f"{min(len(text), 40 + len(text) // 6)} chars")
            trigger = {"type": f"typed {int(m.get('keys') or 12)} keys" + ("; enter" if m.get("enter") else ""),
                       "click": "click", "scroll": "scroll", "copy": "copy"}.get(action, "check")
            lines = [ln for ln in text.splitlines() if ln.strip()]
            last = dict(app=app, title=title, url=url, trigger=trigger, target="", near_text=text[:150].replace("\n", " / "),
                        visible=visible, layout=json.dumps(layout, ensure_ascii=False), n_lines=len(lines),
                        raw_chars=sum(len(ln) for ln in lines))
            add(ts, "capture", **last)
            prev, prev_ts = m, ts
        add(prev_ts + 60, "stop")

    rows.sort(key=lambda r: r["ts"])
    for r in rows:
        cols = list(r)
        db.execute(f"insert into events ({', '.join(cols)}) values ({', '.join('?' * len(cols))})", list(r.values()))
    db.commit()
    db.close()
    return len(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--brief", required=True, help="a brief file, or the brief text itself")
    ap.add_argument("--start", default="2026-11-23")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--name", default="sim")
    ap.add_argument("--world-model", default="sonnet")
    ap.add_argument("--screen-model", default="sonnet")
    ap.add_argument("--workers", type=int, default=40)
    ap.add_argument("--keep", action="store_true", help="reuse stages already written for this name")
    ap.add_argument("--stop-after", choices=["plans"], help="only write the world and day timetables (for sim/to_memory.py)")
    run(ap.parse_args())
