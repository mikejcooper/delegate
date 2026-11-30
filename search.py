"""Search over everything recorded: the text that was on screen, and the steps.

Replaces the seen/ and captures/ file copies: the raw text stays in events.db, and this keeps a full-text index of
it (SQLite FTS5) in data/search.db, updated after every memory update.

  screen lines   each line of on-screen text once per day per window, with the captures it was on
  steps          every step: time · where · action · content · objects · captures

    python search.py "invoice XYZ"                 both kinds, newest days first
    python search.py "inv_2211" --screen           on-screen text only
    python search.py "connection request" --steps  steps only
    python search.py "schedule b" --app Excel --days 30 --limit 40
    python search.py --capture 11975               the full text of one screen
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
def _fts(q):
    """User words → an FTS5 query: every word must appear (prefix match on the last one)."""
    words = [w for w in re.findall(r"[\w£$€.@/-]+", q.lower()) if w.strip(".-/")]
    if not words:
        return None
    return " ".join(f'"{w.replace(chr(34), "")}"' + ("*" if i == len(words) - 1 else "") for i, w in enumerate(words))


def search(q, kind="both", days=None, app=None, limit=20):
    """[{kind, day, time, app, where, text, captures}] best matches, newest days first within relevance."""
    con, out = _db(), []
    fq = _fts(q)
    if not fq:
        return out
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat() if days else "0000"
    if kind in ("both", "screen"):
        rows = con.execute(
            "select l.*, bm25(lines_fts) s from lines_fts join lines l on l.id = lines_fts.rowid "
            "where lines_fts match ? and l.day >= ? and (? is null or l.app like ?) order by l.day desc, s limit ?",
            (fq, since, app, f"%{app}%" if app else None, limit)).fetchall()
        out += [{"kind": "screen", "day": r["day"], "app": r["app"], "where": r["title"], "text": r["line"],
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
    opt = lambda name: args[args.index(name) + 1] if name in args else None
    kind = "screen" if "--screen" in args else "steps" if "--steps" in args else "both"
    words = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--app", "--days", "--limit"))]
    if not words:
        sys.exit(__doc__)
    update(log=lambda *_: None)
    for h in search(" ".join(words), kind, int(opt("--days")) if opt("--days") else None, opt("--app"), int(opt("--limit") or 20)):
        if h["kind"] == "screen":
            print(f"screen  {h['day']}  {h['app']} · {h['where'][:50]}  “{h['text'][:140]}”  captures {h['captures']} (×{h['seen']})")
        else:
            print(f"step    {h['day']} {h['time']}  {h['where'][:50]}  {h['text'][:140]}  captures {h['captures']}")
