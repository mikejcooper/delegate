"""What the AI calls cost, per day and per stage, so the automatic runs can keep under a daily cap.

Every call made through workflows.claude (and the thread-finding agent's own calls) is added to data/spend.jsonl:
one line per call, {"ts", "day", "stage", "cost"}. The step notes and screen descriptions already keep their own
costs in the events database (steps and usage tables), so today's total is both added together.

    import spend
    with spend.stage("topics"):
        ...                       # calls made in here are counted under "topics"
    spend.today_total()           # dollars spent today, every stage
"""
import contextlib
import datetime as dt
import json
import sqlite3
import threading
import time

from describe import DATA_DIR, DB_PATH

LEDGER = DATA_DIR / "spend.jsonl"
CAP = 5.00                    # dollars a day the automatic runs stay under
RESERVE = 0.30                # kept back for the 19:00 evening run, so every day still gets its final topics
SOFT = 4.00                   # from here only topics and the headline keep running; the three agents wait

_local = threading.local()
_lock = threading.Lock()


@contextlib.contextmanager
def stage(name):
    """Count the calls made inside this block under `name` (calls outside any block count as "manual")."""
    before = getattr(_local, "stage", None)
    _local.stage = name
    try:
        yield
    finally:
        _local.stage = before


def record(cost, name=None):
    if not cost:
        return
    now = time.time()
    line = {"ts": round(now, 1), "day": dt.date.fromtimestamp(now).isoformat(),
            "stage": name or getattr(_local, "stage", None) or "manual", "cost": round(float(cost), 5)}
    with _lock:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with open(LEDGER, "a") as f:
            f.write(json.dumps(line) + "\n")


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


def _step_notes(day):
    """The step notes' and screen descriptions' cost today (kept in the events database's steps and usage tables)."""
    t0 = dt.datetime.fromisoformat(day).timestamp()
    try:
        con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
        v = 0.0
        for table in ("steps", "usage"):                 # step notes (steps.py) and screen descriptions (describe.py)
            try:
                v += con.execute(f"select coalesce(sum(cost_usd), 0) from {table} where ts >= ? and ts < ?", (t0, t0 + 86400)).fetchone()[0] or 0
            except sqlite3.Error:
                pass
        con.close()
        return float(v)
    except Exception:
        return 0.0


def by_stage(day=None):
    """{stage: dollars} for a day (today by default), the step notes included as "steps"."""
    day = day or dt.date.today().isoformat()
    out = {}
    for x in _ledger(day):
        out[x["stage"]] = out.get(x["stage"], 0) + x["cost"]
    s = _step_notes(day)
    if s:
        out["steps"] = out.get("steps", 0) + s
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
