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

# The second turn of block making, in the same conversation (the steps are read again from cache): each block's topic,
# thread and, when it changes, where the thread stands. Codes keep the answer short (tags.lists gives the lists).
TAG_PROMPT = """Now tag each block you just made (listed under BLOCKS, numbered) from TOPICS, THREADS and EARLIER \
TODAY below. Use the steps above as the evidence.
- topic: the thing the time was about, kept across days: a customer, a case, a part of a project, a document, a \
chore, a pastime. A project with many parts (a product, a large matter) is an area, and its topics are its parts: \
a page, a feature, a pipeline, a launch, the install. Never the whole project as one topic. Its code (T3) when it is \
the same thing, even days apart. Only if none fits, a new topic: the first \
time write "T{nt}=<name>=<area>=<about>" (the next free number; an area from AREAS, or a new broad one by what the \
work serves; about: one line on what it is and any other name it goes by), named so the same thing on another day \
gets the same topic, and just "T{nt}" for later blocks; the next new one is T{nt1}, and so on. A topic's about says \
what it covers: the same thing under another name (renamed, a nickname, a part of it) keeps its code. When a known \
topic shows up under a new name, write "T3=<its name>=<its area>=<about with the new name added>" once. Name a \
topic, an area and a thread from the work's own content (the business, customer, case or document in its own \
apps), never from a request typed to an AI assistant (Claude, ChatGPT) about it: what someone asks an assistant to \
do, test or check belongs to that chat's topic, not to the work it mentions.
- thread: the piece of work the block moves along, from what started it to where it stands: a request answered, an \
invoice paid, a person contacted, a feature built. Its code (H5) when it carries that work on: a reply can come days \
later, and work done lately can be taken up again. A new thread: the first time "H{nh}=<title>=<kind: what started \
it → what was done, in general words, no names>", then just "H{nh}"; the next new one is H{nh1}. "-" for browsing, \
news and anything that isn't a piece of work.
- now: only when the block changes where its thread stands: "done: ", "waiting on <who>: " (the last thing they did \
was ask someone or hand it over, and no answer is in the record yet) or "open: " (the next move is theirs), then \
where it stands with the exact values. Otherwise leave it empty.
Reply with ONLY tab-separated lines, one per block, in order, no header:
n<TAB>topic<TAB>thread<TAB>now

"""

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

REQUIRED = ("LIVE_PROMPT", "TAG_PROMPT", "DESCRIBE_PROMPT", "SEED_PROMPT", "BLOCK_COLS", "DIGEST_PROMPT")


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


def _session():
    import uuid
    return str(uuid.uuid4())


def _drop_session(sid):
    """The conversation a block-making call kept for its second turn: not needed once that turn is done."""
    for f in (Path.home() / ".claude" / "projects").glob(f"*/{sid}.jsonl"):
        try:
            f.unlink()
        except OSError:
            pass


def split_blocks(steps, last_block=None, before=None, session=None):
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
    text, _, _, cost = claude("sonnet", LIVE_PROMPT, body, session=session, effort="low")
    raw = []
    for ln in text.splitlines():
        c = [x.strip() for x in ln.split("\t")]
        if len(c) >= 2 and re.match(r"\+?\d+$", c[0]) and c[1].isdigit():
            raw.append({"from": int(c[0].lstrip("+")), "to": int(c[1]), "title": c[2] if len(c) > 2 else "",
                        "cont": c[0].startswith("+")})
    raw.sort(key=lambda b: b["from"])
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


def tag_blocks(day, blocks, session, earlier=()):
    """Part 2: the second turn of the split's conversation tags each block (topic, thread, status line), from the
    topics and threads so far (tags.lists). -> cost"""
    import tags
    if not blocks:
        return 0.0
    text, T, H, nt, nh = tags.lists(day, earlier)
    listed = "\n".join(f"{n} · {b.get('start', '')} · {b.get('title', '')}" for n, b in enumerate(blocks, 1))
    ask = (TAG_PROMPT.format(nt=nt, nt1=nt + 1, nh=nh, nh1=nh + 1) + text
           + f"\n\nBLOCKS (n · time · title; one line each in your reply, by this n):\n{listed}")
    reply, _, _, cost = claude("sonnet", LIVE_PROMPT, ask, session=session, resume=True, effort="low")
    tags.apply(reply, blocks, day, T, H)
    return cost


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
        text, _, _, cost = claude("haiku", DESCRIBE_PROMPT, body)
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


