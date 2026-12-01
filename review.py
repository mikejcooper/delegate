"""Reviews over memory for every feature, backed by a registry of everything found so far.

  AS YOU WORK (memory_build.live_tick, every memory update):
      live_review (Sonnet): settle new labels · time blocks with explainers
      day_digest (Sonnet, at most hourly): headline + one phrase per area
  EVERY EVENING (evening, 19:00):
      memory brought up to date (the usual live update, once more) → workflows, habits, tasks (Opus, the whole day) → history for new workflows (keyword search, Opus confirms)
      → task next steps (ai_tasks.deep_dive)

The registry is files, like memory:
    features/registry/INDEX.md          one line per item: id ⇥ type ⇥ name ⇥ first ⇥ last ⇥ seen ⇥ keywords
    features/registry/items/<id>.json   the record (source of truth)  ·  <id>.md the same, readable

    python review.py            run the evening steps now
    python review.py seed       (once) seed the registry from existing workflows and AI Tasks, no AI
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
from workflows import claude

REG = Path.home() / ".day-recorder" / "features" / "registry"
ITEMS = REG / "items"
STATE = REG / "state.json"
FIRST_LOOKBACK_DAYS = 7
MAX_HISTORY_BLOCKS = 15

HISTORY_PROMPT = """Below is a WORKFLOW found in one person's recent computer use, and EARLIER EPISODES from their \
memory that a keyword search flagged as possibly the same thing. Decide which earlier episodes really are runs \
of this workflow (same goal and broadly the same steps), then describe the pattern across all runs.

