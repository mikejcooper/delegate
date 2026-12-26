"""Write the recorder's data for a day into the memory/ file tree (see memory_template/AGENTS.md).

    python memory_build.py [YYYY-MM-DD] [--out DIR]       default: today → ~/.delegate/memory

Facts and neutral descriptions only. One Sonnet call per day (episodes, entities, day
summary); everything else is computed from the recorder's data.
"""

import os
import datetime as dt
import difflib
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse

from describe import DATA_DIR, DB_PATH, ensure_columns
from workflows import BUNDLE_SIZE, claude

HERE = Path(__file__).resolve().parent
DOC_APPS = {"Microsoft Excel", "Numbers", "Microsoft Word", "Pages", "Preview", "Keynote",
            "Microsoft PowerPoint", "TextEdit", "Notion"}
DOC_DOMAINS = {"docs.google.com", "notion.so", "app.notion.com", "www.notion.so", "airtable.com"}
INTERVAL_CAP = 30  # seconds a capture can count for when timing what was on screen


def slug(s, n=48):
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return s[:n] or "untitled"


def squeeze(line):
    return re.sub(r" {3,}", " │ ", line.strip())


def domain(url):
    host = urlparse(url).netloc if url else ""
    return host[4:] if host.startswith("www.") else host


def ranges(ids):
    """[1,2,3,7,9,10] → '1-3,7,9-10'"""
    ids, out = sorted(set(ids)), []
    for i in ids:
        if out and i == out[-1][1] + 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return ",".join(f"{a}-{b}" if a != b else f"{a}" for a, b in out)


def hhmm(ts, secs=False):
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S" if secs else "%H:%M")


def fmt_minutes(s):
    m = int(round(s / 60))
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def covered_logs(con, first_id, last_id):
    """Step notes covering captures first_id..last_id, in order, never overlapping. Batches can be any size
    (80 captures, or whatever built up in 15 minutes); where an older run overlaps, the earlier/longer one wins."""
    rows = con.execute("select first_id, last_id, log from steps where first_id >= ? and first_id <= ?"
                       " order by first_id, last_id desc, id desc", (first_id, last_id)).fetchall()
    out, end = [], first_id - 1
    for f, l, log in rows:
        if f > end:
            out.append((f, l, log))
            end = l
    return out


STEP_COLS = ("time", "where", "action_description", "content_description", "objects", "captures")


TRAILING_CAPS = re.compile(r"\[#?\d+(?:\s*[-–,]\s*#?\d+)*\]\s*$")   # "[#1-#9]" or "[48679-48682]" at the end of a field


STEP_TIME = re.compile(r"(\d{1,2}):(\d{2})(?::\d{2})?")


def misread(hm, ts):
    """Whether "22:57" is really the minutes and seconds of that moment (15:22:57), not an hour and minutes."""
    t = dt.datetime.fromtimestamp(ts)
    return hm != (t.hour, t.minute) and abs(hm[0] * 60 + hm[1] - (t.minute * 60 + t.second)) <= 15


def true_time(written, first_ts, last_ts, next_ts=None):
    """A step's time as its notes gave it, or its captures' own times when it can't be right. The notes shorten the end
    of a range to minutes and seconds ("15:22:26–22:57", which reads as 22:57 at night), or copy a time that was on the
    screen. A step may last until the next capture (next_ts): nothing is captured while the screen stays the same."""
    times = [(int(h), int(m)) for h, m in STEP_TIME.findall(written) if int(h) < 24 and int(m) < 60]
    if not times:
        return written
    lo, hi = (dt.datetime.fromtimestamp(x) for x in (first_ts, max(last_ts, next_ts or 0)))
    a, z = lo.hour * 60 + lo.minute, hi.hour * 60 + hi.minute if hi.date() == lo.date() else 24 * 60
    if (all(a - 2 <= h * 60 + m <= z + 2 for h, m in (times[0], times[-1]))
            and not misread(times[0], first_ts) and not misread(times[-1], last_ts)):
        return written
    return hhmm(first_ts, True) + ("" if first_ts == last_ts else "–" + hhmm(last_ts, True))


