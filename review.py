"""Reviews over memory as you work, plus the evening catch-up.

  AS YOU WORK (memory_build.live_tick, every memory update):
      live_review (Sonnet): time blocks with explainers
      day_digest (Sonnet, at most hourly): the day's headline
  EVERY EVENING (evening, 19:00):
      memory brought up to date (the usual live update, once more)

The old registry (features/registry/, workflows, habits, tasks and agent cards found by find_items / go_deeper) is no
longer written. load_items() still reads what is there for the pages that show it.

    python review.py            run the evening catch-up now
"""

import datetime as dt
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

import ai_tasks as A
import memory_build as M
from workflows import claude, reply_json

REG = Path.home() / ".day-recorder" / "features" / "registry"
ITEMS = REG / "items"
STATE = REG / "state.json"
FIRST_LOOKBACK_DAYS = 7



# ---------------------------------------------------------------------------------------------- registry

def load_items():
    ITEMS.mkdir(parents=True, exist_ok=True)
    return {p.stem: json.loads(p.read_text()) for p in ITEMS.glob("*.json")}










def load_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


# ---------------------------------------------------------------------------------------------- history search





# ---------------------------------------------------------------------------------------------- surface + tasks glue
















# ---------------------------------------------------------------------------------------------- live review

LIVE_PROMPT = """You keep one person's work record up to date as they work. Below: the LAST BLOCK already written (if any), and \
their NEW STEPS, numbered, in order (n. [doing|looking] time | where | action_description | content_description | objects). [doing] means they typed, \
pasted, pressed Enter, saved or clicked a button in that step; [looking] means they only read, scrolled, watched \
or moved around.

Group the new steps into BLOCKS: stretches of work with one purpose, in time order.
- Blocks are consecutive runs of step numbers. Together they cover EVERY new step, each step in exactly one block.
- Start a new block only when the purpose changes: a different piece of work or goal. Not when the app, window or \
kind of doing changes (asking, reading, building and checking the same thing is one block).
- A short [looking] detour they come back from (a feed, a video, a glance at something while waiting) stays inside \
the block around it, even if it's about something else; mention it in a few words in action_description.
- A [doing] step with a different purpose is its own block, however short: editing a document, sending a message \
or filling in a form for something else is real work on another thing.
- Most blocks run 5 to 60 minutes. A 1-2 minute block is only right when it really stands alone.
- Steps marked [heard] (their action starts with 🎙) are what was heard at that time, part of what they were \
doing: a call they were in or worked on, a video they watched, or a call / video with nothing else on screen. \
Use what was said in the action_description and content_description of the block they're in, e.g. "Agreed \
the Q4 targets with Sarah on the Weekly sync and updated the goals doc". A call or video with nothing else \
happening can be a block of its own.
- Steps marked [alongside] ("🎙 heard alongside") were playing while they did something unrelated: NOT part of \
the work. Put each in the block around it (they never start or split a block), and never describe what \
they said in any block's action_description or content_description.
- If the first new steps carry on the LAST BLOCK's purpose, the first block has "continues": true and its title, \
action_description and content_description cover the whole block, old and new together.
For each block:
- "title": 2-6 words naming the work, like a label, e.g. "Jesse Tinsley LinkedIn outreach", "Raw viewer step tree".
- "action_description": what they did in the block, 1-3 sentences, in order, with exact values and names and how \
it ended (sent, saved, decided, left unfinished); short detours in a few words. From the steps' action_description.
- "content_description": what was on screen, 1-2 sentences: what the pages, documents, emails or chats were about. \
From the steps' content_description. Not what they did.
- "where": the main places it happened, from its steps' where, most-used first, " | "-separated, at most 3, \
e.g. "Chrome · linkedin.com/in/jessetinsley | Chrome · linkedin.com/notifications".
- "objects": the objects the block was about, from its steps' objects: each once (merge the same thing named \
differently), most important first, at most 8, "; "-separated, "type: label [id]" with ids copied exactly as the \
steps give them. Leave out the tool's own internals (capture or step numbers of a viewer). "-" if none.


Reply with ONLY a JSON object:
{"blocks": [{"from": n, "to": n, "title": "…", "action_description": "…", "content_description": "…", "where": "…", "objects": "…",
             "continues": false}]}"""

