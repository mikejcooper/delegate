"""The automatic runs: the recorder calls tick() about once a minute, and each stage runs only when something new has
happened since it last ran. There is no spend cap: what each stage costs is still counted (spend.py) and shown on the
page, but nothing is held back for it.

  day           the new steps' blocks (review.make_blocks), then their topics and the day's summary in one Haiku call
                (review.tag_day), and what the day before still had waiting: review.update_day
                                                                      every hour, if there is something new; Update now
                                                                      (the Watch page) does the same at once

  blocks        the blocks of the new steps and their topics (review.update_blocks), while a trial of the quick look is on (quick.py)
                                                                      every 10 minutes, if there are new steps

  suggested agents   agent_ideas.py over the last seven recorded days and what earlier runs found: first the morning after your third
                recorded day, then Mondays and Thursdays, from 08:00, the first time you are at the Mac after that, or when asked (Run now on Suggested agents: data/find_agents). A full run is
                about $2 (finished weeks are read once), so a failed one is tried once more an hour later, then left until the next day it is due.

Runs started by hand (the scripts themselves) count towards the day's total too.

State: data/auto_state.json ({stage: {"last", "seen", "note"}}, plus the last spend check), read by the page's strip.

    python auto.py            one tick now (what the recorder does each minute)
    python auto.py --status   what each stage would do, without running anything
"""
import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

import memory_build as M
import review
import spend

STATE = M.DATA_DIR / "auto_state.json"
EVERY = {"day": 3600, "blocks": M.QUICK_S - 30}   # 30 s less: a tick comes about once a minute, and must not miss its turn
FIND_NOW = M.DATA_DIR / "find_agents"      # Run now, on the Suggested agents page (dashboard/memory/today.py)
FIND_DAYS, FIND_HOUR = (0, 3), 8           # Monday and Thursday, from 08:00
FIND_TRIES, FIND_RETRY_S = 2, 3600
FIND_MIN_DAYS = 3                          # finished recorded days before the first run, which comes the morning after them: too little to go on until then
FIND_TIMEOUT_S = 3600


def _load():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def _save(st):
    STATE.write_text(json.dumps(st, indent=1))


def _updated():
    """When the day was last brought up to date, by the hour or by Update now."""
    try:
        return json.loads(review.UPDATE.read_text()).get("last") or 0
    except (OSError, ValueError):
        return 0


def _slots(now):
    """(the last time the agents were due, the next time), as epoch seconds."""
    d0 = dt.datetime.fromtimestamp(now).replace(hour=FIND_HOUR, minute=0, second=0, microsecond=0)
    ts = [(d0 + dt.timedelta(days=i)) for i in range(-7, 8)]
    ts = [t.timestamp() for t in ts if t.weekday() in FIND_DAYS]
    return max(t for t in ts if t <= now), min(t for t in ts if t > now)


def _found():
    """When the suggested agents were last found, by any run (a full run by hand counts), as epoch seconds."""
    try:
        return dt.datetime.strptime(json.loads((M.DATA_DIR / "agent_ideas.json").read_text())["found"], "%Y-%m-%d %H:%M").timestamp()
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def first_look(now):
    """(the first three recorded days, those still to come taken as the next ones; when the first look is due: 08:00 the
    morning after the third, as epoch seconds). The page's "first agents" dates."""
    days, today = M.all_days()[:FIND_MIN_DAYS], dt.datetime.fromtimestamp(now).date()
    while len(days) < FIND_MIN_DAYS:
        days.append(max(today, days[-1] + dt.timedelta(days=1)) if days else today)
    due = dt.datetime.combine(days[-1] + dt.timedelta(days=1), dt.time(FIND_HOUR))
    return days, due.timestamp()


def _slot(now):
    """The last time a look was due: the first one, when nothing was ever found and it is the later of the two."""
    slot = _slots(now)[0]
    if not _found():
        due = first_look(now)[1]
        if slot < due <= now:
            return due
    return slot


def plan_find(x, now):
    """(due, why) for the suggested agents. x: its state."""
    if FIND_NOW.exists():
        return True, "asked for"
    slot = _slot(now)
    if not _found() and first_look(now)[1] > now:
        return False, "too few recorded days"
    if x.get("since", now) >= slot:                        # switched on since: wait for the next day it is due
        return False, "waits for its next day"
    if _found() >= slot - 24 * 3600:                       # a run in the day before counts as this one
        return False, "found recently"
    if x.get("slot") == slot and x.get("tries", 0) >= FIND_TRIES:
        return False, x.get("note") or "failed"
    if x.get("slot") == slot and now - x.get("last", 0) < FIND_RETRY_S:
        return False, x.get("note") or "tries again in an hour"
    if len(M.all_days()) < FIND_MIN_DAYS:
        return False, "too few recorded days"
    return True, "due"


