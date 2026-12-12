"""The raw-data page (the board's /raw): every capture, its screen rebuilt from what was stored.

  /raw                 the page (raw.html)
  /raw/days            days that have captures
  /raw/list?day=D      that day's events (captures plus switches, shortcuts, copies, and speech), oldest first
  /raw/capture?id=N    one capture: its record, its screen (screen_items, or the older layout text),
                       and what changed since the previous capture of each window
  /raw/shot/N.jpg      its kept screenshot, if there is one
"""
import datetime as dt
import io
import json
import re
import sqlite3
from pathlib import Path

import bundle
import screen_read
import shots
from bundle import compress_bundle
from describe import DATA_DIR, DB_PATH, ensure_columns

PAGE = Path(__file__).resolve().parent / "raw.html"
SHOTS = DATA_DIR / "shots"
STORED = ("ax", "ocr_only")


# ---- data sources: your own data, or a simulation's (~/.day-recorder-sim/<name>/data)
import contextlib
import threading

SIM_ROOT = Path.home() / ".day-recorder-sim"
_SOURCE_LOCK = threading.Lock()


def sources():
    """[{id, label, captures}]: your data first, then each simulation that has a database."""
    out = [{"id": "", "label": "Your data"}]
    for d in sorted(SIM_ROOT.glob("*")):
        if (d / "data" / "events.db").exists():
            out.append({"id": d.name, "label": f"Simulation: {d.name}"})
    return out


@contextlib.contextmanager
def source(src):
    """Point this module and the memory code at a simulation's data for one request (serialised)."""
    import memory_build
    if not src:
        yield
        return
    data = SIM_ROOT / src / "data"
    if not (data / "events.db").exists() or "/" in src or src.startswith("."):
        raise FileNotFoundError(src)
    g = globals()
    with _SOURCE_LOCK:
        saved = (g["DB_PATH"], g["SHOTS"], memory_build.DATA_DIR, memory_build.DB_PATH, memory_build.DAYS_DATA, memory_build.TYPES)
        try:
            g["DB_PATH"], g["SHOTS"] = data / "events.db", data / "shots"
            memory_build.DATA_DIR, memory_build.DB_PATH = data, data / "events.db"
            memory_build.DAYS_DATA, memory_build.TYPES = data / "days", data / "WORK_TYPES.json"
            yield
        finally:
            (g["DB_PATH"], g["SHOTS"], memory_build.DATA_DIR, memory_build.DB_PATH, memory_build.DAYS_DATA,
             memory_build.TYPES) = saved


def _con():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    return con


def days():
    con = _con()
    rows = con.execute("select date(ts, 'unixepoch', 'localtime') d, count(*) n from events "
                       "where kind='capture' group by d order by d desc limit 60").fetchall()
    out = {r["d"]: {"day": r["d"], "captures": r["n"]} for r in rows}
    import memory_build
    for d in memory_build.all_days():                     # days with blocks and steps but no captures (e.g. simulated)
        out.setdefault(d.isoformat(), {"day": d.isoformat(), "captures": 0, "blocks_only": True})
    if DB_PATH.parent.parent.parent == SIM_ROOT and memory_build.all_days():   # a simulation: only the days it was run on
        keep = {d.isoformat() for d in memory_build.all_days()}
        out = {k: v for k, v in out.items() if k in keep}
    return sorted(out.values(), key=lambda x: x["day"], reverse=True)


