"""What was heard: raw facts, and what's concluded from them, kept apart.

RAW (events table, written once by audio.py, never changed):
  speech        one line: ts, ts_end, app (the session's app), trigger (session id), detail (the text),
                track (mic = your microphone, app = what the app played). Echoes are kept too.
  audio_start / audio_end   a session: folder, devices (mic / sound used), bundle; at the end its files
  audio_context what the recorder saw while sound played (tabs marked playing, front window): audio_context.py

INFERENCE (re-runnable; `python heard.py --rebuild <date>` throws a day's away and works it out again):
  speech_inferred   per line: who (you / them / audio / unknown), title / url (the tab or window it came
                    from), how (how that was decided), echo (your mic only picking up the speakers)
  session_inferred  per session: kind (call / dictation / recording / playback / sound), kind_reason

READ through the view `heard`: the raw line joined with its conclusions, echoes left out, under the column
names the rest of the app always used (target = who, title, url, how, title_norm). A line shows up there
once it's been interpreted (a mic line waits until the app's own lines around it are in, for the echo check).

    python heard.py --rebuild 2026-12-01     work out that day's conclusions again from the raw lines
    python heard.py --migrate                one-off: move conclusions out of older raw lines (keeps them)
"""
import json
import sys
import time

from titles import norm_title

VERSION = "1"
_kind_cache = {}   # session -> ((lines, finished), kind, reason): classify again only when new lines came in


def ensure(con):
    from describe import ensure_columns
    ensure_columns(con)
    con.execute("""create table if not exists speech_inferred (event_id integer primary key, who text, title text,
                   url text, how text, title_norm text, echo int default 0, version text, updated real)""")
    con.execute("""create table if not exists session_inferred (session text primary key, kind text, kind_reason text,
                   version text, updated real)""")
    con.execute("""create view if not exists heard as
                   select e.id, e.ts, e.ts_end, 'speech' as kind, e.app, e.trigger, e.detail, e.track,
                          i.who as target, i.title, i.url, i.how, i.title_norm, i.echo
                   from events e join speech_inferred i on i.event_id = e.id
                   where e.kind = 'speech' and coalesce(i.echo, 0) = 0""")
    con.commit()


def session_kind(con, sid):
    """(kind, reason) concluded for a session, or ("", "")."""
    r = con.execute("select kind, kind_reason from session_inferred where session=?", (sid,)).fetchone()
    return (r[0] or "", r[1] or "") if r else ("", "")


SESSION_MAX_S = 12 * 3600   # a session that started longer ago than this, with no end logged, didn't play at a


def _sessions_around(con, a, b):
    """Sessions that played between a and b: [(session id, start, end or None)]. One query on the kind indexes:
    only sessions that started before b (and at most SESSION_MAX_S before a) and hadn't ended by a. It used to
    look up the end of every session ever recorded, one full read of the table each."""
    return [(sid, s, e) for sid, s, e in con.execute(
        "select s.trigger, s.ts, (select e.ts from events e where e.kind='audio_end' and e.trigger=s.trigger) as te "
        "from events s where s.kind='audio_start' and s.trigger is not null and s.ts <= ? and s.ts >= ? "
        "and (te is null or te >= ?)", (b, a - SESSION_MAX_S, a))]


def interpret(con, sessions, rebuild=False, finished=(), log=lambda *a: None):
    """Work out the conclusions for these sessions' lines (only lines without any yet, unless rebuild or the
    session's kind changed). finished: sessions whose text is complete (their kind is final). -> lines done."""
    import audio
    import audio_kind
    ensure(con)
    done = 0
    writes = []   # (sql, values), written together at the end: no write lock is held while it reads
    for sid in sessions:
        raw = con.execute("select id, ts, ts_end, app, detail, track from events where kind='speech' and trigger=? "
                          "order by ts, id", (sid,)).fetchall()
        if not raw:
            continue
        app = raw[0][3] or ""
        key = (len(raw), sid in finished)
        if rebuild or _kind_cache.get(sid, (None,))[0] != key:
            kind, why = audio_kind.classify(con, sid, app, [{"ts": r[1], "who": "you" if r[5] == "mic" else "other",
                                                             "text": r[4] or ""} for r in raw])
            _kind_cache[sid] = (key, kind, why)
        _, kind, why = _kind_cache[sid]
        old = session_kind(con, sid)[0]
        writes.append(("insert or replace into session_inferred (session, kind, kind_reason, version, updated) "
                       "values (?,?,?,?,?)", (sid, kind, why, VERSION, time.time())))
        have = set() if (rebuild or old != kind) else {i for (i,) in con.execute(
            "select event_id from speech_inferred where event_id in (select id from events where kind='speech' and trigger=?)", (sid,))}
        todo = [r for r in raw if r[0] not in have]
        if not todo:
            continue
        start = con.execute("select ts from events where kind='audio_start' and trigger=?", (sid,)).fetchone()
        samples = audio.context_samples(con, sid)
        starts = audio.sound_starts(con, app, samples, start[0] if start else raw[0][1])
        for rid, ts, ts_end, _, text, track in todo:
            a, b = ts, float(ts_end) if ts_end else ts + 3
            echo = 0
            if track == "mic":
                # echo check: needs what every app played around it; until then the line waits (no conclusion)
                around = _sessions_around(con, a - audio.ECHO_WINDOW_S, b + audio.ECHO_WINDOW_S)
                if any(_played_until(sid2) < b + audio.ECHO_WINDOW_S for sid2, _, _ in around):
                    continue
                played = [(t, float(te) if te else t + 3, audio.words(x)) for t, te, x in con.execute(
                    "select ts, ts_end, detail from events where kind='speech' and track='app' and ts >= ? and ts <= ?",
                    (a - 60, b + audio.ECHO_WINDOW_S))]
                echo = 1 if audio.is_echo(a, b, text or "", played) else 0
            title, url, who, how = audio.attribute(a, track == "mic", kind, samples, end=b, starts=starts)
            title = audio.capture_title(con, app, title, a) if title else ""
            writes.append(("insert or replace into speech_inferred (event_id, who, title, url, how, title_norm, echo, "
                           "version, updated) values (?,?,?,?,?,?,?,?,?)",
                           (rid, who, title, url, how, norm_title(title), echo, VERSION, time.time())))
            done += 1
    con.commit()   # end any read before writing
    for sql, vals in writes:
        con.execute(sql, vals)
    con.commit()
    return done


