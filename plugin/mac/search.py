"""Search over everything recorded: the text that was on screen, what was said and heard, and the steps.

Replaces the seen/ and captures/ file copies: the raw text stays in events.db, and this keeps a full-text index of
it (SQLite FTS5) in data/search.db, updated after every memory update.

  screen lines   each line of on-screen text once per day per window, with the captures it was on
  steps          every step: time · where · action · content · objects · captures

    python search.py "invoice XYZ"                 both kinds, newest days first
    python search.py "inv_2211" --screen           on-screen text only
    python search.py "connection request" --steps  steps only
    python search.py "schedule b" --app Excel --days 30 --limit 40
    python search.py --capture 11975               the full text of one screen
    python search.py "signups" --audio             what was heard only: 🎙 steps (topics of calls / videos) and spoken lines
    python search.py --transcript 2026-12-01 10:00 the call / video playing then: contents, then every line
                     [--contents] [--from 10:15 --to 10:25]   only its table of contents / one stretch
    python search.py --speech 24433-24459          those spoken lines, in order
    python search.py --update                      bring the index up to date (runs automatically)
"""
import datetime as dt
import re
import sqlite3
import sys
import time

import bundle
import memory_build as M
from describe import DATA_DIR, DB_PATH

SEARCH_DB = DATA_DIR / "search.db"
MIN_LINE = 3


def _db():
    con = sqlite3.connect(SEARCH_DB, timeout=60)
    con.row_factory = sqlite3.Row
    con.executescript("""
    create table if not exists meta (k text primary key, v text);
    create table if not exists lines (id integer primary key, day text, app text, title text, line text,
        first_id int, last_id int, n int, unique(day, app, title, line));
    create virtual table if not exists lines_fts using fts5(line, app, title, content='lines', content_rowid='id');
    create trigger if not exists lines_ai after insert on lines begin
        insert into lines_fts(rowid, line, app, title) values (new.id, new.line, new.app, new.title); end;
    create table if not exists steps (id integer primary key, day text, time text, place text, action text,
        content text, objects text, captures text, first_id int);
    create virtual table if not exists steps_fts using fts5(action, content, objects, place, content='steps', content_rowid='id');
    create trigger if not exists steps_ai after insert on steps begin
        insert into steps_fts(rowid, action, content, objects, place) values (new.id, new.action, new.content, new.objects, new.place); end;
    create trigger if not exists steps_ad after delete on steps begin
        insert into steps_fts(steps_fts, rowid, action, content, objects, place) values ('delete', old.id, old.action, old.content, old.objects, old.place); end;
    """)
    return con


def _meta(con, k, default=""):
    r = con.execute("select v from meta where k=?", (k,)).fetchone()
    return r[0] if r else default


def _set(con, k, v):
    con.execute("insert or replace into meta (k, v) values (?, ?)", (k, str(v)))


# ---------------------------------------------------------------- keeping it up to date
def update(log=print, batch=400):
    """Index captures not indexed yet, and the steps of days whose steps.tsv changed."""
    con, raw = _db(), sqlite3.connect(DB_PATH, timeout=60)
    raw.row_factory = sqlite3.Row
    last = int(_meta(con, "last_capture", "0") or 0)
    t0, n_caps = time.time(), 0
    while True:
        rows = raw.execute("select * from events where kind='capture' and id > ? and layout is not null order by id limit ?",
                           (last, batch)).fetchall()
        if not rows:
            break
        for r in rows:
            day = dt.datetime.fromtimestamp(r["ts"]).date().isoformat()
            try:
                wins = bundle.row_windows(r)
            except Exception:
                wins = []
            for w in wins:
                for raw_line in (w.get("text") or "").splitlines():
                    line = " ".join(raw_line.split())
                    if len(line) < MIN_LINE:
                        continue
                    cur = con.execute("insert or ignore into lines (day, app, title, line, first_id, last_id, n) values (?,?,?,?,?,?,1)",
                                      (day, w["app"], w.get("title") or "", line, r["id"], r["id"]))
                    if not cur.rowcount:
                        con.execute("update lines set last_id=?, n=n+1 where day=? and app=? and title=? and line=?",
                                    (r["id"], day, w["app"], w.get("title") or "", line))
            last = r["id"]
            n_caps += 1
        _set(con, "last_capture", last)
        con.commit()
    # steps: re-index any day whose steps.tsv is newer than when it was indexed
    n_days = 0
    for p in sorted(M.DAYS_DATA.glob("20*-*-*/steps.tsv")):
        day, mtime = p.parent.name, str(p.stat().st_mtime)
        if _meta(con, f"steps:{day}") == mtime:
            continue
        con.execute("delete from steps where day=?", (day,))
        for s in M.read_steps_tsv(p):
            ids = [int(x) for x in re.findall(r"\d+", s["captures"])]
            con.execute("insert into steps (day, time, place, action, content, objects, captures, first_id) values (?,?,?,?,?,?,?,?)",
                        (day, s["time"], s["where"], s["action_description"], s["content_description"], s["objects"],
                         s["captures"], min(ids) if ids else None))
        _set(con, f"steps:{day}", mtime)
        n_days += 1
    con.commit()
    if n_caps or n_days:
        log(f"search index · {n_caps} capture(s), {n_days} day(s) of steps · {time.time() - t0:.1f}s")