def canonical_steps(con, cap_ids):
    """Haiku's notes for the day, one set per batch (no duplicates from re-runs), as
    (time, where, action_description, content_description, objects, captures). Older notes are read into the same
    shape (v2: no content_description; before that: where = app, no objects). Ids that the captures' URLs and window titles give are added to objects."""
    import objects as I
    out = []
    for first, last, log in covered_logs(con, cap_ids[0], cap_ids[-1]):
        v3 = log.startswith("#steps v3")
        v2 = v3 or log.startswith("#steps v2")
        for l in (l.strip() for l in log.splitlines()):
            if l.count("|") < 2 or l.startswith("#"):
                continue
            parts = [p.strip() for p in l.split("|")]
            caps = ""
            if parts and re.match(r"^\[?#", parts[-1]):
                caps = re.sub(r"[\[\]#\s]", "", parts[-1]).replace("–", "-")
                parts = parts[:-1]
            elif parts and TRAILING_CAPS.search(parts[-1]):
                # the model left out the " | " before the capture numbers (with or without the "#")
                m = TRAILING_CAPS.search(parts[-1])
                caps = re.sub(r"[\[\]#\s]", "", m.group(0)).replace("–", "-")
                parts[-1] = parts[-1][:m.start()].strip()
            nums = [int(x) for x in re.findall(r"\d+", caps)]
            if v2 and nums and (min(nums) < first or max(nums) > last):
                continue        # cites captures outside its batch: replayed from something on screen, not done now
            content = ""
            if v3:
                parts += [""] * (5 - len(parts))
                t, where, what, content = parts[:4]
                its = " | ".join(x for x in parts[4:] if x)        # a "|" inside objects is not a new field
            elif v2:
                parts += [""] * (4 - len(parts))
                t, where, what = parts[:3]
                its = " | ".join(x for x in parts[3:] if x)
            else:
                t, where, what = (parts + ["", "", ""])[:3]
                its = ""
            out.append([t, where, what, content, "" if its.strip() == "-" else its, caps])
    # ids from URLs and window titles of each step's captures
    for s in out:
        ids = [int(x) for x in re.findall(r"\d+", s[5])]
        if not ids:
            continue
        rows = con.execute("select url, title, app, ts from events where kind='capture' and id between ? and ? order by id",
                           (min(ids), max(ids))).fetchall()
        if rows:
            after = con.execute("select ts from events where kind='capture' and id > ? order by id limit 1", (max(ids),)).fetchone()
            s[0] = true_time(s[0], rows[0][3], rows[-1][3], after and after[0])
        # only ids on a good share of the step's captures: not a background tab glimpsed in between
        count, first = {}, {}
        for r in rows:
            for f in {f[2]: f for f in I.from_capture(r[0], r[1], r[2])}.values():
                count[f[2]] = count.get(f[2], 0) + 1
                first.setdefault(f[2], f)
        found = [first[k] for k, n in count.items() if n >= max(1, 0.34 * len(rows))]
        s[4] = I.merge(s[4], found[:6])
    out += audio_as_steps(con, cap_ids[0], cap_ids[-1])
    out.sort(key=lambda s: (min([int(x) for x in re.findall(r"\d+", s[5])] or [0]), s[0]))
    return [tuple(s) for s in out]


AUDIO_MARK = "🎙"   # an audio step's action starts with this: what was heard, not done on screen


