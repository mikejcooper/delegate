"""Audio steps: what was said, topic by topic, for each call / video / recording (audio.py's speech
lines), and whether each part was part of what was being done on screen (audio_pairing.py).

Stored in the audio_steps table, one row per topic stretch:
  session, app, title, kind, first_ts, last_ts, first_id, last_id (its speech lines), topic, note
  (what was said: names, numbers, decisions), people, pair (with / alongside / only), evidence
They are the audio's table of contents: audio.md lists them per day, `search.py --transcript` uses them
as headings, blocks link to them (review.py), and block-making reads them (with = part of the work).

Every call / video / dictation / recording goes to Haiku, every MIN_LIVE_S of new speech while it lasts
(redoing its open topic) and once more when it ends. Whether background audio was part of the work
("maybe" lines) is decided there.

    python audio_steps.py [YYYY-MM-DD]     write the missing audio steps (default today), print them
"""
import datetime as dt
import json
import re
import sqlite3
import time

import audio_pairing

MODEL = "haiku"
CHUNK_S = 15 * 60      # most speech per model call
SETTLE_S = 90          # wait until lines are this old (your mic lines can wait ~1 min for the echo check)
MIN_LIVE_S = 2 * 60    # while a session is still going, write its steps every this much new speech...
REOPEN_MAX_S = 10 * 60 # ...re-doing its last topic with the new lines (it may simply carry on), unless that
                       # topic is already this long (then it's closed, and new lines start after it)

PROMPT = """You turn the transcript of one call, video or recording into a short table of contents, \
topic by topic, and say for each part whether it was part of what the person was doing on their screen.

Input: the source (app, title, kind), then lines "#id HH:MM:SS who [pairing] text". who: you = the person \
(their microphone), them = others on a call, audio = a video or other sound. [pairing] was worked out \
from the screen: with = part of the screen work (its window was in front, they were taking part, or \
dictating); only = nothing on screen; maybe = playing in the background while something else was in \
front. "screen HH:MM:" lines say what was in front then and what it showed (the start of its text).

Write one line per stretch with one topic (usually 1-15 minutes; start a new one when the topic changes \
or the pairing changes):
HH:MM:SS–HH:MM:SS | topic | note | people | pairing | evidence | #first-#last
- topic: 2-6 words, e.g. "Q4 growth targets", "Login bug: session cookie".
- note: what was SAID, 1-2 sentences: names, numbers, decisions, requests, exactly as said. Only the \
audio: what was on screen goes in evidence, not here. For \
alongside stretches of a video, a few words only.
- people: names of people that were said or shown (not teams, tools or companies; not the person \
themselves), "; "-separated, "-" if none.
- pairing: with or only, copied from the lines. For maybe lines decide: "with" only if what they did on \
screen was about what was being said (they looked up, wrote or showed what was being discussed); otherwise \
"alongside" (the usual case: a video or a call playing while they worked on something else). The same \
subject by chance is not enough, nor a tool that is showing this transcript.
- evidence: for maybe lines, one short quote of the line and the screen that decided it; else "-".
- #first-#last: the first and last line ids it covers. Every line in exactly one stretch, in order.
No preamble, no header."""


def ensure_table(con):
    con.execute("""create table if not exists audio_steps (id integer primary key, session text, app text,
                   title text, kind text, first_ts real, last_ts real, first_id int, last_id int, topic text,
                   note text, people text, pair text, evidence text, cost_usd real, created real)""")
    con.commit()


def clean_title(t):
    return re.sub(r"\s*[\U0001F507-\U0001F50A]", "", re.sub(r"^\(\d+\)\s*", "", t or "")).strip()


def _hm(ts, secs=True):
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S" if secs else "%H:%M")


def _sessions(con, t0, t1):
    """Sessions with speech in [t0, t1): (session, app, kind, ended)."""
    out = []
    for sid, app in con.execute("select trigger, max(app) from heard where ts >= ? and ts < ? "
                                "group by trigger order by min(ts)", (t0, t1)):
        import heard
        kind = heard.session_kind(con, sid)[0]
        ended = con.execute("select 1 from events where kind='audio_end' and trigger=?", (sid,)).fetchone() is not None
        out.append((sid, app, kind, ended))
    return out


