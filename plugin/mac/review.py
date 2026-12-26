"""Reviews over memory as you work, plus the evening catch-up.

  EVERY HOUR there is something new (auto.py), or when asked (Update now, on the Watch page): update_day, for today
  and whatever the last recorded day before it still had waiting:
      make_blocks (Sonnet, Haiku): the steps since the last block become blocks with explainers
      tag_day (Haiku): the new blocks' topics and the day's summary, in one call
      day_digest (Haiku): the summary alone, when only that is out of date
  EVERY EVENING (evening, 19:00):
      memory brought up to date (the usual live update, once more)

The old registry (features/registry/, workflows, habits, tasks and agent cards found by find_items / go_deeper) is no
longer written. load_items() still reads what is there for the pages that show it.

    python review.py            run the evening catch-up now
"""

import contextlib
import datetime as dt
import fcntl
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

import ai_tasks as A
import memory_build as M
from workflows import claude, reply_json

REG = Path.home() / ".delegate" / "features" / "registry"
ITEMS = REG / "items"
STATE = REG / "state.json"
FIRST_LOOKBACK_DAYS = 7



# ---------------------------------------------------------------------------------------------- registry

def load_items():
    ITEMS.mkdir(parents=True, exist_ok=True)
    return {p.stem: json.loads(p.read_text()) for p in ITEMS.glob("*.json")}










def load_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


# ---------------------------------------------------------------------------------------------- live review

LIVE_PROMPT = """You keep one person's work record up to date as they work. Below: the LAST BLOCK already written (if any), and \
their NEW STEPS, numbered, in order (n. [doing|looking] time | where | action_description | content_description | objects). [doing] means they typed, \
pasted, pressed Enter, saved or clicked a button in that step; [looking] means they only read, scrolled, watched \
or moved around.

Group the new steps into BLOCKS: stretches of work with one purpose, in time order.
- Blocks are consecutive runs of step numbers. Together they cover EVERY new step, each step in exactly one block.
- Start a new block only when the purpose changes: a different piece of work or goal. Not when the app, window or \
kind of doing changes (asking, reading, building and checking the same thing is one block).
- Every block is about one thing. A step about a different thing starts a new block, however short: a glance at a \
feed, a reply read in another conversation, a message sent about something else. Going back to the earlier work \
starts another new block.
- Steps marked [heard] (their action starts with 🎙) are what was heard at that time, part of what they were \
doing: a call they were in or worked on, a video they watched, or a call / video with nothing else on screen. \
A call or video with nothing else happening can be a block of its own.
- Steps marked [alongside] ("🎙 heard alongside") were playing while they did something unrelated: NOT part of \
the work. Put each in the block around it (they never start or split a block).

For each block give its step range and a title: 2-6 words naming the work, like a label, e.g. "Jesse Tinsley \
LinkedIn outreach", "Raw viewer step tree".
Reply with ONLY tab-separated lines, one per block, in order, no header:
from<TAB>to<TAB>title
Put "+" before the first block's "from" when its steps carry on the LAST BLOCK's purpose."""

# The second part, a call of its own (sort_blocks, hourly): each new block's topic and, in the same answer, the day's
# summary (DIGEST_PROMPT). These instructions and the topics so far (tags.topic_list) are the system prompt.
TOPIC_PROMPT = """Below are {new} of one person's work, each with {given}. Give each block its topic, from TOPICS below.
- Judge each block by its own {own}: what the pages, files, chats and videos in them are about. The blocks around it \
are often about something else, and a tag given earlier can be wrong: never give a block a topic because the block before \
it has it. The topic's name and about must describe this block's own content; when none does, give a new topic.
- topic: the thing the time was about, kept across days: a customer, a case, a part of a project, a document, a \
chore, a pastime. A project with many parts (a product, a large matter) is an area, and its topics are its parts: \
a page, a feature, a pipeline, a launch, the install. Never the whole project as one topic. Its name and then \
its code, both copied from its line (<name> · T3), when it is the same thing, even days apart. Only if none fits, a new topic: the first \
time write "T<n>=<name>=<area>=<about>" (<n> is the NEXT FREE CODE; \
an area from AREAS, or a new broad one by what the work serves; about: one line on what it is and any other name it goes by), named so the same thing on another day \
gets the same topic, and "<name> · T<n>" for later blocks; the next new one takes the number after it, and so on. \
A topic's about says what it covers: the same thing under another name (renamed, a nickname, a part of it) keeps its code. When a known \
topic shows up under a new name, write "T3=<its name>=<its area>=<about with the new name added>" once. Name a \
topic and an area from the work's own content (the business, customer, case or document in its own \
apps), never from a request typed to an AI assistant (Claude, ChatGPT) about it: what someone asks an assistant to \
do, test or check belongs to that chat's topic, not to the work it mentions.
{reply} tab-separated lines, one per block, in the blocks' order: block number<TAB>the block's #id, as given after its \
number<TAB>topic name · T3
Always write the topic's name in front of its code, never a code alone. A topic that is not in TOPICS must be written \
out in full the first time (T<n>=<name>=<area>=<about>). Make a new topic only for something likely to come up again on \
other days or that took real time; a single video, search, post or glance goes under the standing topic for that kind \
of thing."""