def _played_until(sid):
    """Up to when the text of what this session's app played is in (see audio.played_until)."""
    import audio
    m = audio.read_meta(audio.AUDIO_DIR / sid / "meta.json")
    if not m or not m.get("started_ts"):
        return float("inf")
    return audio.played_until(m, audio.AUDIO_DIR / sid)


def rebuild_day(con, day, log=print):
    """Throw away a day's conclusions and work them out again from the raw lines."""
    import datetime as dt
    ensure(con)
    t0 = dt.datetime.combine(day, dt.time()).timestamp()
    sids = [s for (s,) in con.execute("select distinct trigger from events where kind='speech' and ts >= ? and ts < ? "
                                      "and trigger is not null", (t0, t0 + 86400))]
    con.execute("delete from speech_inferred where event_id in (select id from events where kind='speech' and ts >= ? and ts < ?)",
                (t0, t0 + 86400))
    for s in sids:
        con.execute("delete from session_inferred where session=?", (s,))
        _kind_cache.pop(s, None)
    finished = {s for s in sids if con.execute("select 1 from events where kind='audio_end' and trigger=?", (s,)).fetchone()}
    n = interpret(con, sids, rebuild=True, finished=finished)
    log(f"heard · {day}: {n} lines in {len(sids)} sessions interpreted")
    return n


def migrate(con, log=print):
    """One-off: older speech rows held conclusions (who, title, url, how) on the raw line and kept the session in
    url as audio/<id>. Move the conclusions to speech_inferred / session_inferred and leave the raw line as facts:
    track (mic if it was "you", else app), trigger (the session). Idempotent."""
    ensure(con)
    rows = con.execute("select id, target, title, url, how, title_norm, trigger from events where kind='speech' "
                       "and track is null").fetchall()
    for rid, who, title, url, how, tnorm, trig in rows:
        sid = trig or ((url or "")[6:] if (url or "").startswith("audio/") else None)
        con.execute("insert or ignore into speech_inferred (event_id, who, title, url, how, title_norm, echo, version, updated) "
                    "values (?,?,?,?,?,?,0,'migrated',?)", (rid, who, title, "" if (url or "").startswith("audio/") else url,
                                                         how, tnorm, time.time()))
        con.execute("update events set track=?, trigger=?, target=null, title=null, url=null, how=null, title_norm=null "
                    "where id=?", ("mic" if who == "you" else "app", sid, rid))
    con.execute("update events set trigger = substr(url, 7) where kind in ('audio_start', 'audio_end') "
                "and coalesce(trigger, '') = '' and url like 'audio/%'")   # older rows: the session id was in url
    for trig, url, detail in con.execute("select trigger, url, detail from events where kind='audio_start'").fetchall():
        sid = trig or (url or "").removeprefix("audio/")
        d = json.loads(detail or "{}")
        if sid and d.get("kind"):
            con.execute("insert or ignore into session_inferred (session, kind, kind_reason, version, updated) values (?,?,?,?,?)",
                        (sid, d["kind"], d.get("kind_reason", ""), "migrated", time.time()))
    con.commit()
    log(f"heard · migrated {len(rows)} line(s)")
    return len(rows)


if __name__ == "__main__":
    import datetime as dt
    import sqlite3
    from describe import DB_PATH
    con = sqlite3.connect(DB_PATH, timeout=30)
    if "--migrate" in sys.argv:
        migrate(con)
    if "--rebuild" in sys.argv:
        rebuild_day(con, dt.date.fromisoformat(sys.argv[sys.argv.index("--rebuild") + 1]))