def _screen_lines(con, a, b):
    """What was in front, once a minute and on each change, between a and b."""
    from bundle import acted_window, row_windows
    out, last, last_text = [], None, ""
    con.row_factory = sqlite3.Row
    for r in con.execute("select * from events where kind='capture' and ts >= ? and ts <= ? order by ts", (a - 60, b)):
        key = (r["app"], clean_title(r["title"]))
        try:
            w = acted_window(r, row_windows(r)) or {}
        except Exception:
            w = {}
        text = " ".join((w.get("text") or "").split())
        if key != last or text[:200] != last_text[:200]:
            out.append((r["ts"], f"screen {_hm(r['ts'], False)}: {r['app']} · {clean_title(r['title'])[:80]}"
                        + (f" — shows: {text[:240]}" if text else "")))
            last, last_text = key, text
    return out


def _ask(text):
    from workflows import claude
    return claude(MODEL, PROMPT, text, call="audio")


def _parse(text, ids):
    rows = []
    for l in text.splitlines():
        parts = [p.strip() for p in l.split("|")]
        if len(parts) < 7:
            continue
        nums = [int(x) for x in re.findall(r"\d+", parts[6])]
        if not nums:
            continue
        a, b = min(nums), max(nums)
        if a not in ids or b not in ids:
            continue
        pair = parts[4].lower() if parts[4].lower() in ("with", "alongside", "only") else "alongside"
        rows.append({"topic": parts[1], "note": parts[2], "people": "" if parts[3] == "-" else parts[3],
                     "pair": pair, "evidence": "" if parts[5] == "-" else parts[5], "first_id": a, "last_id": b})
    return rows