Reply with ONLY a JSON object:
{"earlier_runs": [{"date": "YYYY-MM-DD", "start": "HH:MM", "end": "HH:MM", "title": "...", "first": n, "last": n}],
 "pattern": "2-3 sentences: how often, when, how long, how it varies; say if there is too little history to tell"}"""


# ---------------------------------------------------------------------------------------------- registry

def load_items():
    ITEMS.mkdir(parents=True, exist_ok=True)
    return {p.stem: json.loads(p.read_text()) for p in ITEMS.glob("*.json")}


def run_key(r):
    return (r.get("date"), r.get("first"), r.get("last"))


def merge_runs(runs):
    """One run per stretch of captures: runs on the same date whose capture ranges overlap are merged."""
    out = []
    for r in sorted(runs, key=lambda r: (r.get("date", ""), r.get("first") or 0)):
        last = out[-1] if out else None
        if (last and last.get("date") == r.get("date") and r.get("first") and last.get("last")
                and int(r["first"]) <= int(last["last"])):
            last["last"] = max(int(last["last"]), int(r.get("last") or 0))
            last["end"] = max(last.get("end", ""), r.get("end", ""))
            last["start"] = min(last.get("start", "99"), r.get("start", "99"))
        else:
            out.append(dict(r))
    return out


def save_item(item):
    runs = merge_runs(item.get("runs", []))
    item["runs"] = runs
    dates = [r["date"] for r in runs if r.get("date")]
    item["first_seen"], item["last_seen"] = (min(dates), max(dates)) if dates else ("", "")
    item["times_seen"] = len(runs)
    ITEMS.mkdir(parents=True, exist_ok=True)
    (ITEMS / f"{item['id']}.json").write_text(json.dumps(item, indent=1, ensure_ascii=False))
    lines = [f"# {item['name']}",
             f"type: {item['type']} · first seen {item['first_seen']} · last seen {item['last_seen']} · seen {item['times_seen']}×",
             f"keywords: {', '.join(item.get('keywords', []))}",
             f"entities: {', '.join(item.get('entities', []))}", "", item.get("summary", "")]
    if item.get("pending"):
        lines += ["", "## Pending", item["pending"]]
    if item.get("type") == "agent":
        card = item.get("card") or {}
        lines += ["", f"## Agent · {item.get('maturity', '?')} · area: {item.get('area', '')}"]
        lines += [f"- signal: {x.get('signal', '')} ({x.get('evidence', '')})" for x in item.get("signals", [])]
        for k in ("watches", "keeps", "does", "asks_you"):
            if card.get(k):
                lines += [f"{k.replace('_', ' ')}: " + "; ".join(card[k])]
    if item.get("ai_role"):
        rec = item.get("recurrence") or {}
        lines += ["", "## Could an AI take it?",
                  f"outcome: {item['ai_role']} · happens again: {rec.get('likely', '?')} ({rec.get('why', '')})",
                  f"trigger: {item.get('trigger', '')} → result: {item.get('result', '')}",
                  f"AI could: {item.get('ai_could', '')}" + (f" · you keep: {item['you_keep']}" if item.get("you_keep") else "")]
        lines += [f"- {i.get('input', '')} ← {i.get('where', '')}" + (f" ({i['source']})" if i.get("source") else "") for i in item.get("inputs", [])]
    if item.get("steps"):
        lines += ["", "## Steps"] + [f"{i + 1}. " + (f"{s.get('app', '')}: {s.get('action', '')} {s.get('label', '')}" if isinstance(s, dict) else str(s))
                                 for i, s in enumerate(item["steps"])]
    if item.get("pattern"):
        lines += ["", "## Pattern", item["pattern"]]
    lines += ["", "## Runs (date ⇥ time ⇥ episode ⇥ captures)"] + [
        f"{r.get('date')}\t{r.get('start')}–{r.get('end')}\t{r.get('title', '')}\t#{r.get('first')}-#{r.get('last')}" for r in runs]
    (ITEMS / f"{item['id']}.md").write_text("\n".join(lines) + "\n")


def write_index(items):
    rows = sorted(items.values(), key=lambda i: i.get("last_seen", ""), reverse=True)
    (REG / "INDEX.md").write_text(
        "# Registry · every workflow and task found so far, most recent first\n"
        "Columns: id ⇥ type ⇥ name ⇥ first seen ⇥ last seen ⇥ times seen ⇥ keywords · details in items/<id>.md\n\n"
        + "\n".join(f"{i['id']}\t{i['type']}\t{i['name']}\t{i.get('first_seen', '')}\t{i.get('last_seen', '')}\t"
                    f"{i.get('times_seen', 0)}\t{', '.join(i.get('keywords', [])[:8])}" for i in rows) + "\n")


def load_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


# ---------------------------------------------------------------------------------------------- history search

def episode_blocks(skip_dates=()):
    """Every episode in memory as (date, block text), oldest first."""
    for ddir in A.days_in_memory():
        text = M.day_blocks_text(ddir)
        if ddir.name in skip_dates or not text:
            continue
        for b in text.split("\n## ")[1:]:
            yield ddir.name, "## " + b.strip()


def search_history(item, skip_dates):
    """Cheap keyword search over all earlier episodes: no AI. Returns the best-matching blocks."""
    terms = {t.lower() for t in item.get("keywords", []) + item.get("entities", []) if len(t) > 2}
    if not terms:
        return []
    need = 1 if len(terms) < 3 else 2
    scored = []
    for date, block in episode_blocks(skip_dates):
        low = block.lower()
        score = sum(1 for t in terms if t in low)
        if score >= need:
            scored.append((score, date, block))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [(d, b) for _, d, b in scored[:MAX_HISTORY_BLOCKS]]


# ---------------------------------------------------------------------------------------------- surface + tasks glue

def write_surface_rows(item, days):
    """Surface's What repeats reads the workflows table: write this workflow's runs on the reviewed days into it."""
    from describe import DB_PATH
    from workflows import ensure_tables
    con = sqlite3.connect(DB_PATH, timeout=60)
    ensure_tables(con)
    for day in days:
        runs = [r for r in item.get("runs", []) if r.get("date") == day]
        con.execute("delete from workflows where day=? and name=?", (day, item["name"]))
        if not runs:
            continue
        import shots
        from describe import DATA_DIR
        evidence = []
        for r in runs:
            if r.get("first") and r.get("last"):
                a_, b_ = int(r["first"]), int(r["last"])
                mid = a_ + (b_ - a_) // 2
                kept = next((i for d in range(0, b_ - a_ + 1) for i in (mid + d, mid - d)
                             if a_ <= i <= b_ and shots.exists(DATA_DIR / "shots", i)), None)
                if kept:
                    evidence.append(kept)
        evidence = evidence[:4]
        data = {"name": item["name"], "apps": item.get("apps", []), "steps": item.get("steps", []), "runs": runs,
                **{k: item.get(k) for k in ("trigger", "result", "recurrence", "inputs", "ai_role", "ai_could", "you_keep")},
                "evidence": evidence, "registry_id": item["id"], "pattern": item.get("pattern", "")}
        con.execute("insert into workflows (day, name, data, created) values (?,?,?,?)",
                    (day, item["name"], json.dumps(data), time.time()))
        con.commit()                      # before mark_evidence opens its own connection
        if evidence:
            from cleanup import mark_evidence
            mark_evidence(evidence, item["name"])
    con.commit()


def as_task_candidate(item):
    """The shape ai_tasks.deep_dive and the AI Tasks page expect."""
    return {"id": item["id"], "process": f"{item['summary']} Pending: {item.get('pending', '')}".strip(),
            "episodes": [f"{r.get('date')} {r.get('start')}–{r.get('end')} {r.get('title', '')}" for r in item["runs"]],
            "captures": [[r["first"], r["last"]] for r in item["runs"] if r.get("first") and r.get("last")],
            "times_seen": item.get("times_seen", 1), "minutes_observed": item.get("minutes", 0),
            "why_candidate": item.get("pending", ""), "recurrence_evidence": f"seen {item.get('times_seen', 1)}× in the registry"}


def write_day_summaries(days):
    from describe import DB_PATH
    from workflows import ensure_tables
    con = sqlite3.connect(DB_PATH, timeout=60)
    ensure_tables(con)
    for day in days:
        dp = digest_path(dt.date.fromisoformat(day))
        if dp.exists():
            con.execute("insert or replace into day_summary values (?,?,?,?)",
                        (day, json.loads(dp.read_text()).get("headline", ""), 0, time.time()))
    con.commit()


def apply_items(found, items, today):
    """Add the review's items to the registry: matched items get their new runs, new ones get a record."""
    changed = []
    for f in found:
        key = f.get("match") if f.get("match") in items else None
        item = items.get(key) or {"id": re.sub(r"[^a-z0-9-]", "", (f.get("id") or "item").lower())[:48], "type": f["type"], "runs": []}
        if not key and item["id"] in items:               # slug clash with a different item
            item["id"] += f"-{today:%m%d}"
        before = len(merge_runs(item["runs"]))
        if f.get("maturity"):
            item["maturity_changed"] = item.get("maturity") != f["maturity"]
            item["maturity"] = f["maturity"]
        for k in ("name", "summary", "apps", "steps", "pending", "minutes", "trigger", "result",
                  "recurrence", "inputs", "ai_role", "ai_could", "you_keep", "status", "next_step", "owner",
                  "waiting_on", "deadline", "area", "signals", "built_from", "minutes_per_week"):
            if f.get(k):
                item[k] = f[k]
        item["keywords"] = sorted(set(item.get("keywords", [])) | set(f.get("keywords", [])))
        item["entities"] = sorted(set(item.get("entities", [])) | set(f.get("entities", [])))
        item["runs"] = merge_runs(item["runs"] + f.get("runs", []))
        item["is_new"] = not key
        item["new_runs"] = max(0, len(item["runs"]) - before)
        stamp = today.isoformat() if hasattr(today, "isoformat") else str(today)
        item.setdefault("created", stamp)
        if item["is_new"] or item["new_runs"]:
            item["updated"] = stamp
        save_item(item)
        items[item["id"]] = item
        changed.append(item)
    return changed