# The third part: what each block did and showed, written from its steps once the blocks are decided (Haiku).
DESCRIBE_PROMPT = """Below are blocks of one person's work, each with its steps (n. [kind] time | where | \
action_description | content_description | objects). For each block write:
- action_description: what they did, 1-3 sentences, in order, with exact values and names and how it ended (sent, \
saved, decided, left unfinished): "sent" or "replied" only when a step says it was sent. Steps that begin "Claude " \
were done by Claude, the AI assistant, on their computer: write those as Claude's ("Claude replied to …"), not \
theirs. When someone else is involved, say briefly what they said or asked, not only what \
the person did. What was heard alongside other work ([alongside] steps) is not part of it.
- content_description: what was on screen, 1-2 sentences: what the pages, documents, emails or chats were about. Not \
what they did.
Reply with ONLY tab-separated lines, one per block, in the blocks' order: block number<TAB>the block's #id, as given \
after its number<TAB>action_description<TAB>content_description"""

SEED_PROMPT = """Below are one person's work episodes. Propose their own labels, to be reused for every step of \
their work from now on: AREAS OF WORK (what it was for: projects, matters, parts of their life; specific to \
them, e.g. "Flat sale" rather than "Property") and ACTIVITIES (the kind of doing, e.g. "Replying to email", \
"Reviewing documents", "Researching", "Building with an AI assistant"). Each list 5-10 items, plus "Other". \
Names: 1-4 words, distinct, stable.

Reply with ONLY: {"areas": [{"name": "…", "description": "one line"}], "activities": [{"name": "…", "description": "one line"}]}"""

BLOCK_COLS = "start ⇥ end ⇥ area ⇥ activity ⇥ action_description ⇥ captures ⇥ thread ⇥ title ⇥ content_description ⇥ where ⇥ objects ⇥ audio ⇥ topic ⇥ thread_now"

REQUIRED = ("LIVE_PROMPT", "TOPIC_PROMPT", "DESCRIBE_PROMPT", "SEED_PROMPT", "BLOCK_COLS", "DIGEST_PROMPT")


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
                            "objects": f[10].strip() if len(f) > 10 else "", "audio": f[11].strip() if len(f) > 11 else "",
                            "topic": f[12].strip() if len(f) > 12 else "", "thread_now": f[13].strip() if len(f) > 13 else ""})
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
        f"{b['start']}\t{b['end']}\t{b['area']}\t{b['activity']}\t{_flat(b['explainer'])}\t#{b.get('first')}-#{b.get('last')}"
        f"\t{b.get('thread', '')}\t{_flat(b.get('title', ''))}\t{_flat(b.get('description', ''))}"
        f"\t{_flat(b.get('where', ''))}\t{_flat(b.get('objects', ''))}\t{_flat(b.get('audio', ''))}"
        f"\t{b.get('topic', '')}\t{_flat(b.get('thread_now', ''))}\n" for b in blocks))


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
    log_text = "\n\n".join(filter(None, (M.day_blocks_text(d).strip() for d in days)))
    if not log_text:                                       # the first day, before any block: nothing to read yet
        return
    text, _, _, c = claude("sonnet", SEED_PROMPT, log_text)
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


def _step_line(n, s):
    return f"{n}. [{_kind_of_step(s)}] {s[0]} | {s[1]} | {s[2]} | {s[3] or '-'} | {s[4] or '-'}"


def _fill(b):
    """A block's times, capture range, where and objects, from its steps (code, not the model)."""
    st = b["steps"]
    ids = [i for s in st for i in _step_ids(s[5])]
    times = [t for s in st for t in re.findall(r"(\d{1,2}:\d{2})(?::\d{2})?", s[0])
             if int(t.split(":")[0]) < 24 and int(t.split(":")[1]) < 60]     # "19:49:00–49:10" ends in min:sec
    wh = {}
    for s in st:
        if s[1]:
            wh[s[1]] = wh.get(s[1], 0) + 1
    obj = {}
    for s in st:
        for o in re.split(r";\s*", s[4] or ""):
            o = o.strip()
            if o and o != "-":
                obj.setdefault(re.sub(r"\s*\[.*?\]\s*", "", o).lower(), [o, 0])[1] += 1
    b.update(first=min(ids) if ids else None, last=max(ids) if ids else None, start=times[0] if times else "",
             end=times[-1] if times else "", area="", activity="",
             where=" | ".join(w for w, _ in sorted(wh.items(), key=lambda kv: -kv[1])[:3]) or "-",
             objects="; ".join(v[0] for v in sorted(obj.values(), key=lambda v: -v[1])[:8]) or "-")
    b.setdefault("explainer", st[0][2] if st else "")
    b.setdefault("description", "")
    return b


