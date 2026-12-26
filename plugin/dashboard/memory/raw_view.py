"""The raw-data page (the board's /raw): every capture, its screen rebuilt from what was stored.

  /raw                 the page (raw.html)
  /raw/days            days that have captures
  /raw/list?day=D      that day's events (captures plus switches, shortcuts, copies, and speech), oldest first
  /raw/capture?id=N    one capture: its record, its screen (screen_items, or the older layout text),
                       and what changed since the previous capture of each window
  /raw/topics          every topic with its minutes a day · /raw/topic?t=ID  one topic's blocks
  /raw/summary?day=D   the day summary
  /raw/goals           Discover's goals and patterns, week by week, with the blocks they point to
  /raw/calls           what each kind of AI call takes on average: tokens in and out, and its cost
  /raw/call?kind=K     the last real call of one kind: what it was sent and what it answered
  /raw/agents          the last Discover run's suggested agents, and what it suggests none for
  /raw/shot/N.jpg      its kept screenshot, if there is one
"""
import datetime as dt
import hashlib
import io
import json
import os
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




def _batch_joins(rows):
    """Which captures this batch joins into one step, by the rule that made what the model got (bundle.joined_steps)."""
    return {i: (g["ids"][0], g["trigger"], len(g["ids"])) for g in bundle.joined_steps(rows) for i in g["ids"]}


def _saved_joins():
    """(file, {"rule", "batches"}): the joins of batches already sent, kept so a day opens at once the next time. A
    sent batch never changes; when the joining code does, the file is started again."""
    rule = hashlib.sha1(Path(bundle.__file__).read_bytes()).hexdigest()[:12]
    f = DB_PATH.parent / "cache" / "joins.json"
    try:
        d = json.loads(f.read_text())
        if d["rule"] == rule and isinstance(d["batches"], dict):
            return f, d
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return f, {"rule": rule, "batches": {}}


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
    out, new = {}, False
    file, saved = _saved_joins()
    for f, l, sent in batches:
        chunk = [r for r in rows if f <= r["id"] <= l]
        if not chunk:
            continue
        key = f"{chunk[0]['id']}-{chunk[-1]['id']}-{len(chunk)}"
        joins = saved["batches"].get(key)
        if joins is None:
            joins = [[i, *v] for i, v in _batch_joins(chunk).items()]
            if sent:
                saved["batches"][key], new = joins, True
        for i, head, trig, n in joins:
            out[i] = {"step": head, "step_trigger": trig, "step_n": n, "batch": [f, l], "sent": sent}
    if new:
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            tmp = file.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(saved, ensure_ascii=False, separators=(",", ":")))
            os.replace(tmp, file)
        except OSError:
            pass                                             # not saved: worked out again next time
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


def _data(name):
    """A saved result as it is now, {} when there is none (yet)."""
    import memory_build
    try:
        return json.loads((memory_build.DATA_DIR / name).read_text())
    except (OSError, ValueError):
        return {}


def topics(src=""):
    """Every topic (tags.py), newest first, with its minutes a day as the Watch page counts them (today.view)."""
    import memory_build
    import today
    tp = _data("topics.json")
    per = {day: d["tper"] for day, d in today.view(src)["days"].items()}
    colours = {t["name"]: t.get("colour") for t in memory_build.load_types()["areas"]}
    out = []
    for tid, t in (tp.get("topics") or {}).items():
        days = {day: p[tid] for day, p in sorted(per.items()) if tid in p}
        out.append({"id": tid, "name": t.get("name") or tid, "area": t.get("area") or "Unsorted", "about": t.get("about", ""),
                    "colour": colours.get(t.get("area")) or "#9AA1AD", "first_seen": t.get("first_seen", ""),
                    "last_seen": t.get("last_seen", ""), "days": days, "minutes": sum(days.values())})
    out.sort(key=lambda t: (t["last_seen"], t["minutes"]), reverse=True)
    return {"topics": out, "untagged": {day: p[""] for day, p in sorted(per.items()) if p.get("")}}


