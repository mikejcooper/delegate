"""What the board's Memory strip shows while Delegate learns: today's moments, how many apps, the app just noted, and
when the first topics are ready, when memory was last brought up to date and when it next will be. Counts and app names only, never a title, text or anything heard. The board reads
it for /memory.json (scripts/memory_status.py, with plain Python: it needs only sqlite) and memory_api serves it as
/live.json.

    {"moments": 484, "apps": 5, "last_app": "Google Chrome", "last_at": 1796282000.1,
     "topics_ready": false, "topics_at": 1796283600.0, "now": 1796282010.0,
     "updated_at": 1796280000.0, "next_at": 1796283600.0, "update": ""}

updated_at: when the hourly update (blocks, topics and the day's summary: review.update_day) last finished, whatever
the day. next_at: the soonest the next one runs (it waits for something new). update: "asked" (Update now, not started
yet), "running", "failed" (the last one didn't finish), or "".
"""
import json
import sqlite3
import time
from pathlib import Path

TOPICS_FIRST = 30 * 60   # a day's first topics: once the first blocks are in
TOPICS_EVERY = 3600      # auto.py: then the blocks, topics and the day's summary come every hour, when there is something new
QUICK_EVERY = 600        # and the blocks and topics this often while a trial of the quick look is on (mac/quick.py)
RUN_MAX = 15 * 60        # an update "running" for longer than this was cut off (a restart)


def start_of_today(now):
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def live(now=None, data_dir=None):
    """data_dir: the app's data folder (default: the recorder's own, from describe.py)."""
    if data_dir is None:
        from describe import DATA_DIR as data_dir
    DATA_DIR = Path(data_dir)
    DB_PATH = DATA_DIR / "events.db"
    now = now or time.time()
    day0 = start_of_today(now)
    out = {"moments": 0, "apps": 0, "last_app": "", "last_at": None, "topics_ready": False, "topics_at": None, "now": now,
           "updated_at": None, "next_at": None, "update": ""}
    first = None
    try:
        con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2)
        try:
            n, apps, first = con.execute("select count(*), count(distinct app), min(ts) from events where ts >= ?",
                                         (day0,)).fetchone()
            out["moments"], out["apps"] = int(n or 0), int(apps or 0)
            row = con.execute("select app, ts from events where app is not null and app != '' order by ts desc limit 1").fetchone()
            if row:
                out["last_app"], out["last_at"] = str(row[0]), float(row[1])
        finally:
            con.close()
    except sqlite3.Error:
        pass
    try:
        day = (json.loads((DATA_DIR / "auto_state.json").read_text()) or {}).get("day") or {}
    except (OSError, ValueError):
        day = {}
    try:   # every update, by the hour or asked for (review.update_day)
        up = json.loads((DATA_DIR / "day_update.json").read_text()) or {}
    except (OSError, ValueError):
        up = {}
    num = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0
    done, failed = num(up.get("last")) or num(day.get("last")), num(up.get("failed"))   # auto_state's: before day_update.json had one
    running = 0 <= now - num(up.get("running")) < RUN_MAX
    out["update"] = "running" if running else "asked" if (DATA_DIR / "catchup").exists() else "failed" if failed > done else ""
    every = TOPICS_EVERY
    if done:
        try:
            if num(json.loads((DATA_DIR / "quick" / "state.json").read_text()).get("until")) > now:
                every, done = QUICK_EVERY, max(done, num(up.get("topics")))
        except (OSError, ValueError, AttributeError):
            pass
    out["updated_at"] = done or None
    out["next_at"] = max(done, num(day.get("last"))) + every if done else None
    try:   # memory's own tick (memory_build.write_status): captures not reviewed yet, and how far behind it is
        ms = json.loads((DATA_DIR / "memory_status.json").read_text()) or {}
    except (OSError, ValueError):
        ms = {}
    up = ms.get("updated")
    if isinstance(up, (int, float)) and up >= day0:
        out["waiting"] = int(ms.get("waiting") or 0)
        quiet = max(0, int((now - up) // 60))   # its tick hasn't run since: add that time
        out["behind_min"] = (int(ms.get("oldest_min") or 0) + quiet) if out["waiting"] else 0
        out["tick_quiet_min"] = quiet
    if done >= day0:
        out["topics_ready"] = True
        out["topics_at"] = max(now, out["next_at"])
    elif first:
        out["topics_at"] = max(now, float(first) + TOPICS_FIRST)
    return out


if __name__ == "__main__":
    print(json.dumps(live(), indent=1))