SPLIT_MODEL, SPLIT_EFFORT = "sonnet", "low"


def _split_lines(text, n):
    """The split's reply -> (its blocks as from, to, title and carries on; whether every line could be read and they
    run from step 1 to step n). The "+" sometimes comes in a column of its own."""
    raw, whole = [], True
    for ln in text.splitlines():
        if not ln.strip() or ln.startswith("```"):
            continue
        c = [x.strip() for x in re.sub(r"^\s*\+\s*", "+", ln).split("\t")]
        if len(c) >= 2 and re.match(r"\+?\d+$", c[0]) and c[1].isdigit():
            raw.append({"from": int(c[0].lstrip("+")), "to": int(c[1]), "title": c[2] if len(c) > 2 else "",
                        "cont": c[0].startswith("+")})
        else:
            whole = False
    raw.sort(key=lambda b: b["from"])
    return raw, bool(whole and raw and raw[0]["from"] == 1 and raw[-1]["to"] == n and all(b["title"] for b in raw))


def split_blocks(steps, last_block=None, before=None):
    """Part 1 of block making: steps (time, where, what, on screen, objects, captures) -> blocks, one Sonnet call that
    gives only each block's step range and title (the rest is filled in later). `before`: the steps just before these,
    for context only, when the block they belong to isn't written yet (a rebuild's chunks run side by side).
    -> (blocks, continues_last, cost); each block carries its "steps"."""
    if not steps:
        return [], False, 0.0
    if before:
        head = ("LAST BLOCK: not written yet. These are the steps just before the new ones, for context only: they "
                "are already in another block, so don't put them in any block. If the first new steps carry on the "
                "work these end with, put \"+\" before the first block's from.\n"
                + "\n".join(_step_line("-", x) for x in before))
    else:
        head = "LAST BLOCK:\n" + (f"{last_block['start']}–{last_block['end']} | {last_block.get('title', '')} | "
                                  f"{last_block['explainer']}" if last_block else "(none)")
    body = head + "\n\nNEW STEPS:\n" + "\n".join(_step_line(n, s) for n, s in enumerate(steps, 1))
    cost = 0.0
    for _ in range(2):                             # a reply that can't be read, or stops short, is asked for once more
        text, _, _, c = claude(SPLIT_MODEL, LIVE_PROMPT, body, effort=SPLIT_EFFORT, call="split")
        cost += c
        raw, whole = _split_lines(text, len(steps))
        if whole:
            break
    n, out, nxt = len(steps), [], 1                # every step in exactly one block: gaps go to the block before
    for k, b in enumerate(raw):
        lo = nxt
        hi = n if k + 1 == len(raw) else max(lo, min(b["to"], raw[k + 1]["from"] - 1))
        if lo > n:
            break
        out.append(dict(b, lo=lo, hi=hi))
        nxt = hi + 1
    if not out:
        out = [{"lo": 1, "hi": n, "title": "", "cont": False}]
    blocks = [_fill({"title": b["title"], "steps": steps[b["lo"] - 1:b["hi"]], "continues": b["cont"]}) for b in out]
    return blocks, bool(blocks and blocks[0]["continues"] and (last_block or before)), cost


SORT_MODEL, SORT_EFFORT = "haiku", "medium"
# at the very end: after the long list of topics, half the answers stopped at the topic lines without it (22 Dec 2026)
BOTH_END = "\n\nAnswer both parts: the {n} topic line(s), then a line with only SUMMARY, then the day's summary as the JSON object."


def _day_lines(blocks, areas, short=False):
    """THE DAY SO FAR, for the summary: a line per block. areas: {topic id: area}; a block not sorted yet says so.
    short: titles, with the start of what was done for blocks of 4 minutes or more: under half the text."""
    said = lambda b: b["explainer"] if not short or not b.get("title") else (  # noqa: E731
        b["title"] + (f": {b['explainer'][:160]}" if block_minutes(b) >= 4 else ""))
    return "\n".join(f"{part_of(_hm_min(b['start']))} | {b['start']} | {b['end']} | "
                     f"{areas.get(b['topic'], '') if b.get('topic') else '(new block: the area of the topic you give it)'} | "
                     f"{said(b)} | {block_minutes(b):.0f}" for b in blocks)