def update(con, day=None, log=print, now=None):
    """Write audio steps for speech not yet covered. -> number of steps written. One process at a time
    (the live update and a manual rebuild would both write the same topics): if another holds the lock,
    returns 0 and leaves it to that one."""
    import fcntl
    from describe import DATA_DIR
    lock = open(DATA_DIR / "audio_steps.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return 0
    try:
        return _update(con, day, log, now)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def _update(con, day=None, log=print, now=None):
    ensure_table(con)
    now = now or time.time()
    day = day or dt.date.today()
    t0 = dt.datetime.combine(day, dt.time()).timestamp()
    written = 0
    for sid, app, kind, ended in _sessions(con, t0, t0 + 86400):
        done_to = con.execute("select max(last_ts) from audio_steps where session=?", (sid,)).fetchone()[0] or 0
        lines = [dict(zip(("id", "ts", "trigger", "target", "app", "title", "detail"), r)) for r in con.execute(
            "select id, ts, trigger, target, app, title, detail from heard where trigger=? and ts > ? "
            "order by ts, id", (sid, done_to))]
        if not lines:
            continue
        if not ended:   # still going: only settled lines, every MIN_LIVE_S of new speech
            lines = [l for l in lines if l["ts"] <= now - SETTLE_S]
            if not lines or (lines[-1]["ts"] - lines[0]["ts"] < MIN_LIVE_S and now - lines[0]["ts"] < MIN_LIVE_S + SETTLE_S):
                continue
        # the last topic so far may carry on into these lines: write it again together with them
        last = con.execute("select id, first_ts, last_ts from audio_steps where session=? order by last_ts desc limit 1",
                           (sid,)).fetchone()
        if last and last[2] - last[1] < REOPEN_MAX_S and lines[0]["ts"] - last[2] < MIN_LIVE_S + SETTLE_S:
            upto = lines[-1]["ts"]
            con.execute("delete from audio_steps where id=?", (last[0],))
            lines = [dict(zip(("id", "ts", "trigger", "target", "app", "title", "detail"), r)) for r in con.execute(
                "select id, ts, trigger, target, app, title, detail from heard where trigger=? "
                "and ts >= ? and ts <= ? order by ts, id", (sid, last[1], upto))]
        pairs = audio_pairing.pair_lines(con, lines)
        for l, (pr, why) in zip(lines, pairs):
            l["pair"], l["why"] = pr, why
        k = kind or audio_pairing.Pairing(con, lines[0]["ts"], lines[0]["ts"]).kind_of(sid, lines[0]["target"])
        if k == "sound":
            continue   # no speech: nothing to sum up
        from titles import same_title
        while lines:
            chunk = [l for l in lines if l["ts"] < lines[0]["ts"] + CHUNK_S]
            lines = lines[len(chunk):]
            # one source at a time: a browser session can play several videos one after another
            runs = []
            for l in chunk:
                if runs and (not l["title"] or not runs[-1][0]["title"] or same_title(l["title"], runs[-1][-1]["title"] or runs[-1][0]["title"])):
                    runs[-1].append(l)
                else:
                    runs.append([l])
            for run in runs:
                written += _write(con, sid, app, k, run, log)
    return written


def _write(con, sid, app, kind, chunk, log):
    from collections import Counter
    title = clean_title(Counter(l["title"] for l in chunk if l["title"]).most_common(1)[0][0]
                        if any(l["title"] for l in chunk) else "") or app
    base = dict(session=sid, app=app, title=title, kind=kind)
    if kind == "playback" and all(l["pair"] == "alongside" for l in chunk):
        rows, cost = [{"topic": title[:80], "note": f"played in the background ({len(chunk)} lines)", "people": "",
                       "pair": "alongside", "evidence": "", "first_id": chunk[0]["id"], "last_id": chunk[-1]["id"]}], 0.0
    else:
        screen = _screen_lines(con, chunk[0]["ts"], chunk[-1]["ts"])
        items = [(l["ts"], f"#{l['id']} {_hm(l['ts'])} {l['target'] or 'audio'} [{l['pair']}"
                  + (f": {l['why'].split(': ', 1)[-1]}" if l["pair"] == "maybe" else "") + f"] {l['detail']}") for l in chunk]
        body = "\n".join(t for _, t in sorted(items + screen))
        text, _, _, cost = _ask(f"Source: {app} · {title} ({kind})\n\n{body}")
        rows = _parse(text, {l["id"] for l in chunk})
        if not rows:
            log(f"audio steps · {sid}: no usable reply, will retry")
            return 0
    ts_of = {l["id"]: l["ts"] for l in chunk}
    pos = {l["id"]: i for i, l in enumerate(chunk)}
    # every line in exactly one stretch: each stretch runs to the line before the next one starts
    rows.sort(key=lambda r: pos[r["first_id"]])
    for n, r in enumerate(rows):
        a = pos[r["first_id"]] if n else 0
        b = pos[rows[n + 1]["first_id"]] - 1 if n + 1 < len(rows) else len(chunk) - 1
        r["first_id"], r["last_id"] = chunk[a]["id"], chunk[max(a, b)]["id"]
        con.execute("insert into audio_steps (session, app, title, kind, first_ts, last_ts, first_id, last_id, topic, "
                    "note, people, pair, evidence, cost_usd, created) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, app, title, kind, ts_of[r["first_id"]], ts_of[r["last_id"]], r["first_id"], r["last_id"],
                     r["topic"], r["note"], r["people"], r["pair"], r["evidence"], cost if n == 0 else 0.0, time.time()))
    con.commit()
    log(f"audio steps · {app} · {title[:40]}: {len(rows)} topic(s) · ${cost:.4f}")
    return len(rows)


def covered_until(con, since):
    """Time up to which every spoken line since `since` is in an audio step (inf when all are): screen
    batches wait for it, so blocks are made with the audio of their time."""
    ensure_table(con)
    first = None
    for sid, in con.execute("select distinct trigger from heard where ts >= ?", (since,)):
        done_to = con.execute("select max(last_ts) from audio_steps where session=?", (sid,)).fetchone()[0] or 0
        t = con.execute("select min(ts) from heard where trigger=? and ts > ?", (sid, max(done_to, since))).fetchone()[0]
        if t is not None:
            first = t if first is None else min(first, t)
    return first if first is not None else float("inf")


def day_steps(con, day):
    """The day's audio steps, oldest first, as dicts."""
    ensure_table(con)
    t0 = dt.datetime.combine(day, dt.time()).timestamp()
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute("select * from audio_steps where first_ts >= ? and first_ts < ? order by first_ts",
                                         (t0, t0 + 86400))]


if __name__ == "__main__":
    import sys
    from describe import DB_PATH
    d = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today()
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    update(con, d)
    for s in day_steps(con, d):
        print(f"{_hm(s['first_ts'])}–{_hm(s['last_ts'])[3:]} {s['pair']:9} {s['app']} · {s['title'][:40]} | {s['topic']} | {s['note'][:100]}")
