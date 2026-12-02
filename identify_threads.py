"""Look-back agent (MVP): reads the last few days of facts and finds THREADS: pieces of work whose evidence is spread
across apps, blocks and days, linked by reasons (a reply, the same file, the same person and request, cause → effect).

It works at the level of days and blocks (with their steps) only; reading raw captures is for the deeper analysis
after a "yes". It starts from each day's "blocks at a glance", then digs with tools:
  read_day(date)                 that day's file: blocks at a glance, then each block with its steps
  read_block(first)              one block with its steps (first = the block's first capture number)
  search_steps(query)            steps on any day containing the words (search.py, steps only)

Writes (judgements, never facts):
  memory/inferred/threads/<id>.md   for agents and people: title, status, the links with their reasons
  memory/inferred/INDEX.md          one line per thread
  data/inferred_threads.json        the same, for the Memory tab and the /raw page (read back through
                                    memory_build.load_threads, which falls back to the old inferred_paths.json)

    python identify_threads.py         last 3 days ending today
    python identify_threads.py --days 5 --end 2026-11-28
"""
import datetime as dt
import json
import re
import shutil
import sys
import time

import memory_build as M
import review
import search
from workflows import claude, reply_json

MODEL = "sonnet"
MAX_TOOL_CALLS = 16
MAX_RUN_COST = 0.40       # dollars: past this, the agent is told to answer with what it has (one run can't eat the day's cap)
READ_LINES = 150
INFERRED = M.MEMORY_DIR / "inferred"
THREADS_JSON = M.THREADS_JSON

PROMPT = """You read one person's recorded work and keep a list of their THREADS. A thread is one piece of work from \
what started it to where it stands now: a request answered, an invoice paid, a ticket solved, a person contacted.

A thread's links are blocks (or one step in a block), joined by content: the same person, organisation, file, \
conversation, or one thing replying to or causing another. Ids help but are rarely there. Replies can come days \
later. A block can belong to two threads.

For each thread, say what started it, what happened at each link and why it belongs, and how it stands now: \
status is exactly "done", "waiting on <who>" or "open" (only from evidence): "waiting on <who>" when the last \
thing they did was ask someone, hand it over or promise to wait for a reply, and no answer is in the record yet; \
"open" when the next move is theirs. "waiting_on" names who, in a few words ("engineering (Tomasz)", "the \
customer", "finance"), empty unless waiting. "now" says where it stands in one line. Give it:
- kind: what started it → what was done, in general words reused every time ("supplier sends invoice → pay it", \
"customer double-charged → refund via finance"), so repeats can be counted. Different trigger or outcome = \
different kind. Write it so another person's case of the same type would fit: no names, products or specific \
causes ("customer escalation → investigate, escalate to engineering", not "Corvane jobs on wrong day → fix \
timezones"). The specifics belong in the title and the links. Reuse a kind from KINDS SO FAR only when it fits \
exactly.
- bucket: the broad area of work or life it belongs to, a few words reused every time ("customer support", \
"billing", "sales outreach", "team admin", "personal admin"), by what the work serves, not the kind of task \
(triaging a support queue is customer support). Reuse one from BUCKETS SO FAR when it fits.

Routines count too: work done the same way on several days (a morning triage, a weekly report) is a thread of its \
own on each day it happens, even when parts of it also start other threads.

EARLIER THREADS are from previous runs. If new work continues one, extend it rather than starting a new thread.

Leave out personal browsing. Every block under MUST ACCOUNT FOR goes in a thread or in \
skipped, with a reason.

Tools (one per turn): {"tool": "read_block", "first": N} · {"tool": "read_day", "date": "YYYY-MM-DD"} · \
{"tool": "search_steps", "query": "words"} (any day).

Reply with ONLY JSON: {"thinking": "one line", "call": {…}}, or:
{"threads": [{"id": "new" | "<earlier id>", "title": "", "kind": "", "bucket": "", "status": "", "waiting_on": "", "now": "",
            "links": [{"evidence": "block #N" | "block #N step HH:MM", "what": "", "why": ""}]}],
 "skipped": [{"block": N, "why": ""}]}
When extending an earlier thread, give only its new links."""


# ---------------------------------------------------------------- tools
def _cap(text, n=READ_LINES):
    lines = text.splitlines()
    return "\n".join(lines[:n]) + (f"\n… ({len(lines) - n} more lines)" if len(lines) > n else "")