def find_status(now=None):
    """For the Suggested agents page: {"state": "asked"|"running"|"failed"|"", "next": epoch seconds}, and before
    anything was ever found "plan": the first three days (ISO dates)."""
    now = now or time.time()
    x = _load().get("find") or {}
    note = x.get("note") or ""
    state = ("running" if note == "running" and now - x.get("last", 0) < FIND_TIMEOUT_S + 600 else
             "asked" if FIND_NOW.exists() else "failed" if note.startswith("failed") else "")
    out = {"state": state, "next": _slots(now)[1]}
    if not _found():
        days, due = first_look(now)
        out["plan"] = [d.isoformat() for d in days]
        if due > now:
            out["next"] = due
        elif plan_find(x, now)[0]:                         # due, and starting within a minute of being at the Mac
            out["next"] = now
    return out


def find_agents(log):
    """The agent finder in a process of its own, so its calls are counted as its own and it runs the current code."""
    r = subprocess.run([sys.executable, str(Path(__file__).with_name("agent_ideas.py"))], capture_output=True, text=True,
                       timeout=FIND_TIMEOUT_S)
    for ln in r.stdout.strip().splitlines()[-12:]:
        log(f"agents: {ln.strip()}")
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["the finder stopped"])[-1])


def plan(now=None):
    """What each stage would do now: [(stage, due, why)]; due=True means it would run (cap permitting)."""
    now = now or time.time()
    st, day = _load(), dt.date.today()
    out = []
    for s in ("day",):
        x = st.get(s, {})
        last = max(x.get("last", 0), _updated())
        if now - last < EVERY[s]:
            out.append((s, False, f"ran {int((now - last) / 60)} min ago"))
        elif not review.waiting(day):
            out.append((s, False, "no new activity"))
        else:
            out.append((s, True, "new activity"))
    if M.quick_on(now) and not out[0][1]:                  # the hourly update does these too
        last = max((st.get(s) or {}).get("last", 0) for s in ("day", "blocks"))
        if now - last >= EVERY["blocks"] and review.not_sorted(day):
            out.append(("blocks", True, "new steps"))
    due, why = plan_find(st.get("find", {}), now)
    out.insert(0 if why == "asked for" else len(out), ("find", due, why))
    return out


def run_stage(s, why, log):
    day = dt.date.today()
    if s == "find":
        find_agents(log)
        return
    with spend.stage(s):
        if s == "day":
            review.update_day(day, log)
        elif s == "blocks":
            review.update_blocks(day, log)


def tick(log=print, idle=False):
    """One tick. idle: nobody at the Mac, so the agent finder isn't started."""
    now, st = time.time(), _load()
    spent = spend.today_total()
    st["check"] = {"at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "spent": spent}
    f = st.setdefault("find", {})
    f.setdefault("since", now)
    if f.get("note") == "running":                         # one tick at a time: that run was cut off (a restart)
        f["note"] = "failed: stopped before it finished"
    _save(st)
    todo = plan(now)
    if idle:
        todo = [t for t in todo if t[0] != "find"]
    elif any(s == "find" and due for s, due, _ in todo) and review.waiting(dt.date.today()):
        # the finder takes several minutes and reads the day as last updated: bring that up to date first, so it sees
        # the newest work and the page isn't an hour and more behind while it runs. A failure here never stops it.
        try:
            run_stage("day", "before the agents", log)
            st.setdefault("day", {}).update(last=time.time(), note="ok", at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
        except Exception as e:  # noqa: BLE001
            log(f"auto day failed: {e}")
    for s, due, why in todo:
        x = st.setdefault(s, {})
        if not due:
            if s != "find":                                # its note stays how the last run went
                x["note"] = why
            continue
        if s == "find":
            slot = _slot(now)
            if why == "asked for":
                FIND_NOW.unlink(missing_ok=True)
            x.update(tries=(x.get("tries", 0) if x.get("slot") == slot else 0) + 1, slot=slot)
        x.update(last=now, note="running")
        _save(st)
        try:
            run_stage(s, why, log)
            x["note"] = "ok"
        except SystemExit as e:                            # the scripts stop this way when there's nothing to do
            x["note"] = f"nothing to do ({e})"
        except Exception as e:
            x["note"] = f"failed: {e}"[:160]
            log(f"auto {s} failed: {e}")
        x["at"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        st["check"]["spent"] = spend.today_total()
        _save(st)
        return s                                           # one stage per tick
    _save(st)
    return None


if __name__ == "__main__":
    if "--status" in sys.argv:
        spent = spend.today_total()
        print(f"spent today ${spent:.2f} · by stage {spend.by_stage()}")
        for s, due, why in plan():
            print(f"  {s:8} {'would run' if due else 'waits'} · {why}")
    else:
        print("ran:", tick())
