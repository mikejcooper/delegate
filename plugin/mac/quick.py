"""The quick look, on trial: spots what you did by hand within minutes, beside the twice-weekly finder
(agent_ideas.py), which it never changes. Nothing it finds is shown anywhere yet; it is kept to be compared.

It runs only while a trial is on (quick/state.json has an "until" that hasn't passed): `quick.py --start 7`.

  look    after every update of the day's blocks, which come every 10 minutes while a trial is on (auto.py) and there is
          something new: what in the new ones was done by hand that an agent handles, or could (Haiku). Then, for
          each find about an agent, whether the change holds, against its text and the notes (Sonnet,
          agent_ideas.check_changes)
  daily   from 18:00: the day's blocks and the running list -> the list brought up to date, and which jobs on it
          are worth an agent. The first time it reads the last recorded days, one by one

The recorder asks wants() twice a minute (no model, no import of this file while no trial is on) and starts this
file as a process of its own, one at a time, so its calls are counted as its own.

Data, all in data/quick/: state.json (the trial's dates, how far each part has read, the list), finds.jsonl (each
thing found, with the check's verdict), runs.jsonl (each run's seconds, tokens and cost).

    python quick.py --start [days]     start a trial (7 days)
    python quick.py --stop             end it
    python quick.py --report           what it found, beside what the finder suggests
    python quick.py look|daily         one run now
"""
import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import agent_ideas as A
import memory_build as M
import review
import workflows as W

DIR = M.DATA_DIR / "quick"
STATE, FINDS, RUNS, LOCKED = DIR / "state.json", DIR / "finds.jsonl", DIR / "runs.jsonl", DIR / "lock"
LOOK_BLOCKS = 5           # blocks in one look: in longer lists it overlooks things
BEFORE_MIN = 60           # minutes of earlier notes shown with them, so work cut in two by an update still makes sense
DAILY_HOUR = 18
RETRY_S, TRIES = 900, 3   # a run that failed: again after this long, this many times, then its part is passed over
FEW_BLOCKS = 30           # fewer than this left over from a day are read with the next day's
MIN_SEEN, MIN_DAYS = 3, 2  # a job is only considered for an agent once seen this often, on this many days


# ---- the trial and its state --------------------------------------------------------------------------------------
def load():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def save(st):
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    os.replace(tmp, STATE)


def on(st, now=None):
    return (st.get("until") or 0) > (now or time.time())


def _append(path, row):
    DIR.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def rows(path):
    try:
        return [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]
    except (OSError, ValueError):
        return []


def start(days=7):
    """Starts from now: nothing before it is looked at, except the days the first daily run reads."""
    now = time.time()
    con = sqlite3.connect(f"file:{M.DB_PATH}?mode=ro", uri=True, timeout=30)
    last = con.execute("select coalesce(max(id), 0) from events").fetchone()[0]
    con.close()
    st = load()
    st.update({"since": now, "until": now + days * 86400, "block_to": last})
    st.setdefault("daily_to", 0)
    st.setdefault("list", [])
    save(st)
    return st


# ---- what there is to do ------------------------------------------------------------------------------------------
def new_blocks(st, day):
    """The day's described blocks that reach past what was looked at."""
    return [dict(b, _day=str(day)) for b in review.read_blocks(day)
            if b.get("first") and (b.get("last") or 0) > st.get("block_to", 0) and b.get("explainer")]


def wants(now=None, st=None):
    """What there is to do: "look", "daily" or None. No model is called."""
    now, st = now or time.time(), st or load()
    if not on(st, now):
        return None
    tried = st.get("tried") or {}
    ready = lambda k: now - (tried.get(k) or {}).get("at", 0) >= RETRY_S  # noqa: E731
    today = dt.date.fromtimestamp(now)
    f = review.blocks_path(today)
    if ready("look") and f.exists() and f.stat().st_mtime > st.get("blocks_at", 0) and new_blocks(st, today):
        return "look"
    if dt.datetime.fromtimestamp(now).hour >= DAILY_HOUR and st.get("daily") != str(today) and ready("daily"):
        return "daily"
    return None


# ---- calls, counted per run ---------------------------------------------------------------------------------------
_sum, _sum_lock = {"in": 0, "out": 0, "cost": 0.0}, threading.Lock()


def ask(model, system, text, effort=None, cache_system=False, call=None):
    """workflows.claude, added up for the run it belongs to."""
    r = W.claude(model, system, text, effort=effort, cache_system=cache_system,
                 call="check" if call == "check changes" else call)
    with _sum_lock:
        _sum["in"] += r[1]
        _sum["out"] += r[2]
        _sum["cost"] += r[3]
    return r