def read_day(a):
    try:
        d = dt.date.fromisoformat(str(a.get("date", "")))
    except ValueError:
        return "read_day needs a date YYYY-MM-DD"
    p = M.day_md(d)
    return _cap(p.read_text()) if p.exists() else f"no day file for {d}"


def read_block(a):
    n = int(re.sub(r"\D", "", str(a.get("first", ""))) or 0)
    for d in M.all_days():
        for b in review.read_blocks(d):
            if b.get("first") and b["first"] <= n <= (b.get("last") or b["first"]):
                steps = [s for s in M.read_steps_tsv(M.day_dir(d) / "steps.tsv")
                         if re.findall(r"\d+", s["captures"]) and b["first"] <= int(re.findall(r"\d+", s["captures"])[0]) <= b["last"]]
                return (f"block #{b['first']}–#{b['last']} · {d} {b['start']}–{b['end']} · {b.get('title', '')}\n"
                        f"action: {b['explainer']}\ncontent: {b.get('description', '')}\nwhere: {b.get('where', '')}\n"
                        f"objects: {b.get('objects', '')}\nsteps:\n"
                        + "\n".join(f"  {s['time']} | {s['where']} | {s['action_description']} | {s['content_description'] or '-'} | "
                                    f"{s['objects'] or '-'} | #{s['captures']}" for s in steps))
    return f"no block contains capture {n}"


def search_steps(a):
    q = str(a.get("query", "")).strip()
    hits = search.search(q, kind="steps", limit=15)
    if not hits:
        return f"no results for '{q}'"
    out = []
    for h in hits:
        if h["kind"] == "screen":
            out.append(f"screen {h['day']} · {h['app']} · {h['where'][:50]} · “{h['text'][:150]}” · captures {h['captures']}")
        else:
            out.append(f"step   {h['day']} {h['time']} · {h['where'][:50]} · {h['text'][:150]} · captures {h['captures']}")
    return "\n".join(out)


TOOLS = {"read_day": read_day, "read_block": read_block, "search_steps": search_steps}


def parse(text):
    try:
        return reply_json(text)
    except ValueError:
        m = re.search(r'<invoke name="(\w+)">(.*?)</invoke>', text, re.S)      # the model's own tool-call style
        if m and m.group(1) in TOOLS:
            args = dict(re.findall(r'<parameter name="(\w+)">\s*(.*?)\s*</parameter>', m.group(2), re.S))
            return {"call": {"tool": m.group(1), **args}}
        return {}


def kinds_so_far():
    ks = sorted({p.get("kind", "") for p in _load().get("threads", []) if "→" in (p.get("kind") or "")})
    return "\n".join(f"- {k}" for k in ks) or "(none yet)"


CALL_TIMEOUTS_S = (60, 120)   # normal calls take 10-35 s; a hung one is stopped at 60 s, then retried with longer


def call_model(body, log=print):
    import subprocess
    from describe import CLAUDE_BIN, DATA_DIR
    for attempt, limit in enumerate(CALL_TIMEOUTS_S, 1):
        t = time.time()
        try:
            res = subprocess.run([CLAUDE_BIN, "-p", "--model", MODEL, "--output-format", "json", "--tools", "",
                                  "--strict-mcp-config", "--no-session-persistence", "--system-prompt", PROMPT],
                                 input=body, capture_output=True, text=True, timeout=limit, cwd=DATA_DIR)
            out = json.loads(res.stdout)
            log(f"    (model call {time.time() - t:.0f}s)")
            cost = out.get("total_cost_usd", 0) or 0
            try:
                import spend                      # counted in the day's spend log (for the daily cap)
                spend.record(cost)
            except Exception:
                pass
            return out.get("result", ""), cost
        except (subprocess.TimeoutExpired, ValueError) as ex:
            log(f"  model call {'stopped after ' + str(limit) + 's' if isinstance(ex, subprocess.TimeoutExpired) else 'failed'} "
                f"(attempt {attempt})")
    return "", 0.0


# ---------------------------------------------------------------- the run
def buckets_so_far():
    bs = sorted({p.get("bucket", "") for p in _load().get("threads", []) if p.get("bucket")})
    return "\n".join(f"- {b}" for b in bs) or "(none yet)"


def _blocks(days):
    return [(d, b) for d in days for b in review.read_blocks(d) if b.get("first")]


def _is_doing(b):
    return review._doing(f"{b['first']}-{b['last']}")


