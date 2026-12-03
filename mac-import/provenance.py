"""Experiment: how much of what you produced in a task was already on screen?

For each task (a workflow run with a capture range):
  produced  = lines that newly appeared near your cursor after you typed, pasted or pressed Enter
  sources   = all screen text (every window) from CONTEXT_MIN before the task up to that moment
  A  line provenance:   share of produced lines found (exactly or nearly) in the sources
  B  phrase provenance: share of produced 3-word phrases found in the sources
  C  thinking time:     pauses of PAUSE_S+ with nothing new near the cursor, as a share of the task

    python provenance.py [YYYY-MM-DD]
"""

import datetime as dt
import difflib
import json
import re
import sqlite3
import sys

from describe import DB_PATH, ensure_columns

CONTEXT_MIN = 15
PAUSE_S = 20
PRODUCING = ("typed", "cmd+v", "ctrl+v", "enter")


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[│|]", " ", s)).strip().lower()


def words(s):
    return re.findall(r"[a-z0-9£$€%@.'/-]+", norm(s))


def trigrams(ws):
    return {" ".join(ws[i:i + 3]) for i in range(len(ws) - 2)}


def window_text(layout, app, title):
    for w in layout:
        if w["app"] == app and w["title"] == (title or ""):
            return w["text"]
    for w in layout:
        if w["app"] == app:
            return w["text"]
    return ""


FURNITURE_SHARE = 0.15   # a line on screen in this share of the day's captures is UI furniture
SPINNER_RE = re.compile(r"(esc to interrupt|auto mode on|shift\+tab|ctx \d+%|\(\d+s .|done \d\d:\d\d|^[•*›>»] *\w+(ing|ed)\.{2,}|thinking\)|tokens\))")


def furniture(con, day_start, day_end):
    """Normalised lines that appear in many captures across the day: toolbars, status bars."""
    from collections import Counter
    counts, n = Counter(), 0
    for (layout,) in con.execute("select layout from events where kind='capture' and layout is not null and ts>=? and ts<?",
                                 (day_start, day_end)):
        n += 1
        lines = {norm(l) for w in json.loads(layout) for l in w["text"].splitlines() if len(norm(l)) >= 8}
        counts.update(lines)
    return {l for l, c in counts.items() if c >= FURNITURE_SHARE * n}


def is_mine(n, mine_all):
    """Is screen line `n` (a version of) something you produced? Cheap word-overlap test."""
    if not mine_all:
        return False
    wn = set(n.split())
    for m in mine_all[-40:]:
        if m[:20] == n[:20]:
            return True
        wm = set(m.split())
        if len(wn) >= 4 and len(wn & wm) >= 0.7 * min(len(wn), len(wm)):
            return True
    return False


def app_matches(task_apps, app):
    a = app.lower()
    for t in task_apps:
        t = t.lower()
        if t in a or a in t or (("web" in t or "claude.ai" in t or "notion" in t or "gmail" in t) and "chrome" in a):
            return True
    return False