DEEPER_MODEL = "opus"

AGENT_PROMPT = """Below is an AGENT candidate found in one person's work: an area that keeps generating work and \
could be owned by an AI over time. You also get the RELATED ITEMS from their registry (workflows, tasks, habits) \
and the EPISODES of that area over recent days, from their memory.

Describe the agent as it could work for them, from this evidence only:
- what it would WATCH (inputs that arrive on their own: which emails, documents, events, apps)
- what it would KEEP (the state it maintains: positions, deadlines, agreed points, open asks)
- what it would DO or PREPARE (each concrete, e.g. "summarise each new email against your current position")
- what it would ASK THEM (decisions that stay theirs)
- why now, at this maturity, and what evidence would move it up a level
- how much of their time the area takes, from the episodes (minutes per week)
No generic claims; anything you can't support from the evidence, leave out.

Reply with ONLY a JSON object:
{"name": "max 5 words", "maturity": "emerging|likely|clear", "summary": "one sentence",
 "watches": ["…"], "keeps": ["…"], "does": ["…"], "asks_you": ["…"],
 "why_now": "1-2 sentences", "to_mature": "what evidence would move it up", "minutes_per_week": n,
 "tools": ["what it would need access to"]}"""


def deeper_context(item, today):
    """What memory holds about this item. Workflow: earlier episodes that may be runs of it (keyword search, no AI).
    Task: the history of this issue (its steps, typing, on-screen text, documents)."""
    if item["type"] == "workflow":
        hits = search_history(item, skip_dates={today.isoformat()} | {r["date"] for r in item["runs"]})
        return "\n\n".join(f"[{d}]\n{b}" for d, b in hits)
    if item["type"] == "agent":
        items = load_items()
        related = "\n\n".join((ITEMS / f"{i}.md").read_text() for i in item.get("built_from", []) if (ITEMS / f"{i}.md").exists())
        eps = [f"[{d}]\n{b}" for d, b in episode_blocks() if item.get('area', '') and item.get('area', '') in "\n".join(b.splitlines()[:2])][-40:]
        return f"RELATED ITEMS:\n{related or '(none)'}\n\nEPISODES IN THIS AREA:\n" + "\n\n".join(eps)
    return A.context_for(as_task_candidate(item), A.days_in_memory())