def day_list(day):
    d = dt.date.fromisoformat(day)
    t0 = dt.datetime.combine(d, dt.time()).timestamp()
    con = _con()
    rows = con.execute(
        "select id, ts, kind, trigger, app, title, url, target, detail, raw_chars, "
        "screen_items is not null as has_items from events where ts >= ? and ts < ? "
        "and kind in ('capture', 'click', 'switch', 'shortcut', 'copy', 'idle_start', 'idle_end') order by id",
        (t0, t0 + 86400)).fetchall()
    text_rows = con.execute("select * from events where kind='capture' and layout is not null and ts >= ? and ts < ? "
                            "order by id", (t0, t0 + 86400)).fetchall()
    joins = _day_joins(con, text_rows)
    out = []
    for r in rows:
        out.append({**joins.get(r["id"], {}), "id": r["id"], "t": dt.datetime.fromtimestamp(r["ts"]).strftime("%H:%M:%S"), "kind": r["kind"],
                    "trigger": (r["target"] or "") if r["kind"] == "click" else (r["trigger"] or r["detail"] or ""), "app": r["app"] or "", "title": r["title"] or "",
                    "url": r["url"] or "", "target": r["target"] or "", "chars": r["raw_chars"] or 0,
                    "items": bool(r["has_items"]), "shot": r["kind"] == "capture" and shots.exists(SHOTS, r["id"])})
    return _with_audio(con, out, t0)


def _with_audio(con, out, t0):
    """Add the day's audio (speech lines, start / end of each recording) to the list. Speech is logged
    after it's transcribed, so its id is later than the captures around it: each gets `at`, the id of
    the last event at or before the time it was spoken, and is listed there (blocks and steps are id ranges)."""
    import bisect
    import heard
    heard.ensure(con)
    # spoken lines with what's concluded about them (heard view: echoes left out), and the sessions' start / end
    rows = con.execute("select id, ts, kind, trigger, app, title, url, target, detail, how from heard where ts >= ? and ts < ? "
                       "union all select id, ts, kind, trigger, app, title, url, target, detail, how from events "
                       "where ts >= ? and ts < ? and kind in ('audio_start', 'audio_end') order by ts, id",
                       (t0, t0 + 86400, t0, t0 + 86400)).fetchall()
    if not rows:
        return out
    times = [dt.datetime.strptime(e["t"], "%H:%M:%S").time() for e in out]
    secs = [x.hour * 3600 + x.minute * 60 + x.second for x in times]
    for e, s in zip(out, secs):
        e["at"] = e["id"]
    audio = []
    for r in rows:
        s = r["ts"] - t0
        i = bisect.bisect_right(secs, s) - 1
        rank = 2   # after the event it's anchored to
        # nothing before it for a while, but activity starts just after (as in audio_pairing): with that
        if (i < 0 or s - secs[i] > 300) and i + 1 < len(secs) and secs[i + 1] - s <= 120:
            i, rank = i + 1, 0
        speech = r["kind"] == "speech"
        audio.append({"id": r["id"], "t": dt.datetime.fromtimestamp(r["ts"]).strftime("%H:%M:%S"), "kind": r["kind"],
                      "at": out[i]["id"] if i >= 0 else 0, "s": s, "rank": rank,
                      "trigger": (r["detail"] or "") if speech else (r["title"] or r["app"] or ""),
                      "who": (r["target"] or "") if speech else "", "how": r["how"] or "",
                      "app": r["app"] or "", "title": r["title"] or "", "url": r["url"] or "",
                      "target": "", "chars": 0, "items": False, "shot": False})
    for e, s in zip(out, secs):
        e["s"] = s
    import audio_steps as AS
    AS.ensure_table(con)
    steps = con.execute("select session, first_ts, last_ts, pair, topic from audio_steps where first_ts < ? and last_ts >= ?",
                        (t0 + 86400, t0)).fetchall()
    by_sess = {}
    for st in steps:
        by_sess.setdefault(st[0], []).append(st)
    for e, r in zip(audio, rows):
        hit = next((st for st in by_sess.get(r["trigger"], []) if st[1] <= r["ts"] <= st[2]), None)
        e["pair"], e["topic"] = (hit[3], hit[4]) if hit else ("", "")
    merged = sorted(out + audio, key=lambda e: (e["at"], e.get("rank", 1), e["s"], e["id"]))
    for e in merged:
        e.pop("s", None)
        e.pop("rank", None)
    return merged


_JOINS = {}   # (first id, last id, count) -> {capture id: (step head id, step trigger, captures in step)}