def live_review(day, new_steps, log=print):
    """After each memory update: extend the day's blocks with the new steps, in three parts: split (Sonnet: step
    ranges and titles), tag (a second turn of that conversation: topic, thread, status), describe (Haiku). Then the
    topics and threads are rebuilt from the tags (tags.build)."""
    import tags
    if not new_steps:
        return 0.0
    if (M.DATA_DIR / "rebuilding").exists():      # a rebuild is running: it picks these steps up when it ends
        log("live review held: blocks are being rebuilt")
        return 0.0
    blocks = read_blocks(day)
    sid = _session()
    try:
        made, cont, c1 = split_blocks(new_steps, blocks[-1] if blocks else None, session=sid)
        c2 = tag_blocks(day, made, sid, earlier=blocks)
    finally:
        _drop_session(sid)
    redo = []
    if cont and blocks and made:                   # the first new block carries on the last one: one block, described again
        b, last = made.pop(0), blocks[-1]
        merged = _fill({"title": last.get("title") or b["title"], "steps": _steps_of(day, last["first"], last["last"]) + b["steps"]})
        merged.update(topic=last.get("topic") or b.get("topic", ""), thread=last.get("thread") or b.get("thread", ""),
                      thread_now=b.get("thread_now") or last.get("thread_now", ""))
        blocks[-1] = merged
        redo = [merged]
    c3 = describe_blocks(redo + made)
    write_blocks(day, blocks + made)
    tags.build()
    log(f"live review · {len(made) + cont} block(s) for {len(new_steps)} steps · split ${c1:.3f} · tag ${c2:.3f} · "
        f"describe ${c3:.3f}")
    return c1 + c2 + c3


REBUILD_WORKERS = 6      # chunks split side by side in a rebuild
CONTEXT_STEPS = 20       # steps before a chunk shown to it for context only


def rebuild_blocks(day, log=print, chunk=150):
    """Re-make a whole day's blocks from its steps: the chunks are split side by side (each shown the steps just
    before it), then tagged in order (each needs the topics and threads the one before made), then the blocks that
    carry on across a chunk edge are joined, and all are described side by side."""
    import tags
    from concurrent.futures import ThreadPoolExecutor
    t0 = time.time()
    steps = [tuple(s[k] for k in M.STEP_COLS) for s in M.read_steps_tsv(M.day_dir(day) / "steps.tsv")]
    steps = [s for s in steps if _step_ids(s[5])]          # a step with no captures can't be placed
    steps.sort(key=lambda s: _step_ids(s[5])[0])
    starts = list(range(0, len(steps), chunk))
    sids = [_session() for _ in starts]
    try:
        with ThreadPoolExecutor(max_workers=REBUILD_WORKERS) as ex:
            res = list(ex.map(lambda ks: split_blocks(steps[ks[0]:ks[0] + chunk], before=steps[max(0, ks[0] - CONTEXT_STEPS):ks[0]] or None,
                                                       session=ks[1]), zip(starts, sids)))
        t1 = time.time()
        blocks, cost = [], {"split": sum(r[2] for r in res), "tag": 0.0, "describe": 0.0}
        for (made, cont, _), sid in zip(res, sids):
            cost["tag"] += tag_blocks(day, made, sid, earlier=blocks)
            if cont and blocks and made:
                b, a = made.pop(0), blocks[-1]
                a["steps"] += b["steps"]
                _fill(a)
                a["thread_now"] = b.get("thread_now") or a.get("thread_now", "")
            blocks += made
    finally:
        for sid in sids:
            _drop_session(sid)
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
        f"{len({b.get('thread') for b in blocks if b.get('thread')})} threads · "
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
    threads, agent ideas and maps replaced them. Topics and threads now come from each block's tags, given as the
    blocks are made (tags.py), so there is no topics pass here any more."""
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