def go_deeper(item, today, log=print):
    """The same step for every item: gather context from memory → one Opus call with the question for its type
    → its card. Workflow: did it happen before, and what's the pattern? Task: what do you want next, and the next
    action? Returns the cost."""
    ctx = deeper_context(item, today)
    run_dir = A.RUNS / today.isoformat()
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / f"{item['id']}.context.txt").write_text(ctx)
    if item["type"] == "workflow":
        if not ctx:
            item["pattern"] = item.get("pattern") or "No earlier runs found in memory yet."
            save_item(item)
            return 0.0
        text, _, _, cost = claude(DEEPER_MODEL, HISTORY_PROMPT,
                                  f"WORKFLOW: {json.dumps({k: item.get(k) for k in ('name', 'summary', 'steps', 'runs')}, ensure_ascii=False)}"
                                  f"\n\nEARLIER EPISODES:\n{ctx}")
        h = json.loads(text[text.find("{"): text.rfind("}") + 1])
        item["runs"] = merge_runs(item["runs"] + h.get("earlier_runs", []))
        item["pattern"] = h.get("pattern", "")
        save_item(item)
        log(f"  deeper · workflow {item['id']}: {len(h.get('earlier_runs', []))} earlier runs · ${cost:.3f}")
        return cost
    if item["type"] == "agent":
        text, _, _, cost = claude(DEEPER_MODEL, AGENT_PROMPT,
                                  f"AGENT: {json.dumps({k: item.get(k) for k in ('name', 'maturity', 'area', 'summary', 'signals')}, ensure_ascii=False)}\n\n{ctx}")
        card = json.loads(text[text.find("{"): text.rfind("}") + 1])
        old = item.get("card") or {}
        added = [k for k in card.get("keeps", []) if k not in old.get("keeps", [])]
        if old and added:                       # what this day's work added to what the agent keeps (Today page)
            item.setdefault("card_updates", []).append({"date": today.isoformat(), "added": added})
        item["card"] = card
        item["maturity_changed"] = False
        save_item(item)
        log(f"  deeper · agent {item['id']} ({card.get('maturity')}) · ${cost:.3f}")
        return cost
    # task
    c = as_task_candidate(item)
    if A.USE_LIVE_TOOLS:
        spec = A.deep_dive(c, ctx, log)
    else:
        text, tin, _, cost = claude(DEEPER_MODEL, A.PLAN_PROMPT, f"TASK: {json.dumps(c, ensure_ascii=False)}\n\nHISTORY FROM MEMORY:\n{ctx}")
        spec = json.loads(text[text.find("{"): text.rfind("}") + 1])
        spec.update(candidate=c, cost=cost, tokens_in=tin)
    spec["analysed"] = today.isoformat()
    A.TASKS.mkdir(parents=True, exist_ok=True)
    (A.TASKS / f"{item['id']}.json").write_text(json.dumps(spec, indent=1, ensure_ascii=False))
    st = A.load_state()
    st.setdefault(item["id"], {"status": "suggested", "found": today.isoformat()})
    if spec.get("verdict") == "reject":
        st[item["id"]]["status"] = "rejected"
    A.save_state(st)
    log(f"  deeper · task {item['id']} → {spec.get('verdict')} · ${spec['cost']:.3f}")
    return spec["cost"]


# ---------------------------------------------------------------------------------------------- live review