def overview(days):
    """Every block: [doing|looking] time · title — what was done · objects · #first."""
    out = []
    for d in days:
        bl = [b for b in review.read_blocks(d) if b.get("first")]
        if bl:
            out.append(f"=== {d} ({len(bl)} blocks)\n" + "\n".join(
                f"[{'doing' if _is_doing(b) else 'looking'}] {b['start']}–{b['end']} · {b.get('title') or ''} — "
                f"{b['explainer']} · objects: {(b.get('objects') or '-')[:300]} · #{b['first']}" for b in bl))   # full action text: outcomes come last
    return "\n\n".join(out)


FINISHED = re.compile(r"\b(sent|posted|commented|paid|submitted|saved|filed|signed|uploaded|replied|emailed|booked|"
                      r"ordered|transferred|approved|published|entered|edited|closed|resolved|escalated|raised)\b", re.I)
TRIGGER = re.compile(r"\b(asked|asks|asking|requested|requests|request|received|arrived|new ticket|opened a ticket|"
                     r"invoice from|complain\w*|reported|chased|reminder)\b", re.I)
def _words(t):
    return set(re.findall(r"[a-z]{4,}", (t or "").lower()))


def must_account(days):
    """[(first, label)]: blocks that look like a trigger or an ending, plus [doing] routines (a similar block at about
    the same time on another day). Each must end up in a thread or in skipped."""
    out, allb = [], _blocks(M.all_days())
    for d, b in _blocks(days):
        text = f"{b.get('title', '')} {b['explainer']}"
        why = ("ending" if FINISHED.search(text) and _is_doing(b) else "trigger" if TRIGGER.search(text) else "")
        if b["first"] in routine_firsts(days, allb):
            why = (why + ", " if why else "") + "routine"
        if why:
            out.append((b["first"], f"#{b['first']} {d} {b['start']} {b.get('title', '')} ({why})"))
    return out


def routine_firsts(days, allb=None):
    """[doing] blocks with a similar title at about the same time on another day: possible routines."""
    allb = allb or _blocks(M.all_days())
    hh = lambda x: int(x["start"][:2]) * 60 + int(x["start"][3:5]) if re.match(r"\d\d:\d\d", x["start"]) else -999
    out = set()
    def common(b):          # title words that aren't names (people, organisations, files named in its objects)
        names = {w.lower() for w in re.findall(r"\b[A-Z][A-Za-z]+", b.get("objects") or "")}
        return _words(b.get("title")) - names - {"with", "from", "about", "into", "and", "for", "this", "that"}
    for d, b in _blocks(days):          # [looking] too: a morning triage is mostly reading
        w = common(b)
        if any(d2 != d and abs(hh(b2) - hh(b)) <= 60 and len(w & common(b2)) >= 2 for d2, b2 in allb):
            out.add(b["first"])
    return out


def _block_of(ev):
    m = re.search(r"#\s*(\d+)", str(ev)) or re.search(r"(\d+)", str(ev))
    return int(m.group(1)) if m else 0


def _ev_ids(thread):
    return {_block_of(l.get("evidence", "")) for l in thread.get("links", []) if isinstance(l, dict)} - {0}


def _used(r):
    used = set().union(*(_ev_ids(p) for p in r.get("threads", []))) if r.get("threads") else set()
    return used | {_block_of(x.get("block", "")) for x in r.get("skipped") or [] if isinstance(x, dict)}


NAME = re.compile(r"\b[A-Z][a-zA-Z&]{2,}\b")
STOP = {"The", "And", "For", "With", "From", "Customer", "Morning", "End", "Day", "Weekly", "Daily", "Pending"}


def _names(t):
    return {w for w in NAME.findall(t or "")} - STOP


def look_alikes(r, earlier):
    """[(new title, earlier id, earlier title)]: new threads that share a name and kind words with an earlier thread
    that isn't done, so are probably the same piece of work continuing."""
    out = []
    for p in r.get("threads", []):
        if str(p.get("id") or "new") != "new":
            continue
        for e in earlier:
            if str(e.get("status", "")).startswith("done"):
                continue
            shared = _names(p.get("title")) & _names(e.get("title"))
            kind_words = _words(p.get("kind")) & _words(e.get("kind"))
            if shared and (len(kind_words) >= 2 or len(shared) >= 2):
                out.append((p.get("title", ""), e["id"], e.get("title", "")))
                break
    return out


