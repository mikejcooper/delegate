"""The automatic runs: the recorder calls tick() about once a minute, and each stage runs only when something new has
happened since it last ran. There is no spend cap: what each stage costs is still counted (spend.py) and shown on the
page, but nothing is held back for it.

  day summary   the day's headline (review.day_digest)                    every 30 min, if there are new blocks

Runs started by hand (the scripts themselves) count towards the day's total too. The suggested agents
(agent_ideas.py) are found by hand (python agent_ideas.py), not here.

State: data/auto_state.json ({stage: {"last", "seen", "note"}}, plus the last spend check), read by the page's strip.

    python auto.py            one tick now (what the recorder does each minute)
    python auto.py --status   what each stage would do, without running anything
"""
import datetime as dt
import json
import sys
import time

import memory_build as M
import review
import spend

STATE = M.DATA_DIR / "auto_state.json"
EVERY = {"day": 30 * 60}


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


def plan(now=None):
    """What each stage would do now: [(stage, due, why)]; due=True means it would run (cap permitting)."""
    now = now or time.time()
    st, day = _load(), dt.date.today()
    act = activity(day)
    out = []
    for s in ("day",):                                # topics and threads come with the blocks (their tags)
        x = st.get(s, {})
        if x.get("seen") == act:
            out.append((s, False, "no new activity"))
        elif now - x.get("last", 0) < EVERY[s]:
            out.append((s, False, f"ran {int((now - x['last']) / 60)} min ago"))
        else:
            out.append((s, True, "new activity"))
    return out


def run_stage(s, why, log):
    day = dt.date.today()
    with spend.stage(s):
        if s == "day":
            review.day_digest(day, log, force=True)        # the headline (topics and threads come with the blocks' tags)


def tick(log=print):
    now, st = time.time(), _load()
    spent = spend.today_total()
    st["check"] = {"at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "spent": spent}
    for s, due, why in plan(now):
        x = st.setdefault(s, {})
        if not due:
            x["note"] = why
            continue
        seen = activity(dt.date.today()) if s == "day" else None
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
            x["seen"] = seen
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