LIVE_PROMPT = """You keep one person's work record up to date as they work. Below: their OPEN THREADS (the pieces of work they have going), the LAST BLOCK already written (if any), and \
their NEW STEPS, numbered, in order (n. [doing|looking] time | where | action_description | content_description | objects). [doing] means they typed, \
pasted, pressed Enter, saved or clicked a button in that step; [looking] means they only read, scrolled, watched \
or moved around.

Group the new steps into BLOCKS: stretches of work with one purpose, in time order.
- Blocks are consecutive runs of step numbers. Together they cover EVERY new step, each step in exactly one block.
- Start a new block only when the purpose changes: a different piece of work or goal. Not when the app, window or \
kind of doing changes (asking, reading, building and checking the same thing is one block). Steps that belong to a \
different open thread have a different purpose.
- A short [looking] detour they come back from (a feed, a video, a glance at something while waiting) stays inside \
the block around it, even if it belongs to another thread; mention it in a few words in action_description. \
The open-threads rule is for [doing] work.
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
    t = json.loads(text[text.find("{"): text.rfind("}") + 1])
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
    body = ("OPEN THREADS:\n" + (open_thread_titles(today) or "(none yet)")
            + "\n\nLAST BLOCK:\n" + (f"{last_block['start']}–{last_block['end']} | "
                                    f"{last_block.get('title', '')} | {last_block['explainer']}"
                                    if last_block else "(none)")
            + "\n\nNEW STEPS:\n" + "\n".join(f"{n}. [{_kind_of_step(s)}] {s[0]} | {s[1]} | {s[2]} | {s[3] or '-'} | {s[4] or '-'}"
                                                for n, s in enumerate(steps, 1)))
    text, _, _, cost = claude("sonnet", LIVE_PROMPT, body)
    r = json.loads(text[text.find("{"): text.rfind("}") + 1])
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
OPEN_THREADS_MAX = 12      # open threads shown to block-making (titles only)
OPEN_THREADS_DAYS = 14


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


def open_thread_titles(today):
    """Titles of threads active in the last OPEN_THREADS_DAYS days, most recent first, at most OPEN_THREADS_MAX."""
    try:
        import threads as T
    except Exception:
        return ""
    since = ((dt.date.fromisoformat(today) if today else dt.date.today()) - dt.timedelta(days=OPEN_THREADS_DAYS)).isoformat()
    ts = sorted((t for t in T.load_all().values() if t.get("last_seen", "")[:10] >= since),
                key=lambda t: t.get("last_seen", ""), reverse=True)[:OPEN_THREADS_MAX]
    return "\n".join(f"- {t['title']}" + (f" ({t['status']})" if t.get("status") else "") for t in ts)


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
    # (live threads and the context finder are off: finding pieces of work across days is the weekly
    #  look-back's job, written to memory/inferred/; threads.py / context_finder.py remain as agent tools)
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


DIGEST_PROMPT = """Below are one person's time blocks for one day (start | end | area of work | activity | \
what was done | minutes). Summarise the day very lightly, for them to glance at later ("on Monday I did…").

Reply with ONLY a JSON object:
{"headline": "max 10 words: the 1-2 things the day was mostly about",
 "areas": [{"area": "exact area name as given", "summary": "max 12 words: the main thing done, as a short phrase, no full stop",
            "delegable": 0-100, "delegable_why": "max 10 words"}]}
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
    """A light summary of the day from its time blocks: a headline and a sentence or two per area. Sonnet."""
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
    lines = "\n".join(f"{b['start']} | {b['end']} | {b['area']} | {b['activity']} | {b['explainer']} | {block_minutes(b):.0f}" for b in blocks)
    text, _, _, cost = claude("sonnet", DIGEST_PROMPT, lines)
    d = json.loads(text[text.find("{"): text.rfind("}") + 1])
    d["updated"] = time.time()
    dp.write_text(json.dumps(d, indent=1, ensure_ascii=False))
    log(f"day digest · {day} · ${cost:.3f}")
    return cost