def checks(r, reads, days, must, earlier=()):
    """Everything the answer still owes (empty when it is ready)."""
    out = []
    alike = look_alikes(r, earlier)
    if alike:
        out.append("These new threads look like earlier threads that aren't done. If one continues the earlier work, give it "
                   "the earlier id (and only its new links); if it is really different work, keep it new: "
                   + "; ".join(f"'{t}' ~ {i} ('{et}')" for t, i, et in alike))
    searched = " ".join(x.split("\n", 1)[0].lower() for x in reads if x.startswith("[search_steps"))
    read_ids = {int(m) for x in reads if x.startswith("[read_block") for m in re.findall(r'"first": "?(\d+)', x.split("\n", 1)[0])}
    kinds = {p.get("kind", "") for p in r.get("threads", []) if p.get("kind")}
    unsearched = [k for k in kinds if not any(w in searched for w in re.findall(r"[a-z]{5,}", k.lower()))]
    if unsearched:
        out.append(f"Run search_steps for repeats of: {'; '.join(unsearched[:6])}.")
    for p in r.get("threads", []):        # only new threads: an extension's new links are clear from the overview
        if str(p.get("id") or "new") == "new" and len(p.get("links", [])) > 1 and not (_ev_ids(p) & read_ids):
            out.append(f"Read at least one block of the thread '{p.get('title', '')}'.")
    starts = {_block_of(p["links"][0].get("evidence", "")) for p in r.get("threads", []) if p.get("links")}
    skipped = {_block_of(x.get("block", "")) for x in r.get("skipped") or [] if isinstance(x, dict)}
    routines = [label for first, label in must if "routine" in label and first not in starts | skipped]
    if routines:
        out.append("These look like routines (similar work at about the same time on other days). Make each the first "
                   "link of a thread of its own (kind e.g. \"start of day → triage the queue\"), even if its parts also "
                   "start other threads, or put it in \"skipped\" saying why it isn't a routine: " + "; ".join(routines))
    missing = [label for first, label in must if first not in _used(r)]
    if missing:
        out.append("These blocks are in no thread and not in skipped. Add each to a thread or to \"skipped\" with a reason: "
                   + "; ".join(missing))
    return out


def _load():
    """Threads so far (inferred_threads.json, or the old inferred_paths.json with its keys renamed)."""
    return M.load_threads() or {"threads": [], "runs": [], "skipped": []}


def _outside(prev, window):
    """Earlier threads with their links inside this window removed (this run re-reads those days)."""
    out = []
    for p in prev.get("threads", []):
        links = [l for l in p.get("links", []) if l.get("date") not in window]
        if links:
            out.append({**p, "links": links, "days": sorted({l.get("date", "") for l in links if l.get("date")})})
    return out


def earlier_threads(earlier):
    if not earlier:
        return "(none)"
    lines = []
    for p in earlier:
        last = p["links"][-1]
        lines.append(f"- {p['id']} · {p['title']} · {p.get('kind', '')} · {p.get('status', '')} · now: {p.get('now', '')[:100]} · last: "
                     f"{last.get('date', '')} {last.get('what', '')[:100]}")
    return "\n".join(lines)