# ---------------------------------------------------------------- searching
def _fts(q, any_word=False):
    """User words → an FTS5 query: every word must appear (prefix match on the last one); any_word: any of them."""
    words = [w for w in re.findall(r"[\w£$€.@/-]+", q.lower()) if w.strip(".-/")]
    if not words:
        return None
    return (" OR " if any_word else " ").join(f'"{w.replace(chr(34), "")}"' + ("*" if i == len(words) - 1 or any_word else "")
                                              for i, w in enumerate(words))


def search(q, kind="both", days=None, app=None, limit=20):
    """[{kind, day, time, app, where, text, captures}] best matches, newest days first within relevance. Nothing with
    every word: the matches with any of them, best first, each marked "any_word"."""
    out = _search(_fts(q), kind, days, app, limit)
    if not out and len(re.findall(r"[\w£$€.@/-]+", q)) > 1:
        out = [dict(r, any_word=True) for r in _search(_fts(q, any_word=True), kind, days, app, limit)]
    return out


def _search(fq, kind, days, app, limit):
    con, out = _db(), []
    if not fq:
        return out
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat() if days else "0000"
    if kind in ("both", "screen"):
        rows = con.execute(
            "select l.*, bm25(lines_fts) s from lines_fts join lines l on l.id = lines_fts.rowid "
            "where lines_fts match ? and l.day >= ? and (? is null or l.app like ?) order by l.day desc, s limit ?",
            (fq, since, app, f"%{app}%" if app else None, limit)).fetchall()
        raw = sqlite3.connect(DB_PATH, timeout=60)
        when = lambda i: (lambda r: dt.datetime.fromtimestamp(r[0]).strftime("%H:%M:%S") if r else "")(
            raw.execute("select ts from events where id=?", (i,)).fetchone())
        out += [{"kind": "screen", "day": r["day"], "time": when(r["first_id"]), "app": r["app"], "where": r["title"], "text": r["line"],
                 "captures": f"{r['first_id']}-{r['last_id']}" if r["first_id"] != r["last_id"] else str(r["first_id"]),
                 "seen": r["n"]} for r in rows]
    if kind in ("both", "steps"):
        rows = con.execute(
            "select st.*, bm25(steps_fts) s from steps_fts join steps st on st.id = steps_fts.rowid "
            "where steps_fts match ? and st.day >= ? and (? is null or st.place like ?) order by st.day desc, s limit ?",
            (fq, since, app, f"%{app}%" if app else None, limit)).fetchall()
        out += [{"kind": "step", "day": r["day"], "time": r["time"], "where": r["place"], "text": r["action"],
                 "content": r["content"], "objects": r["objects"], "captures": r["captures"]} for r in rows]
    return out


def _hm(ts, secs=True):
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S" if secs else "%H:%M")


def audio_search(q, days=None, limit=20):
    """Spoken lines with every word in them (the raw layer: events.db, no copy). Topics of calls and
    videos are steps (🎙), found with the other steps."""
    words = [w for w in re.findall(r"[\w£$€.@/-]+", q.lower()) if w.strip(".-/")]
    if not words:
        return []
    raw = sqlite3.connect(DB_PATH, timeout=60)
    raw.row_factory = sqlite3.Row
    since = time.time() - days * 86400 if days else 0
    like = " and ".join(["lower(detail) like ?"] * len(words))
    out = [{"kind": "said", "day": dt.date.fromtimestamp(r["ts"]).isoformat(), "time": _hm(r["ts"]), "who": r["target"] or "",
            "where": f"{r['app']} · {r['title'] or ''}", "text": r["detail"], "id": r["id"]}
           for r in raw.execute(f"select * from heard where ts >= ? and {like} order by ts desc limit ?",
                                (since, *[f"%{w}%" for w in words], limit))]
    return out