class _Blocks:
    """Blocks of any day, read once each: by their first capture, by a capture inside them, or by a time of day."""
    def __init__(self):
        self.days = {}

    def of(self, day):
        import review
        if day not in self.days:
            try:
                self.days[day] = [b for b in review.read_blocks(dt.date.fromisoformat(day)) if b.get("first")]
            except (OSError, ValueError):
                self.days[day] = []
        return self.days[day]

    def row(self, day, b):
        import review
        return {"day": day, "first": b["first"], "start": b["start"], "end": b["end"], "title": b["title"] or b["explainer"],
                "minutes": round(review.block_minutes(b))}

    def holding(self, days, n):
        """The block with capture n in it (blocks are re-made, so its first capture may have moved)."""
        hits = [(b["last"] - b["first"], day, b) for day in days for b in self.of(day) if b["last"] and b["first"] <= n <= b["last"]]
        return self.row(*min(hits, key=lambda h: h[0])[1:]) if hits else None

    def at(self, day, hhmm, about):
        """The block at a time. Blocks can overlap: then the one sharing most words with what is said of it."""
        hits = [b for b in self.of(day) if b["start"] <= hhmm <= b["end"]]
        if not hits:
            return None
        said = _words(about)
        return self.row(day, max(hits, key=lambda b: (len(said & _words(" ".join((b["title"], b["explainer"], b["where"], b["objects"])))),
                                                      b["start"] == hhmm, b["start"])))


def _words(text):
    return set(re.findall(r"[a-z0-9£$]{4,}", text.lower()))


def topic_blocks(tid):
    """One topic's blocks on every day, oldest first."""
    B, out = _Blocks(), []
    for day, d in sorted((_data("topics.json").get("days") or {}).items()):
        firsts = {k for k, v in (d.get("assigned") or {}).items() if v == tid}
        if firsts:
            out += [B.row(day, b) for b in B.of(day) if str(b["first"]) in firsts]
    return out


