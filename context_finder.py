"""DEPRECATED (2026-11-30): switched off in the live pipeline and due to be removed. Finding pieces of work across
days is now the look-back agent's job (lookback.py → memory/inferred/). Kept for now only as a source of tools to
reuse; don't build on it.

Context finder: an agent that decides whether we understand what a thread is about, and if not, reads the
underlying screens until it does. What it learns is saved on the thread (`understanding`), with the captures it
read, so it never reads the same thing twice.

Each turn the model sees the thread, what it understood before, the thread's recent blocks and everything read so
far, and replies with either
  {"understood": false, "missing": ..., "read": {"tool": ..., ...}}     read more
  {"understood": true, "done": {...}}                                    it understands (or has read enough)
Code runs the read (no model involved) and calls again. At most MAX_READS reads per run.

Tools (local, read-only):
  read_steps(block)                       a block's steps: time | where | action | content | objects
  find_screen(window, looking_for)        up to 3 captures of that window (any day) whose text contains it
  read_screen(block | "#capture")         the stored screen text of that window at that moment

Live (review.live_review → after threads.update): threads that got new blocks, except routine ones, at most
MAX_RUNS_A_DAY runs that read something per day.

    python context_finder.py <thread id>      run it now on one thread (saves its understanding)
"""
import datetime as dt
import json
import re
import sqlite3
import sys
import time
from collections import Counter

import bundle
import memory_build as M
import review
import threads as T
from workflows import claude

MODEL = "sonnet"
MAX_READS = 4
READ_LINES = 100
FIND_HITS = 3
FIND_SCAN = 600                 # most recent captures of a window searched by find_screen
MAX_RUNS_A_DAY = 10             # runs that read something
ROUTINE_AREAS = {"Personal browsing and admin"}
STATE = M.DATA_DIR / "context_finder.json"   # machine state, not a thread

PROMPT = """You write what one person's THREAD of work is about. A thread is a piece of work they come back to \
(a document they're building, an email conversation, a case, a feature); blocks were matched to it by a quick \
sorter that doesn't understand them. Below: the thread, what was UNDERSTOOD before (if anything, with what was \
already read), its recent BLOCKS (stretches of work: action = what they did, content = what was on screen), and \
anything you have READ so far in this run.

Your job: make sure we understand
  (a) what the thing is, as a whole (the whole document, page or conversation, not only the part touched today),
  (b) what they are doing with it: what their actions mean (what a formula calculates, what a message asks),
  (c) why, only if something on screen says it.
(a) is understood only when every part you can see named (sheet tabs, sections, linked pages, earlier messages in \
the conversation) has been read, or searched for with find_screen and not found on any screen.
If what was understood before still covers the new blocks, stop at once. Otherwise read the underlying screens, one \
read at a time, choosing the read most likely to fill the gap. To see other parts of the same document or page \
(another sheet, an earlier email in the thread), use find_screen with the window's name and a heading or word you \
expect there, then read_screen the best match.

Tools:
  read_steps   {"tool": "read_steps", "block": <block's first capture number>}
  find_screen  {"tool": "find_screen", "window": "<part of the window title>", "looking_for": "<word or heading>"}
  read_screen  {"tool": "read_screen", "block": <n>}  or  {"tool": "read_screen", "capture": <n>}
Don't repeat a read listed as already read. Stop as soon as more reading would not change your answer.

A block that is clearly not part of this thread (a different piece of work the sorter put here): list its first \
capture number in "not_this_thread".
Rules for the answer: say only what the screens show. Mark anything you infer with "(inferred)". "why" is \
"not visible" unless a screen states it. Keep exact names and figures only where they explain the thing.

Reply with ONLY a JSON object, one of:
{"understood": false, "missing": "what we don't know yet", "read": {…one tool call…}}
{"understood": true, "done": {"about": "2-4 sentences: what the thing is as a whole, and why if a screen says it \
(else end with 'Purpose not visible.')", "now": "1-2 sentences: what is happening now, explaining the latest actions, \
then ' · ' and a 1-3 word status, e.g. 'drafting', 'sent', 'waiting for reply'", "confidence": "high|medium|low", \
"sources": ["capture #… (what it showed)", "steps of block #…"], "not_this_thread": [], "parts": [{"name": "every part you saw named: a \
sheet tab or section of the main document, or an earlier message in the same conversation (not every page \
visited)", "read": true | false | "not on screen"}]}}"""