WORKFLOW_PROMPT = """Below is one person's working day from their memory: BLOCKS (stretches of work with one \
purpose, each with its area, what was done and its steps) and STEPS (time | where | action_description | content_description | objects | captures). Above it is the list of \
WORKFLOWS, HABITS, TASKS and AGENTS ALREADY KNOWN from earlier days, and TIME PER AREA OF WORK over the last \
14 days.

The point is to find work an AI could take on next time. A WORKFLOW is a repeatable unit of work that turns a \
trigger and some inputs into an output, through steps that stay roughly the same each time while the content \
changes (e.g. "invoice email → bill in Xero", "check a document, then reply to the sender", "reply to \
correspondence on a matter using the case notes"). Name it at the level where next time's steps would be the \
same: not one instance ("reply to Sam on 3 May"), not a whole area ("legal admin").

Judge every workflow on two tests:
1. WILL IT HAPPEN AGAIN? "likely" (seen more than once, or clearly the kind of thing that recurs: new invoices, \
new emails on an ongoing matter, new documents to check), "possible", or "unlikely". One clear run is enough \
if there is a good reason it recurs.
2. COULD AN AI GET THE CONTEXT NEXT TIME? For each input it needs, where it lives: "screen" (was on screen, so \
in memory), "document", "tool" (a connected app: email, calendar, Notion, CRM…), "web", or "their head" \
(a decision, preference, relationship or knowledge only they have).
Then the outcome: "do" (likely to recur and all context is reachable: an AI could do it), "prepare" (likely to \
recur, but a decision or knowledge stays with them: an AI could prepare it for them), or "yours" (depends on \
what's in their head, or won't recur).

A workflow must ALSO pass all four of these, or it is not a workflow:
- SAVES TIME: an AI doing it next time would save at least ~5 minutes of hands-on time per run (the time \
actually spent, not the span). Quick 1-2 minute lookups don't count.
- SAME SHAPE EACH TIME: the steps and the output are the same each run. A conversation that changes with every \
message (a negotiation, a dispute, a back-and-forth thread) is a task, not a workflow.
- RECURRENCE WITH EVIDENCE: it happened more than once with different inputs, or its trigger is a routine \
stream (invoices, orders, applications, a weekly report). "Might happen again" is not enough.
- CONCRETE: a clear trigger and a clear output. Open-ended thinking, research or shaping ideas is not a workflow.
Finding none is normal: most days have none. Return an empty list rather than stretch.
Separately, HABITS: how they move things around while working, whatever the work is (a self-message used as \
a clipboard, copy-paste loops, re-reading the same material, checking inbox or feeds, switching back and forth). \
Report a habit only if it happened at least 3 times today. Habits are never workflows.
TASKS: a specific open loop: something owed by them, awaited from a named person, or promised, with a next step. \
A task must pass all of these:
- STILL OPEN: no evidence it is done. A sent reply that closed the loop closes it; a reply that asked something \
new keeps it open. If a KNOWN task was closed today, report it with "status": "closed".
- CLEAR NEXT STEP AND WHO HAS IT: they owe it, or they are waiting on a named person; a deadline if there is one.
- WORTH IT: the next step takes ~5+ minutes, or missing it has a deadline or a real risk.
- CONCRETE: a specific person, document or thing, not a vague intention ("should look into pricing").
For each task, judge where the context for the next step lives (same places as above) and the outcome: "do", \
"prepare" or "yours". A back-and-forth with one party (a negotiation, a dispute) is a task, never a workflow.

AGENTS: an area of their work that keeps generating work and could be owned and managed over time by an AI: \
something that watches for new input, keeps track of where things stand, and does or prepares the next steps. \
Look across the known items and the 14 days of area time, not just today. Signals:
- the same area, people or documents keep showing up across several workflows, tasks or habits
- new input arrives on its own (emails, documents, events), so there is something to watch
- there is state to keep (positions, deadlines, what was agreed, what is pending)
- they keep reloading context (a re-reading habit, revisiting the same material)
- judgment repeats within rules they have already set out (a strategy, a policy, past decisions)
- time adds up across days (roughly 15+ minutes a week)
Maturity: "emerging" (2-3 signals, a few days of evidence: it is starting to look like one), "likely" (most \
signals, a week or more), "clear" (consistent over weeks). Re-report a known agent when today adds evidence, \
with its maturity now. Don't force it: no agent is a normal answer.

Exclude work on building or testing the "Day Recorder" tool itself or its pages. If an item is clearly the \
same as a known one, set "match" to its id. Finding no workflows, habits, tasks or agents is normal.

Reply with ONLY a JSON object:
{"workflows": [{"match": "known id or null", "id": "short-kebab-slug for a new one", "name": "max 8 words",
  "summary": "one sentence", "trigger": "what starts it", "result": "what it produces",
  "recurrence": {"likely": "likely|possible|unlikely", "why": "one short sentence with evidence"},
  "inputs": [{"input": "…", "where": "screen|document|tool|web|their head", "source": "e.g. Outlook, Notion, the attachment"}],
  "ai_role": "do|prepare|yours", "ai_could": "max 15 words: what an AI would do next time",
  "you_keep": "max 12 words: what stays with them, or empty",
  "keywords": ["3-8 words to search history for"], "entities": ["people, orgs, documents, sites"],
  "apps": ["app", ...], "steps": [{"app": "...", "action": "1-2 word verb", "label": "max 5 words"}],
  "runs": [{"date": "YYYY-MM-DD", "start": "HH:MM", "end": "HH:MM", "title": "what this run was", "first": n, "last": n}],
  "minutes": n}],
 "habits": [{"match": "known id or null", "id": "short-kebab-slug", "name": "max 8 words",
  "summary": "one sentence: what they do and what it costs them", "keywords": [], "entities": [],
  "runs": [{"date": "YYYY-MM-DD", "start": "HH:MM", "end": "HH:MM", "title": "this occurrence", "first": n, "last": n}],
  "minutes": n}],
 "tasks": [{"match": "known id or null", "id": "short-kebab-slug", "name": "max 8 words", "status": "open|closed",
  "summary": "one sentence", "pending": "what is outstanding, who owes what, by when",
  "next_step": "max 15 words", "owner": "them|other", "waiting_on": "who, if owner is other", "deadline": "YYYY-MM-DD or empty",
  "inputs": [{"input": "…", "where": "screen|document|tool|web|their head", "source": "…"}],
  "ai_role": "do|prepare|yours", "ai_could": "max 15 words", "you_keep": "max 12 words",
  "keywords": [], "entities": [], "apps": [],
  "runs": [{"date": "YYYY-MM-DD", "start": "HH:MM", "end": "HH:MM", "title": "this piece of work on it", "first": n, "last": n}],
  "minutes": n}],
 "agents": [{"match": "known id or null", "id": "short-kebab-slug", "name": "max 5 words, e.g. 'Supplier disputes manager'",
  "maturity": "emerging|likely|clear", "area": "the area of work", "summary": "one sentence: what it would own",
  "signals": [{"signal": "…", "evidence": "dates, items, habits"}], "built_from": ["registry ids of related items"],
  "days": ["YYYY-MM-DD dates the area was active"], "minutes_per_week": n, "keywords": [], "entities": []}]}
Workflow steps: 2-7 in order. Runs: only from today's data, with capture numbers; minutes = time actually spent \
on it, not the span it was spread over."""

