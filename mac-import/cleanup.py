"""Clean-up of screenshots (checked daily): delete those older than KEEP_DAYS, except
captures marked as evidence for a workflow, which are saved as full images first.

    sh dev.sh cleanup [days]     run now (the recorder also runs it once a day)
"""

import json
import re
import sqlite3
import sys
import time
from collections import defaultdict

import shots
from describe import DATA_DIR, DB_PATH, ensure_columns

KEEP_DAYS = 21  # three weeks
SHOTS_DIR = DATA_DIR / "shots"
EVIDENCE_DIR = DATA_DIR / "evidence"


def mark_evidence(capture_ids, workflow):
    """Keep these captures' screenshots for good: saved as full images in data/evidence/."""
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=60)
    ensure_columns(con)
    cache = {}
    for cid in capture_ids:
        if shots.exists(SHOTS_DIR, cid) and not (EVIDENCE_DIR / f"{cid}.webp").exists():
            shots.read(SHOTS_DIR, cid, cache).save(EVIDENCE_DIR / f"{cid}.webp", "WEBP", quality=70)
        con.execute("insert or replace into evidence values (?,?,?)", (cid, workflow, time.time()))
    con.commit()


def cleanup_screenshots(days=KEEP_DAYS, log=print):
    if not SHOTS_DIR.exists():
        return 0, 0
    cutoff = time.time() - days * 86400
    groups = defaultdict(list)   # keyframe id -> files of it and the patches built on it
    newest = defaultdict(float)
    for f in SHOTS_DIR.iterdir():
        m = re.match(r"(\d+)", f.name)
        if not m:
            continue
        cid = int(m.group(1))
        key = cid
        if f.suffix == ".json":
            key = json.loads(f.read_text()).get("key", cid)
        elif shots.exists(SHOTS_DIR, cid):
            key = json.loads((SHOTS_DIR / f"{cid}.json").read_text()).get("key", cid)
        groups[key].append(f)
        newest[key] = max(newest[key], f.stat().st_mtime)
    removed = freed = 0
    for key, files in groups.items():
        if newest[key] > cutoff:   # a chain is deleted only when all of it is old
            continue
        for f in files:
            freed += f.stat().st_size
            f.unlink()
            removed += 1
    log(f"cleanup: removed {removed} screenshot files older than {days} days ({freed / 1e6:.1f} MB);"
        f" evidence is kept in {EVIDENCE_DIR}")
    return removed, freed


if __name__ == "__main__":
    cleanup_screenshots(float(sys.argv[1]) if len(sys.argv) > 1 else KEEP_DAYS)