def audio_as_steps(con, first_id, last_id):
    """What was heard, as steps among the screen steps: one per topic of a call / video / recording
    (audio_steps.py), with its time, source, what was said and who.
      part of the work (pairing with / only):  "🎙 on the call: …", "🎙 watched: …", "🎙 listened to: …"
      not part of it (alongside):              "🎙 heard alongside: …"  (listed in its block, never described)
    Each is anchored (its "captures") to the capture in force when it started (or, with nothing on screen
    before it, the one just after), so it sits in time order and lands in the block of that time. Its
    spoken lines are given as [speech #first-#last] at the end of what was said."""
    import audio_steps as AS
    AS.ensure_table(con)
    a = con.execute("select ts from events where id=?", (first_id,)).fetchone()
    z = con.execute("select ts from events where id=?", (last_id,)).fetchone()
    if not a or not z:
        return []
    nxt = con.execute("select min(ts) from events where kind='capture' and layout is not null and id > ?", (last_id,)).fetchone()[0]
    first_ever = first_id == con.execute("select min(id) from events where kind='capture' and layout is not null").fetchone()[0]
    out = []
    rows = [dict(r) for r in con.execute("select * from audio_steps where first_ts >= ? and first_ts < ? "
                                         "order by first_ts", (a[0] - 3600 if first_ever else a[0] - 300, nxt or z[0] + 86400))]
    # a video is one step (its topics joined), not one per topic: calls keep a step per topic. The topic by
    # topic detail stays in `search.py --transcript`.
    from titles import same_title
    merged = []
    for r in rows:
        r = dict(r, people=r["people"] or "", spans={r["pair"]: max(1.0, r["last_ts"] - r["first_ts"])})
        # the same video's step, even with another video's pieces in between (two tabs playing)
        m = next((x for x in reversed(merged) if r["kind"] == "playback" and x["kind"] == "playback"
                  and x["session"] == r["session"] and same_title(x["title"], r["title"])
                  and r["first_ts"] - x["last_ts"] < 180), None)
        if m:
            m["topic"] = m["topic"] if r["topic"] in m["topic"] else f"{m['topic']}; {r['topic']}"
            m["note"] = f"{m['note']} {r['note']}"
            m["people"] = "; ".join(dict.fromkeys(x for x in (m["people"] + ";" + r["people"]).split(";") if x.strip()))
            m["last_ts"], m["last_id"] = r["last_ts"], r["last_id"]
            for k, v in r["spans"].items():
                m["spans"][k] = m["spans"].get(k, 0) + v
        else:
            merged.append(r)
    for r in merged:   # watched or heard alongside: whichever took most of the time
        if len(r["spans"]) > 1:
            heard = r["spans"].get("alongside", 0)
            r["pair"] = "alongside" if heard > sum(r["spans"].values()) / 2 else max(
                (k for k in r["spans"] if k != "alongside"), key=lambda k: r["spans"][k])
            r["mixed"] = True
    for r in merged:
        if len(r["note"]) > 400:
            r["note"] = r["note"][:400].rsplit(" ", 1)[0] + " …"
        before = con.execute("select id, ts from events where kind='capture' and layout is not null and ts <= ? "
                             "order by ts desc limit 1", (r["first_ts"],)).fetchone()
        after = con.execute("select id, ts from events where kind='capture' and layout is not null and ts > ? "
                            "order by ts limit 1", (r["first_ts"],)).fetchone()
        if before and r["first_ts"] - before[1] <= 300:
            anchor = before[0]
        elif after and after[1] - r["first_ts"] <= 120:
            anchor = after[0]
        else:
            anchor = before[0] if before else (after[0] if after else first_id)
        if not first_id <= anchor <= last_id:
            continue
        you = con.execute("select count(*) from heard where target='you' and trigger=? and ts >= ? and ts <= ?",
                          (r["session"], r["first_ts"], r["last_ts"])).fetchone()[0]
        kind = r["kind"] or ""
        if r["pair"] == "alongside":
            verb = "heard alongside"
        elif kind == "call":
            verb = "on the call" + (" (talking)" if you else " (listening)")
        elif kind == "playback":
            verb = ("listened to" if r["pair"] == "only" else "watched") + (" (partly in the background)" if r.get("mixed") else "")
        elif kind == "dictation":
            verb = "dictated"
        else:
            verb = "recorded"
        what = {"call": "call", "playback": "video / audio", "recording": "recording", "dictation": "dictation"}.get(kind, kind)
        place = f"{r['app']} · {r['title']} ({what}{', nothing else on screen' if r['pair'] == 'only' else ''})"
        people = "; ".join(f"person: {x.strip()}" for x in (r["people"] or "").split(";") if x.strip())
        out.append([f"{hhmm(r['first_ts'])}–{hhmm(r['last_ts'])}", place, f"{AUDIO_MARK} {verb}: {r['topic']}",
                    f"{r['note']} [speech #{r['first_id']}-#{r['last_id']}]", people, str(anchor)])
    return out


def read_steps_tsv(path):
    """A day's steps.tsv as dicts (STEP_COLS), whichever format the day was written in."""
    out = []
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        f = line.split("\t")
        if len(f) < 3 or not f[0][:2].isdigit():
            continue
        if len(f) >= 7:        # oldest: time, app, what, why, area, activity, captures
            out.append({"time": f[0], "where": f[1], "action_description": f[2], "content_description": "",
                        "objects": "", "captures": f[6]})
        elif len(f) == 5:      # v2: time, where, what, objects, captures
            out.append({"time": f[0], "where": f[1], "action_description": f[2], "content_description": "",
                        "objects": f[3], "captures": f[4]})
        else:
            f += [""] * (6 - len(f))
            st = dict(zip(STEP_COLS, f[:6]))
            m = None if re.search(r"\d", st["captures"]) else TRAILING_CAPS.search(st["objects"])
            if m:          # written before the fix above: the capture numbers ended up at the end of objects
                st["captures"] = re.sub(r"[\[\]#\s]", "", m.group(0)).replace("–", "-")
                st["objects"] = st["objects"][:m.start()].strip().rstrip(";").strip()
            out.append(st)
    return out