SEED_PROMPT = """Below are one person's work episodes. Propose their own labels, to be reused for every step of \
their work from now on: AREAS OF WORK (what it was for: projects, matters, parts of their life; specific to \
them, e.g. "Flat sale" rather than "Property") and ACTIVITIES (the kind of doing, e.g. "Replying to email", \
"Reviewing documents", "Researching", "Building with an AI assistant"). Each list 5-10 items, plus "Other". \
Names: 1-4 words, distinct, stable.

Reply with ONLY: {"areas": [{"name": "…", "description": "one line"}], "activities": [{"name": "…", "description": "one line"}]}"""

BLOCK_COLS = "start ⇥ end ⇥ area ⇥ activity ⇥ action_description ⇥ captures ⇥ thread ⇥ title ⇥ content_description ⇥ where ⇥ objects ⇥ audio"

REQUIRED = ("LIVE_PROMPT", "SEED_PROMPT", "BLOCK_COLS", "DIGEST_PROMPT")


def blocks_path(day):
    return M.day_dir(day) / "blocks.tsv"


def read_blocks(day):
    p = blocks_path(day)
    out = []
    if p.exists():
        for line in p.read_text().splitlines():
            f = line.split("\t")
            if len(f) >= 6 and not line.startswith("#"):
                a, _, b = f[5].lstrip("#").partition("-")
                out.append({"start": f[0], "end": f[1], "area": f[2], "activity": f[3], "explainer": f[4],
                            "first": int(a) if a.isdigit() else None, "last": int(b.lstrip("#")) if b.lstrip("#").isdigit() else None,
                            "thread": f[6].strip() if len(f) > 6 else "", "title": f[7].strip() if len(f) > 7 else "",
                            "description": f[8].strip() if len(f) > 8 else "", "where": f[9].strip() if len(f) > 9 else "",
                            "objects": f[10].strip() if len(f) > 10 else "", "audio": f[11].strip() if len(f) > 11 else ""})
                out[-1]["action_description"], out[-1]["content_description"] = out[-1]["explainer"], out[-1]["description"]
    return out


def link_audio(day, blocks):
    """Each block's "audio": what was heard during it, by time, from the audio steps: part of it (with /
    only) or alongside, with the speech line ids, so an agent can go to the exact stretch
    (search.py --speech <first>-<last>). Joined over a block's time: one entry per source and pairing."""
    import audio_steps as AS
    con = sqlite3.connect(M.DB_PATH, timeout=60)
    AS.ensure_table(con)
    d0 = dt.datetime.combine(day, dt.time()).timestamp()
    steps = con.execute("select first_ts, last_ts, first_id, last_id, app, title, kind, pair from audio_steps "
                        "where first_ts >= ? and first_ts < ? order by first_ts", (d0, d0 + 86400)).fetchall()
    hm = lambda t: dt.datetime.fromtimestamp(t).strftime("%H:%M")
    for b in blocks:
        b["audio"] = ""
        if not steps or b.get("first") is None:
            continue
        # the block's own time (its steps' times); its capture range only when those are missing (a
        # listening step is anchored to the capture before it, which can be well before the block)
        if all(re.fullmatch(r"\d{1,2}:\d{2}", x or "") for x in (b.get("start"), b.get("end"))):
            lo = dt.datetime.combine(day, dt.time.fromisoformat(b["start"].zfill(5))).timestamp()
            hi = dt.datetime.combine(day, dt.time.fromisoformat(b["end"].zfill(5))).timestamp() + 59
        else:
            span = con.execute("select min(ts), max(ts) from events where kind='capture' and id >= ? and id <= ?",
                               (b["first"], b["last"])).fetchone()
            if span[0] is None:
                continue
            lo, hi = span
        groups = {}
        for a, z, fi, la, app, title, kind, pr in steps:
            # overlapping for real: at least half of the audio step, or 60s of it, inside the block
            if min(z, hi) - max(a, lo) < min(60, (z - a) / 2):
                continue
            part = "part" if pr in ("with", "only") else "alongside"
            g = groups.setdefault((app, AS.clean_title(title), kind, part), [a, z, fi, la])
            g[0], g[1], g[2], g[3] = min(g[0], a), max(g[1], z), min(g[2], fi), max(g[3], la)
        b["audio"] = "; ".join(
            f"{'heard alongside' if part == 'alongside' else 'part of it'}: {app} · {title[:60]} ({kind}) "
            f"{hm(a)}–{hm(z)} speech #{fi}-#{la}"
            for (app, title, kind, part), (a, z, fi, la) in sorted(groups.items(), key=lambda kv: kv[1][0]))


