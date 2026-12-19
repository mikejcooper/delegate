"""What the board's Memory strip shows while Delegate learns: today's moments, how many apps, the app just noted, and
when the first topics are ready. Counts and app names only, never a title, text or anything heard. The board reads
it for /memory.json (scripts/memory_status.py, with plain Python: it needs only sqlite) and memory_api serves it as
/live.json.

    {"moments": 484, "apps": 5, "last_app": "Google Chrome", "last_at": 1796282000.1,
     "topics_ready": false, "topics_at": 1796283600.0, "now": 1796282010.0}
"""
import json
import sqlite3
import time
from pathlib import Path

TOPICS_EVERY = 30 * 60   # auto.py: the day summary (topics) runs every 30 min once there is something new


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
    out = {"moments": 0, "apps": 0, "last_app": "", "last_at": None, "topics_ready": False, "topics_at": None, "now": now}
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
    last = day.get("last")
    if isinstance(last, (int, float)) and last >= day0:
        out["topics_ready"] = True
        out["topics_at"] = max(now, last + TOPICS_EVERY)
    elif first:
        out["topics_at"] = max(now, float(first) + TOPICS_EVERY)
    return out


if __name__ == "__main__":
    print(json.dumps(live(), indent=1))