FIND_MODEL = "opus"


def area_time(day, days=14):
    """Time per area of work from memory's time blocks, for the cross-day view agents need."""
    from collections import Counter, defaultdict
    tot, per = Counter(), defaultdict(dict)
    for k in range(days):
        d = day - dt.timedelta(days=k)
        for b in read_blocks(d):
            m = block_minutes(b)
            tot[b["area"]] += m
            per[b["area"]][d.isoformat()] = per[b["area"]].get(d.isoformat(), 0) + m
    return "\n".join(f"{a}\t{t:.0f} min\t{len(per[a])} days\t" + ", ".join(f"{d} {m:.0f}m" for d, m in sorted(per[a].items()))
                     for a, t in tot.most_common()) or "(no time blocks yet)"


# DEPRECATED (2026-11-30): the evening review (find_items / evening: workflows, habits, tasks, agents in one Opus call
# over a day's blocks and steps) is due to be replaced by the look-back agent (lookback.py) and suggestions built from
# its paths in memory/inferred/. Still runs for now; remove once the look-back produces suggestions.
def find_items(day, log=print):
    """Opus, once a day: the day's workflows, habits, tasks and agents, matched against everything known in the registry."""
    ddir = M.day_dir(day)
    if not (ddir / "steps.tsv").exists():
        return 0.0
    known = "\n".join(l for l in ((REG / "INDEX.md").read_text().splitlines() if (REG / "INDEX.md").exists() else [])
                      if any(f"\t{t}\t" in l for t in ("workflow", "habit", "task", "agent"))) or "(none yet)"
    steps = "\n".join("\t".join(s[k] for k in M.STEP_COLS) for s in M.read_steps_tsv(ddir / "steps.tsv"))
    body = (f"ALREADY KNOWN:\n{known}\n\nTIME PER AREA OF WORK, LAST 14 DAYS (area ⇥ total ⇥ days active ⇥ per day):\n{area_time(day)}\n\nBLOCKS ({day}):\n" + M.day_blocks_text(ddir)
            + f"\n\nSTEPS ({day}; time ⇥ where ⇥ what ⇥ objects ⇥ captures):\n{steps}")
    text, tin, _, cost = claude(FIND_MODEL, WORKFLOW_PROMPT, body)
    r = json.loads(text[text.find("{"): text.rfind("}") + 1])
    found = ([dict(f, type="workflow") for f in r.get("workflows", [])] + [dict(f, type="habit") for f in r.get("habits", [])]
             + [dict(f, type="task") for f in r.get("tasks", [])]
             + [dict(f, type="agent", runs=[{"date": d, "title": f.get("area", "")} for d in f.get("days", [])]) for f in r.get("agents", [])])
    for f in found:
        for run in f.get("runs", []):
            run.setdefault("date", day.isoformat())
    items = load_items()
    changed = apply_items(found, items, day)
    write_index(items)
    n = {t: sum(1 for f in found if f["type"] == t) for t in ("workflow", "habit", "task", "agent")}
    log(f"found · {n['workflow']} workflows, {n['habit']} habits, {n['task']} tasks, {n['agent']} agents ({sum(1 for c in changed if not c['is_new'])} known) · {tin:,} tokens · ${cost:.3f}")
    return cost