def write_blocks(day, blocks):
    link_audio(day, blocks)
    p = blocks_path(day)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"# Time blocks · {BLOCK_COLS}\n" + "".join(
        f"{b['start']}\t{b['end']}\t{b['area']}\t{b['activity']}\t{b['explainer']}\t#{b.get('first')}-#{b.get('last')}"
        f"\t{b.get('thread', '')}\t{_flat(b.get('title', ''))}\t{_flat(b.get('description', ''))}"
        f"\t{_flat(b.get('where', ''))}\t{_flat(b.get('objects', ''))}\t{_flat(b.get('audio', ''))}\n" for b in blocks))


def _flat(text):
    return " ".join(str(text or "").split())


def apply_labels(labels, today):
    types = M.load_types()
    mapping = {}
    for l in labels:
        kind = "areas" if l.get("kind") == "area" else "activities"
        to = (l.get("to") or "Other").strip()
        if l.get("action") == "create" and to not in {t["name"] for t in types[kind]}:
            types[kind].append({"name": to, "description": l.get("description", ""), "first_seen": today})
        mapping[(l.get("proposed") or "").strip()] = to
    M.save_types(types)
    return mapping


def seed_types(log=print):
    if M.TYPES.exists():
        return
    days = A.days_in_memory()[-7:]
    text, _, _, c = claude("sonnet", SEED_PROMPT, "\n\n".join(M.day_blocks_text(d) for d in days))
    t = reply_json(text)
    today = dt.date.today().isoformat()
    for kind in ("areas", "activities"):
        for x in t.get(kind, []):
            x["first_seen"] = today
    M.save_types({"areas": t.get("areas", []), "activities": t.get("activities", [])})
    log(f"work types seeded · {len(t.get('areas', []))} areas, {len(t.get('activities', []))} activities · ${c:.3f}")


def _step_ids(caps):
    return [int(x) for x in re.findall(r"\d+", caps or "")]


def _none(x):
    x = " ".join(str(x or "").split())
    return "" if x in ("-", "—", "none") else x