def build(day, out_root, use_llm=True, log=print, refresh=False):
    con = sqlite3.connect(DB_PATH, timeout=60)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    d0 = dt.datetime.combine(day, dt.time()).timestamp()
    events = con.execute("select * from events where ts>=? and ts<? order by id", (d0, d0 + 86400)).fetchall()
    caps = [e for e in events if e["kind"] == "capture" and e["layout"]]
    if not caps:
        log(f"{day}: no captures")
        return None
    ddir = day_dir(day)
    ddir.mkdir(parents=True, exist_ok=True)

    # ---- steps (Haiku's notes, de-duplicated) ----
    steps = canonical_steps(con, [c["id"] for c in caps])
    (ddir / "steps.tsv").write_text("".join("\t".join(s) + "\n" for s in steps))

    write_day_views(day, out_root)
    write_week_and_root(out_root)
    try:
        import search                   # on-screen text and steps, searchable (replaces the seen/ and captures/ copies)
        search.update(log)
    except Exception as ex:
        log(f"search index failed: {str(ex)[:120]}")
    guide = out_root / "AGENTS.md"     # a link to the app's guide, not a copy: one guide for every memory folder
    if guide.is_symlink() or guide.exists():
        guide.unlink()
    guide.symlink_to(HERE / "memory_template" / "AGENTS.md")
    note = out_root / "CLAUDE.md"     # so `claude` opened here reads AGENTS.md (a link, like AGENTS.md)
    if note.is_symlink() or note.exists():
        note.unlink()
    note.symlink_to(HERE / "memory_template" / "CLAUDE.md")
    return ddir


# markdown for agents only. It sits next to the data folder (~/.delegate/memory for your data,
# ~/.day-recorder-sim/<name>/memory for a simulation); without DAY_RECORDER_DATA it is ~/.delegate/memory.
MEMORY_DIR = (DATA_DIR.parent / "memory") if os.environ.get("DAY_RECORDER_DATA") else Path.home() / ".delegate" / "memory"
DAYS_DATA = DATA_DIR / "days"                                # machine files per day: steps.tsv, blocks.tsv, digest.json


# ---- the discovery agents' results (judgements, never facts): the threads (tags.py, from each block's tags), the
# older agent ideas and process maps (their finders are gone; the raw page still reads what they left) and predictions (predict_thread.py).
# Threads were called "paths" and ideas "jobs" until Dec 2026. Writers write the new names; every reader goes through
# the load_* functions below, which read the new file and fall back to the old one, turning old keys into new ones.
THREADS_JSON = DATA_DIR / "inferred_threads.json"            # {"threads": [...], "skipped": [...], "runs": [...]}
OLD_THREADS_JSON = DATA_DIR / "inferred_paths.json"          # before: {"paths": [...], ...}
IDEAS_JSON = DATA_DIR / "inferred_ideas.json"                # {"ideas": [{..., "threads": [thread id, …]}]}
OLD_IDEAS_JSON = DATA_DIR / "inferred_jobs.json"             # before: {"jobs": [{..., "paths": [...]}]}
MAPS_JSON = DATA_DIR / "inferred_maps.json"                  # {idea name: map, with "idea" (was "job")}
PREDICTIONS_JSON = DATA_DIR / "inferred_predictions.json"    # {thread id: prediction, with "thread" (was "path")}
THREADS_MD_DIR = "threads"                                   # memory/inferred/threads/<id>.md (was paths/<id>.md)
IDEAS_MD = "ideas.md"                                        # memory/inferred/ideas.md (was jobs.md)


def _read_inferred(data_dir, *names):
    """The first of these files (in data_dir, else the current DATA_DIR) that exists, parsed; None if none does or
    it can't be read."""
    for name in names:
        f = Path(data_dir or DATA_DIR) / name
        if f.exists():
            try:
                return json.loads(f.read_text())
            except (OSError, ValueError):
                return None
    return None


def _rename(d, old, new):
    if isinstance(d, dict) and new not in d and old in d:
        d[new] = d.pop(old)
    return d


def load_threads(data_dir=None):
    """The look-back agent's threads: {"found", "window", "runs", "threads", "skipped"}; {} before it has run.
    Reads inferred_threads.json, else the old inferred_paths.json (key "paths" -> "threads")."""
    d = _read_inferred(data_dir, THREADS_JSON.name, OLD_THREADS_JSON.name)
    if not isinstance(d, dict):
        return {}
    _rename(d, "paths", "threads")
    for r in d.get("runs") or []:
        _rename(r, "paths", "threads")
    d.setdefault("threads", [])
    return d