STEPS_GIVEN = {"given": "its steps (n. [kind] time | where | action_description | content_description | objects)", "own": "steps"}
NOTES_GIVEN = {"given": "what they did, what was on screen and where", "own": "notes"}


def sort_new(day, blocks, effort=SORT_EFFORT):
    """The topics alone, every 10 minutes while a trial of the quick look is on (update_blocks): from the blocks' descriptions, not their steps, and a short
    list of topics. A fraction of what sort_blocks reads. -> cost"""
    import tags
    cost, left = 0.0, list(blocks)
    for go in range(3):
        if not left:
            break
        listed, codes, names = tags.topic_list(day, left)
        body = "\n\n".join(f"BLOCK {n} · #{b['first']}\ntitle: {b.get('title', '')}\ndid: {b.get('explainer', '')}\non screen: {b.get('description', '')}"
                            f"\nwhere: {b.get('where', '')[:200]}" for n, b in enumerate(left, 1))
        reply, _, _, c = claude(SORT_MODEL, TOPIC_PROMPT.format(new="blocks", reply="Reply with ONLY", **NOTES_GIVEN) + "\n\n" + listed, body,
                                effort=effort, call="topics")
        cost += c
        got = tags.read_lines(reply, left, codes, names, strict=go < 2)
        tags.apply(got, day, codes)
        left = [b for b in left if b["first"] not in {x["first"] for x, _ in got}]
    for b in left:
        b["topic"] = "unsorted"
    return cost


def sort_blocks(day, blocks, so_far=None):
    """Part 2: one Haiku call gives each block its topic, from its steps and the topics so far (tags.topic_list), and,
    with so_far (all the day's blocks, these included), sums up the day in the same answer. A block whose line is
    missing, names another block or gives a new topic without writing it out is asked again (its topic only).
    -> (cost, the summary, or None when there is none or it can't be read)"""
    import tags
    cost, digest, left = 0.0, None, list(blocks)
    for go in range(3):
        if not left:
            break
        listed, codes, names = tags.topic_list(day)
        body = "\n\n".join(f"BLOCK {n} · #{b['first']} · {b.get('title', '')}\n"
                            + "\n".join(_step_line(k, x) for k, x in enumerate(b["steps"], 1)) for n, b in enumerate(left, 1))
        both = go == 0 and so_far
        if both:
            system = ("Two jobs. FIRST: " + TOPIC_PROMPT.format(new="NEW BLOCKS", reply="First, the topics:", **STEPS_GIVEN).replace("Below", "below", 1)
                      + "\n\nSECOND, after a line with only SUMMARY: " + DIGEST_PROMPT)
            body = "NEW BLOCKS:\n\n" + body + "\n\n" + DAY_HEAD + _day_lines(so_far, tags.areas()) + BOTH_END.format(n=len(left))
        else:
            system = TOPIC_PROMPT.format(new="blocks", reply="Reply with ONLY", **STEPS_GIVEN)
        reply, _, _, c = claude(SORT_MODEL, system + "\n\n" + listed, body, effort=SORT_EFFORT, call="sort" if both else None)
        cost += c
        if both:
            digest = _read_digest(reply)
        got = tags.read_lines(reply, left, codes, names, strict=go < 2)
        tags.apply(got, day, codes)
        left = [b for b in left if b["first"] not in {x["first"] for x, _ in got}]
    for b in left:
        b["topic"] = "unsorted"
    return cost, digest


def read_block(a, steps=True):
    """One block in full (the block containing capture a["first"]), with its steps unless steps=False."""
    n = int(re.sub(r"\D", "", str(a.get("first", ""))) or 0)
    for d in M.all_days():
        for b in read_blocks(d):
            if b.get("first") and b["first"] <= n <= (b.get("last") or b["first"]):
                rows = [] if not steps else [s for s in M.read_steps_tsv(M.day_dir(d) / "steps.tsv")
                         if re.findall(r"\d+", s["captures"]) and b["first"] <= int(re.findall(r"\d+", s["captures"])[0]) <= b["last"]]
                return (f"block #{b['first']}–#{b['last']} · {d} {b['start']}–{b['end']} · {b.get('title', '')}\n"
                        f"action: {b['explainer']}\ncontent: {b.get('description', '')}\nwhere: {b.get('where', '')}\n"
                        f"objects: {b.get('objects', '')}" + ("" if not rows else "\nsteps:\n"
                        + "\n".join(f"  {s['time']} | {s['where']} | {s['action_description']} | {s['content_description'] or '-'} | "
                                    f"{s['objects'] or '-'} | #{s['captures']}" for s in rows)))
    return f"no block contains capture {n}"