def run(days_back=3, end=None, log=lambda *a: print(*a, flush=True)):
    end = end or dt.date.today()
    days = [d for d in M.all_days() if end - dt.timedelta(days=days_back - 1) <= d <= end]
    if not days:
        raise SystemExit("no days with data in that window")
    window = {str(d) for d in days}
    earlier = _outside(_load(), window)
    cutoff = str(days[0] - dt.timedelta(days=14))
    shown = [p for p in earlier if not str(p.get("status", "")).startswith("done") or (p.get("days") or [""])[-1] >= cutoff]
    must = must_account(days)
    head = (f"KINDS SO FAR:\n{kinds_so_far()}\n\nBUCKETS SO FAR:\n{buckets_so_far()}\n\nEARLIER THREADS:\n{earlier_threads(shown)}\n\n"
            f"DAYS ({days[0]} to {days[-1]}):\n{overview(days)}\n\nMUST ACCOUNT FOR:\n"
            + ("\n".join(label for _, label in must) or "(none)"))
    reads, cost, threads, t0, sent_back, skipped = [], 0.0, None, time.time(), False, []
    log(f"look-back over {len(days)} day(s): {', '.join(sorted(window))} · {len(earlier)} earlier thread(s) · "
        f"{len(must)} to account for")
    for turn in range(MAX_TOOL_CALLS + 2):
        last = turn >= MAX_TOOL_CALLS or cost >= MAX_RUN_COST
        body = head + "\n\nREAD SO FAR:\n" + ("\n\n".join(reads) or "(nothing yet)")
        if last:
            body += "\n\n(No more tool calls: answer now with your threads.)"
        text, c = call_model(body, log)
        cost += c
        r = parse(text)
        if "threads" not in r and isinstance(r.get("paths"), list):     # the old word, if the model echoes it
            r["threads"] = r.pop("paths")
        if "threads" in r:
            problems = [] if (last or sent_back) else checks(r, reads, days, must, earlier)      # one send-back at most
            if problems:
                sent_back = True
                reads.append("[check] Before answering:\n" + "\n".join(f"- {x}" for x in problems))
                log(f"  turn {turn + 1}: sent back · " + " | ".join(x[:70] for x in problems)[:220] + f"  (${c:.3f})")
                continue
            threads = [p for p in r["threads"] if isinstance(p, dict)]
            used = _used(r)
            skipped = ([x for x in (r.get("skipped") or []) if isinstance(x, dict)]
                       + [{"block": f, "why": "not covered: the agent gave no thread or reason"} for f, _ in must if f not in used])
            log(f"  turn {turn + 1}: {len(threads)} thread(s), {len(r.get('skipped') or [])} skipped  (${c:.3f})")
            break
        call = r.get("call") or (r if r.get("tool") else {})       # it sometimes sends the call without the wrapper
        tool = call.get("tool")
        if tool not in TOOLS:
            log(f"  turn {turn + 1}: no usable call ({text[:100]!r})")
            reads.append("[note] Reply with one valid tool call, or with your threads.")
            continue
        args = {k: v for k, v in call.items() if k != "tool"}
        out = TOOLS[tool](args)
        log(f"  turn {turn + 1}: {r.get('thinking', '')[:90]}\n           {tool}({', '.join(f'{k}={v}' for k, v in args.items())}) "
            f"← {len(out.splitlines())} lines  (${c:.3f})")
        reads.append(f"[{tool} {json.dumps(args, ensure_ascii=False)}]\n{out}")
    if threads is None:
        log("no threads returned")
        return cost
    save(threads, days, cost, log, skipped)
    log(f"done · {len(threads)} thread(s) · ${cost:.3f} · {time.time() - t0:.0f}s")
    return cost


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "thread"


def _skipped_records(skipped):
    """[{first, date, time, title, why}] for the blocks it considered and left out, with the block's details."""
    by_first = {b["first"]: (d, b) for d in M.all_days() for b in review.read_blocks(d) if b.get("first")}
    out = []
    for x in skipped:
        n = _block_of(x.get("block", ""))
        d, b = by_first.get(n, (None, None))
        out.append({"first": n, "date": str(d) if d else "", "time": f"{b['start']}–{b['end']}" if b else "",
                    "title": (b.get("title") or b["explainer"][:60]) if b else "", "why": x.get("why", "")})
    return out


def _fill(l, by_first):
    """Add date, time, where and the block's capture number to a link, from its evidence."""
    n = _block_of(l.get("evidence", ""))
    d, b = by_first.get(n, (None, None))
    if b is None:                       # evidence named a capture inside a block, not its first
        for (dd, bb) in by_first.values():
            if bb["first"] <= n <= (bb.get("last") or bb["first"]):
                d, b = dd, bb
                break
    step_t = re.search(r"step\s*(\d\d:\d\d)", str(l.get("evidence", "")))
    out = {"evidence": l.get("evidence", ""), "what": l.get("what", ""), "reason": l.get("why") or l.get("reason", ""),
           "date": str(d) if d else l.get("date", ""), "time": step_t.group(1) if step_t else (b["start"] if b else l.get("time", "")),
           "where": (b.get("where") or "")[:60] if b else l.get("where", ""), "ids": [b["first"]] if b else ([n] if n else [])}
    return out