def load_ideas(data_dir=None):
    """The pattern agent's agent ideas: {"found", "model", "days", "n_days", "cost", "ideas"}, each idea listing its
    "threads" (ids); {} before it has run. Reads inferred_ideas.json, else the old inferred_jobs.json ("jobs" ->
    "ideas", each job's "paths" -> "threads")."""
    d = _read_inferred(data_dir, IDEAS_JSON.name, OLD_IDEAS_JSON.name)
    if not isinstance(d, dict):
        return {}
    _rename(d, "jobs", "ideas")
    for i in d.get("ideas") or []:
        _rename(i, "paths", "threads")
    d.setdefault("ideas", [])
    return d


def load_maps(data_dir=None):
    """Process maps by idea name ({} if none); each map's "job" (its idea's name) is read as "idea"."""
    d = _read_inferred(data_dir, MAPS_JSON.name)
    if not isinstance(d, dict):
        return {}
    for m in d.values():
        _rename(m, "job", "idea")
    return d


def load_predictions(data_dir=None):
    """Predictions by thread id ({} if none); each one's "path" (its thread's id) is read as "thread"."""
    d = _read_inferred(data_dir, PREDICTIONS_JSON.name)
    if not isinstance(d, dict):
        return {}
    for p in d.values():
        _rename(p, "path", "thread")
    return d


def day_dir(day, root=None):
    """A day's machine files (steps.tsv, blocks.tsv, digest.json): data/days/<date>/."""
    return DAYS_DATA / (day.isoformat() if hasattr(day, "isoformat") else str(day))


def week_of(day):
    return f"{day.isocalendar()[0]}-W{day.isocalendar()[1]:02d}"


def day_md(day, root=None):
    """The day's markdown for agents: memory/days/<date>.md."""
    return (root or MEMORY_DIR) / "days" / f"{day.isoformat()}.md"


def all_days():
    """Every day with machine files, oldest first."""
    out = []
    for p in sorted(DAYS_DATA.glob("????-??-??")):
        try:
            out.append(dt.date.fromisoformat(p.name))
        except ValueError:
            pass
    return out


TYPES = DATA_DIR / "WORK_TYPES.json"
PALETTE = ["#2D6FB3", "#D9480F", "#0F766E", "#7C3AED", "#65A30D", "#DB2777", "#CA8A04", "#0891B2",
           "#B91C1C", "#4338CA", "#15803D", "#A16207", "#475569", "#9333EA"]   # ordered so neighbours differ in hue


def load_types():
    return json.loads(TYPES.read_text()) if TYPES.exists() else {"areas": [], "activities": []}


def save_types(types):
    """WORK_TYPES.json (source) + WORK_TYPES.md (readable). Names and colours never change once given."""
    for kind in ("areas", "activities"):
        used = {t.get("colour") for t in types[kind]}
        free = [c for c in PALETTE if c not in used]
        for t in types[kind]:
            if not t.get("colour"):
                t["colour"] = free.pop(0) if free else PALETTE[len(used) % len(PALETTE)]
                used.add(t["colour"])
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    TYPES.write_text(json.dumps(types, indent=1, ensure_ascii=False))
    md = ["# Work types · this person's own labels, learned from their work and kept stable",
          "Every time block in blocks.tsv carries one area of work and one activity from these lists.", ""]
    for kind, title in (("areas", "Areas of work (what it was for)"), ("activities", "Activities (what kind of doing)")):
        md += [f"## {title}"] + [f"{t['name']}\t{t.get('description', '')}\tfirst seen {t.get('first_seen', '')}"
                                 for t in types[kind]] + [""]
    (DATA_DIR / "WORK_TYPES.md").write_text("\n".join(md))


def types_prompt():
    t = load_types()
    fmt = lambda xs: "\n".join(f"- {x['name']}: {x.get('description', '')}" for x in xs) or "(none yet)"
    return f"\n\nTHIS PERSON'S AREAS OF WORK:\n{fmt(t['areas'])}\n\nTHIS PERSON'S ACTIVITIES:\n{fmt(t['activities'])}"


def type_colour(kind, name):
    for t in load_types()[kind]:
        if t["name"] == name:
            return t["colour"]
    return "#9AA1AD"


FLUSH_AFTER_S = 15 * 60          # send what has built up once the oldest unsent capture is this old
SPEECH_LAG_S = 3 * 60            # captures this recent wait: what was said then isn't text yet (audio.py)
QUICK_S = 10 * 60                # while a trial of the quick look is on (quick.py): notes and blocks this often
LOCK = threading.Lock()          # the live tick and the evening refresh never write memory at the same time
STATUS = DATA_DIR / "memory_status.json"