def remove_item(iid):
    for ext in ("json", "md"):
        (ITEMS / f"{iid}.{ext}").unlink(missing_ok=True)
    (A.TASKS / f"{iid}.json").unlink(missing_ok=True)
    st = A.load_state()
    if st.pop(iid, None) is not None:
        A.save_state(st)


def evening(log=print):
    """19:00: bring memory up to date, find the day's workflows (Opus), then the deep work for what's new or changed."""
    state = load_state()
    today = dt.date.today()
    since = dt.date.fromisoformat(state["last_review"]) if state.get("last_review") else today - dt.timedelta(days=FIRST_LOOKBACK_DAYS - 1)
    days = [since + dt.timedelta(days=i) for i in range((today - since).days + 1)]
    M.refresh(days, log)
    total = find_items(today, log)
    closed = [i for i in load_items().values() if i["type"] == "task" and i.get("status") == "closed"]
    if closed:                                   # closed today: AI Tasks stops offering them
        st = A.load_state()
        for i in closed:
            if i["id"] in st or (A.TASKS / f"{i['id']}.json").exists():
                st.setdefault(i["id"], {})["status"] = "done"
        A.save_state(st)
    items = load_items()
    todays = [i for i in items.values() if i.get("updated") == today.isoformat()]

    # go deeper on what's new or changed: workflows not yet looked back on; open tasks (at most MAX_DEEP_PER_RUN)
    task_state = A.load_state()
    deeper = [i for i in todays if (i["type"] == "workflow" and not i.get("pattern"))
              or (i["type"] == "agent" and (not i.get("card") or i.get("maturity_changed")))]
    tasks = [i for i in todays if i["type"] == "task" and i.get("status") != "closed"
             and task_state.get(i["id"], {}).get("status") not in ("dismissed", "rejected", "done")]
    for item in deeper + tasks[:A.MAX_DEEP_PER_RUN]:
        total += go_deeper(item, today, log)

    # Surface's What repeats for today: every workflow with a run today
    from describe import DB_PATH
    con = sqlite3.connect(DB_PATH, timeout=60)
    con.execute("delete from workflows where day=?", (today.isoformat(),))
    con.commit()
    for item in load_items().values():
        if item["type"] == "workflow" and any(r.get("date") == today.isoformat() for r in item.get("runs", [])):
            write_surface_rows(item, [today.isoformat()])
    task_state = A.load_state()
    task_state["_last_run"] = {"date": today.isoformat(), "cost": round(total, 3), "candidates": len(todays),
                               "deep": len(tasks[:A.MAX_DEEP_PER_RUN])}
    A.save_state(task_state)

    write_index(load_items())
    write_day_summaries([d.isoformat() for d in days])
    state.update(last_review=today.isoformat(), last_cost=round(total, 3))
    REG.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1))
    log(f"evening done · {len(todays)} items changed today · ${total:.3f}")
    return total


review = evening        # old name


def seed(log=print):
    """Start the registry from what already exists (workflows table + AI Tasks), with no AI calls."""
    from describe import DB_PATH
    con = sqlite3.connect(DB_PATH, timeout=60)
    items = load_items()
    for day, name, data in con.execute("select day, name, data from workflows order by day"):
        w = json.loads(data)
        iid = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48]
        item = items.get(iid) or {"id": iid, "type": "workflow", "name": name, "runs": [], "keywords": [], "entities": []}
        item.update(apps=w.get("apps", []), steps=w.get("steps", []))
        item.setdefault("summary", " → ".join(f"{x.get('action', '')} {x.get('label', '')}".strip() for x in w.get("steps", [])))
        item["runs"] += [{**r, "date": day, "title": name} for r in w.get("runs", [])]
        save_item(item)
        items[iid] = item
    for p in A.TASKS.glob("*.json"):
        s = json.loads(p.read_text())
        c = s.get("candidate", {})
        runs = []
        for e, cap in zip(c.get("episodes", []), c.get("captures", []) + [[None, None]] * 20):
            m = re.match(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d)–(\d\d:\d\d) ?(.*)", e)
            if m:
                runs.append({"date": m[1], "start": m[2], "end": m[3], "title": m[4], "first": cap[0], "last": cap[1]})
        item = {"id": p.stem, "type": "task", "name": s.get("title") or p.stem, "summary": c.get("process", "")[:300],
                "pending": s.get("status_now", ""), "runs": runs, "keywords": [], "entities": []}
        save_item(item)
        items[p.stem] = item
    write_index(items)
    log(f"seeded {len(items)} items · {REG / 'INDEX.md'}")


if __name__ == "__main__":
    if "seed" in sys.argv:
        seed()
    else:
        evening()