def save(threads, days, cost, log=print, skipped=()):
    """Write this run's threads. Earlier threads keep their links outside this run's days; a thread the agent extends
    gets its new links added; nothing outside the window is deleted."""
    pdir = INFERRED / M.THREADS_MD_DIR
    pdir.mkdir(parents=True, exist_ok=True)
    window = {str(d) for d in days}
    prev = _load()
    earlier = {p["id"]: p for p in _outside(prev, window)}
    by_first = {b["first"]: (d, b) for d, b in _blocks(M.all_days())}
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    touched, used = set(), set(earlier)
    for p in threads:
        links = [_fill(l, by_first) for l in p.get("links", []) if isinstance(l, dict)]
        pid = str(p.get("id") or "new")
        if pid in earlier:                                     # extends an earlier thread
            e = earlier[pid]
            have = {(l.get("evidence"), l.get("date")) for l in e["links"]}
            e["links"] = sorted(e["links"] + [l for l in links if (l["evidence"], l["date"]) not in have],
                                key=lambda l: (l.get("date", ""), l.get("time", "")))
            e.update(status=p.get("status") or e.get("status", ""), title=p.get("title") or e["title"],
                     kind=p.get("kind") or e.get("kind", ""), bucket=p.get("bucket") or e.get("bucket", ""),
                     now=p.get("now") or e.get("now", ""), waiting_on=p.get("waiting_on", ""), extended=stamp)
        else:
            pid = _slug(p.get("title", ""))
            while pid in used:
                pid += "-2"
            earlier[pid] = {"id": pid, "title": p.get("title", ""), "status": p.get("status", ""), "kind": p.get("kind", ""),
                            "bucket": p.get("bucket", ""), "now": p.get("now", ""), "waiting_on": p.get("waiting_on", ""),
                            "links": sorted(links, key=lambda l: (l.get("date", ""), l.get("time", ""))), "found": stamp,
                            "window": [str(days[0]), str(days[-1])]}
        used.add(pid)
        touched.add(pid)
    allp = []
    for p in earlier.values():
        p["days"] = sorted({l.get("date", "") for l in p["links"] if l.get("date")})
        allp.append(p)
    allp.sort(key=lambda r: (r.get("days") or [""])[0])
    for f in pdir.glob("*.md"):
        if f.stem not in earlier:
            f.unlink()
    for p in allp:
        (pdir / f"{p['id']}.md").write_text(
            f"# {p['title']}\nstatus: {p['status']} · now: {p.get('now', '')}\nkind: {p['kind']} · bucket: {p.get('bucket', '')} · found {p.get('found', '')}"
            + (f" · extended {p['extended']}" if p.get("extended") else "") + "\n\nLinks (evidence · what · why it belongs):\n"
            + "".join(f"- {l.get('date', '')} {l.get('time', '')} · {l.get('evidence', '')} · {l.get('where', '')} · "
                      f"{l.get('what', '')}\n  why: {l.get('reason', '')}\n" for l in p["links"]))
    new_skipped = _skipped_records(skipped)
    all_skipped = sorted([x for x in prev.get("skipped", []) if x.get("date") not in window] + new_skipped,
                         key=lambda x: (x["date"], x["first"]))
    runs = (prev.get("runs") or []) + [{"at": stamp, "window": [str(days[0]), str(days[-1])], "cost": round(cost, 4),
                                        "threads": len(touched), "skipped": len(new_skipped)}]
    (INFERRED / "INDEX.md").write_text(
        "# Inferred · judgements, not facts\nWritten by the look-back agent. Every link cites blocks; check it against them "
        "before relying on it.\n\n"
        "Look-back runs:\n" + "".join(f"- {r['at']} over {r['window'][0]}–{r['window'][1]} · {r.get('threads', 0)} thread(s) · ${r['cost']:.3f}\n" for r in runs)
        + "\nThreads (bucket · title · status · kind · days · file):\n"
        + "".join(f"- {r.get('bucket', '')} · {r['title']} · {r['status']} · {r['kind']} · {', '.join(r['days'])} · {M.THREADS_MD_DIR}/{r['id']}.md\n"
                  for r in sorted(allp, key=lambda r: (r.get('bucket', ''), (r.get('days') or [''])[0])))
        + "\nConsidered and left out (block · why):\n"
        + "".join(f"- {x['date']} {x['time']} · block #{x['first']} {x['title']} · {x['why']}\n" for x in all_skipped))
    THREADS_JSON.write_text(json.dumps({"found": stamp, "window": [min(r["window"][0] for r in runs), max(r["window"][1] for r in runs)],
                                        "runs": runs, "threads": allp, "skipped": all_skipped}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    a = sys.argv[1:]
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    run(int(opt("--days", 3)), dt.date.fromisoformat(opt("--end")) if opt("--end") else None)