def quick_on(now=None):
    """Whether a trial of the quick look is on: until when is in its state file."""
    try:
        return (json.loads((DATA_DIR / "quick" / "state.json").read_text()).get("until") or 0) > (now or time.time())
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def flush_after():
    """How old the oldest unsent capture gets before a small batch goes. The last minutes always wait for their speech,
    so with a trial on, a batch every QUICK_S means one that starts this long ago."""
    return QUICK_S + SPEECH_LAG_S if quick_on() else FLUSH_AFTER_S


def day_rows(con, day):
    d0 = dt.datetime.combine(day, dt.time()).timestamp()
    return con.execute("select * from events where kind='capture' and layout is not null and ts>=? and ts<? order by id",
                       (d0, d0 + 86400)).fetchall()


def done_to_of(con, rows):
    logs = covered_logs(con, rows[0]["id"], rows[-1]["id"])
    return logs[-1][1] if logs else rows[0]["id"] - 1


def flush(con, day, log=print, final=False):
    """Send unsent captures to Haiku: in batches of BUNDLE_SIZE, plus a smaller batch once the oldest
    unsent capture is flush_after() old (or always, when final). Each batch starts where the last ended.
    Returns (batches sent, captures still waiting)."""
    from workflows import step_log
    rows = day_rows(con, day)
    if not rows:
        return 0, 0
    done_to = done_to_of(con, rows)
    todo = [r for r in rows if r["id"] > done_to]
    if not final:   # leave the last few minutes: their speech is still being turned into text (~1-2 min late),
        cutoff = time.time() - SPEECH_LAG_S   # and what was heard then isn't in audio steps yet (audio_steps.py)
        if todo:
            import audio_steps
            cutoff = min(cutoff, max(audio_steps.covered_until(con, todo[0]["ts"] - 3600), time.time() - 30 * 60))
        ready = [r for r in todo if r["ts"] <= cutoff]
        waiting_extra = len(todo) - len(ready)
        todo = ready
    else:
        waiting_extra = 0
    sent, after = 0, flush_after()
    while todo:
        if len(todo) < BUNDLE_SIZE and not final and time.time() - todo[0]["ts"] < after:
            break
        step_log(con, todo[:BUNDLE_SIZE], log)
        todo = todo[BUNDLE_SIZE:]
        sent += 1
    return sent, len(todo) + waiting_extra


def write_status(waiting, oldest=None):
    """memory_status.json, written every tick: captures not yet reviewed, and how old the oldest of them is (minutes),
    so the Watch tab can say when memory is behind instead of showing the last good count."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    st = {"updated": time.time(), "waiting": waiting, "flush_after_min": flush_after() // 60}
    if waiting and oldest:
        st["oldest_min"] = int((time.time() - oldest) // 60)
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    tmp.replace(STATUS)


def _open():
    import heard
    from workflows import ensure_tables
    con = sqlite3.connect(DB_PATH, timeout=60)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    ensure_tables(con)
    heard.ensure(con)                                      # the view of what was heard, before the first sound ever is
    return con


def live_tick(log=print):
    """Called by the recorder about once a minute: today's step notes and memory files. The blocks, topics and summary
    come every hour (auto.py), or now when asked to catch up (Update now, on the Watch page)."""
    now_all = False
    if not LOCK.acquire(blocking=False):
        return
    try:
        day = dt.date.today()
        con = _open()
        rows = day_rows(con, day)
        try:
            import audio_steps
            audio_steps.update(con, day, log)          # topics of what was heard, before blocks read them
        except Exception as e:
            log(f"audio steps failed: {e}")
        catchup = DATA_DIR / "catchup"   # Update now (the Watch tab): send what's waiting, the last small batch too
        now_all = catchup.exists()
        sent, waiting = flush(con, day, log, final=now_all)
        if now_all:
            log(f"caught up on request · {sent} batch(es)")
        left = day_rows(con, day)
        left = [r for r in left if r["id"] > done_to_of(con, left)] if left else []
        write_status(len(left), left[0]["ts"] if left else None)   # every tick: the true count, even with nothing sent
        if sent or not (day_dir(day) / "steps.tsv").exists():
            build(day, MEMORY_DIR, use_llm=False, log=log)      # files only; episodes stay as they were
            log(f"memory updated · {sent} batch(es) · {waiting} captures waiting")
    finally:
        LOCK.release()
        if now_all:
            _update_now(day, catchup, log)


def _update_now(day, asked, log):
    """The update asked for: the page says Updating until `asked` is gone and the update has ended."""
    import review
    import spend
    try:
        with spend.stage("day"):
            review.update_day(day, log)
    finally:
        asked.unlink(missing_ok=True)


def send_rest(day, log=print):
    """A finished day's captures that never got their step notes (the Mac was closed before they were due). -> batches sent"""
    with LOCK:
        con = _open()
        d0 = dt.datetime.combine(day, dt.time()).timestamp()
        last = con.execute("select max(id) from events where kind='capture' and layout is not null and ts>=? and ts<?",
                           (d0, d0 + 86400)).fetchone()[0]
        if not last or con.execute("select 1 from steps where last_id>=? and first_id<=? limit 1", (last, last)).fetchone():
            return 0
        sent, _ = flush(con, day, log, final=True)
        if sent:
            build(day, MEMORY_DIR, use_llm=False, log=log)
        return sent