def speech(first, last):
    """Spoken lines first..last (ids), in time order."""
    raw = sqlite3.connect(DB_PATH, timeout=60)
    raw.row_factory = sqlite3.Row
    rows = raw.execute("select * from heard where id >= ? and id <= ? order by ts", (first, last)).fetchall()
    return "\n".join(f"#{r['id']} {dt.datetime.fromtimestamp(r['ts']):%Y-%m-%d %H:%M:%S} {r['target'] or '':6} "
                     f"[{r['app']} · {r['title'] or ''}] {r['detail']}" for r in rows) or f"no spoken lines {first}-{last}"


def transcript(day, at, contents_only=False, frm=None, to=None):
    """A call / video / recording as one readable document, built from what's stored (nothing is kept
    twice): header, the blocks it touched, a table of contents (its audio steps: time, topic, lines,
    part of the work or alongside, block), then each topic's lines (L<n> time who text) with what was
    on screen whenever it changed. `at`: a time it was playing (HH:MM)."""
    import audio_steps as AS
    import review
    raw = sqlite3.connect(DB_PATH, timeout=60)
    raw.row_factory = sqlite3.Row
    d = dt.date.fromisoformat(day)
    t = dt.datetime.combine(d, dt.time.fromisoformat(at.zfill(5))).timestamp()
    sess = raw.execute("select trigger, min(ts) a, max(ts) b from heard where ts >= ? and ts < ? "
                       "group by trigger order by (case when min(ts) <= ? + 60 and max(ts) >= ? - 60 then 0 else 1 end), "
                       "abs(min(ts) - ?) limit 1", (t - 6 * 3600, t + 6 * 3600, t, t, t)).fetchone()
    if not sess:
        return f"nothing was heard around {day} {at}"
    sid = sess["trigger"]
    lines = raw.execute("select * from heard where trigger=? order by ts, id", (sid,)).fetchall()
    num = {r["id"]: n for n, r in enumerate(lines, 1)}
    AS.ensure_table(raw)
    steps = raw.execute("select * from audio_steps where session=? order by first_ts", (sid,)).fetchall()
    app, title = lines[0]["app"], AS.clean_title(next((r["title"] for r in lines if r["title"]), ""))
    you = sum(1 for r in lines if r["target"] == "you")
    blocks = [b for b in review.read_blocks(d) if b.get("audio") and f"speech #" in b["audio"]
              and any(f"#{s['first_id']}-" in b["audio"] or f"-#{s['last_id']}" in b["audio"] for s in steps)]
    blink = lambda s: next((f"{b['start']}–{b['end']} {b.get('title') or ''}" for b in review.read_blocks(d)
                            if b.get("first") and f"#{s['first_id']}" in (b.get("audio") or "")), "")
    out = [f"# {app} · {title} · {_hm(sess['a'], False)}–{_hm(sess['b'], False)} · {len(lines)} lines"
           + (f" · you spoke ({you})" if you else ""),
           "Blocks: " + (" · ".join(f"{b['start']}–{b['end']} {b.get('title') or ''} (#{b['first']}-#{b['last']})" for b in blocks) or "-")]
    if steps:
        out += ["", "## Contents", "| Time | Topic | Lines | Part of the work? | Block |", "|---|---|---|---|---|"]
        for s in steps:
            rel = {"with": "yes", "only": "yes (nothing else on screen)", "alongside": "no, heard alongside"}[s["pair"]]
            out.append(f"| {_hm(s['first_ts'], False)}–{_hm(s['last_ts'], False)} | {s['topic']}: {s['note']} | "
                       f"L{num.get(s['first_id'], '?')}–L{num.get(s['last_id'], '?')} | {rel} | {blink(s) or '-'} |")
    if contents_only:
        return "\n".join(out)
    lo = dt.datetime.combine(d, dt.time.fromisoformat(frm.zfill(5))).timestamp() if frm else 0
    hi = dt.datetime.combine(d, dt.time.fromisoformat(to.zfill(5))).timestamp() + 59 if to else float("inf")
    sections = [(s["first_ts"], s["last_ts"], f"## {_hm(s['first_ts'], False)}–{_hm(s['last_ts'], False)} · {s['topic']}") for s in steps] \
        or [(sess["a"], sess["b"], f"## {_hm(sess['a'], False)}–{_hm(sess['b'], False)}")]
    caps = raw.execute("select ts, app, title from events where kind='capture' and ts >= ? and ts <= ? order by ts",
                       (sess["a"] - 60, sess["b"])).fetchall()
    ci, last_front = 0, None
    for a, b, head in sections:
        if b < lo or a > hi:
            continue
        out += ["", head]
        for r in lines:
            if not (a <= r["ts"] <= b) or not (lo <= r["ts"] <= hi):
                continue
            cur = None
            while ci < len(caps) and caps[ci]["ts"] <= r["ts"]:   # what was in front when this was said
                cur = caps[ci]
                ci += 1
            if cur is not None and (cur["app"], AS.clean_title(cur["title"])) != last_front:
                last_front = (cur["app"], AS.clean_title(cur["title"]))
                out.append(f"      [screen {_hm(cur['ts'])}: {last_front[0]} · {last_front[1][:80]}]")
            out.append(f"L{num[r['id']]} {_hm(r['ts'])} {r['target'] or 'audio':5} {r['detail']}")
    return "\n".join(out)