def summary(day):
    """The day summary (review.day_digest) as saved: headline, a few bullets per part of the day, and when."""
    import review
    f = review.digest_path(dt.date.fromisoformat(day))
    try:
        d = json.loads(f.read_text())
    except (OSError, ValueError):
        return {}
    at = d.get("updated") or f.stat().st_mtime
    return dict(d, updated=dt.datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M"))


_MON = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
_WHEN = re.compile(r"\b(\d{1,2}) (" + "|".join(_MON) + r")\b|\b([01]?\d|2[0-3]):([0-5]\d)\b")


def _cited(title, text, days, B):
    """The blocks a goal or pattern points to: by capture ("b105556"), or by a time it gives after a date
    ("6 Dec 09:14"). -> rows, oldest first"""
    rows = {}
    for n in re.findall(r"\bb(\d{3,})\b", text):
        r = B.holding(days, int(n))
        if r:
            rows[(r["day"], r["first"])] = r
    for line in text.splitlines():
        day = None
        for m in _WHEN.finditer(line):
            if m.group(1):
                day = next((d for d in days if (int(d[5:7]), int(d[8:])) == (_MON[m.group(2)], int(m.group(1)))), None)
            elif day:
                near = line[max(0, m.start() - 160):m.end() + 160]          # what is said around the time
                r = B.at(day, f"{int(m.group(3)):02d}:{m.group(4)}", title + " " + near)
                if r:
                    rows[(r["day"], r["first"])] = r
    return sorted(rows.values(), key=lambda r: (r["day"], r["start"]))


# What each kind of AI call takes on average (tokens in, tokens out, dollars), until enough real ones are in the spend
# log: worked out on 22 Dec 2026 from the logged costs, the real prompts' sizes and four full Discover test runs.
CALLS = {"steps": (26000, 6300, 0.0057), "audio": (1300, 1000, 0.0006), "split": (4400, 600, 0.0133),
         "describe": (7000, 3800, 0.0025), "sort": (33000, 5100, 0.0058),
         "topics": (7000, 1000, 0.0013), "summary": (10000, 750, 0.0011),
         "pick": (366000, 48000, 1.21), "time": (5500, 700, 0.018)}
CALLS_MIN, CALLS_LAST = 5, 200
# The quick look's runs (mac/quick.py), only while its trial is on: (tokens in, out, dollars) a run, and runs a week.
# Worked out on 24-26 Dec 2026 from replays and real runs.
TRIAL = {"look": ((6500, 200, 0.0008), 370), "check": ((19000, 420, 0.038), 45), "daily": ((42000, 1600, 0.104), 14)}
# With a trial on, blocks are made every 10 minutes while you work, not every hour: more calls, smaller ones. From the
# 352 ten-minute stretches with work in them, 18-24 Dec 2026.
WEEK_TRIAL = {"split": (390, 218), "describe": (390, 190)}
# Calls from before this are left out: until 22 Dec 2026 steps were split every 15 minutes, in smaller, cheaper calls
CALLS_SINCE = {"split": 1797952439, "describe": 1797952439}
# How many calls of each kind a week takes, until a whole week of them is in the log: (calls, what they come to in
# average ones). From 17-21 Dec 2026 (564 steps a day, in hourly
# updates split 40 steps at a time: about 20 calls a day). Pick: tests of 22 Dec over a week's blocks.
CALLS_WEEK = {"steps": (250, 250), "audio": (680, 680), "split": (143, 143), "describe": (143, 143), "sort": (84, 84), "topics": (390, 390), "summary": (84, 84),
              "pick": (2, 2), "time": (36, 36)}


def _last_week(rows, now):
    """(calls, dollars) of the seven whole days before today, from [(ts, dollars)]; None if they don't go back that far."""
    end = dt.datetime.combine(now.date(), dt.time())
    a, z = (end - dt.timedelta(days=7)).timestamp(), end.timestamp()
    if not rows or min(t for t, _ in rows) > a:
        return None
    w = [c for t, c in rows if a <= t < z]
    return len(w), sum(w)


def calls(now=None):
    """{kind of call: {"in", "out", "cost", "n", "week", "week_calls", "week_real"}}: the average of its last CALLS_LAST
    calls in the spend log ("n" of them). Fewer than CALLS_MIN: the estimate above, with n 0. Step notes keep their
    tokens in the steps table too. "week": dollars over the last seven whole days, where every one of them is on record
    ("week_real"; step notes and audio notes from their own tables); else the usual number of calls times the average."""
    got, dated = {k: [] for k in CALLS}, {k: [] for k in CALLS}
    try:
        for ln in (DATA_DIR / "spend.jsonl").read_text().splitlines():
            if '"call"' not in ln:
                continue
            try:
                x = json.loads(ln)
                if x.get("stage") != "test" and x["call"] in got and x["ts"] >= CALLS_SINCE.get(x["call"], 0):
                    got[x["call"]].append((x["in"], x["out"], x["cost"]))
                    dated[x["call"]].append((x["ts"], x["cost"]))
            except (ValueError, KeyError):
                pass
    except OSError:
        pass
    con = sqlite3.connect(f"file:{DATA_DIR / 'events.db'}?mode=ro", uri=True)
    try:
        got["steps"] = con.execute("select input_tokens, output_tokens, cost_usd from steps where cost_usd > 0 "
                                   "order by id desc limit ?", (CALLS_LAST,)).fetchall()[::-1]
        dated["steps"] = con.execute("select ts, cost_usd from steps where cost_usd > 0 and ts > 0").fetchall()
        dated["audio"] = con.execute("select created, cost_usd from audio_steps where cost_usd > 0 and created > 0").fetchall()
    except sqlite3.Error:
        pass
    finally:
        con.close()
    on = bool(trial(now))
    out, week = {}, dict(CALLS_WEEK, **(WEEK_TRIAL if on else {}))
    for k, est in CALLS.items():
        if k in (("sort",) if on else ("topics", "summary")):       # with a trial on, topics and the summary are calls of their own
            continue
        rows = got[k][-CALLS_LAST:]
        n = len(rows) if len(rows) >= CALLS_MIN else 0
        a = [sum(r[i] for r in rows) / n for i in range(3)] if n else est
        out[k] = {"in": round(a[0]), "out": round(a[1]), "cost": round(a[2], 5), "n": n}
        w = _last_week(dated[k], now or dt.datetime.now())
        out[k].update(zip(("week_calls", "week", "week_real"),
                          (w[0], round(w[1], 4), True) if w else (week[k][0], round(week[k][1] * a[2], 4), False)))
    return out


def trial(now=None):
    """{} with no trial of the quick look on; else its last day, and its kinds of call in the shape of calls()."""
    now = now or dt.datetime.now()
    try:
        st = json.loads((DATA_DIR / "quick" / "state.json").read_text())
        until = dt.datetime.fromtimestamp(st["until"])
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if until <= now:
        return {}
    got = {k: [] for k in TRIAL}
    try:
        for ln in (DATA_DIR / "quick" / "runs.jsonl").read_text().splitlines():
            x = json.loads(ln)
            if x.get("kind") in got:
                got[x["kind"]].append((x["ts"], x["in"], x["out"], x["cost"], x.get("calls") or 1))
    except (OSError, ValueError, KeyError):
        pass
    out = {"trial": {"until": until.date().isoformat()}}
    for k, (est, week) in TRIAL.items():
        calls = sum(r[4] for r in got[k])
        real = calls >= CALLS_MIN
        a = [sum(r[i] for r in got[k]) / calls for i in (1, 2, 3)] if real else est
        out[k] = {"in": round(a[0]), "out": round(a[1]), "cost": round(a[2], 5), "n": calls if real else 0}
        w = _last_week([(r[0], r[3]) for r in got[k]], now)
        out[k].update(zip(("week_calls", "week", "week_real"),
                          (w[0], round(w[1], 4), True) if w else (week, round(week * a[2], 4), False)))
    return out


def call_example(kind):
    """The last real call of a kind: its instructions, what it was sent and what it answered (spend.keep_example)."""
    try:
        return json.loads((DATA_DIR / "call_examples" / f"{kind}.json").read_text()) if kind in CALLS or kind in TRIAL else {}
    except (OSError, ValueError):
        return {}


def goals():
    """What Discover read out of the blocks before picking agents (agent_ideas_weeks.json): its goals, its patterns across
    days and what it left out, each with the blocks it points to. One list since 22 Dec 2026, written in the same call as
    the agents; before that, one per week."""
    w, B, weeks = _data("agent_ideas_weeks.json"), _Blocks(), []
    tag_days = w.get("tag_days") or {}
    for part in w.get("parts") or []:
        m = re.search(r"=== WEEK (\d+): (\S+) to (\S+) ===", part)
        if not m:
            continue
        a, z = dt.date.fromisoformat(m.group(2)), dt.date.fromisoformat(m.group(3))
        days = [str(a + dt.timedelta(days=i)) for i in range((z - a).days + 1)]
        secs = re.split(r"^# PART \d+\. .*$", part, flags=re.M)[1:] + ["", "", ""]
        items = []
        for kind, sec, rx in (("goal", secs[0], r"^## \[(W\d+ #\d+)\] *(.*)$"), ("pattern", secs[1], r"^\[(W\d+ P\d+)\] *(?:\*\*Pattern:\*\*)? *(.*)$")):
            hits = list(re.finditer(rx, sec, re.M))
            for i, h in enumerate(hits):
                text = sec[h.end():hits[i + 1].start() if i + 1 < len(hits) else len(sec)].strip()
                items.append({"tag": h.group(1), "kind": kind, "title": h.group(2).strip(), "text": text,
                              "days": tag_days.get(h.group(1)) or [], "blocks": _cited(h.group(2), text, days, B)})
        weeks.append({"n": int(m.group(1)), "from": m.group(2), "to": m.group(3), "items": items,
                      "left_out": [x.strip() for x in re.findall(r"^- \*\*Left out:\*\* *(.*)$", secs[2], re.M)]})
    return {"weeks": weeks, "cost": w.get("cost")}


def agents():
    """The suggested agents of the last Discover run (agent_ideas.json), as saved, each with the goals and patterns it
    was picked from ("tags"); and the goals it suggests no agent for, with why."""
    d = _data("agent_ideas.json")
    out = [dict(a, tags=list(dict.fromkeys(t for c in a.get("covers") or [] for t in c.get("tags") or []))) for a in d.get("agents") or []]
    return dict({k: d.get(k) for k in ("found", "model", "days", "n_days", "cost", "no_agent", "other_patterns")}, agents=out)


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