DESCRIBE_BATCH = 15


def describe_blocks(blocks, workers=8):
    """Part 3: each block's action and content descriptions, written by Haiku from its steps, in parallel batches.
    Each line of the answer names its block twice, by number and by #id (the block's first capture): a line is used
    only when both agree, so one slip in the numbering can't shift the rest of a batch onto the wrong blocks. A
    batch with lines that don't agree is asked again in smaller batches. -> cost"""
    from concurrent.futures import ThreadPoolExecutor
    todo = [b for b in blocks if b.get("steps")]
    for b in todo:
        b["_described"] = False

    def one(batch):
        body = "\n\n".join(f"BLOCK {n} · #{b.get('first')} · {b.get('title', '')}\n"
                            + "\n".join(_step_line(k, s) for k, s in enumerate(b["steps"], 1))
                            for n, b in enumerate(batch, 1))
        text, _, _, cost = claude("haiku", DESCRIBE_PROMPT, body, call="describe")
        for ln in text.splitlines():
            c = ln.split("\t")
            m = re.match(r"\s*(?:BLOCK\s*)?(\d+)\s*$", c[0]) if c else None
            if not m or len(c) < 4 or not 1 <= int(m.group(1)) <= len(batch):
                continue
            b = batch[int(m.group(1)) - 1]
            if re.sub(r"\D", "", c[1]) != str(b.get("first")):          # number and #id disagree: not this block
                continue
            b["explainer"], b["description"] = _flat(c[2]) or b["explainer"], _flat(c[3])
            b["_described"] = True
        return cost
    cost = 0.0
    for size in (DESCRIBE_BATCH, 5, 1):            # again, in smaller batches, for any block left out or mismatched
        left = [b for b in todo if not b["_described"]]
        batches = [left[i:i + size] for i in range(0, len(left), size)]
        if not batches:
            break
        with ThreadPoolExecutor(max_workers=min(workers, len(batches))) as ex:
            cost += sum(ex.map(one, batches))
    for b in todo:
        b.pop("_described", None)
    return cost


def redescribe(day, log=print):
    """Write a day's block descriptions again from their steps (the third part only): the blocks, their tags and
    threads stay as they are. -> (blocks described, how many changed, cost)"""
    blocks = [b for b in read_blocks(day) if b.get("first") and b.get("last")]
    before = {b["first"]: b.get("explainer", "") for b in blocks}
    steps = [tuple(s[k] for k in M.STEP_COLS) for s in M.read_steps_tsv(M.day_dir(day) / "steps.tsv")]
    steps = [s for s in steps if _step_ids(s[5])]
    for b in blocks:
        b["steps"] = [s for s in steps if b["first"] <= _step_ids(s[5])[0] <= b["last"]]
    cost = describe_blocks(blocks)
    for b in blocks:
        b.pop("steps", None)
    write_blocks(day, blocks)
    M.write_day_views(day)
    changed = sum(1 for b in blocks if b.get("explainer", "") != before[b["first"]])
    log(f"{day}: {len(blocks)} block(s) described again · ${cost:.3f}")
    return len(blocks), changed, cost
    cost = 0.0
    for attempt in range(2):                       # once more for any block the answer left out
        left = [b for b in todo if not b["_described"]]
        batches = [left[i:i + DESCRIBE_BATCH] for i in range(0, len(left), DESCRIBE_BATCH)]
        if not batches:
            break
        with ThreadPoolExecutor(max_workers=min(workers, len(batches))) as ex:
            cost += sum(ex.map(one, batches))
    for b in todo:
        b.pop("_described", None)
    return cost


def _steps_of(day, first, last):
    """The day's steps whose first capture is in first..last (a block written earlier)."""
    out = [tuple(s[k] for k in M.STEP_COLS) for s in M.read_steps_tsv(M.day_dir(day) / "steps.tsv")]
    return [s for s in out if _step_ids(s[5]) and first <= _step_ids(s[5])[0] <= last]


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