def analyse(con, first, last, task_apps=(), furn=frozenset()):
    t0 = con.execute("select ts from events where id=?", (first,)).fetchone()[0]
    caps = con.execute("select * from events where kind='capture' and layout is not null and ts >= ? and id <= ? order by id",
                       (t0 - CONTEXT_MIN * 60, last)).fetchall()
    source_lines, source_tri = [], set()
    mine_all = []          # everything you produced in this task so far (never a source)
    prev_window = {}
    produced = []          # (line, found_line, phrase_cov)
    pauses = 0.0
    last_change = None
    for c in caps:
        layout = json.loads(c["layout"])
        key = (c["app"], c["title"])
        win = window_text(layout, c["app"], c["title"])
        in_task = c["id"] >= first
        mine = set()
        if in_task and any(p in (c["trigger"] or "") for p in PRODUCING) and (not task_apps or app_matches(task_apps, c["app"])):
            before = set(norm(l) for l in prev_window.get(key, "").splitlines())
            near = norm(c["near_text"] or "")
            for line in win.splitlines():
                n = norm(line)
                if len(n) < 8 or n in before or n in furn or SPINNER_RE.search(n):
                    continue
                if n[:25] not in near:        # only lines near the cursor count as yours
                    continue
                mine.add(n)
                mine_all.append(n)
                exact = n in source_lines
                close = exact or bool(difflib.get_close_matches(n, source_lines[-3000:], n=1, cutoff=0.85))
                ws = words(line)
                tri = trigrams(ws)
                cov = (len(tri & source_tri) / len(tri)) if tri else (1.0 if close else 0.0)
                if "cmd+v" in (c["trigger"] or "") or "ctrl+v" in (c["trigger"] or ""):
                    close, cov = True, max(cov, 0.9)   # pasted: it came from somewhere
                produced.append((line.strip(), close, cov, len(ws)))
            if last_change is not None and c["ts"] - last_change > PAUSE_S:
                pauses += c["ts"] - last_change - PAUSE_S
            last_change = c["ts"]
        # everything else visible becomes a possible source for later output
        # (never your own output, its half-typed versions, or UI furniture)
        for w in layout:
            for line in w["text"].splitlines():
                n = norm(line)
                if len(n) >= 8 and n not in mine and n not in furn and not SPINNER_RE.search(n) \
                        and not is_mine(n, mine_all):
                    source_lines.append(n)
                    source_tri |= trigrams(words(line))
        prev_window[key] = win
    # keep only the final version of each typed line: drop lines that a later one extends
    uniq = []
    for i, p in enumerate(produced):
        n = norm(p[0])
        if any(norm(q[0]) != n and (norm(q[0]).startswith(n[:max(12, len(n) - 3)])
               or difflib.SequenceMatcher(None, n, norm(q[0])).ratio() > 0.7) for q in produced[i + 1:]):
            continue
        if any(norm(q[0]) == n for q in uniq):
            continue
        uniq.append(p)
    total_words = sum(p[3] for p in uniq) or 1
    line_prov = sum(p[3] for p in uniq if p[1]) / total_words
    phrase_prov = sum(p[2] * p[3] for p in uniq) / total_words
    t_end = con.execute("select ts from events where id=?", (last,)).fetchone()[0]
    return {"produced": uniq, "words": sum(p[3] for p in uniq), "line_prov": line_prov, "phrase_prov": phrase_prov,
            "pause_share": pauses / max(1, t_end - t0), "minutes": (t_end - t0) / 60}


def main():
    day = sys.argv[1] if len(sys.argv) > 1 else dt.date.today().isoformat()
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    rows = con.execute("select name, data from workflows where day=?", (day,)).fetchall()
    d0 = dt.datetime.combine(dt.date.fromisoformat(day), dt.time()).timestamp()
    furn = furniture(con, d0, d0 + 86400)
    print(f"{len(furn)} furniture lines ignored")
    results = []
    for r in rows:
        w = json.loads(r["data"])
        for run in w.get("runs", []):
            if not (run.get("first") and run.get("last")):
                continue
            res = analyse(con, int(run["first"]), int(run["last"]), w.get("apps", []), furn)
            res.update(name=r["name"], run=f'{run.get("start")}–{run.get("end")}', first=run["first"], last=run["last"])
            results.append(res)
    for res in results:
        print(f'\n## {res["name"]}  ({res["run"]}, #{res["first"]}–#{res["last"]}, {res["minutes"]:.0f} min)')
        print(f'   produced: {len(res["produced"])} lines, {res["words"]} words')
        print(f'   A line provenance  {res["line_prov"]:5.0%}   B phrase provenance {res["phrase_prov"]:5.0%}   '
              f'C thinking pauses {res["pause_share"]:4.0%}')
        for line, found, cov, n in res["produced"][:12]:
            print(f'     {"✓" if found else ("~" if cov > .5 else "✗")} {cov:4.0%}  {line[:100]}')
    json.dump([{k: v for k, v in r.items()} for r in results], open("/tmp/claude-501/provenance.json", "w"), default=str)


if __name__ == "__main__":
    main()
