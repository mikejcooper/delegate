"""Run parts of the memory pipeline on chosen days, from the Memory tab's dev footer.

One job at a time, in a background thread; the page polls /dev/status for the log. The job's state is kept in
data/dev_job.json, so whichever process answers /dev/status (each Memory request can be its own) sees it.

  steps    real day: send unsent captures to Haiku and rebuild the day's files
           simulated day: rewrite steps.tsv from the answer key (sim/to_memory.py)
  threads  workthreads.py: key match + Haiku per 15 min of steps → threads/, and the day's
           blocks.tsv (one block per step, with its thread)
  blocks   (old, not in the footer) live review over the day's steps (Sonnet)
  digest   headline, area summaries and scores (Sonnet)
  views    memory/days/<date>.md and the week and front pages (no AI)
"""
import datetime as dt
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

import memory_build as M
import review

HERE = Path(__file__).resolve().parent
STEPS = {                                  # in pipeline order; the footer numbers them
    "steps":   {"label": "Steps",          "cost": "real: Haiku on unsent captures · simulated: ~$0.15/day"},
    "threads": {"label": "Threads",        "cost": "key match + Haiku every 15 min of steps · ~$0.10–0.20/day · rewrites the day's blocks"},
    "digest":  {"label": "Digest",         "cost": "Haiku · under $0.01/day"},
    "views":   {"label": "Day views",      "cost": "free"},
}
JOB = {"running": False, "step": None, "days": [], "log": [], "cost": 0.0, "started": None, "finished": None, "error": None}
_LOCK = threading.Lock()
MARK = "SIMULATED.json"


JOB_FILE = M.DATA_DIR / "dev_job.json" if hasattr(M, "DATA_DIR") else None


def _save():
    if JOB_FILE:
        tmp = JOB_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(JOB, pid=os.getpid())))
        os.replace(tmp, JOB_FILE)


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def status():
    """This process's job, or the one in dev_job.json (another process's): a running job whose process is gone
    counts as stopped."""
    job = dict(JOB)
    if not job["running"] and JOB_FILE and JOB_FILE.exists():
        try:
            saved = json.loads(JOB_FILE.read_text())
            if saved.get("running") and not _alive(saved.get("pid")):
                saved.update(running=False, error=saved.get("error") or "stopped")
            job = {k: saved.get(k, v) for k, v in JOB.items()}
        except (OSError, ValueError):
            pass
    return dict(job, steps=STEPS)


def is_sim(day):
    return (M.day_dir(day) / MARK).exists()


def _log(msg):
    JOB["log"].append(f"{dt.datetime.now():%H:%M:%S} {msg}")
    JOB["log"] = JOB["log"][-200:]
    _save()


def _read_steps(day):
    p = M.day_dir(day) / "steps.tsv"
    if not p.exists():
        return []
    return [tuple(s[k] for k in M.STEP_COLS) for s in M.read_steps_tsv(p)]   # STEP_COLS order


def _hourly(steps, minutes=60):
    out, cur, start = [], [], None
    for s in steps:
        t = s[0].split("–")[0]
        m = int(t[:2]) * 60 + int(t[3:5])
        if start is None:
            start = m
        if m - start >= minutes and cur:
            out.append(cur)
            cur, start = [], m
        cur.append(s)
    return out + ([cur] if cur else [])


def _sim():
    sys.path.insert(0, str(HERE.parent.parent.parent / "mac-dev" / "sim"))   # the simulations: only in the source repo
    import to_memory
    return to_memory


def run_steps(day):
    if is_sim(day):
        n, cost = _sim().sim_steps(day)
        _log(f"{day} · simulated steps rewritten · {n} steps · ${cost:.3f}")
        return cost
    con = M._open()
    sent, waiting = M.flush(con, day, _log, final=True)
    M.build(day, M.MEMORY_DIR, use_llm=False, log=_log)
    _log(f"{day} · {sent} batch(es) sent to Haiku · files rebuilt")
    return 0.0        # Haiku cost is logged per batch above


def run_blocks(day):
    steps = _read_steps(day)
    if not steps:
        _log(f"{day} · no steps")
        return 0.0
    bp = review.blocks_path(day)
    if bp.exists():
        shutil.copy(bp, bp.with_name("blocks.prev.tsv"))
        bp.unlink()
    cost = 0.0
    for chunk in _hourly(steps):
        cost += review.live_review(day, chunk, lambda m: _log(f"{day} · {m}"))
    return cost + review.tag_day(day, _log)


def run_threads(day):
    import workthreads
    return workthreads.run_day(day, _log)


def run_digest(day):
    return review.day_digest(day, lambda m: _log(m), force=True)


def run_views(day):
    M.write_day_views(day)
    if is_sim(day):
        idx = M.day_md(day)
        mk = json.loads((M.day_dir(day) / MARK).read_text())
        idx.write_text(f"> SIMULATED DAY ({mk.get('sim')}): made-up data for testing, not this person's real work. See {MARK}.\n\n"
                       + idx.read_text())
    _log(f"{day} · episodes and index written")
    return 0.0


RUN = {"steps": run_steps, "threads": run_threads, "blocks": run_blocks, "digest": run_digest, "views": run_views}


def start(step, days):
    if step not in RUN:
        raise ValueError("unknown step")
    days = sorted({dt.date.fromisoformat(d) for d in days})
    if not days or len(days) > 31:
        raise ValueError("pick 1–31 days")
    with _LOCK:
        if JOB["running"] or status()["running"]:
            raise ValueError("a job is already running")
        JOB.update(running=True, step=step, days=[str(d) for d in days], log=[], cost=0.0,
                   started=time.time(), finished=None, error=None)
        _save()

    def work():
        try:
            _log(f"{STEPS[step]['label']} on {len(days)} day(s)")
            for d in days:
                if not M.day_dir(d).exists() and step != "steps":
                    _log(f"{d} · nothing in memory, skipped")
                    continue
                JOB["cost"] += RUN[step](d) or 0.0
            if step in ("steps", "views"):
                M.write_week_and_root(M.MEMORY_DIR)
            _log(f"done · ${JOB['cost']:.3f}")
        except Exception as ex:
            JOB["error"] = str(ex)[:300]
            _log(f"failed: {JOB['error']}")
        finally:
            JOB.update(running=False, finished=time.time())
            _save()

    threading.Thread(target=work).start()        # not a daemon: the process lives until the job ends
    return status()