def refresh(days, log=print):
    """The evening finish for each day: send every unsent capture (including a last partial batch) through the same
    live review as during the day, then rewrite the files, episodes (from blocks) and the day's digest."""
    import review
    with LOCK:
        con = _open()
        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        for day in days:
            rows = day_rows(con, day)
            if not rows:
                continue
            try:
                import audio_steps
                audio_steps.update(con, day, log)
            except Exception as e:
                log(f"audio steps failed: {e}")
            sent, _ = flush(con, day, log, final=True)
            if sent or not (day_dir(day) / "steps.tsv").exists():
                build(day, MEMORY_DIR, use_llm=False, log=log)
            review.make_blocks(day, log)
            review.tag_day(day, log)
            review.day_digest(day, log)
            write_day_views(day)
        write_status(0)


def _ids(text):
    return [int(x) for x in re.findall(r"\d+", text or "")]


def blocks_with_steps(day, out_root=None):
    """The day's time blocks, each with the steps inside it (a step belongs to the block holding its first
    capture; the narrowest block when two overlap). Steps outside every block come back as block None."""
    import review
    ddir = day_dir(day, out_root or MEMORY_DIR)
    blocks = [dict(b, steps=[]) for b in review.read_blocks(day)]
    loose = []
    for s in read_steps_tsv(ddir / "steps.tsv"):
        ids = _ids(s["captures"])
        if not ids:
            continue
        home = [b for b in blocks if b.get("first") and b.get("last") and b["first"] <= ids[0] <= b["last"]]
        if home:
            min(home, key=lambda b: b["last"] - b["first"])["steps"].append(s)
        else:
            loose.append(s)
    return blocks, loose


def day_blocks_text(ddir):
    """A day's blocks as markdown: the full part of memory/days/<date>.md (ddir is the day's data folder or date)."""
    name = ddir.name if hasattr(ddir, "name") else str(ddir)
    p = MEMORY_DIR / "days" / f"{name}.md"
    if p.exists():
        text = p.read_text()
        return text[text.find("\n## "):] if "\n## " in text else ""
    return ""