def _batch_joins(rows):
    """Which captures this batch joins into one step: read off compress_bundle itself, so it always matches
    what the model got."""
    key = (rows[0]["id"], rows[-1]["id"], len(rows))
    if key not in _JOINS:
        _, per = compress_bundle(rows)
        groups = []
        for r in rows:
            t = per.get(r["id"], "")
            if t.startswith("(merged into the step above") and groups:
                groups[-1]["ids"].append(r["id"])
                groups[-1]["trigger"] = t[len("(merged into the step above: "):-1]
            else:
                groups.append({"ids": [r["id"]], "trigger": r["trigger"] or ""})
        _JOINS[key] = {i: (g["ids"][0], g["trigger"], len(g["ids"])) for g in groups for i in g["ids"]}
    return _JOINS[key]


def _day_joins(con, rows):
    """{capture id: {step, step_trigger, step_n, batch, sent}} for the day's captures that have text,
    batched the way they were (or will be) sent: the stored batches, then runs of 80."""
    if not rows:
        return {}
    if not con.execute("select 1 from sqlite_master where type='table' and name='steps'").fetchone():
        return {}
    logs = con.execute("select first_id, last_id from steps where first_id >= ? and first_id <= ? "
                       "order by first_id, last_id desc, id desc", (rows[0]["id"], rows[-1]["id"])).fetchall()
    batches, end = [], rows[0]["id"] - 1
    for f, l in logs:
        if f > end:
            batches.append((f, l, True))
            end = l
    rest = [r for r in rows if r["id"] > end]
    for k in range(0, len(rest), 80):
        batches.append((rest[k]["id"], rest[min(k + 79, len(rest) - 1)]["id"], False))
    out = {}
    for f, l, sent in batches:
        chunk = [r for r in rows if f <= r["id"] <= l]
        if not chunk:
            continue
        for i, (head, trig, n) in _batch_joins(chunk).items():
            out[i] = {"step": head, "step_trigger": trig, "step_n": n, "batch": [f, l], "sent": sent}
    return out


def blocks(day):
    """The day's time blocks (memory blocks.tsv): a stretch of steps with one purpose."""
    import memory_build
    import review
    d = dt.date.fromisoformat(day)
    colours = {t["name"]: t.get("colour") for t in memory_build.load_types()["areas"]}
    return [{"first": b["first"], "last": b["last"], "start": b["start"], "end": b["end"], "what": b["explainer"],
             "title": b.get("title", ""), "action_description": b["explainer"], "content_description": b.get("description", ""),
             "where": b.get("where", ""), "objects": b.get("objects", ""), "audio": b.get("audio", ""),
             "area": b["area"], "activity": b["activity"], "colour": colours.get(b["area"]) or "#9AA1AD",
             "topic": b.get("topic", ""), "thread": b.get("thread", ""), "thread_now": b.get("thread_now", "")}
            for b in review.read_blocks(d) if b.get("first") and b.get("last")]


def threads(day):
    """The look-back agent's latest threads (memory_build.load_threads: data/inferred_threads.json, or the old
    inferred_paths.json); those touching `day` first."""
    import memory_build
    d = memory_build.load_threads()
    if not d:
        return {"found": None, "threads": []}
    d["threads"].sort(key=lambda x: (day not in x.get("days", []), x.get("title", "")))
    preds = memory_build.load_predictions()                         # predicted next steps (predict_thread.py), by thread id
    for x in d["threads"]:
        x["today"] = day in x.get("days", [])
        if x["id"] in preds:
            x["prediction"] = preds[x["id"]]
    return d


def ideas():
    """The pattern agent's agent ideas (memory_build.load_ideas: data/inferred_ideas.json, or the old
    inferred_jobs.json), each with its process map if it has one."""
    import memory_build
    out = memory_build.load_ideas() or {"found": None, "ideas": []}
    maps = memory_build.load_maps()                                 # process maps (from the older finder, kept as they were), by idea name
    for j in out.get("ideas", []):
        if j.get("name") in maps:
            j["map"] = maps[j["name"]]
    return out