@contextlib.contextmanager
def counted(kind, **more):
    """One part of a run, written to runs.jsonl when it worked."""
    before, t = dict(_sum), time.time()
    yield more
    _append(RUNS, dict({"ts": round(t, 1), "kind": kind, "s": round(time.time() - t, 1)}, **more,
                       **{k: round(_sum[k] - before[k], 5) for k in _sum}))


# ---- the look and the check ---------------------------------------------------------------------------------------
LOOK_PROMPT = """You watch one person's work, a few minutes at a time, for things their agents could take over. Read the NEW NOTES and list only what is worth keeping. EARLIER NOTES are the hour before, already read: use them to understand the new ones, and never list something that only they show.

- "fix": they did by hand, their own way, something one of THEIR AGENTS handles: sent their own answer instead of its draft, corrected what it made, did a step it missed. One entry per person, case or item, even when one note holds several.
- "by hand": a piece of routine work no agent handles, that they would plausibly do again the same way (checking, copying between apps, chasing, replying to the same kind of message, filing). Never one-off thinking, reading, browsing, chatting with an AI, building software or testing it.
Most stretches have nothing: then give an empty list. Not worth keeping: an agent or workflow running, reading an agent's draft, saying yes to it unchanged, working on the agents themselves or on Delegate.
Reply with JSON only: {"found": [{"kind": "fix"|"by hand", "agent": "<A number, or I number of an idea it fits, or ''>", "job": "<the routine job in 3 to 7 words, general enough to match the next time>", "did": "<what they did, under 20 words, with the order number, person or place it was about, as the notes name it>", "at": "<HH:MM>"}]}
"""


def look_text(kn, blocks, before=()):
    keys = A._case_keys(kn)
    ws = [f"A{i} {w.get('title') or w['skill']}: {' '.join(str(w.get('about') or '').split())[:260]}"
          + (" · its cases: " + "; ".join(sorted(map(str, keys[w["skill"]]))[:16]) if keys.get(w["skill"]) else "")
          for i, w in enumerate(kn["workflows"])]
    ids = [f"I{i} {x['name']}: {str((x.get('idea') or {}).get('summary') or '')[:110]}" for i, x in enumerate(kn["ideas"])]
    return (LOOK_PROMPT + "\nTHEIR AGENTS\n" + "\n".join(ws) + "\n\nIDEAS SUGGESTED BEFORE\n" + "\n".join(ids)
            + ("\n\nEARLIER NOTES\n" + "\n".join(A._line(b, {})[:500] for b in before) if before else "")
            + "\n\nNEW NOTES\n" + "\n".join(A._line(b, {})[:900] for b in blocks))


def _clean(x, kn, keys):
    """One find as kept: "skill" when it is about an agent they have, by the case it names before what the look said."""
    if not isinstance(x, dict) or not str(x.get("did") or "").strip():
        return None
    f = {k: str(x.get(k) or "").strip() for k in ("kind", "job", "did", "at")}
    a, ws = str(x.get("agent") or "").strip(), kn["workflows"]
    m = re.fullmatch(r"([AI])(\d+)", a)
    n = int(m.group(2)) if m else -1
    f["skill"] = ws[n]["skill"] if m and m.group(1) == "A" and n < len(ws) else ""
    f["idea"] = kn["ideas"][n]["name"] if m and m.group(1) == "I" and n < len(kn["ideas"]) else ""
    text = (f["job"] + " " + f["did"]).lower()
    named = [s for s, ks in keys.items() if any(A._names(text, k) for k in ks)]
    if named and f["skill"] not in named:
        f["skill"], f["idea"] = named[0], ""
    return f


def look(blocks, kn, before=()):
    """-> the finds in these blocks. A few blocks a call, side by side. before: the notes just before them."""
    parts = [blocks[i:i + LOOK_BLOCKS] for i in range(0, len(blocks), LOOK_BLOCKS)]
    keys = A._case_keys(kn)

    def one(i):
        bs = parts[i]
        earlier = (list(before) + blocks[:i * LOOK_BLOCKS])[-12:]
        text, _, _, _ = A.claude("haiku", "You reply with JSON only.", look_text(kn, bs, earlier), effort="low", call="look")
        got = (A.reply_json(text) or {}).get("found") or []
        return [dict(f, day=bs[0]["_day"]) for f in (_clean(x, kn, keys) for x in got) if f]
    with counted("look", calls=len(parts)):
        with ThreadPoolExecutor(4) as ex:
            return [f for fs in ex.map(one, range(len(parts))) for f in fs]