def lines_between(first, last, app=None, title=None, limit=400):
    """On-screen lines whose captures overlap first..last (one window if app/title given), in first-seen order."""
    con = _db()
    return [dict(r) for r in con.execute(
        "select * from lines where first_id <= ? and last_id >= ? and (? is null or app = ?) and (? is null or title = ?) "
        "order by first_id limit ?", (last, first, app, app, title, title, limit)).fetchall()]


def actions_between(first, last):
    """What they typed (text near the cursor afterwards) and clicked, from the raw captures."""
    raw = sqlite3.connect(DB_PATH, timeout=60)
    raw.row_factory = sqlite3.Row
    out = []
    for c in raw.execute("select id, ts, app, title, trigger, target, near_text from events where kind='capture' and id between ? and ? "
                         "order by id", (first, last)):
        t = dt.datetime.fromtimestamp(c["ts"]).strftime("%H:%M:%S")
        trig = c["trigger"] or ""
        if re.search(r"typed|cmd\+v|enter", trig) and c["near_text"]:
            out.append({"id": c["id"], "t": t, "app": c["app"], "title": c["title"] or "", "what": f"[{trig}] near cursor: {c['near_text'][:600]}"})
        elif trig.startswith("click") and c["target"]:
            out.append({"id": c["id"], "t": t, "app": c["app"], "title": c["title"] or "", "what": f"clicked {c['target'][:120]}"})
    return out


def screen(capture_id):
    """The full text of one capture, window by window."""
    raw = sqlite3.connect(DB_PATH, timeout=60)
    raw.row_factory = sqlite3.Row
    r = raw.execute("select * from events where id=? and kind='capture'", (capture_id,)).fetchone()
    if not r:
        return f"no capture {capture_id}"
    head = f"capture #{r['id']} · {dt.datetime.fromtimestamp(r['ts']):%Y-%m-%d %H:%M:%S} · {r['trigger'] or ''} · front: {r['app']} · {r['title'] or ''}"
    return head + "".join(f"\n\n--- {w['app']} · {w.get('title') or ''}\n{w.get('text') or ''}" for w in bundle.row_windows(r))


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--update" in args:
        update()
        sys.exit()
    if "--capture" in args:
        print(screen(int(args[args.index("--capture") + 1])))
        sys.exit()
    if "--speech" in args:
        a, _, b = args[args.index("--speech") + 1].lstrip("#").partition("-")
        print(speech(int(a), int((b or a).lstrip("#"))))
        sys.exit()
    if "--transcript" in args:
        i = args.index("--transcript")
        o = lambda name: args[args.index(name) + 1] if name in args else None
        print(transcript(args[i + 1], args[i + 2], "--contents" in args, o("--from"), o("--to")))
        sys.exit()
    opt = lambda name: args[args.index(name) + 1] if name in args else None
    kind = "screen" if "--screen" in args else "steps" if "--steps" in args else "audio" if "--audio" in args else "both"
    words = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--app", "--days", "--limit"))]
    if not words:
        sys.exit(__doc__)
    update(log=lambda *_: None)
    days, limit = int(opt("--days")) if opt("--days") else None, int(opt("--limit") or 20)
    if kind == "audio":   # what was heard: 🎙 steps (topics of calls / videos) and spoken lines
        hits = [h for h in search(" ".join(words), "steps", days, opt("--app"), limit * 3) if h["text"].startswith("🎙")][:limit]
    else:
        hits = search(" ".join(words), kind, days, opt("--app"), limit)
    if kind in ("both", "audio"):
        hits += audio_search(" ".join(words), days, limit)
    for h in hits:
        if h["kind"] == "said":
            print(f"said    {h['day']} {h['time']}  {h['who']:5} [{h['where'][:50]}]  “{h['text'][:140]}”  speech #{h['id']}")
            continue
        if h["kind"] == "screen":
            print(f"screen  {h['day']} {h['time']}  {h['app']} · {h['where'][:50]}  “{h['text'][:140]}”  captures {h['captures']} (×{h['seen']}, first seen then)")
        else:
            print(f"step    {h['day']} {h['time']}  {h['where'][:50]}  {h['text'][:140]}  captures {h['captures']}")