def make_blocks(steps, last_block=None, today=None):
    """Steps (time, where, what, objects, captures) -> blocks, one Sonnet call. Blocks are consecutive runs of
    steps chosen by the model; code fills times and capture ranges and makes sure every step is in a block.
    -> (blocks, continues_last, cost)"""
    if not steps:
        return [], False, 0.0
    body = ("LAST BLOCK:\n" + (f"{last_block['start']}–{last_block['end']} | "
                                    f"{last_block.get('title', '')} | {last_block['explainer']}"
                                    if last_block else "(none)")
            + "\n\nNEW STEPS:\n" + "\n".join(f"{n}. [{_kind_of_step(s)}] {s[0]} | {s[1]} | {s[2]} | {s[3] or '-'} | {s[4] or '-'}"
                                                for n, s in enumerate(steps, 1)))
    text, _, _, cost = claude("sonnet", LIVE_PROMPT, body)
    r = reply_json(text)
    new = []                                       # blocks no longer carry an area
    if new:
        types = M.load_types()
        types["areas"] += [{"name": a["name"], "description": a.get("description", ""), "first_seen": today or ""} for a in new]
        M.save_types(types)
    # every step in exactly one block: sort by start, close gaps by extending the previous block, clamp to range
    raw = sorted((b for b in r.get("blocks", []) if isinstance(b.get("from"), int)), key=lambda b: b["from"])
    n, out, nxt = len(steps), [], 1
    for k, b in enumerate(raw):
        lo = nxt
        hi = min(n, max(lo, b.get("to") or lo))
        if k + 1 == len(raw):
            hi = n
        elif raw[k + 1]["from"] > hi + 1:
            hi = raw[k + 1]["from"] - 1          # a gap the model left: the earlier block keeps those steps
        if lo > n:
            break
        out.append(dict(b, lo=lo, hi=hi))
        nxt = hi + 1
    if not out:
        out = [{"lo": 1, "hi": n, "action_description": steps[0][2]}]
    blocks = []
    for b in out:
        mine = steps[b["lo"] - 1: b["hi"]]
        ids = [i for s in mine for i in _step_ids(s[5])]
        times = [t for s in mine for t in re.findall(r"\d{1,2}:\d{2}", s[0])]
        summary = (b.get("action_description") or b.get("summary") or b.get("what") or "").strip()
        blocks.append({"start": times[0] if times else "", "end": times[-1] if times else "", "area": "",
                       "activity": "", "explainer": summary, "title": (b.get("title") or "").strip(),
                       "description": (b.get("content_description") or b.get("description") or "").strip(), "where": _none(b.get("where")),
                       "objects": _none(b.get("objects")), "first": min(ids) if ids else None,
                       "last": max(ids) if ids else None, "continues": bool(b.get("continues"))})
    return blocks, bool(blocks and blocks[0]["continues"] and last_block), cost


INPUT_TRIGGERS = ("typed", "enter", "cmd+v", "cmd+s", "cmd+enter", "ctrl+v", "ctrl+s")
ACTION_TARGETS = ("button", "menu item", "check box", "checkbox", "radio button", "toggle", "pop up button")
NAV_BUTTONS = ("reload", "back", "forward", "new tab", "close tab", "close", "minimize", "zoom", "full screen")


def _kind_of_step(s):
    """[doing] / [looking] for screen steps (from their captures); [heard] / [alongside] for audio steps."""
    if s[2].startswith("🎙 heard alongside"):
        return "alongside"
    if s[2].startswith("🎙"):
        return "heard"
    return "doing" if _doing(s[5]) else "looking"


def _doing(caps):
    """A step is [doing] if, in its captures, they typed, pasted, pressed Enter, saved or clicked a button."""
    ids = _step_ids(caps)
    if not ids:
        return False
    import sqlite3
    con = sqlite3.connect(M.DB_PATH, timeout=30)
    rows = con.execute("select kind, trigger, target from events where id between ? and ? and kind in ('capture', 'click')",
                       (min(ids), max(ids))).fetchall()
    for kind, trig, target in rows:
        if kind == "capture" and any(t in (trig or "") for t in INPUT_TRIGGERS):
            return True
        t = (target or "").lower()
        if t.startswith(ACTION_TARGETS) and not any(f'"{n}' in t for n in NAV_BUTTONS):   # browser/window controls are moving around
            return True
    return False


def live_review(day, new_steps, log=print):
    """After each memory update: extend the day's blocks with the new steps. Sonnet, one call.
    Workflows, habits and tasks are found once a day, in the evening (find_items)."""
    if not new_steps:
        return 0.0
    blocks = read_blocks(day)
    made, cont, cost = make_blocks(new_steps, blocks[-1] if blocks else None, day.isoformat())
    if cont:
        b = made.pop(0)
        blocks[-1].update(end=b["end"] or blocks[-1]["end"], last=b["last"] or blocks[-1]["last"],
                          explainer=b["explainer"] or blocks[-1]["explainer"], title=b.get("title") or blocks[-1].get("title", ""),
                          description=b.get("description") or blocks[-1].get("description", ""),
                          where=b.get("where") or blocks[-1].get("where", ""), objects=b.get("objects") or blocks[-1].get("objects", ""))
    blocks = blocks + made
    # (finding pieces of work across days is the look-back's job, written to memory/inferred/)
    write_blocks(day, blocks)
    log(f"live review · {len(made) + cont} block(s) for {len(new_steps)} steps · ${cost:.3f}")
    return cost