def agents():
    """The older agent finder's agents (data/inferred_agents.json, kept as it was), each with its evidence blocks as
    rows the page can list and open: {day, first, start, title, thread, now}, oldest first."""
    import memory_build
    import review
    try:
        out = json.loads((memory_build.DATA_DIR / "inferred_agents.json").read_text())
    except (OSError, ValueError):
        return {"found": None, "agents": []}
    cache = {}

    def block(day, first):
        if day not in cache:
            try:
                cache[day] = {b["first"]: b for b in review.read_blocks(dt.date.fromisoformat(day)) if b.get("first")}
            except (OSError, ValueError):
                cache[day] = {}
        return cache[day].get(first)

    for a in out.get("agents", []):
        for key, field in (("evidence_blocks", "rows"), ("partly_blocks", "partly_rows")):
            rows = []
            for day, first in a.get(key) or []:
                b = block(day, first) or {}
                rows.append({"day": day, "first": first, "start": b.get("start", ""), "end": b.get("end", ""),
                             "title": b.get("title", "") or "(block no longer there)", "thread": b.get("thread", ""),
                             "now": b.get("thread_now", ""), "minutes": round(review.block_minutes(b)) if b else 0})
            a[field] = rows
    return out


def hsteps(day):
    """The model's steps for the day (memory steps.tsv): one action each, with the captures it covers."""
    d = dt.date.fromisoformat(day)
    import memory_build
    f = memory_build.day_dir(d) / "steps.tsv"
    if not f.exists():
        return []
    import memory_build
    out = []
    for s in memory_build.read_steps_tsv(f):
        ids = [int(x) for x in re.findall(r"\d+", s["captures"])]
        if ids:
            out.append(dict(s, first=min(ids), last=max(ids)))
    out.sort(key=lambda h: h["first"])
    return out


def _stored_lines(screen):
    """{(app, title): set of stored texts} for a capture's screen."""
    out = {}
    if screen.get("windows") is not None and "items" in screen:
        for src, win, _x, _y, w, h, text, _role in screen["items"]:
            if src in STORED and win is not None and w >= 1 and h >= 1:
                w = screen["windows"][win]
                out.setdefault((w["app"], w["title"]), set()).add(text)
    return out


def _screen_of(row):
    """The capture's screen: screen_items if recorded, else the older per-window layout text."""
    if row["screen_items"] is not None:
        return screen_read.unpack(row["screen_items"])
    if row["layout"]:
        lay = json.loads(row["layout"])
        return {"v": 0, "windows": [{"app": w["app"], "title": w["title"]} for w in lay],
                "layout": [w["text"] for w in lay]}
    return None


def _layout_lines(screen):
    out = {}
    for w, text in zip(screen.get("windows", []), screen.get("layout", [])):
        out[(w["app"], w["title"])] = {re.sub(r"\s+", " ", l).strip() for l in text.splitlines() if l.strip()}
    return out


def capture(cid):
    con = _con()
    row = con.execute("select * from events where id=?", (cid,)).fetchone()
    if row is None:
        return None
    screen = _screen_of(row)
    lines = (_stored_lines(screen) if screen and screen.get("v") else _layout_lines(screen)) if screen else {}
    # the previous capture of each window on screen now, for what changed
    changes = []
    prev_rows = con.execute("select * from events where kind='capture' and id < ? and (screen_items is not null "
                            "or layout is not null) order by id desc limit 40", (cid,)).fetchall()
    for key, now in lines.items():
        for p in prev_rows:
            ps = _screen_of(p)
            if not ps:
                continue
            pl = (_stored_lines(ps) if ps.get("v") else _layout_lines(ps)).get(key)
            if pl is not None:
                skipped = [r[0] for r in con.execute(
                    "select id from events where kind='capture' and id > ? and id < ? and layout is null "
                    "and screen_items is null", (p["id"], cid))]
                changes.append({"app": key[0], "title": key[1], "since": p["id"], "skipped": skipped,
                                "since_t": dt.datetime.fromtimestamp(p["ts"]).strftime("%H:%M:%S"),
                                "new": sorted(now - pl, key=lambda s: s)[:200], "gone": sorted(pl - now)[:200]})
                break
        else:
            changes.append({"app": key[0], "title": key[1], "since": None, "new": [], "gone": [], "first": True})
    nb = con.execute("select (select max(id) from events where kind='capture' and id < ?) p, "
                     "(select min(id) from events where kind='capture' and id > ?) n", (cid, cid)).fetchone()
    rec = {k: row[k] for k in ("id", "kind", "trigger", "app", "title", "url", "target", "near_text", "visible",
                               "raw_chars", "n_lines")}
    rec["t"] = dt.datetime.fromtimestamp(row["ts"]).strftime("%Y-%m-%d %H:%M:%S")
    return {"record": rec, "screen": screen, "changes": changes, "prev": nb["p"], "next": nb["n"],
            "shot": shots.exists(SHOTS, cid), "fed": fed(con, cid)}