def _minute(f):
    m = re.match(r"(\d{1,2}):(\d{2})", f.get("at") or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def same(a, b):
    """Whether two finds are the same moment, told twice: a block that work carries on in is read again."""
    if a["day"] != b["day"] or a.get("skill", "") != b.get("skill", ""):
        return False
    x, y = _minute(a), _minute(b)
    if x is None or y is None or abs(x - y) > 15:
        return False
    ta, tb = a["job"] + " " + a["did"], b["job"] + " " + b["did"]
    code = lambda t: set(re.findall(r"\b[A-Z]{2,}-\d+\b", t))
    if code(ta) and code(tb):
        return bool(code(ta) & code(tb))
    words = lambda t: set(re.findall(r"[a-z0-9£$]{4,}", t.lower())) - A._COMMON
    return len(words(ta) & words(tb)) >= 3


def keep(found, blocks, kn, log=print):
    """Leave out what is already kept, check the rest that would change an agent, and write them down."""
    old = [f for f in rows(FINDS) if f.get("day") in {x["day"] for x in found}]
    new = []
    for f in found:
        if not any(same(f, o) for o in old + new):
            new.append(f)
    by = {w["skill"]: w for w in kn["workflows"]}
    todo = [f for f in new if f["skill"] in by]
    if todo:
        agents = []
        for f in todo:
            d = dt.date.fromisoformat(f["day"])
            agents.append({"name": f["skill"], "target": {"kind": "workflow", "name": f["skill"]}, "changes": [
                {"what": f["did"], "step": "", "seen": [{"case": f["job"], "did": f["did"], "at": f"{d.day} {d:%b} {f['at'][:5]}"}]}]})
        with counted("check", calls=len(todo)):
            why = [[] for _ in agents]
            with ThreadPoolExecutor(4) as ex:
                list(ex.map(lambda i: A.check_changes([agents[i]], kn, blocks, log=why[i].append), range(len(agents))))
        for f, a, w in zip(todo, agents, why):
            c = (a.get("changes") or [None])[0]
            # a check that failed keeps the change as it was: said as unchecked, never as held
            f.update({"verdict": "held" if a.get("checked") else "unchecked", "change": c["what"], "now": c.get("now", "")} if c
                     else {"verdict": "dropped", "why": " ".join(w).strip()[:240]})
    for f in new:
        at = _minute(f)
        late = time.time() - dt.datetime.combine(dt.date.fromisoformat(f["day"]), dt.time()).timestamp() - at * 60 if at is not None else None
        _append(FINDS, dict(f, found=round(time.time(), 1), **({"after_min": round(late / 60)} if late is not None else {})))
    if new:
        log(f"quick look: {len(new)} found, {sum(f.get('verdict') == 'held' for f in new)} would change an agent")
    return new


# ---- the two runs -------------------------------------------------------------------------------------------------
def run_look(st, log=print):
    day = dt.date.today()
    at = review.blocks_path(day).stat().st_mtime
    blocks = new_blocks(st, day)
    if blocks:
        kn, all_ = A.known_list(), [dict(b, _day=str(day)) for b in review.read_blocks(day) if b.get("first")]
        keep(look(blocks, kn, earlier(all_, blocks)), all_, kn, log=log)
        st["block_to"] = max(b["last"] for b in blocks)
    st["blocks_at"] = at
    save(st)


def earlier(all_, new):
    """The blocks of the BEFORE_MIN minutes before the new ones."""
    first, t = min(b["first"] for b in new), A._hm(new[0].get("start"))
    return [b for b in all_ if b["first"] < first and (t is None or (A._hm(b.get("end")) or 0) >= t - BEFORE_MIN)]


RULE = """An agent runs again and again, on an event or at a time, and hands something back to check or approve. Suggest one only for a job the person did by hand at least 3 times on at least 2 different days. One agent per job, named by its job. Not agents: one-off research, idle browsing, building or testing software, chatting with an AI, anything an agent they HAVE already does."""

DAILY_PROMPT = """You keep a running list of jobs a person does by hand, one day at a time, so that repeated ones can become agents. You see only TODAY'S LOG and the list left by the days before: anything not on the list is forgotten.
- Add every job they did by hand that could plausibly come back, even seen once and even if small: checking, chasing, copying, replying to one kind of message, preparing, tracking something that waits on others or has a date. Better one too many than a lost one.
- When today shows a job already on the list, add today's moments to that entry (same words for the same job) and never start a second one.
- A moment is one time they did it: visits a few minutes apart are one moment.
{rule}
Reply with JSON only, changes only: {{"add": [{{"job": "", "does": "<what an agent would do, under 15 words>", "moments": ["<day time: what they did, under 12 words>"]}}], "update": [{{"n": <entry number>, "moments": ["<today's new ones>"]}}]}}"""

PICK_PROMPT = """Below is a running list of jobs a person keeps doing by hand, with the moments each was seen. Choose the few worth offering to build an agent for now. Being offered a weak one costs their trust; a good one left out comes back tomorrow. For each entry ask, and leave it out at the first no:
1. Does something real come out of it that they or someone else then uses: a message answered, a record kept, a payment or date not missed, a decision made on time?
2. Would it go wrong, late or missing if nobody did it? A glance at a number, a page or an account out of interest is a no.
3. Will it still come up next month? Research, preparation or a purchase for one project, trip or deal is a no.
4. Is each time much the same work, with something to start on (a message, a new item, a date), and enough of it to be worth handing over?
5. Is it not already done by an agent they HAVE, or a part of a wider entry you choose? Two entries that are one job: choose the wider one.
{rule}
Reply with JSON only: {{"ready": [{{"n": <entry number>, "why": "<what it saves them from, under 15 words>"}}]}}. An empty list is a fine answer."""


def _seen(x):
    """(moments, days) an entry was seen: moments are written "2026-12-22 10:41: …" or "22 Dec 10:41: …"."""
    ms = list(dict.fromkeys(x.get("moments") or []))
    return len(ms), len(set(x.get("days") or []))


def update_list(lst, got, day):
    """The daily reply put into the list. An entry number that isn't there is ignored."""
    ms = lambda x: [str(m).strip() for m in x.get("moments") or [] if str(m).strip()]
    for u in got.get("update") or []:
        n = u.get("n") if isinstance(u, dict) else None
        if isinstance(n, int) and 0 <= n < len(lst) and ms(u):
            x = lst[n]
            x["moments"] = list(dict.fromkeys(x["moments"] + ms(u)))
            x["days"] = sorted(set(x["days"]) | {day})
    have = {x["job"].lower() for x in lst}
    for a in got.get("add") or []:
        job = str(a.get("job") or "").strip() if isinstance(a, dict) else ""
        if job and ms(a) and job.lower() not in have:
            lst.append({"job": job, "does": str(a.get("does") or "").strip(), "moments": ms(a), "days": [day], "ready": None})
            have.add(job.lower())
    return lst


def _list_text(lst, idx=None):
    return "\n".join(f"{i}. {x['job']} ({x['does']}), {len(x['days'])} day(s): {'; '.join(x['moments'][-12:])}"
                     for i, x in enumerate(lst) if idx is None or i in idx) or "(empty)"


def _have(kn):
    return "AGENTS THEY HAVE\n" + ("\n".join(f"- {w.get('title') or w['skill']}: {' '.join(str(w.get('about') or '').split())[:260]}"
                                             for w in kn["workflows"]) or "- none")


def unread(st, upto=None):
    """[(day, its unread blocks)], oldest first: the last recorded days. A few left over from an evening go with the next day."""
    out, left = [], []
    for d in [d for d in M.all_days() if not upto or d <= upto][-A.LOG_DAYS:]:
        bs = left + [dict(b, _day=str(d)) for b in review.read_blocks(d) if b.get("first") and b["first"] > st.get("daily_to", 0)]
        if len(bs) < FEW_BLOCKS and d < (upto or dt.date.today()):
            left = bs
            continue
        left = []
        if bs:
            out.append((str(d), bs))
    return out


def run_daily(st, log=print, upto=None):
    kn = A.known_list()
    for day, blocks in unread(st, upto):
        spotted = [f for f in rows(FINDS) if f["day"] == day and not f.get("skill")]
        text = (DAILY_PROMPT.format(rule=RULE) + "\n\n" + _have(kn) + "\n\nTHE LIST\n" + _list_text(st["list"])
                + ("\n\nSPOTTED DURING THE DAY\n" + "\n".join(f"- {f['at']} {f['job']}: {f['did']}" for f in spotted) if spotted else "")
                + f"\n\nTODAY'S LOG, {day}\n" + "\n".join(A._line(b, {}) for b in blocks))
        with counted("daily", day=day, calls=1):
            got = A.reply_json(A.claude(A.FIND_MODEL, A.SYSTEM, text, effort="medium", call="daily")[0])
            if not isinstance(got, dict):
                raise ValueError("the daily reply had no list in it")
        update_list(st["list"], got, day)
        st["daily_to"] = max(b["first"] for b in blocks)
        save(st)                                              # day by day: a later one that fails loses nothing
        pick_ready(st, kn, day, log)
        save(st)
    st["daily"] = str(upto or dt.date.today())
    save(st)


def pick_ready(st, kn, day, log=print):
    """Which jobs on the list are worth an agent, among those seen often enough. One chosen before stays chosen."""
    can = [i for i, x in enumerate(st["list"]) if not x.get("ready") and _seen(x)[0] >= MIN_SEEN and _seen(x)[1] >= MIN_DAYS]
    if not can:
        return
    chosen = [x["job"] for x in st["list"] if x.get("ready")]
    text = (PICK_PROMPT.format(rule=RULE) + "\n\n" + _have(kn) + ("\n\nCHOSEN BEFORE (don't choose the same job again)\n- "
            + "\n- ".join(chosen) if chosen else "") + "\n\nTHE LIST\n" + _list_text(st["list"], set(can)))
    with counted("daily", day=day, pick=True, calls=1):
        got = (A.reply_json(A.claude(A.FIND_MODEL, A.SYSTEM, text, effort="medium", call=None)[0]) or {}).get("ready") or []
    for r in got:
        if isinstance(r, dict) and r.get("n") in can:
            x = st["list"][r["n"]]
            x["ready"], x["why"] = day, str(r.get("why") or "").strip()
            log(f"quick look: worth an agent: {x['job']}")


def run(kind, log=print):
    """One run, if a trial is on and no other is running. A failed one is noted, and tried again later."""
    DIR.mkdir(parents=True, exist_ok=True)
    A.claude = review.claude = ask
    with open(LOCKED, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        st = load()
        if not on(st):
            return False
        try:
            {"look": run_look, "daily": run_daily}[kind](st, log)
        except Exception as e:  # noqa: BLE001
            st = load()
            t = (st.get("tried") or {}).get(kind) or {}
            n = t.get("n", 0) + 1
            st.setdefault("tried", {})[kind] = {"at": time.time(), "n": n, "why": str(e)[:200]}
            if n >= TRIES:                                    # passed over, so it never tries the same thing for ever
                st["tried"][kind]["n"] = 0
                if kind == "look":
                    bs = new_blocks(st, dt.date.today())
                    st["block_to"] = max([b["last"] for b in bs] + [st.get("block_to", 0)])
                elif kind == "daily":
                    st["daily"] = str(dt.date.today())
            save(st)
            log(f"quick look ({kind}) failed: {str(e)[:160]}")
            return False
        (st.get("tried") or {}).pop(kind, None)
        save(st)
        return True


# ---- what it found ------------------------------------------------------------------------------------------------
def report(out=print):
    st, fs, rs = load(), rows(FINDS), rows(RUNS)
    out(f"{'On' if on(st) else 'Off'}" + (f", {dt.datetime.fromtimestamp(st['since']):%d %b %H:%M} to {dt.datetime.fromtimestamp(st['until']):%d %b %H:%M}" if st.get("since") else ""))
    for k in ("look", "check", "daily"):
        r = [x for x in rs if x["kind"] == k]
        if r:
            out(f"  {k:6} {len(r):4} runs · {sorted(x['s'] for x in r)[len(r) // 2]:.0f}s typical · ${sum(x['cost'] for x in r):.2f}")
    s = sorted(f["after_min"] for f in fs if f.get("after_min") is not None)
    if s:
        out(f"  found {s[len(s) // 2]} minutes after it was done, typically; {s[-1]} at most")
    out("\nChanges to agents")
    for f in fs:
        if f.get("skill"):
            out(f"  [{f.get('verdict')}] {f['day']} {f['at']} {f['skill']}: {f.get('change') or f['did']}" + (f"  ({f['why']})" if f.get("why") else ""))
    out("\nJobs worth an agent")
    for x in st.get("list") or []:
        if x.get("ready"):
            out(f"  {x['ready']} {x['job']}: {x['does']} ({_seen(x)[0]} times, {_seen(x)[1]} days)")
    out(f"  and {sum(not x.get('ready') for x in st.get('list') or [])} more being watched")
    out("\nThe finder's own suggestions")
    for a in A.load().get("agents") or [] if A.OUT_JSON.exists() else []:
        out(f"  {a.get('status', '')}: {a.get('name')}")


if __name__ == "__main__":
    a = sys.argv[1:] or ["--report"]
    if a[0] == "--start":
        s = start(int(a[1]) if len(a) > 1 else 7)
        print(f"on until {dt.datetime.fromtimestamp(s['until']):%d %b %H:%M}")
    elif a[0] == "--stop":
        s = load()
        s["until"] = time.time()
        save(s)
        print("off")
    elif a[0] in ("look", "daily"):
        run(a[0])
    else:
        report()