@contextlib.contextmanager
def _writing():
    """One writer of blocks at a time, across threads and processes (the live update, the tagging, a run by hand)."""
    with open(M.DATA_DIR / "blocks.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def live_review(day, new_steps, log=print):
    """Extend the day's blocks with the new steps, in two parts: split (Sonnet: step
    ranges and titles) and describe (Haiku). Their topics come next (tag_day): until then a block's topic is empty and the pages say "Not sorted yet"."""
    with _writing():
        return _live_review(day, new_steps, log)


def _live_review(day, new_steps, log):
    if not new_steps:
        return 0.0
    if (M.DATA_DIR / "rebuilding").exists():      # a rebuild is running: it picks these steps up when it ends
        log("live review held: blocks are being rebuilt")
        return 0.0
    blocks = read_blocks(day)
    made, cont, c1 = split_blocks(new_steps, blocks[-1] if blocks else None)
    redo = []
    if cont and blocks and made:                   # the first new block carries on the last one: one block, described again
        b, last = made.pop(0), blocks[-1]
        merged = _fill({"title": last.get("title") or b["title"], "steps": _steps_of(day, last["first"], last["last"]) + b["steps"]})
        merged.update(topic=last.get("topic", ""), thread=last.get("thread", ""), thread_now=last.get("thread_now", ""))
        blocks[-1] = merged
        redo = [merged]
    c3 = describe_blocks(redo + made)
    write_blocks(day, blocks + made)
    log(f"live review · {len(made) + cont} block(s) for {len(new_steps)} steps · split ${c1:.3f} · describe ${c3:.3f}")
    return c1 + c3


# steps in one split at most. Given a busy hour whole (66 to 123 steps), Sonnet sometimes put an hour and a half of
# different work in one block; in groups of 40 it made the same blocks as every 15 minutes did (19 Dec's day, 22 Dec 2026)
SPLIT_STEPS = 40


def pending_steps(day, blocks=None):
    """The day's steps that are in no block yet: the ones after its last block."""
    done = max((b["last"] or 0 for b in (read_blocks(day) if blocks is None else blocks)), default=0)
    return _steps_of(day, done + 1, float("inf"))


def make_blocks(day, log=print):
    """Put the day's steps so far into blocks, picking up where the last block ends, whatever wrote it. Saved a group
    at a time, so a call that fails loses nothing: the rest are done next time. -> cost"""
    cost = 0.0
    with _writing():
        if (M.DATA_DIR / "rebuilding").exists():
            return 0.0
        todo = pending_steps(day)
        n = -(-len(todo) // SPLIT_STEPS)                   # even groups: never a last one of a step or two
        for k in range(n):
            cost += _live_review(day, todo[k * len(todo) // n:(k + 1) * len(todo) // n], log)
    return cost


UPDATE = M.DATA_DIR / "day_update.json"    # {"last": the last update that finished, "running": since when, "failed": when}


def _update_state(**k):
    try:
        st = json.loads(UPDATE.read_text())
    except (OSError, ValueError):
        st = {}
    st = {x: v for x, v in {**st, **k}.items() if v}
    tmp = UPDATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    tmp.replace(UPDATE)


def update_day(day, log=print):
    """The hourly update: blocks, then their topics and the day's summary, for the day before's leftovers and the day.
    The Watch page shows when it last finished (live_status.py)."""
    now = time.time()
    _update_state(running=now)
    try:
        seed_types(log)
        finish_days(log)
        cost = make_blocks(day, log) + tag_day(day, log) + day_digest(day, log)
        M.write_day_views(day)
    except BaseException:
        _update_state(running=None, failed=time.time())
        raise
    # a new install with no block yet has had no update: "last" would hide when the first topics come, and hold them an hour
    done = any(blocks_path(d).exists() for d in M.all_days())
    _update_state(running=None, failed=None, **({"last": time.time()} if done else {}))
    return cost


def update_blocks(day, log=print):
    """Between two hourly updates, while a trial of the quick look is on: the blocks and their topics. The day's
    summary waits for the hour."""
    cost = make_blocks(day, log) + tag_new(day, log)
    M.write_day_views(day)
    _update_state(topics=time.time(), failed=None)
    return cost


def not_sorted(day):
    """Whether the day has steps in no block, or blocks with no topic."""
    blocks = read_blocks(day)
    return any(b.get("first") and not b.get("topic") for b in blocks) or bool(pending_steps(day, blocks))


def _summary_old(day):
    bp, dp = blocks_path(day), digest_path(day)
    return bp.exists() and (not dp.exists() or dp.stat().st_mtime < bp.stat().st_mtime)


def waiting(day):
    """Whether an update would have something to do: steps in no block, or blocks with no topic, on the day or the last
    recorded one before it; or, with topics coming every 10 minutes, only the day's summary to write."""
    return any(not_sorted(d) for d in _day_before(day) + [day]) or (M.quick_on() and _summary_old(day))


def _day_before(day):
    return [d for d in M.all_days() if d < day][-1:]


SORT_MAX, SORT_STEPS = 60, 300     # blocks and steps in one call at most: an hour is about 10 blocks, a catch-up can be a day


NEW_MAX = 20             # blocks in one topics-only call


def tag_new(day, log=print):
    """Give the day's blocks that have no topic yet theirs (sort_new), without the summary. Saved a group at a time.
    -> cost"""
    import tags
    with _writing():
        if (M.DATA_DIR / "rebuilding").exists():
            return 0.0
        blocks = read_blocks(day)
        todo, cost, done = [b for b in blocks if b.get("first") and not b.get("topic")], 0.0, 0
        try:
            for k in range(0, len(todo), NEW_MAX):
                cost += sort_new(day, todo[k:k + NEW_MAX])
                write_blocks(day, blocks)
                done += 1
        finally:
            if done:
                tags.build()
    if todo:
        log(f"topics · {day} · {len(todo)} block(s) · ${cost:.3f}")
    return cost


def tag_day(day, log=print):
    """Sort the day's blocks that have no topic yet, in order, a group at a time (each needs the topics the one before
    made), and sum the day up with the last group. Each group is saved as it is done, so a call that fails loses
    nothing: the rest are sorted next time. While a trial of the quick look is on, topics come every 10 minutes and the
    summary on its own (day_digest). -> cost"""
    import tags
    if M.quick_on():
        return tag_new(day, log)
    with _writing():
        if (M.DATA_DIR / "rebuilding").exists():
            return 0.0
        blocks = read_blocks(day)
        todo = [i for i, b in enumerate(blocks) if b.get("first") and not b.get("topic")]
        if not todo:
            return 0.0
        cost, k, calls, digest = 0.0, 0, 0, None
        try:
            while k < len(todo):
                group, n = [], 0
                while k < len(todo) and (not group or (n < SORT_STEPS and len(group) < SORT_MAX)):
                    b = blocks[todo[k]]
                    b["steps"] = _steps_of(day, b["first"], b["last"])
                    group.append(b)
                    n += len(b["steps"])
                    k += 1
                c, digest = sort_blocks(day, group, blocks if k == len(todo) else None)
                cost += c
                calls += 1
                write_blocks(day, blocks)
        finally:
            if calls:
                tags.build()
        if digest:
            _save_digest(day, digest, blocks)
    log(f"sorted · {day} · {len(todo)} block(s) in {calls} call(s) · {'summary too' if digest else 'no summary'} · ${cost:.3f}")
    return cost


def finish_days(log=print):
    """The last recorded day before today: what was recorded after its last update (the Mac was closed, or the day
    ended before the hour did) gets its step notes, blocks, topics and summary."""
    for d in _day_before(dt.date.today()):
        if M.send_rest(d, log) + make_blocks(d, log) + tag_day(d, log) + day_digest(d, log):
            M.write_day_views(d)


REBUILD_WORKERS = 6      # chunks split side by side in a rebuild
CONTEXT_STEPS = 20       # steps before a chunk shown to it for context only


def rebuild_blocks(day, log=print, chunk=150):
    """Re-make a whole day's blocks from its steps: the chunks are split side by side (each shown the steps just
    before it), then sorted in order (each needs the topics the one before made), then the blocks that
    carry on across a chunk edge are joined, and all are described side by side."""
    import tags
    from concurrent.futures import ThreadPoolExecutor
    t0 = time.time()
    steps = [tuple(s[k] for k in M.STEP_COLS) for s in M.read_steps_tsv(M.day_dir(day) / "steps.tsv")]
    steps = [s for s in steps if _step_ids(s[5])]          # a step with no captures can't be placed
    steps.sort(key=lambda s: _step_ids(s[5])[0])
    starts = list(range(0, len(steps), chunk))
    with ThreadPoolExecutor(max_workers=REBUILD_WORKERS) as ex:
        res = list(ex.map(lambda k: split_blocks(steps[k:k + chunk], before=steps[max(0, k - CONTEXT_STEPS):k] or None), starts))
    t1 = time.time()
    blocks, cost = [], {"split": sum(r[2] for r in res), "tag": 0.0, "describe": 0.0}
    for made, cont, _ in res:
        cost["tag"] += sort_blocks(day, made)[0]
        if cont and blocks and made:
            b, a = made.pop(0), blocks[-1]
            a["steps"] += b["steps"]
            _fill(a)
        blocks += made
    t2 = time.time()
    cost["describe"] = describe_blocks(blocks)
    p = blocks_path(day)
    if p.exists() and not p.with_name("blocks.prev.tsv").exists():
        p.with_name("blocks.prev.tsv").write_text(p.read_text())
    write_blocks(day, blocks)
    tags.build()
    M.write_day_views(day)                         # the pages read memory/days/<date>.md
    total = sum(cost.values())
    log(f"{day}: {len(steps)} steps → {len(blocks)} blocks · {len({b.get('topic') for b in blocks})} topics · "
        + " · ".join(f"{k} ${v:.3f}" for k, v in cost.items()) + f" = ${total:.3f} · split {t1 - t0:.0f}s, tag {t2 - t1:.0f}s, "
        f"describe {time.time() - t2:.0f}s")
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


DAY_HEAD = "THE DAY SO FAR (part | start | end | area | what was done | minutes):\n"
DIGEST_PROMPT = """a very light summary of the whole day so far (THE DAY SO FAR, with any new blocks), for them to glance \
at later ("on Monday I did…"). ONLY a JSON object:
{"headline": "max 10 words: the 1-2 things the day was mostly about",
 "parts": {"<part name exactly as given>": ["bullet", "…"]},
 "areas": [{"area": "exact area name as given", "summary": "max 12 words: the main thing done, as a short phrase, no full stop"}]}
"parts": every part below, each 1-4 bullets of what they did in it, the biggest first. A bullet is max 8 words, \
starts with a past-tense verb or the thing worked on ("Fixed the Aldermoor import", "Corvane: call and fixes"), \
no full stop. Merge blocks about the same thing into one bullet; leave out tiny ones when a part is busy; a short \
part gets one bullet.
Include every area in THE DAY SO FAR and no other. Write like a quick diary note: "Replied to the supplier about the delayed order", not a report."""


def digest_path(day):
    return M.day_dir(day) / "digest.json"


def block_minutes(b):
    try:
        s_ = dt.datetime.strptime(b["start"], "%H:%M")
        e_ = dt.datetime.strptime(b["end"], "%H:%M")
        return max(1.0, (e_ - s_).total_seconds() / 60)
    except ValueError:
        return 1.0


def _read_digest(reply):
    """The summary in a reply -> {"headline", "parts", "areas"}, or None when it can't be read."""
    try:
        d = reply_json(reply)
    except ValueError:
        return None
    if not (isinstance(d.get("headline"), str) and d["headline"].strip() and isinstance(d.get("parts"), dict) and d["parts"]):
        return None
    d["parts"] = {str(k): v for k, v in d["parts"].items() if isinstance(v, list)}
    d["areas"] = [a for a in d.get("areas") or [] if isinstance(a, dict)] if isinstance(d.get("areas"), list) else []
    return d


def _save_digest(day, d, blocks):
    """Write the summary, keeping only the areas the day's blocks are in (the model sometimes lists every area)."""
    import tags
    areas = tags.areas()
    used = {areas.get(b.get("topic")) for b in blocks}
    d = {"headline": d["headline"], "parts": d["parts"], "areas": [a for a in d["areas"] if a.get("area") in used], "updated": time.time()}
    digest_path(day).write_text(json.dumps(d, indent=1, ensure_ascii=False))


def day_digest(day, log=print, force=False):
    """The day's summary alone: a headline, a few bullets per part of the day (the day page's calendar) and a phrase
    per area. It normally comes with the topics (tag_day); this call is for when it is older than the day's blocks: no
    block was new, or that answer couldn't be read (asked twice; then the summary there was stays). -> cost"""
    import tags
    bp, dp = blocks_path(day), digest_path(day)
    if not bp.exists() or (dp.exists() and not force and dp.stat().st_mtime >= bp.stat().st_mtime):
        return 0.0
    blocks = read_blocks(day)
    if not blocks:
        return 0.0
    cost, d, short = 0.0, None, M.quick_on()
    for _ in range(2):
        text, _, _, c = claude(SORT_MODEL, "Write " + DIGEST_PROMPT, DAY_HEAD + _day_lines(blocks, tags.areas(), short),
                               effort="low" if short else SORT_EFFORT, call="summary" if short else None)
        cost += c
        d = _read_digest(text)
        if d:
            _save_digest(day, d, blocks)
            break
    log(f"day digest · {day} · {'written' if d else 'unreadable, kept the last one'} · ${cost:.3f}")
    return cost


# DEPRECATED (2026-11-30): the evening review (find_items / evening: workflows, habits, tasks, agents in one Opus call
# over a day's blocks and steps) is due to be replaced by the suggested agents (agent_ideas.py).
# Still runs for now.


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
    threads, agent ideas and maps replaced them. Topics come from each block's tag (tag_day)."""
    state = load_state()
    today = dt.date.today()
    since = dt.date.fromisoformat(state["last_review"]) if state.get("last_review") else today - dt.timedelta(days=FIRST_LOOKBACK_DAYS - 1)
    days = [since + dt.timedelta(days=i) for i in range((today - since).days + 1)]
    M.refresh(days, log)
    cost = 0.0
    state.update(last_review=today.isoformat(), last_cost=round(cost, 4))
    REG.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1))
    log(f"evening done · memory brought up to date for {len(days)} day(s)")
    return cost


if __name__ == "__main__":
    evening()