def _con():
    con = sqlite3.connect(M.DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def thread_blocks(t, days=3):
    """The thread's blocks from its last few days, as review.read_blocks gives them."""
    out = []
    for d in sorted({b["day"] for b in t.get("blocks", [])})[-days:]:
        firsts = {b["first"] for b in t["blocks"] if b["day"] == d}
        out += [dict(b, day=d) for b in review.read_blocks(dt.date.fromisoformat(d)) if b.get("first") in firsts]
    return out


def find_block(blocks, n):
    n = int(re.sub(r"\D", "", str(n)) or 0)
    return next((b for b in blocks if b["first"] == n), None) or next((b for b in blocks if b["first"] <= n <= b["last"]), None)


def _window_text(row, app=None):
    wins = bundle.row_windows(row)
    mine = [w for w in wins if w["app"] == (app or row["app"]) and (w["title"] == (row["title"] or "") or not app)]
    mine = mine or [w for w in wins if w["app"] == (app or row["app"])] or wins[:1]
    return (mine[0]["title"], mine[0]["text"]) if mine else ("", "")


# ---------------------------------------------------------------- tools
def read_steps(blocks, a):
    b = find_block(blocks, a.get("block"))
    if not b:
        return f"no block {a.get('block')} in this thread", None
    rows = []
    for s in M.read_steps_tsv(M.day_dir(dt.date.fromisoformat(b["day"])) / "steps.tsv"):
        ids = [int(x) for x in re.findall(r"\d+", s["captures"])]
        if ids and b["first"] <= ids[0] <= b["last"]:
            rows.append(f"{s['time']} | {s['where']} | {s['action_description']} | {s['content_description'] or '-'} | {s['objects'] or '-'}")
    return f"steps of block #{b['first']} ({b.get('title', '')}):\n" + "\n".join(rows), f"steps #{b['first']}"


def find_screen(blocks, a):
    win, want = str(a.get("window") or "").strip(), str(a.get("looking_for") or "").strip().lower()
    if not win or not want:
        return "find_screen needs a window and looking_for", None
    con = _con()
    rows = con.execute("select * from events where kind='capture' and layout is not null and (title like ? or app like ?) "
                       "order by id desc limit ?", (f"%{win}%", f"%{win}%", FIND_SCAN)).fetchall()
    hits, seen = [], set()
    for r in rows:
        title, text = _window_text(r)
        lead = want.split()[0] if want.split() else want
        for line in text.splitlines():
            low = line.lower()
            # a line naming several parts at once ("Schedule A │ Schedule B │ Schedule C") is a tab bar or menu,
            # not the part itself
            if want in low and not (len(lead) > 3 and low.count(lead) >= 2):
                key = re.sub(r"\s+", " ", line.strip().lower())[:80]
                if key not in seen:
                    seen.add(key)
                    when = dt.datetime.fromtimestamp(r["ts"]).strftime("%m-%d %H:%M")
                    hits.append(f"#{r['id']}  {when}  {title[:50]}  “{line.strip()[:120]}”")
                break
        if len(hits) >= FIND_HITS:
            break
    return (f"captures of '{win}' containing '{want}':\n" + "\n".join(hits)) if hits else f"no capture of '{win}' contains '{want}'", None


def read_screen(blocks, a):
    con = _con()
    if a.get("capture"):
        row = con.execute("select * from events where id=? and kind='capture'", (int(re.sub(r"\D", "", str(a["capture"])) or 0),)).fetchone()
        if not row:
            return f"no capture {a['capture']}", None
        title, text = _window_text(row)
        src = f"#{row['id']}"
    else:
        b = find_block(blocks, a.get("block"))
        if not b:
            return f"no block {a.get('block')} in this thread", None
        rows = con.execute("select * from events where kind='capture' and id between ? and ? and layout is not null",
                           (b["first"], b["last"])).fetchall()
        if not rows:
            return "no stored screens for that block", None
        app = Counter(r["app"] for r in rows).most_common(1)[0][0]
        row = max((r for r in rows if r["app"] == app),
                  key=lambda r: (any(t in (r["trigger"] or "") for t in ("typed", "enter", "click")), len(_window_text(r, app)[1])))
        title, text = _window_text(row, app)
        src = f"#{row['id']}"
    when = dt.datetime.fromtimestamp(row["ts"]).strftime("%Y-%m-%d %H:%M")
    lines = [l for l in text.splitlines() if l.strip()][:READ_LINES]
    return f"screen of capture {src} ({when}) · {row['app']} · {title}:\n" + "\n".join(lines), f"screen {src}"


TOOLS = {"read_steps": read_steps, "find_screen": find_screen, "read_screen": read_screen}


def parse_reply(text):
    """The model's reply as a dict, whatever shape it came in: our JSON, JSON with the tool name as a key, or the
    XML tool-call style (<invoke name="read_screen"><parameter name="block">13331</parameter></invoke>)."""
    r = {}
    try:
        r = json.loads(text[text.find("{"): text.rfind("}") + 1])
    except ValueError:
        pass
    if r.get("understood") or "done" in r:
        return r
    rd = r.get("read") if isinstance(r.get("read"), dict) else {}
    tool = rd.get("tool") if rd.get("tool") in TOOLS else next((n for n in TOOLS if n in rd), None)
    if tool and isinstance(rd.get(tool), dict):
        rd = {**rd[tool]}
    if not tool:                                     # not JSON we understand: find the first tool named in the text
        hits = sorted((text.find(n), n) for n in TOOLS if n in text)
        tool = hits[0][1] if hits else None
        rd = {}
    if not tool:
        return r
    src = json.dumps(rd) + " " + text
    def grab(name, pat):
        m = (re.search(rf'"{name}"\s*:\s*"?{pat}"?', src) or re.search(rf'<parameter name="{name}">\s*{pat}\s*</parameter>', src))
        return m.group(1).strip() if m else None
    args = {k: v for k, v in (("block", grab("block", r"#?(\d+)")), ("capture", grab("capture", r"#?(\d+)")),
                              ("window", grab("window", r"([^\"<]+)")), ("looking_for", grab("looking_for", r"([^\"<]+)"))) if v}
    return {"understood": False, "missing": r.get("missing", ""), "read": {"tool": tool, **args}}


def _norm(x):
    return re.sub(r"[^a-z0-9 ]", " ", str(x).lower()).split()


def _looked_for(name, searched):
    """Was this part searched for already (under this or a similar name)?"""
    n = set(_norm(name))
    return any(len(n & set(_norm(k))) >= min(2, len(set(_norm(k)))) for k in searched if _norm(k))


# ---------------------------------------------------------------- the agent
def run(tid, log=print, save=True):
    """One run on one thread. Returns (cost, read_anything)."""
    th = T.load_all()
    t = th.get(tid)
    if not t:
        raise SystemExit(f"no thread {tid}")
    blocks = thread_blocks(t)
    before = t.get("understanding") or {}
    head = (f"THREAD: {t['title']}\nabout: {t.get('about', '') or '(not written yet)'}\nnow: {t.get('now', '') or '-'}\n"
            f"objects: {'; '.join(t.get('objects', []))}\n\n"
            + ("UNDERSTOOD BEFORE:\n" + json.dumps({k: before.get(k) for k in ("sources", "parts")},
                                                   ensure_ascii=False) + f"\nalready read: {', '.join(before.get('read', [])) or '-'}\n\n"
               if before else "UNDERSTOOD BEFORE: (nothing yet)\n\n")
            + "BLOCKS:\n" + "\n".join(
                f"#{b['first']} {b['day']} {b['start']}–{b['end']} | {b.get('title', '')} | action: {b['explainer']} | "
                f"content: {b.get('description', '') or '-'} | where: {b.get('where', '') or '-'}" for b in blocks))
    reads, read_keys, cost = [], list(before.get("read", [])), 0.0
    turns = []          # the run's log, saved on the thread
    searched = set(before.get("searched", []))      # parts already looked for in earlier runs
    sent_back = False
    log(f"══ context finder · {t['title']}  ({len(blocks)} blocks{', understood before' if before else ''})")
    done = None
    for turn in range(MAX_READS + 1):
        body = head + "\n\nREAD THIS RUN:\n" + ("\n\n".join(reads) or "(nothing yet)")
        if turn == MAX_READS:
            body += "\n\n(No more reads allowed: answer now with understood: true and your best understanding.)"
        text, _, _, c = claude(MODEL, PROMPT, body)
        cost += c
        r = parse_reply(text)
        if not r:
            log(f"   turn {turn + 1}: unreadable reply, asking again: {text[:120]!r}")
            text, _, _, c = claude(MODEL, PROMPT, body + "\n\n(Your last reply was not valid JSON. Reply with ONLY the JSON object.)")
            cost += c
            r = parse_reply(text)
            if not r:
                log(f"   turn {turn + 1}: unreadable again, stopping")
                break
        if r.get("understood") or "done" in r:
            done = r.get("done") or {}
            # code, not the model: a named part that was neither read nor searched for sends it back to look
            unread = [p.get("name") for p in done.get("parts", []) if isinstance(p, dict) and p.get("read") is False
                      and p.get("name") and not _looked_for(p["name"], searched)]
            if unread and len(unread) <= 3 and not sent_back and turn < MAX_READS:
                log(f"   turn {turn + 1}: answered, but parts not looked for: {', '.join(unread)} → sent back")
                turns.append({"kind": "sent back", "note": f"parts not looked for: {', '.join(unread)}", "cost": round(c, 4)})
                reads.append(f"[check] You listed these parts as not read and haven't searched for them: {', '.join(unread)}. "
                             f"Use find_screen for each (with the window's name) before answering.")
                searched.update(unread)          # ask once per part
                sent_back = True
                done = None
                continue
            log(f"   turn {turn + 1}: understood ✓ (${c:.3f})")
            turns.append({"kind": "understood", "note": done.get("confidence", ""), "cost": round(c, 4)})
            break
        rd = r.get("read") or {}
        tool = rd.get("tool")
        if tool not in TOOLS:            # no usable tool: make the next turn the answer
            reads.append("[note] No valid tool was given. Answer now with understood: true.")
            log(f"   turn {turn + 1}: no usable tool in {str(r)[:160]}")
            turns.append({"kind": "no tool", "note": str(rd)[:80], "cost": round(c, 4)})
            continue
        log(f"   turn {turn + 1}: missing: {r.get('missing', '')}")
        out, key = TOOLS[tool](blocks, rd) if tool in TOOLS else (f"unknown tool {tool}", None)
        if tool == "find_screen":
            searched.add(str(rd.get("looking_for", "")))
        if key and key in read_keys:
            out = f"(already read {key} in an earlier run; its contents are reflected in UNDERSTOOD BEFORE)"
        elif key:
            read_keys.append(key)
        log(f"      → {tool}({', '.join(f'{k}={v}' for k, v in rd.items() if k != 'tool')})  ← {len(out.splitlines())} lines (${c:.3f})")
        reads.append(f"[{tool} {json.dumps({k: v for k, v in rd.items() if k != 'tool'}, ensure_ascii=False)}]\n{out}")
        turns.append({"kind": "read", "missing": r.get("missing", ""), "tool": tool,
                      "args": {k: v for k, v in rd.items() if k != "tool"}, "lines": len(out.splitlines()),
                      "result": out.splitlines()[0][:160] if out else "", "cost": round(c, 4)})
    if save:
        th = T.load_all()
        t = th[tid]
        t["finder_runs"] = (t.get("finder_runs", []) + [{
            "at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "turns": turns, "cost": round(cost, 4),
            "outcome": "understood" if done else "stopped without an answer", "reads": sum(1 for x in turns if x["kind"] == "read")}])[-10:]
        T.save(t)
    if done:
        for k in ("about", "now", "confidence"):
            log(f"      {k}: {done.get(k, '')}")
        log(f"      sources: {'; '.join(done.get('sources', []))}")
        if save:
            th = T.load_all()                      # fresh copy: other updates may have run meanwhile
            t = th[tid]
            t["about"], t["now"] = done.get("about") or t.get("about", ""), done.get("now") or t.get("now", "")
            t["understanding"] = {**{k: done.get(k, "") for k in ("confidence",)},
                                  "sources": done.get("sources", []), "read": read_keys[-30:],
                                  "searched": sorted(searched)[-30:],
                                  "parts": done.get("parts", []),
                                  "updated": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
            T.save(t)
            move_out(tid, done.get("not_this_thread") or [], log)
            T.write_index(T.load_all())
    log(f"   ${cost:.3f}")
    return cost, bool(reads)


def move_out(tid, firsts, log=print):
    """Blocks the finder says aren't part of this thread go to a new thread of their own (titled after the block)."""
    import review
    firsts = {int(re.sub(r"\D", "", str(x)) or 0) for x in firsts}
    if not firsts:
        return
    th = T.load_all()
    t = th.get(tid)
    for b in [b for b in t.get("blocks", []) if b["first"] in firsts]:
        t["blocks"].remove(b)
        nt = {"v": 2, "id": T.new_id(b["title"], th), "title": b["title"], "area": t.get("area", ""), "first_seen": b["day"],
              "last_seen": f"{b['day']} {b['end']}", "blocks": [b], "about": "", "now": "", "objects": []}
        th[nt["id"]] = nt
        T.save(nt)
        day = dt.date.fromisoformat(b["day"])
        bl = review.read_blocks(day)
        for x in bl:
            if x.get("first") == b["first"]:
                x["thread"] = nt["id"]
        review.write_blocks(day, bl)
        log(f"      moved block #{b['first']} ({b['title']}) out of {tid} → {nt['id']}")
    T.save(t)


def _state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def after_update(day, thread_ids, log=print, cap=True):
    """Live: write about/now for every thread that just got new blocks. Routine threads get `now` from their last
    block, no model. Runs that read screens are capped per day."""
    st = _state()
    d = day.isoformat()
    used = st.get(d, 0)
    th = T.load_all()
    cost = 0.0
    for tid in dict.fromkeys(thread_ids):
        t = th.get(tid)
        if not t:
            continue
        if t.get("area") in ROUTINE_AREAS:
            last = t["blocks"][-1] if t.get("blocks") else {}
            t["now"] = f"{last.get('title', '')} ({last.get('start', '')}) · routine"
            t["about"] = t.get("about") or f"Routine: {t['title']}."
            T.save(t)
            continue
        if cap and used >= MAX_RUNS_A_DAY:
            log(f"context finder: daily cap reached ({MAX_RUNS_A_DAY}), skipped {tid}")
            continue
        try:
            c, read = run(tid, log)
        except Exception as ex:
            log(f"context finder failed on {tid}: {str(ex)[:120]}")
            continue
        cost += c
        used += 1 if read else 0
    st[d] = used
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st))
    return cost


if __name__ == "__main__":
    run(sys.argv[1])
