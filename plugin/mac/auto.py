"""The automatic runs: the recorder calls tick() about once a minute, and each stage runs only when something new has
happened since it last ran, and only while the day's AI spend stays under the cap (spend.py).

  day summary   topics for today (provisional) + the day's headline     every 30 min, if there are new blocks
  threads       identify_threads.py over today, keeping earlier days     every 30 min, if there are new blocks
  agent ideas   identify_agent_ideas.py                                  when the threads have changed, at most hourly
  maps          create_process_maps.py, one routine per tick             a routine with no map, or 3+ cases since its map

At most one stage runs per tick, in that order. The day's spend decides what may run:
  under $4 (spend.SOFT)         everything
  $4 to $4.70 (cap - reserve)   only the day summary (Activity depends on it)
  past that                     nothing until midnight; the 19:00 evening run keeps the reserve for the final topics
Runs started by hand (the scripts themselves) are never blocked; they count towards the day's total.

State: data/auto_state.json ({stage: {"last", "seen", "note"}}, plus the last spend check), read by the page's strip.

    python auto.py            one tick now (what the recorder does each minute)
    python auto.py --status   what each stage would do, without running anything
"""
import datetime as dt
import hashlib
import json
import sys
import time

import memory_build as M
import review
import spend

STATE = M.DATA_DIR / "auto_state.json"
EVERY = {"day": 30 * 60, "threads": 30 * 60, "ideas": 60 * 60, "maps": 30 * 60}
TYPICAL = {"day": 0.05, "threads": 0.10, "ideas": 0.12, "maps": 0.12}   # until a stage has runs of its own to go by
NEW_CASES_FOR_REMAP = 3


def _load():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def _save(st):
    STATE.write_text(json.dumps(st, indent=1))


def activity(day):
    """A fingerprint of the day's blocks: changes whenever a block is added or grows."""
    bs = review.read_blocks(day)
    return f"{len(bs)}:{bs[-1].get('last') if bs else 0}"


def threads_seen():
    """A fingerprint of the threads: changes when one is added, extended, or changes status."""
    t = M.load_threads().get("threads", [])
    key = sorted((x.get("id", ""), x.get("status", ""), len(x.get("links", []))) for x in t)
    return hashlib.sha1(json.dumps(key).encode()).hexdigest()[:12]


def maps_due():
    """Routines that need a map: none yet, or 3+ more cases than the map was drawn from."""
    maps = M.load_maps()
    out = []
    for i in M.load_ideas().get("ideas", []):
        if i.get("label") != "routine" or i.get("stage"):
            continue
        m = maps.get(i["name"])
        if not m or len(i.get("threads", [])) - (m.get("n_cases") or 0) >= NEW_CASES_FOR_REMAP:
            out.append(i["name"])
    return out


def plan(now=None):
    """What each stage would do now: [(stage, due, why)]; due=True means it would run (cap permitting)."""
    now = now or time.time()
    st, day = _load(), dt.date.today()
    act = activity(day)
    out = []
    for s in ("day", "threads"):
        x = st.get(s, {})
        if x.get("seen") == act:
            out.append((s, False, "no new activity"))
        elif now - x.get("last", 0) < EVERY[s]:
            out.append((s, False, f"ran {int((now - x['last']) / 60)} min ago"))
        else:
            out.append((s, True, "new activity"))
    x, seen = st.get("ideas", {}), threads_seen()
    if x.get("seen") == seen:
        out.append(("ideas", False, "threads unchanged"))
    elif now - x.get("last", 0) < EVERY["ideas"]:
        out.append(("ideas", False, f"ran {int((now - x['last']) / 60)} min ago"))
    else:
        out.append(("ideas", True, "threads changed"))
    due = maps_due()
    x = st.get("maps", {})
    if not due:
        out.append(("maps", False, "every routine has an up-to-date map"))
    elif now - x.get("last", 0) < EVERY["maps"]:
        out.append(("maps", False, f"ran {int((now - x['last']) / 60)} min ago"))
    else:
        out.append(("maps", True, due[0]))
    return out


def allowed(s, spent):
    """May this stage run, given what's been spent today? -> (yes, reason if not)."""
    est = spend.typical(s, TYPICAL[s])
    if spent + est > spend.CAP - spend.RESERVE:
        return False, f"paused · daily cap (${spent:.2f} of ${spend.CAP:.0f})"
    if s != "day" and spent >= spend.SOFT:
        return False, f"paused · near the cap (${spent:.2f} of ${spend.CAP:.0f})"
    return True, ""


def run_stage(s, why, log):
    day = dt.date.today()
    with spend.stage(s):
        if s == "day":
            import topics
            topics.run_day(day, log=log)                   # today so far (provisional; redone each time)
            review.day_digest(day, log, force=True)        # the headline, from the same blocks
        elif s == "threads":
            import identify_threads
            identify_threads.run(days_back=1, end=day, log=log)   # today only; earlier days' threads are kept
        elif s == "ideas":
            import identify_agent_ideas
            identify_agent_ideas.run(log=log)
        elif s == "maps":
            import create_process_maps
            create_process_maps.run(why, log=log)


def tick(log=print):
    now, st = time.time(), _load()
    spent = spend.today_total()
    st["check"] = {"at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "spent": spent, "cap": spend.CAP}
    for s, due, why in plan(now):
        x = st.setdefault(s, {})
        if not due:
            x["note"] = why
            continue
        ok, reason = allowed(s, spent)
        if not ok:
            x["note"] = reason
            continue
        seen = activity(dt.date.today()) if s in ("day", "threads") else threads_seen() if s == "ideas" else None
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
        if seen is not None:
            x["seen"] = seen if s != "ideas" else threads_seen()
        x["at"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        st["check"]["spent"] = spend.today_total()
        _save(st)
        return s                                           # one stage per tick
    _save(st)
    return None


if __name__ == "__main__":
    if "--status" in sys.argv:
        spent = spend.today_total()
        print(f"spent today ${spent:.2f} of ${spend.CAP:.0f} · by stage {spend.by_stage()}")
        for s, due, why in plan():
            ok, reason = allowed(s, spent) if due else (False, "")
            print(f"  {s:8} {'would run' if due and ok else 'waits'} · {why}{' · ' + reason if reason else ''}")
    else:
        print("ran:", tick())
