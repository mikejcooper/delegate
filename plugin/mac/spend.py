"""What the AI calls cost, per day and per stage, shown on the page (no cap: nothing is held back for it).

Every model call the app makes is added to data/spend.jsonl: one line per call, {"ts", "day", "stage", "cost"}.
Calls through workflows.claude record themselves; the jobs with their own claude call (describe, steps, share labels,
agent builds) call record() with their stage. The ledger is the one record: the steps and usage tables in the events
database hold some of the same calls, so they are not added again. The board's Analytics tab reads this file.

A call made outside a stage() block is named after the job that made it (the script that ran: agent_ideas.py ->
"agent ideas"), so nothing lands in an unnamed lump.

    import spend
    with spend.stage("topics"):
        ...                       # calls made in here are counted under "topics"
    spend.today_total()           # dollars spent today, every stage
"""
import contextlib
import datetime as dt
import json
import os
import sys
import threading
import time

from describe import DATA_DIR

LEDGER = DATA_DIR / "spend.jsonl"

_local = threading.local()
_lock = threading.Lock()

# the job a call belongs to, by the script that ran it, when no stage() block names it
JOBS = {"agent_ideas": "agent ideas", "idea_examples": "agent ideas", "ai_tasks": "agent builds",
        "workthreads": "threads", "predict_thread": "threads", "review": "look-back", "memory_build": "look-back",
        "audio_steps": "audio notes", "audio": "audio notes", "steps": "step notes", "recorder": "step notes",
        "describe": "describe", "share_labels": "share labels", "memory_share": "share labels",
        "digest": "digests", "quick": "quick look", "auto": "digests", "memory_api": "look-back", "today": "look-back"}


def _job():
    name = os.path.splitext(os.path.basename(sys.argv[0] or ""))[0]
    return JOBS.get(name, name or "manual")


@contextlib.contextmanager
def stage(name):
    """Count the calls made inside this block under `name` (calls outside any block count as "manual")."""
    before = getattr(_local, "stage", None)
    _local.stage = name
    try:
        yield
    finally:
        _local.stage = before


def record(cost, name=None, call=None, tokens=None):
    """call: which kind of call it was ("split", "goals": raw_view.CALLS); tokens: (in, out). Both optional."""
    if not cost:
        return
    now = time.time()
    line = {"ts": round(now, 1), "day": dt.date.fromtimestamp(now).isoformat(),
            "stage": name or getattr(_local, "stage", None) or _job(), "cost": round(float(cost), 5)}
    if call and tokens:
        line.update(call=call, **{"in": int(tokens[0]), "out": int(tokens[1])})
    with _lock:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with open(LEDGER, "a") as f:
            f.write(json.dumps(line) + "\n")


EXAMPLES = DATA_DIR / "call_examples"      # <kind>.json: the last real call of each kind, for the Raw page
HEAD, TAIL = 40_000, 4_000


def _clip(t):
    return t if len(t) <= HEAD + TAIL else t[:HEAD] + "\n\n[… cut here …]\n\n" + t[-TAIL:]


def keep_example(call, model, system, text, reply, tokens, cost):
    """Keep what this call was sent and what it answered, in place of the last one of its kind. A much smaller call
    doesn't replace a fuller example from the last week. Tests (the "test" stage) are never kept."""
    if not call or getattr(_local, "stage", None) == "test":
        return
    p = EXAMPLES / f"{call}.json"
    try:
        old = json.loads(p.read_text())
        if len(text) < old["input_chars"] / 2 and time.time() - old["at"] < 7 * 86400:
            return
    except (OSError, ValueError, KeyError, TypeError):
        pass
    EXAMPLES.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps({"call": call, "at": time.time(), "model": model, "system": system, "input": _clip(text),
                               "input_chars": len(text), "reply": _clip(reply), "reply_chars": len(reply),
                               "in": tokens[0], "out": tokens[1], "cost": cost}, ensure_ascii=False, indent=1))
    os.replace(tmp, p)


def _ledger(day):
    out = []
    try:
        for ln in LEDGER.read_text().splitlines():
            try:
                x = json.loads(ln)
            except ValueError:
                continue
            if x.get("day") == day:
                out.append(x)
    except FileNotFoundError:
        pass
    return out


def by_stage(day=None):
    """{stage: dollars} for a day (today by default)."""
    day = day or dt.date.today().isoformat()
    out = {}
    for x in _ledger(day):
        out[x["stage"]] = out.get(x["stage"], 0) + x["cost"]
    return {k: round(v, 4) for k, v in out.items()}


def today_total():
    return round(sum(by_stage().values()), 4)


def typical(name, default):
    """What a run of this stage usually costs: the mean of its last few runs (one run = the calls within a minute)."""
    runs, cur, last_ts = [], 0.0, None
    try:
        lines = [json.loads(ln) for ln in LEDGER.read_text().splitlines()[-400:] if ln.strip()]
    except (FileNotFoundError, ValueError):
        lines = []
    for x in lines:
        if x.get("stage") != name:
            continue
        if last_ts is not None and x["ts"] - last_ts > 600:
            runs.append(cur)
            cur = 0.0
        cur += x["cost"]
        last_ts = x["ts"]
    if cur:
        runs.append(cur)
    runs = runs[-4:]
    return round(sum(runs) / len(runs), 4) if runs else default