def rebuild_blocks(day, log=print, chunk=150):
    """Re-make a whole day's blocks from its steps (e.g. after the block rule changes)."""
    steps = [tuple(s[k] for k in M.STEP_COLS) for s in M.read_steps_tsv(M.day_dir(day) / "steps.tsv")]
    steps.sort(key=lambda s: (_step_ids(s[5]) or [0])[0])
    blocks, total = [], 0.0
    for k in range(0, len(steps), chunk):
        made, cont, cost = make_blocks(steps[k:k + chunk], blocks[-1] if blocks else None, day.isoformat())
        total += cost
        if cont:
            b = made.pop(0)
            blocks[-1].update(end=b["end"] or blocks[-1]["end"], last=b["last"] or blocks[-1]["last"],
                              explainer=b["explainer"] or blocks[-1]["explainer"], title=b.get("title") or blocks[-1].get("title", ""),
                              description=b.get("description") or blocks[-1].get("description", ""),
                              where=b.get("where") or blocks[-1].get("where", ""), objects=b.get("objects") or blocks[-1].get("objects", ""))
        blocks += made
    for b, first in ((b, next((st for st in steps if _step_ids(st[5]) and _step_ids(st[5])[0] == b.get("first")), None)) for b in blocks):
        if not b["explainer"] and first:
            b["explainer"] = first[2]
    p = blocks_path(day)
    if p.exists() and not p.with_name("blocks.prev.tsv").exists():
        p.with_name("blocks.prev.tsv").write_text(p.read_text())
    write_blocks(day, blocks)
    log(f"{day}: {len(steps)} steps → {len(blocks)} blocks · ${total:.3f}")
    return blocks, total


# Parts of the day, by when a block starts (minutes after midnight). The day page (today.html) groups its calendar
# by these, and the digest writes a few bullets for each.
PARTS = [(0, "Early morning"), (7 * 60, "Morning"), (10 * 60, "Late morning"), (12 * 60 + 30, "Afternoon"),
         (16 * 60 + 15, "End of day"), (19 * 60, "Evening")]


def part_of(minute):
    name = PARTS[0][1]
    for start, n in PARTS:
        if minute >= start:
            name = n
    return name


def _hm_min(s):
    try:
        h, m = s.split(":")[:2]
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return 0


DIGEST_PROMPT = """Below are one person's time blocks for one day, grouped into parts of the day (part | start | end | \
area of work | activity | what was done | minutes). Summarise the day very lightly, for them to glance at later \
("on Monday I did…").

Reply with ONLY a JSON object:
{"headline": "max 10 words: the 1-2 things the day was mostly about",
 "parts": {"<part name exactly as given>": ["bullet", "…"]},
 "areas": [{"area": "exact area name as given", "summary": "max 12 words: the main thing done, as a short phrase, no full stop",
            "delegable": 0-100, "delegable_why": "max 10 words"}]}
"parts": every part below, each 1-4 bullets of what they did in it, the biggest first. A bullet is max 8 words, \
starts with a past-tense verb or the thing worked on ("Fixed the Aldermoor import", "Corvane: call and fixes"), \
no full stop. Merge blocks about the same thing into one bullet; leave out tiny ones when a part is busy; a short \
part gets one bullet.
Include every area below. Write like a quick diary note: "Replied to the supplier about the delayed order", not a report.
"delegable" is how much of that area's work on this day an AI agent with access to their apps could have done for \
them, judged from what was actually done: looking things up, re-reading to get back up to speed, drafting from \
notes, sorting and checking score high; design and product decisions, positions, conversations and personal \
browsing score low. "delegable_why" names what it could or couldn't take, e.g. "Research yes; the positioning \
is yours"."""