def _covers(log_line, cid):
    for a, b in re.findall(r"#(\d+)(?:\s*[-–]\s*#?(\d+))?", log_line):
        if int(a) <= cid <= int(b or a):
            return True
    return False


def _block_of(text, cid):
    """The block of a stored bundle that covers capture cid."""
    for blk in re.split(r"\n(?=#\d)", text or ""):
        m = re.match(r"#(\d+)(?:-(\d+))?", blk)
        if m and int(m.group(1)) <= cid <= int(m.group(2) or m.group(1)):
            return blk
    return None


def _both(rows, head):
    """This step's text built from the OCR layout, and from the new merged screen."""
    out = {}
    for mode in ("ocr", "screen"):
        bundle.USE_SCREEN_ITEMS = mode == "screen"
        try:
            out[mode] = compress_bundle(rows)[1].get(head)
        finally:
            bundle.USE_SCREEN_ITEMS = True
    return out


def fed(con, cid):
    """What the step model got for this capture: its lines in the bundle it was sent in (rebuilt the same
    way, from the same captures), and the step note Haiku wrote that covers it. Unsent: a preview."""
    if not con.execute("select 1 from sqlite_master where type='table' and name='steps'").fetchone():
        return {"sent": False, "text": None, "why": "no steps were made for this data"}
    st = con.execute("select first_id, last_id, log, input_tokens, cost_usd, bundle from steps where first_id <= ? and "
                     "last_id >= ? order by id desc limit 1", (cid, cid)).fetchone()
    if st:
        first, last, sent = st["first_id"], st["last_id"], True
    else:
        done = con.execute("select max(last_id) from steps where last_id < ?", (cid,)).fetchone()[0] or 0
        first, last, sent = done + 1, cid, False
    rows = con.execute("select * from events where kind='capture' and layout is not null and id >= ? and id <= ? "
                       "order by id", (first, last)).fetchall()
    if not sent:
        rows = rows[-80:]
    if not any(r["id"] == cid for r in rows):
        return {"sent": sent, "text": None, "why": "no screen text stored, so nothing was sent for it"}
    _, per = compress_bundle(rows)
    ids = [r["id"] for r in rows]
    head = cid
    for i in reversed(ids[:ids.index(cid) + 1]):       # a merged capture: show the step it joined
        if not str(per.get(i, "")).startswith("(merged"):
            head = i
            break
    actual = _block_of(st["bundle"], head) if sent else None
    out = {"sent": sent, "text": actual or per.get(head), "merged_into": head if head != cid else None,
           "first": ids[0], "last": ids[-1], "n": len(ids), "pos": ids.index(cid) + 1,
           "as_sent": bool(actual), "has_screen": any(r["screen_items"] is not None for r in rows if head <= r["id"] <= cid)}
    if out["has_screen"]:
        out["built"] = _both(rows, head)
    if sent:
        out.update(tokens=st["input_tokens"], cost=st["cost_usd"],
                   note=[l for l in (st["log"] or "").splitlines() if l.strip() and _covers(l, cid)])
    return out


def shot_jpeg(cid, marked=True):
    """A capture's screen as JPEG, with the red circle where the pointer was (marked=False: without, for pages
    that draw their own marker)."""
    if not shots.exists(SHOTS, cid):
        return None
    img = shots.read(SHOTS, cid, marked=marked)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=78)
    return buf.getvalue()