def write_day_views(day, out_root=None):
    """memory/days/<date>.md: the day at a glance (one line per block), then each block in full with its steps. No AI."""
    import review
    out_root = out_root or MEMORY_DIR
    ddir = day_dir(day, out_root)
    if not ddir.exists():
        return
    blocks, loose = blocks_with_steps(day, out_root)
    md, lines = [], []
    for b in blocks:
        objs = []
        for s in b["steps"]:
            for o in (s.get("objects") or "").split("; "):
                if o.strip() and o.strip() not in objs:
                    objs.append(o.strip())
        wheres = list(dict.fromkeys(s["where"] for s in b["steps"] if s["where"]))
        caps = f"#{b.get('first')}–#{b.get('last')}"
        md.append(f"## {b['start']}–{b['end']} · {b.get('title') or b['explainer']}\n"
                  f"{fmt_minutes(review.block_minutes(b) * 60)} · captures {caps}"
                  + "\n"
                  f"action_description: {b['explainer']}\n"
                  + (f"content_description: {b['description']}\n" if b.get("description") else "")
                  + (f"where: {b.get('where') or ' | '.join(wheres[:4])}\n" if b.get("where") or wheres else "")
                  + (f"objects: {b.get('objects') or '; '.join(objs[:10])}\n" if b.get("objects") or objs else "")
                  + (f"audio: {b['audio']}\n" if b.get("audio") else "")
                  + "".join(f"- {s['time']} · {s['where']} · {s['action_description']} [{s['captures']}]\n" for s in b["steps"]))
        lines.append(f"{b['start']}–{b['end']}  {b.get('title') or ''}{' — ' if b.get('title') else ''}{b['explainer']} · {caps}")
    if loose:
        md.append("## Steps outside any block\n" + "".join(f"- {s['time']} · {s['where']} · {s['action_description']} [{s['captures']}]\n" for s in loose))
    try:
        headline = json.loads(review.digest_path(day).read_text()).get("headline", "")
    except Exception:
        headline = ""
    con = sqlite3.connect(DB_PATH, timeout=60)
    ts = [r[0] for r in con.execute("select ts from events where kind='capture' and ts>=? and ts<? order by ts",
                                    (dt.datetime.combine(day, dt.time()).timestamp(), dt.datetime.combine(day, dt.time()).timestamp() + 86400))]
    # Active time: every minute with any of your own input (a capture, click, app switch, shortcut or copy). Counting
    # captures alone undercounts when the recorder takes fewer of them (a busy database, a restart).
    t0 = dt.datetime.combine(day, dt.time()).timestamp()
    active = 60 * con.execute(
        "select count(distinct cast(ts/60 as int)) from events where ts>=? and ts<? and kind in "
        "('capture','click','switch','shortcut','copy')", (t0, t0 + 86400)).fetchone()[0]
    span = f" · {hhmm(ts[0])}–{hhmm(ts[-1])}" if ts else ""
    out = day_md(day, out_root)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        f"# {day:%a %d %b %Y} · active {fmt_minutes(active)} · {len(ts)} captures · {len(blocks)} blocks{span}\n"
        f"Week: ../weeks/{week_of(day)}.md · deeper: python search.py \"words\" (screen text and steps), "
        f"python search.py --capture <id> (one screen)\n\n"
        + (f"{headline}\n\n" if headline else "")
        + "Blocks at a glance:\n" + "\n".join(lines) + "\n\n"
        + _drop_audio_md(day, out_root)
        + "Each block below: `## start–end · title`, then time · captures, action_description (what was done), "
        "content_description (what was on screen), where, objects, audio (what was heard: part of it, or heard alongside), "
        "and its steps (time · where · what [captures]; 🎙 steps are what was heard).\n\n"
        + "\n".join(md) + "\n")


def _drop_audio_md(day, out_root):
    """Audio is in the steps now (🎙 steps): remove the per-day audio file older versions wrote. -> ""."""
    p = (out_root or MEMORY_DIR) / "days" / f"{day.isoformat()}.audio.md"
    if p.exists():
        p.unlink()
    return ""


def write_week_and_root(out_root):
    """memory/weeks/<week>.md (one line per day) and memory/INDEX.md (one line per week)."""
    weeks = {}
    for day in all_days():
        p = day_md(day, out_root)
        if not p.exists():
            continue
        lines = p.read_text().split("\n")
        first = lines[0].lstrip("# ")
        headline = lines[3].strip() if len(lines) > 3 and lines[3].strip() and not lines[3].startswith(("#", "Blocks at a glance")) else ""
        weeks.setdefault(week_of(day), []).append(f"{day.isoformat()}  {first.split(' · ', 1)[-1]} · {headline[:160]} · days/{day.isoformat()}.md")
    (out_root / "weeks").mkdir(parents=True, exist_ok=True)
    root_lines = []
    for w, day_lines in sorted(weeks.items()):
        (out_root / "weeks" / f"{w}.md").write_text(f"# Week {w}\nOne line per day; open days/<date>.md for that day's blocks.\n\n"
                                                    + "\n".join(day_lines) + "\n")
        root_lines.append(f"{w}  {len(day_lines)} days · weeks/{w}.md")
    (out_root / "INDEX.md").write_text(
        "# Memory · front page\nRead AGENTS.md for how to search. Weeks, newest first:\n\n" + "\n".join(reversed(root_lines)) + "\n\n"
        "Search everything (on-screen text and steps): python search.py \"words\" · judgements: inferred/INDEX.md\n")
    inf = out_root / "inferred"
    if not (inf / "INDEX.md").exists():
        inf.mkdir(parents=True, exist_ok=True)
        (inf / "INDEX.md").write_text(
            "# Inferred · judgements, not facts\nWritten by the discovery agents. Every claim cites blocks, steps or captures; "
            "check it against them before relying on it.\n\n"
            "threads/<id>.md: one thread of work, up to 22 Dec 2026 (no longer made)\n"
            "ideas.md: agent ideas: kinds of work (thread shapes), their variations, rules and suggestions\n\n"
            "(nothing yet)\n")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else Path.home() / ".delegate" / "memory"
    if "--out" in sys.argv:
        args = [a for a in args if a != str(out)]
    day = dt.date.fromisoformat(args[0]) if args else dt.date.today()
    out.mkdir(parents=True, exist_ok=True)
    print(build(day, out, use_llm="--no-llm" not in sys.argv))