DIGEST_EVERY_S = 3600          # today's digest is refreshed at most hourly


def digest_path(day):
    return M.day_dir(day) / "digest.json"


def block_minutes(b):
    try:
        s_ = dt.datetime.strptime(b["start"], "%H:%M")
        e_ = dt.datetime.strptime(b["end"], "%H:%M")
        return max(1.0, (e_ - s_).total_seconds() / 60)
    except ValueError:
        return 1.0


def day_digest(day, log=print, force=False):
    """A light summary of the day from its time blocks: a headline, a few bullets per part of the day (the day
    page's calendar) and a phrase per area. Sonnet.

    TODO (cost, 2 Dec 2026): auto.py's day stage calls this every 30 min with force=True, and each call resends the
    whole day, so it grows to ~$0.03 a run by the afternoon (~$0.40-0.60 a day). Cheaper later: keep the bullets of
    parts that have ended and only re-summarise the current part (and the headline), or refresh hourly."""
    bp, dp = blocks_path(day), digest_path(day)
    if not bp.exists():
        return 0.0
    if dp.exists() and not force:
        fresh = dp.stat().st_mtime >= bp.stat().st_mtime
        recent = day == dt.date.today() and time.time() - dp.stat().st_mtime < DIGEST_EVERY_S
        if fresh or recent:
            return 0.0
    blocks = read_blocks(day)
    if not blocks:
        return 0.0
    lines = "\n".join(f"{part_of(_hm_min(b['start']))} | {b['start']} | {b['end']} | {b['area']} | {b['activity']} | {b['explainer']} | {block_minutes(b):.0f}" for b in blocks)
    text, _, _, cost = claude("sonnet", DIGEST_PROMPT, lines)
    d = reply_json(text)
    d["updated"] = time.time()
    dp.write_text(json.dumps(d, indent=1, ensure_ascii=False))
    log(f"day digest · {day} · ${cost:.3f}")
    return cost







# DEPRECATED (2026-11-30): the evening review (find_items / evening: workflows, habits, tasks, agents in one Opus call
# over a day's blocks and steps) is due to be replaced by the look-back agent (identify_threads.py) and suggestions built from
# its threads in memory/inferred/. Still runs for now; remove once the look-back produces suggestions.


def remove_item(iid):
    for ext in ("json", "md"):
        (ITEMS / f"{iid}.{ext}").unlink(missing_ok=True)
    (A.TASKS / f"{iid}.json").unlink(missing_ok=True)
    st = A.load_state()
    if st.pop(iid, None) is not None:
        A.save_state(st)










def evening(log=print):
    """19:00: bring memory up to date for every day since the last evening run (the usual live update, once more).
    Finding workflows, habits, tasks and agent cards (find_items / go_deeper, Opus) was removed on 2026-12-01:
    threads, agent ideas and maps (identify_threads.py, identify_agent_ideas.py, create_process_maps.py) replaced them. Then topics for every ended day
    that has none yet (topics.py)."""
    state = load_state()
    today = dt.date.today()
    since = dt.date.fromisoformat(state["last_review"]) if state.get("last_review") else today - dt.timedelta(days=FIRST_LOOKBACK_DAYS - 1)
    days = [since + dt.timedelta(days=i) for i in range((today - since).days + 1)]
    M.refresh(days, log)
    cost = 0.0
    try:                                   # topics: every ended day without them gets them, once (topics.py, Sonnet)
        import topics
        cost = topics.pending(log)
    except Exception as e:
        log(f"topics failed: {e}")
    state.update(last_review=today.isoformat(), last_cost=round(cost, 4))
    REG.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1))
    log(f"evening done · memory brought up to date for {len(days)} day(s) · topics ${cost:.3f}")
    return cost


if __name__ == "__main__":
    evening()
