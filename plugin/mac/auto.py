"""The automatic runs: the recorder calls tick() about once a minute, and each stage runs only when something new has
happened since it last ran. There is no spend cap: what each stage costs is still counted (spend.py) and shown on the
page, but nothing is held back for it.

  day summary   the day's headline (review.day_digest)                    every 30 min, if there are new blocks
  agents        discover_agents.py (all blocks with their thread tags)     when the blocks or threads have changed,
                                                                         at most twice a day
  maps          create_process_maps.py, right after the agent finder,     each agent with no map, or 3+ cases since its map
                for every agent that needs one, each with its Examples
                (idea_examples.py, Haiku, ~$0.01)
  updates       suggest_updates.py, right after the maps: for each agent  each built agent with new blocks since its
                that became a workflow, what you still did by hand next   last check (Sonnet, ~$0.03 each)
                to it, as suggested updates on its Builder Memory tab

At most one stage runs per tick, in that order. Runs started by hand (the scripts themselves) count towards the
day's total too.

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
EVERY = {"day": 30 * 60, "threads": 30 * 60, "agents": 12 * 60 * 60}
TYPICAL = {"day": 0.05, "threads": 0.10, "agents": 2.00, "maps": 0.12}   # until a stage has runs of its own to go by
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


def agents_seen():
    """A fingerprint for agent discovery: the threads, and today's blocks (yesterday's are settled by then)."""
    return threads_seen() + ":" + activity(dt.date.today())


def maps_due():
    """Agents (discover_agents.py) that need a map: none yet, or 3+ more cases than the map was drawn from. Workflow
    agents first, then by minutes a week."""
    import discover_agents
    maps = M.load_maps()
    agents = sorted(discover_agents.load().get("agents", []),
                    key=lambda a: (a["kind"] != "workflow", -(a.get("facts") or {}).get("min_per_week", 0)))
    out = []
    for a in agents:
        f = a.get("facts") or {}                      # its cases: its threads, and its blocks in none of them
        n = (f.get("threads") or 0) + (f.get("loose") or 0)
        m = maps.get(a["id"])
        if not m or n - (m.get("n_cases") or 0) >= NEW_CASES_FOR_REMAP:
            out.append(a["id"])
    return out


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
    x, seen = st.get("agents", {}), agents_seen()
    if x.get("seen") == seen:
        out.append(("agents", False, "blocks and threads unchanged"))
    elif now - x.get("last", 0) < EVERY["agents"]:
        out.append(("agents", False, f"ran {int((now - x['last']) / 60)} min ago"))
    else:
        out.append(("agents", True, "blocks or threads changed"))
    due = maps_due()                                  # never a stage of its own: drawn right after the agent finder
    out.append(("maps", False, "every agent has an up-to-date map" if not due
                else f"{len(due)} to draw after the next agent finder run"))
    return out


def run_stage(s, why, log):
    day = dt.date.today()
    with spend.stage(s):
        if s == "day":
            review.day_digest(day, log, force=True)        # the headline (topics and threads come with the blocks' tags)
        elif s == "agents":
            import discover_agents
            discover_agents.run(log=log)
            draw_maps(log)
            suggest_updates(log)


def suggest_updates(log):
    """Right after the agent finder (which links your new blocks to agents): for each agent that became a workflow,
    what you still did by hand next to it, as suggested updates on its Memory tab in the Builder."""
    import suggest_updates as SU
    with spend.stage("updates"):
        try:
            SU.run_all(log=log)
        except Exception as e:
            log(f"auto suggested updates failed: {e}")


def draw_maps(log):
    """Right after the agent finder: a map (and its examples) for every agent that is new, has no map yet, or has
    3+ cases since its map. One failing doesn't stop the rest. -> (drawn, failed)"""
    import create_process_maps
    drawn, failed = 0, 0
    for aid in maps_due():
        with spend.stage("maps"):
            try:
                create_process_maps.run(aid, log=log)  # and its examples, which go with the map
                drawn += 1
            except Exception as e:
                failed += 1
                log(f"auto map for {aid} failed: {e}")
    return drawn, failed


def tick(log=print):
    now, st = time.time(), _load()
    spent = spend.today_total()
    st["check"] = {"at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "spent": spent}
    for s, due, why in plan(now):
        x = st.setdefault(s, {})
        if not due:
            x["note"] = why
            continue
        seen = (activity(dt.date.today()) if s == "day" else agents_seen() if s == "agents" else None)
        x.update(last=now, note="running")
        _save(st)
        try:
            run_stage(s, why, log)
            x["note"] = "ok"
            if s == "agents":                              # its maps were drawn straight after
                st.setdefault("maps", {}).update(last=now, at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
        except SystemExit as e:                            # the scripts stop this way when there's nothing to do
            x["note"] = f"nothing to do ({e})"
        except Exception as e:
            x["note"] = f"failed: {e}"[:160]
            log(f"auto {s} failed: {e}")
        if seen is not None:
            x["seen"] = agents_seen() if s == "agents" else seen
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
