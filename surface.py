"""Surface: your week, and the workflows that repeat in it, built from the recorder's data.

    sh dev.sh surface              build data/surface.html from what's stored (no AI, free)
    sh dev.sh surface --analyze    first find workflows for days not analysed yet (and today)

Time, apps and switches come straight from recorded events. Workflows come from the
`workflows` table that workflows.py fills (Claude Haiku + one stronger call per day).
"""

import datetime as dt
import hashlib
import html
import json
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict

import shots
from describe import DATA_DIR, DB_PATH, ensure_columns
import memory_build
from workflows import analyse_day, ensure_tables

DAYS = 7
GAP_S = 300            # a gap this long between events ends a stretch of activity
OUT = DATA_DIR / "surface.html"
VIEW = DATA_DIR / ".surface-view"
SHOTS = DATA_DIR / "shots"
EVIDENCE = DATA_DIR / "evidence"
esc = html.escape

APP_COLOURS = {"Gmail": "#C5372C", "Microsoft Outlook": "#0F6CBD", "Outlook": "#0F6CBD", "Xero": "#1F8FB8",
               "Salesforce": "#2D5FA8", "Airtable": "#B8860B", "Notion": "#2F3135", "Slack": "#5B3A6E",
               "Google Chrome": "#5F6368", "Chrome": "#5F6368", "iTerm2": "#3B3F46", "Claude": "#B4532A",
               "Microsoft Excel": "#1E7D45", "Excel": "#1E7D45", "Sheets": "#1E7D45", "Finder": "#4C7BD9"}
WORKFLOW_COLOURS = ["#1F8FB8", "#B8860B", "#7A4FB5", "#1E7D45", "#C2361F", "#2D5FA8", "#8A5A1F", "#0E6E5C"]


def app_colour(app):
    if app in APP_COLOURS:
        return APP_COLOURS[app]
    h = int(hashlib.md5(app.encode()).hexdigest()[:6], 16)
    return f"hsl({h % 360} 45% 38%)"


def fmt_minutes(m):
    m = int(round(m))
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def day_start(d):
    return dt.datetime.combine(d, dt.time()).timestamp()


def segments(events):
    """Stretches of activity in one app: [(start_ts, end_ts, app)]."""
    out, cur, seg_start, last_ts = [], None, None, None
    for e in events:
        ts, kind, app = e["ts"], e["kind"], e["app"] or ""
        if last_ts is not None and cur and ts - last_ts > GAP_S:
            out.append((seg_start, last_ts + 30, cur))
            cur = None
        if kind in ("idle_start", "pause", "stop"):
            if cur:
                out.append((seg_start, ts, cur))
            cur = None
        elif app and kind in ("switch", "capture", "copy", "shortcut"):
            if cur is None:
                cur, seg_start = app, ts
            elif app != cur:
                out.append((seg_start, ts, cur))
                cur, seg_start = app, ts
        last_ts = ts
    if cur and last_ts:
        out.append((seg_start, last_ts + 30, cur))
    return [s for s in out if s[1] - s[0] >= 5]


def run_times(run, d, con):
    """(start_ts, end_ts) of a workflow run: from its capture numbers, else its HH:MM times."""
    first, last = run.get("first"), run.get("last")
    if first and last:
        a = con.execute("select ts from events where id=?", (int(first),)).fetchone()
        b = con.execute("select ts from events where id=?", (int(last),)).fetchone()
        if a and b:
            return a[0], max(b[0], a[0] + 30)
    try:
        s = dt.datetime.combine(d, dt.time.fromisoformat(run["start"])).timestamp()
        e = dt.datetime.combine(d, dt.time.fromisoformat(run["end"])).timestamp()
        return s, max(e, s + 30)
    except (KeyError, ValueError):
        return None


def thumb(cid, cache):
    """A small image of capture `cid` for the page, from its kept screenshot or saved evidence."""
    out = VIEW / f"{cid}.webp"
    if out.exists():
        return out.name
    try:
        if (EVIDENCE / f"{cid}.webp").exists():
            from PIL import Image
            img = Image.open(EVIDENCE / f"{cid}.webp")
        elif shots.exists(SHOTS, cid):
            img = shots.read(SHOTS, cid, cache)
        else:
            return None
        img.convert("RGB").resize((640, round(img.height * 640 / img.width))).save(out, "WEBP", quality=75)
        return out.name
    except Exception:
        return None


def build(end_day, analyze=False):
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    ensure_tables(con)
    days = [end_day - dt.timedelta(days=i) for i in range(DAYS - 1, -1, -1)]

    if analyze:
        done = {r[0] for r in con.execute("select distinct day from day_summary")}
        for d in days:
            has_captures = con.execute("select 1 from events where kind='capture' and layout is not null"
                                       " and ts >= ? and ts < ? limit 1", (day_start(d), day_start(d) + 86400)).fetchone()
            if has_captures and (d.isoformat() not in done or d == dt.date.today()):
                analyse_day(d)

    # ---- time, apps and switches, straight from events ----
    per_day, all_segs = {}, []
    for d in days:
        evs = con.execute("select ts, kind, app from events where ts >= ? and ts < ? order by id",
                          (day_start(d), day_start(d) + 86400)).fetchall()
        segs = segments(evs)
        per_day[d] = segs
        all_segs += segs
    active = {d: sum(e - s for s, e, _ in per_day[d]) for d in days}
    switches, pairs = 0, Counter()
    for d in days:
        apps = [a for _, _, a in per_day[d]]
        for a, b in zip(apps, apps[1:]):
            if a != b:
                switches += 1
                pairs[tuple(sorted((a, b)))] += 1
    top_pair = pairs.most_common(1)[0] if pairs else None

    # ---- workflows, from the workflows table ----
    rows = con.execute("select day, name, data from workflows where day >= ? and day <= ? order by day",
                       (days[0].isoformat(), days[-1].isoformat())).fetchall()
    groups = defaultdict(lambda: {"runs": [], "per_day": Counter(), "minutes": 0.0, "evidence": [], "latest": None})
    for r in rows:
        w, d = json.loads(r["data"]), dt.date.fromisoformat(r["day"])
        g = groups[r["name"].strip()]
        g["latest"] = w
        for run in w.get("runs", []):
            t = run_times(run, d, con)
            if not t:
                continue
            g["runs"].append({"day": d, "start": t[0], "end": t[1], "first": run.get("first"), "last": run.get("last")})
            g["per_day"][d] += 1
            g["minutes"] += (t[1] - t[0]) / 60
        g["evidence"] += [int(i) for i in w.get("evidence", []) if str(i).isdigit()]
    cards = []
    for name, g in groups.items():
        n = len(g["runs"]) or 1
        w = g["latest"] or {}
        per_run = float(w.get("saves_minutes_per_run") or 0)
        cards.append({"name": name, "w": w, "runs": g["runs"], "per_day": g["per_day"], "count": len(g["runs"]),
                      "minutes": g["minutes"], "each": g["minutes"] / n,
                      "saves": min(g["minutes"], per_run * len(g["runs"])), "evidence": list(dict.fromkeys(g["evidence"]))[:6]})
    ROLE_ORDER = {"do": 0, "prepare": 1, "yours": 2}
    cards.sort(key=lambda c: (ROLE_ORDER.get(c["w"].get("ai_role"), 3), -c["minutes"], -c["count"]))
    for i, c in enumerate(cards):
        c["colour"] = WORKFLOW_COLOURS[i % len(WORKFLOW_COLOURS)]

    # ---- hours shown ----
    if all_segs:
        first_h = min(dt.datetime.fromtimestamp(s).hour for s, _, _ in all_segs)
        last_h = max(dt.datetime.fromtimestamp(e).hour + 1 for _, e, _ in all_segs)
        h0, h1 = min(first_h, 9), max(last_h, h0 + 8 if (h0 := min(first_h, 9)) else 17)
    else:
        h0, h1 = 8, 19
    span_s = (h1 - h0) * 3600

    def pos(ts, d):
        x = (ts - day_start(d) - h0 * 3600) / span_s * 100
        return max(0.0, min(100.0, x))

    # ---- page ----
    shutil.rmtree(VIEW, ignore_errors=True)
    VIEW.mkdir(parents=True)
    cache = {}
    total_active = sum(active.values())
    total_runs = sum(c["count"] for c in cards)
    total_wf_min = sum(c["minutes"] for c in cards)
    total_saves = sum(c["saves"] for c in cards)
    working_days = sum(1 for d in days if active[d] > 1800)
    busiest = max(days, key=lambda d: active[d]) if total_active else None

    import review
    day_blocks = {}
    for d in days:
        day_blocks[d] = []
        for b in review.read_blocks(d):
            try:
                s_ = dt.datetime.combine(d, dt.time.fromisoformat(b["start"])).timestamp()
                e_ = dt.datetime.combine(d, dt.time.fromisoformat(b["end"])).timestamp()
            except ValueError:
                continue
            day_blocks[d].append({**b, "s": s_, "e": max(e_, s_ + 60), "colour": memory_build.type_colour("areas", b["area"])})
    hours_html = "".join(f'<span class="hr" style="left:{(h - h0) / (h1 - h0) * 100:.2f}%">{h:02d}:00</span>'
                         for h in range(h0, h1 + 1))
    day_rows = []
    for d in days:
        blocks = []
        for s, e, app in per_day[d]:
            l, r = pos(s, d), pos(e, d)
            if r - l > 0.05:
                blocks.append(f'<span class="blk other" style="left:{l:.2f}%;width:{r - l:.2f}%" title="{esc(app)}"></span>')
        for b in day_blocks[d]:                       # area of work, from memory's time blocks
            l, r = pos(b["s"], d), pos(b["e"], d)
            if r - l > 0.05:
                blocks.append(f'<span class="blk area" style="left:{l:.2f}%;width:{max(r - l, 0.3):.2f}%;background:{b["colour"]}" '
                              f'title="{esc(b["start"])}–{esc(b["end"])} · {esc(b["area"])} · {esc(b["activity"])}\n{esc(b["explainer"])}"></span>')
        for c in cards:
            for run in c["runs"]:
                if run["day"] != d:
                    continue
                l, r = pos(run["start"], d), pos(run["end"], d)
                blocks.append(f'<a class="blk wf" href="#wf-{cards.index(c)}" style="left:{l:.2f}%;width:{max(r - l, 0.4):.2f}%" '
                              f'title="Workflow: {esc(c["name"])} · '
                              f'{dt.datetime.fromtimestamp(run["start"]):%H:%M}–{dt.datetime.fromtimestamp(run["end"]):%H:%M}"></a>')
        weekend = d.weekday() >= 5
        day_rows.append(f'''<div class="dlabel{' dim' if weekend and not active[d] else ''}">{d:%a %d}</div>
          <div class="lane">{''.join(blocks)}</div>
          <div class="dact">{fmt_minutes(active[d] / 60) if active[d] else '–'}</div>''')
    area_mins, act_mins = Counter(), Counter()
    for d in days:
        for b in day_blocks[d]:
            area_mins[b["area"]] += (b["e"] - b["s"]) / 60
            act_mins[b["activity"]] += (b["e"] - b["s"]) / 60
    legend = "".join(f'<span class="lg"><span class="sw" style="background:{memory_build.type_colour("areas", a)}"></span>{esc(a)}</span>'
                     for a, _ in area_mins.most_common(8)) + '<span class="lg"><span class="sw wfsw"></span>Workflow run</span>'

    def bars(counter, kind):
        top = counter.most_common(8)
        mx = max([m for _, m in top] or [1])
        return "".join(f'<div class="brow"><span class="bname">{esc(n)}</span><span class="btrack"><span class="bfill" style="width:{m / mx * 100:.0f}%;'
                       f'background:{memory_build.type_colour(kind, n) if kind == "areas" else "var(--ink)"}"></span></span>'
                       f'<span class="bmin">{fmt_minutes(m)}</span></div>' for n, m in top)
    latest = next((d for d in reversed(days) if day_blocks[d]), None)
    step_rows = "".join(f'<li><span class="bt">{esc(b["start"])}–{esc(b["end"])}</span><span class="chip" style="--c:{b["colour"]}">{esc(b["area"])}</span>'
                        f'<span class="act">{esc(b["activity"])}</span><span class="ex">{esc(b["explainer"])}</span></li>'
                        for b in (day_blocks[latest] if latest else []))
    steps_panel = f"""<section class="panel" aria-labelledby="steps-h">
    <div class="phead"><h2 id="steps-h">{f"{latest:%A}, step by step" if latest else "Step by step"}</h2>
      <span class="sm muted">Areas and activities are your own labels, learned from your work</span></div>
    {f'<div class="split2"><div><h3>By area of work</h3>{bars(area_mins, "areas")}</div><div><h3>By activity</h3>{bars(act_mins, "activities")}</div></div>' if area_mins else ""}
    {f'<ol class="blocks">{step_rows}</ol>' if step_rows else '<p class="empty">Time blocks appear here once memory has been updated with labelled steps.</p>'}
  </section>"""

    letters = "".join(f"<span>{d:%a}"[:-1][:7] + "</span>" for d in days)
    ROLE = {"do": ("AI could do it", "ok"), "prepare": ("AI could prepare it", "prep"), "yours": ("Yours", "yours")}

    def role_line(w):
        if not w.get("ai_role"):
            return ""
        label, cls = ROLE.get(w["ai_role"], ("", "yours"))
        rec = w.get("recurrence") or {}
        flow = f'{esc(w.get("trigger", ""))} → {esc(w.get("result", ""))}' if w.get("trigger") else ""
        who = (f'<span><b>AI could:</b> {esc(w.get("ai_could", ""))}</span>' if w.get("ai_could") and w["ai_role"] != "yours" else "") + \
              (f'<span><b>You keep:</b> {esc(w.get("you_keep", ""))}</span>' if w.get("you_keep") else "")
        return (f'<div class="role"><span class="rpill {cls}">{label}</span>'
                f'<span class="rmeta">Happens again: {esc(rec.get("likely", "?"))}{" · " + esc(rec.get("why", "")) if rec.get("why") else ""}</span></div>'
                + (f'<div class="flow">{flow}</div>' if flow else "") + (f'<div class="who">{who}</div>' if who else ""))

    card_html = []
    for i, c in enumerate(cards):
        w = c["w"]
        steps = "".join(f'''<div class="step"><div class="sapp" style="background:{app_colour(s.get("app", ""))}">{esc(s.get("app", ""))}</div>
            <div class="sbody"><span class="schip">{esc(s.get("action", ""))}</span></div>
            <div class="slabel">{esc(s.get("label", ""))}</div></div>''' for s in [x if isinstance(x, dict) else {"label": str(x)} for x in w.get("steps", [])][:7])
        mx = max(c["per_day"].values() or [1])
        bars = "".join(f'<span class="bar" title="{d:%a %d}: {c["per_day"][d]}" style="height:{max(4, c["per_day"][d] / mx * 100):.0f}%;'
                       f'background:{c["colour"]};opacity:{1 if c["per_day"][d] else .2}"></span>' for d in days)
        by_day = defaultdict(list)
        for run in c["runs"]:
            ids = f' · #{run["first"]}–#{run["last"]}' if run.get("first") else ""
            by_day[run["day"]].append(f'{dt.datetime.fromtimestamp(run["start"]):%H:%M}–{dt.datetime.fromtimestamp(run["end"]):%H:%M}{ids}')
        runs_list = "".join(f'<li><b>{d:%a %d}</b> {" · ".join(v)}</li>' for d, v in sorted(by_day.items()))
        thumbs = "".join(f'<a href=".surface-view/{t}" target="_blank"><img src=".surface-view/{t}" alt="Capture #{cid}" loading="lazy"><span>#{cid}</span></a>'
                         for cid in c["evidence"] if (t := thumb(cid, cache)))
        apps_path = " → ".join(esc(a) for a in w.get("apps", []))
        card_html.append(f'''<article class="card" id="wf-{i}">
          <div class="cmain">
            <div class="ctitle"><span class="dot" style="background:{c["colour"]}"></span><h3>{esc(c["name"])}</h3>
              <span class="cmeta">×{c["count"]} this week · ~{fmt_minutes(c["each"])} each · {fmt_minutes(c["minutes"])} in total</span></div>
            {role_line(w)}
            <div class="path">{apps_path}</div>
            <div class="steps">{steps}</div>
            <details><summary>See the runs ({c["count"]}) and evidence</summary>
              <ul class="runs">{runs_list}</ul>
              <div class="thumbs">{thumbs or '<p class="muted">No screenshots kept for these runs.</p>'}</div>
            </details>
          </div>
          <div class="cside">
            <div><div class="muted sm">Time spent</div><div class="big">{fmt_minutes(c["minutes"])}</div><div class="muted sm">this week</div></div>
            <div><div class="muted sm">Runs per day</div><div class="bars">{bars}</div><div class="letters">{letters}</div></div>
          </div>
        </article>''')
    summaries = con.execute("select day, summary from day_summary where day >= ? and day <= ? order by day desc",
                            (days[0].isoformat(), days[-1].isoformat())).fetchall()
    # ---- Your days: headline → areas (with a sentence each) → time blocks ----
    def day_card(d, open_):
        blocks = day_blocks[d]
        if not blocks:
            return ""
        try:
            dg = json.loads(review.digest_path(d).read_text())
        except Exception:
            dg = {}
        mins, acts = Counter(), defaultdict(Counter)
        for b in blocks:
            m_ = (b["e"] - b["s"]) / 60
            mins[b["area"]] += m_
            acts[b["area"]][b["activity"]] += m_
        summ = {a.get("area"): a.get("summary", "") for a in dg.get("areas", [])}
        chip = lambda a: f'<span class="achip" style="--c:{memory_build.type_colour("areas", a)}">{esc(a)} <b>{fmt_minutes(mins[a])}</b></span>'
        headline = dg.get("headline") or "Mostly " + ", ".join(a for a, _ in mins.most_common(3)) + "."
        area_rows = []
        for a, m_ in mins.most_common():
            rows = "".join(f'<li><span class="bt">{esc(b["start"])}–{esc(b["end"])}</span><span class="act">{esc(b["activity"])}</span>'
                           f'<span class="ex">{esc(b["explainer"])}</span></li>' for b in blocks if b["area"] == a)
            top_acts = " · ".join(f"{esc(n)} {fmt_minutes(x)}" for n, x in acts[a].most_common(2))
            area_rows.append(f'''<details class="area"><summary>{chip(a)}<span class="asum">{esc(summ.get(a, ""))}</span></summary>
              <p class="aacts">{top_acts}</p><ol class="blocks">{rows}</ol></details>''')
        return f'''<details class="day"{" open" if open_ else ""}><summary>
            <span class="dname">{d:%A %d %b}</span><span class="dtime">{fmt_minutes(active[d] / 60)}</span>
            <span class="dhead">{esc(headline)}</span>
            <span class="dchips">{"".join(chip(a) for a, _ in mins.most_common(3))}</span></summary>
          <div class="areas">{"".join(area_rows)}</div></details>'''
    latest_day = next((d for d in reversed(days) if day_blocks[d]), None)
    today_section = ""
    if latest_day:
        tb = day_blocks[latest_day]
        t0 = dt.datetime.fromtimestamp(min(b["s"] for b in tb)).replace(minute=0, second=0, microsecond=0)
        t1 = dt.datetime.fromtimestamp(max(b["e"] for b in tb)).replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
        span = (t1 - t0).total_seconds()
        x = lambda ts: (ts - t0.timestamp()) / span * 100
        lane = "".join(f'<span class="tblk" style="left:{x(b["s"]):.2f}%;width:{max(x(b["e"]) - x(b["s"]), 0.35):.2f}%;background:{b["colour"]}" '
                       f'title="{esc(b["start"])}–{esc(b["end"])} · {esc(b["area"])} · {esc(b["activity"])}\n{esc(b["explainer"])}"></span>' for b in tb)
        hrs = int(span // 3600)
        ticks = "".join(f'<span class="ttick" style="left:{h / hrs * 100:.2f}%">{(t0 + dt.timedelta(hours=h)):%H:%M}</span>' for h in range(0, hrs + 1))
        tm = Counter()
        for b in tb:
            tm[b["area"]] += (b["e"] - b["s"]) / 60
        # ---- by hour: every minute counted once (where blocks overlap, the one that started later wins)
        minute_owner = {}
        for b in sorted(tb, key=lambda b: b["s"]):
            m0 = int(b["s"] // 60)
            for m in range(m0, max(m0 + 1, int(b["e"] // 60))):
                minute_owner[m] = b
        hour_area, hour_ex = defaultdict(Counter), defaultdict(Counter)
        for m, b in minute_owner.items():
            h = dt.datetime.fromtimestamp(m * 60).replace(minute=0, second=0, microsecond=0)
            hour_area[h][b["area"]] += 1
            hour_ex[h][(b["area"], b["explainer"])] += 1
        tm = Counter(b["area"] for b in minute_owner.values())          # minutes per area, each minute once
        chips = "".join(f'<span class="achip" style="--c:{memory_build.type_colour("areas", a)}">{esc(a)} <b>{fmt_minutes(m_)}</b></span>' for a, m_ in tm.most_common())
        hour_rows = []
        for k in range(hrs):
            h = t0 + dt.timedelta(hours=k)
            mins = sum(hour_area[h].values())
            segs = "".join(f'<span class="hseg" style="width:{m_ / 60 * 100:.1f}%;background:{memory_build.type_colour("areas", a)}" '
                           f'title="{esc(a)} · {m_:.0f} min"></span>' for a, m_ in hour_area[h].most_common())
            top = hour_area[h].most_common(1)
            what = next((ex for (a, ex), _ in hour_ex[h].most_common() if top and a == top[0][0]), "")
            hour_rows.append(f'''<div class="hrow{" idle" if mins < 1 else ""}"><span class="hlab">{h:%H:%M}</span>
              <span class="hbar">{segs}</span><span class="hmin">{f"{mins:.0f}m" if mins >= 1 else "–"}</span>
              <span class="hwhat">{f'<b style="color:{memory_build.type_colour("areas", top[0][0])}">{esc(top[0][0])}</b> · {esc(what)}' if top else '<span class="muted">Away</span>'}</span></div>''')
        is_today = latest_day == dt.date.today()
        today_section = f'''<section class="today" aria-labelledby="today-h">
    <div class="eyebrow">{"Today" if is_today else "Latest day"} · {latest_day:%A %d %B} · {fmt_minutes(active[latest_day] / 60)} active</div>
    <h1 id="today-h">Where your day went</h1>
    <div class="tview" role="tablist" aria-label="Day view">
      <button type="button" role="tab" aria-selected="true" data-view="timeline">Timeline</button>
      <button type="button" role="tab" aria-selected="false" data-view="hours">By hour</button></div>
    <div class="tlane-wrap" data-pane="timeline"><div class="tlane">{lane}</div><div class="taxis">{ticks}</div></div>
    <div class="hours" data-pane="hours" hidden>{"".join(hour_rows)}</div>
    <div class="tchips">{chips}</div>
  </section>'''
    day_cards = [c for c in (day_card(d, i == 0) for i, d in enumerate(reversed(days))) if c]
    days_section = f'''<section aria-labelledby="yd-h" class="yourdays">
    <h2 id="yd-h">Your days</h2>
    {"".join(day_cards) or '<p class="empty">Days appear here once memory has labelled time blocks.</p>'}
  </section>'''
    summary_html = "".join(f'<li><b>{dt.date.fromisoformat(r["day"]):%a %d}</b> {esc(r["summary"])}</li>' for r in summaries)
    analysed = {r["day"] for r in summaries}
    missing = [d for d in days if active[d] > 600 and d.isoformat() not in analysed]
    missing_note = (f'<p class="note">Not analysed yet: {", ".join(f"{d:%a %d}" for d in missing)}. Run '
                    f'<code>sh dev.sh surface --analyze</code> to find workflows there.</p>') if missing else ""

    import ai_tasks_page
    ait_html, ait_waiting = ai_tasks_page.section()
    agents_html, agents_n = ai_tasks_page.agents_section()
    try:
        mem_updated = json.loads(memory_build.STATUS.read_text())["updated"]
    except Exception:
        mem_updated = 0
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Surface</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Space+Grotesk:wght@500;700&display=swap">
<style>
:root {{ --bg:#F4F5F7; --card:#fff; --ink:#16181C; --muted:#5B606B; --line:#E2E4E9; --soft:#EEF0F3; --other:#D3D6DC; --lane:#F4F5F7;
        --ok:#0E6E5C; --okbg:#E3F1EC; --rec:#C2361F; --display:"Space Grotesk", Inter, sans-serif }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ --bg:#121416; --card:#1B1E22; --ink:#E9EBEE; --muted:#9BA1AB;
  --line:#2C3036; --soft:#262A30; --other:#3A3F47; --lane:#22262B; --ok:#5FD0A6; --okbg:#173329; color-scheme:dark }} }}
* {{ box-sizing:border-box }}
body {{ margin:0; background:var(--bg); color:var(--ink); font:15px/1.5 Inter, -apple-system, system-ui, sans-serif }}
header {{ background:var(--card); border-bottom:1px solid var(--line) }}
.hin, main {{ max-width:1280px; margin:0 auto; padding-left:max(16px, 32px); padding-right:max(16px, 32px) }}
.hin {{ display:flex; flex-wrap:wrap; align-items:center; gap:12px 28px; padding-block:14px }}
.brand {{ display:flex; align-items:center; gap:10px; font:700 18px var(--display) }}
.tabs {{ display:flex; gap:4px }}
.tab {{ display:inline-flex; align-items:center; gap:6px; padding:8px 14px; border-radius:8px; color:var(--muted); font-weight:600; font-size:14px; text-decoration:none }}
.tab:hover {{ background:var(--soft); color:var(--ink) }}
.tab[aria-selected="true"] {{ background:var(--ink); color:var(--bg) }}
.badge {{ min-width:18px; height:18px; padding:0 5px; border-radius:99px; background:var(--ok); color:var(--card); font-size:11px; line-height:18px; text-align:center }}
[data-panel][hidden] {{ display:none !important }}
.rec {{ margin-left:auto; display:flex; align-items:center; gap:8px; font-size:13px; color:var(--muted) }}
.rec .sep {{ opacity:.5 }}
.rec i {{ width:8px; height:8px; border-radius:50%; background:var(--rec) }}
main {{ padding-block:28px 48px; display:flex; flex-direction:column; gap:24px }}
.eyebrow {{ font-size:13px; color:var(--muted); font-weight:500 }}
h1 {{ margin:2px 0 0; font:700 34px/1.15 var(--display) }}
h2 {{ margin:0; font:700 19px var(--display) }}
.tiles {{ display:grid; grid-template-columns:repeat(4, minmax(0,1fr)); gap:12px }}
@media (max-width:820px) {{ .tiles {{ grid-template-columns:repeat(2, minmax(0,1fr)) }} }}
.tile {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:16px 18px }}
.tile.ok {{ background:var(--okbg); border-color:transparent; color:var(--ok) }}
.tile b {{ display:block; font:700 28px var(--display); font-variant-numeric:tabular-nums }}
.sm {{ font-size:12.5px }} .muted {{ color:var(--muted) }}
.panel {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:20px 22px }}
.phead {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:baseline; gap:8px; margin-bottom:14px }}
.legend {{ display:flex; flex-wrap:wrap; gap:12px; font-size:12.5px; color:var(--muted) }}
.lg {{ display:inline-flex; align-items:center; gap:6px }} .sw {{ width:12px; height:12px; border-radius:3px; display:inline-block }}
.scroll {{ overflow-x:auto }}
.week {{ min-width:860px; display:grid; grid-template-columns:90px minmax(0,1fr) 70px; row-gap:10px; column-gap:14px; align-items:center }}
.axis {{ position:relative; height:18px; font-size:12px; color:var(--muted); font-variant-numeric:tabular-nums }}
.hr {{ position:absolute; transform:translateX(-50%) }}
.dlabel {{ font-size:13.5px; font-weight:600 }} .dlabel.dim {{ color:var(--muted); font-weight:500 }}
.lane {{ position:relative; height:30px; background:var(--lane); border-radius:6px; overflow:hidden }}
.blk {{ position:absolute; top:5px; bottom:5px; border-radius:3px }}
.blk.other {{ background:var(--other) }} .blk.area {{ top:4px; bottom:8px; border-radius:3px }}
.blk.wf {{ top:auto; bottom:2px; height:4px; background:var(--ink); border-radius:2px }} .wfsw {{ background:var(--ink); height:4px !important; margin-top:4px }}
.split2 {{ display:grid; grid-template-columns:1fr 1fr; gap:24px; margin-bottom:18px }} @media (max-width:720px) {{ .split2 {{ grid-template-columns:1fr }} }}
.split2 h3 {{ margin:0 0 8px; font-size:12px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted) }}
.brow {{ display:grid; grid-template-columns:minmax(0,170px) 1fr 52px; gap:10px; align-items:center; font-size:13.5px; margin-bottom:6px }}
.bname {{ overflow:hidden; text-overflow:ellipsis; white-space:nowrap }} .btrack {{ height:8px; background:var(--lane); border-radius:99px; overflow:hidden }}
.bfill {{ display:block; height:100% }} .bmin {{ text-align:right; font-variant-numeric:tabular-nums; color:var(--muted) }}
.today {{ display:flex; flex-direction:column; gap:12px }}
.tlane-wrap {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px 10px }}
.tlane {{ position:relative; height:56px; background:var(--lane); border-radius:8px; overflow:hidden }}
.tblk {{ position:absolute; top:0; bottom:0; border-radius:2px }} .tblk:hover {{ filter:brightness(1.15) }}
.taxis {{ position:relative; height:22px; margin-top:6px; font-size:12px; color:var(--muted); font-variant-numeric:tabular-nums }}
.ttick {{ position:absolute; transform:translateX(-50%) }} .ttick:first-child {{ transform:none }} .ttick:last-child {{ transform:translateX(-100%) }}
.tchips {{ display:flex; flex-wrap:wrap; gap:6px }}
.tview {{ display:inline-flex; gap:4px; background:var(--soft); padding:3px; border-radius:10px; align-self:flex-start }}
.tview button {{ font:600 13px Inter, sans-serif; border:0; background:transparent; color:var(--muted); padding:6px 12px; border-radius:8px; cursor:pointer }}
.tview button[aria-selected="true"] {{ background:var(--card); color:var(--ink); box-shadow:0 1px 2px rgba(0,0,0,.08) }}
.tview button:focus-visible {{ outline:2px solid var(--ok); outline-offset:2px }}
.hours {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:10px 20px; display:flex; flex-direction:column }}
.hrow {{ display:grid; grid-template-columns:52px minmax(120px, 260px) 44px minmax(0,1fr); gap:12px; align-items:center; padding:7px 0; border-bottom:1px solid var(--soft) }}
.hrow:last-child {{ border-bottom:0 }} .hrow.idle {{ opacity:.55 }}
.hlab {{ font-variant-numeric:tabular-nums; color:var(--muted); font-size:13px }}
.hbar {{ display:flex; height:14px; background:var(--lane); border-radius:4px; overflow:hidden }} .hseg {{ display:block; height:100% }}
.hmin {{ text-align:right; font-variant-numeric:tabular-nums; font-size:13px; color:var(--muted) }}
.hwhat {{ font-size:13.5px; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }} .hwhat b {{ font-weight:600 }}
@media (max-width:640px) {{ .hrow {{ grid-template-columns:44px 1fr 40px }} .hwhat {{ grid-column:1 / -1; white-space:normal }} }}
.weekhead {{ margin-top:12px }} .weekhead h2 {{ font-size:24px }}
.aacts {{ margin:0 0 4px; font-size:12.5px; color:var(--muted) }}
.yourdays {{ display:flex; flex-direction:column; gap:10px }}
.day {{ background:var(--card); border:1px solid var(--line); border-radius:14px }}
.day > summary, .area > summary {{ color:var(--ink); font-weight:400; font-size:inherit }}
.day > summary {{ list-style:none; cursor:pointer; padding:16px 20px; display:grid; grid-template-columns:170px 70px 1fr; gap:6px 14px; align-items:baseline }}
.day > summary::-webkit-details-marker, .area > summary::-webkit-details-marker {{ display:none }}
.day > summary:focus-visible, .area > summary:focus-visible {{ outline:2px solid var(--ok); outline-offset:2px; border-radius:12px }}
.dname {{ font:700 16px var(--display) }} .dtime {{ font-variant-numeric:tabular-nums; color:var(--muted); font-size:13.5px }}
.dhead {{ font-size:15px }} .dchips {{ grid-column:3; display:flex; flex-wrap:wrap; gap:6px }}
@media (max-width:640px) {{ .day > summary {{ grid-template-columns:1fr auto }} .dhead, .dchips {{ grid-column:1 / -1 }} }}
.achip {{ display:inline-flex; gap:6px; align-items:baseline; font-size:12.5px; font-weight:600; padding:2px 9px; border-radius:99px;
  color:var(--c); background:color-mix(in srgb, var(--c) 14%, transparent); white-space:nowrap }} .achip b {{ font-weight:700; font-variant-numeric:tabular-nums }}
.areas {{ border-top:1px solid var(--soft); padding:6px 20px 12px }}
.area > summary {{ list-style:none; cursor:pointer; padding:8px 0; display:grid; grid-template-columns:minmax(0,260px) 1fr; gap:2px 14px; align-items:baseline; border-bottom:1px solid var(--soft) }}
.area > summary .achip {{ justify-self:start }} .asum {{ font-size:14px }} .aacts {{ grid-column:2; font-size:12.5px; color:var(--muted) }}
@media (max-width:640px) {{ .area > summary {{ grid-template-columns:1fr }} .aacts {{ grid-column:1 }} }}
.area[open] > summary {{ border-bottom:0 }} .area .blocks {{ margin:0 0 8px; padding-left:0 }}
.area .blocks li {{ grid-template-columns:96px 170px 1fr }} .area .blocks .ex {{ grid-column:auto }}
@media (max-width:640px) {{ .area .blocks li {{ grid-template-columns:1fr }} }}
.blocks {{ list-style:none; margin:0; padding:0; display:flex; flex-direction:column }}
.blocks li {{ display:grid; grid-template-columns:96px auto 1fr; gap:4px 12px; padding:9px 0; border-top:1px solid var(--soft); align-items:baseline }}
.blocks .bt {{ font-variant-numeric:tabular-nums; color:var(--muted); font-size:13px }}
.blocks .chip {{ justify-self:start; font-size:12px; font-weight:600; padding:2px 8px; border-radius:99px; color:var(--c); background:color-mix(in srgb, var(--c) 14%, transparent) }}
.blocks .act {{ font-size:13px; color:var(--muted) }} .blocks .ex {{ grid-column:2 / -1; font-size:14px }}
@media (max-width:560px) {{ .blocks li {{ grid-template-columns:1fr }} .blocks .ex {{ grid-column:auto }} }}
.dact {{ text-align:right; font-size:13px; font-weight:600; font-variant-numeric:tabular-nums }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px; display:grid; grid-template-columns:minmax(0,1fr) 230px; gap:20px; scroll-margin-top:20px }}
@media (max-width:820px) {{ .card {{ grid-template-columns:1fr }} .cside {{ border-left:0 !important; padding-left:0 !important }} }}
.cmain {{ min-width:0; display:flex; flex-direction:column; gap:10px }}
.ctitle {{ display:flex; flex-wrap:wrap; align-items:center; gap:6px 12px }} .ctitle h3 {{ margin:0; font:700 18px var(--display) }}
.dot {{ width:12px; height:12px; border-radius:50% }} .cmeta {{ font-size:13px; color:var(--muted); font-variant-numeric:tabular-nums }}
.path {{ font-size:13px; color:var(--muted) }}
.steps {{ display:flex; gap:8px; overflow-x:auto; padding-bottom:2px }}
.step {{ flex:0 0 120px; border:1px solid var(--line); border-radius:8px; overflow:hidden; background:var(--lane) }}
.sapp {{ height:16px; color:#fff; font-size:9.5px; font-weight:600; padding:0 6px; line-height:16px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis }}
.sbody {{ height:30px; padding:7px }} .schip {{ padding:2px 7px; border-radius:99px; background:var(--rec); color:#fff; font-size:10px; font-weight:700 }}
.slabel {{ font-size:11.5px; padding:2px 7px 7px; line-height:1.3 }}
.idea {{ margin:0; font-size:14px }}
.role {{ display:flex; flex-wrap:wrap; gap:6px 10px; align-items:baseline }}
.rpill {{ font-size:12px; font-weight:700; padding:2px 9px; border-radius:99px }}
.rpill.ok {{ color:var(--ok); background:var(--okbg) }} .rpill.prep {{ color:#9A5B00; background:#FBEFD9 }} .rpill.yours {{ color:var(--muted); background:var(--soft) }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) .rpill.prep {{ color:#F2B65A; background:#3A2C14 }} }}
.rmeta {{ font-size:13px; color:var(--muted) }} .flow {{ font-size:14px }}
.who {{ display:flex; flex-wrap:wrap; gap:4px 18px; font-size:13.5px }} .who b {{ font-weight:600 }}
details summary {{ cursor:pointer; font-weight:600; font-size:14px; color:var(--ok) }}
.runs {{ margin:8px 0; padding-left:18px; font-size:13px; font-variant-numeric:tabular-nums }}
.thumbs {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(180px,1fr)); gap:8px }}
.thumbs a {{ position:relative; display:block }} .thumbs img {{ width:100%; border-radius:6px; border:1px solid var(--line); display:block }}
.thumbs span {{ position:absolute; left:6px; bottom:6px; background:rgba(0,0,0,.6); color:#fff; font-size:11px; padding:1px 6px; border-radius:4px }}
.cside {{ border-left:1px solid var(--soft); padding-left:20px; display:flex; flex-direction:column; gap:12px; justify-content:center }}
.big {{ font:700 26px var(--display); font-variant-numeric:tabular-nums }} .ok {{ color:var(--ok) }}
.bars {{ display:flex; align-items:flex-end; gap:5px; height:40px }} .bar {{ flex:1; border-radius:3px 3px 0 0; min-height:2px }}
.letters {{ display:flex; gap:5px; font-size:10px; color:var(--muted); margin-top:3px }} .letters span {{ flex:1; text-align:center }}
.days {{ margin:0; padding-left:18px; font-size:14px; display:flex; flex-direction:column; gap:6px }}
.note {{ margin:0; padding:10px 14px; border-radius:10px; background:var(--okbg); color:var(--ok); font-size:14px }}
code {{ font-family:ui-monospace, Menlo, monospace; font-size:13px }}
.empty {{ color:var(--muted); margin:0 }}
</style><style>""" + ai_tasks_page.CSS + f"""</style></head><body>
<header><div class="hin">
  <div class="brand"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#C2361F" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4" fill="#C2361F"/></svg>Day Recorder</div>
  <nav class="tabs" role="tablist" aria-label="Main">
    <a class="tab" role="tab" href="#surface" data-tab="surface">Surface</a>
    <a class="tab" role="tab" href="#ai-tasks" data-tab="ai-tasks">AI Tasks{f' <span class="badge">{ait_waiting}</span>' if ait_waiting else ''}</a>
    <a class="tab" role="tab" href="#agents" data-tab="agents">Agents{f' <span class="badge">{agents_n}</span>' if agents_n else ''}</a></nav>
  <div class="rec"><i></i><span id="mem-status" data-updated="{mem_updated}">Memory updated –</span>
    <span class="sep">·</span><span>Analysis {dt.datetime.now():%a %H:%M}</span></div>
</div></header>
<main data-panel="surface">
  {today_section}
  {days_section}
  <div class="weekhead">
    <div class="eyebrow">Last 7 days · {days[0]:%a %d} – {days[-1]:%a %d %B}</div>
    <h2>Your week, and what repeats</h2>
  </div>
  <div class="tiles">
    <div class="tile"><div class="sm muted">Active time</div><b>{fmt_minutes(total_active / 60)}</b>
      <div class="sm muted">{working_days} working day{'s' if working_days != 1 else ''}{f' · busiest {busiest:%A}' if busiest else ''}</div></div>
    <div class="tile"><div class="sm muted">Workflow runs</div><b>{total_runs}</b>
      <div class="sm muted">{len(cards)} workflow{'s' if len(cards) != 1 else ''} · {fmt_minutes(total_wf_min)} in total</div></div>
    <a class="tile ok" href="#ai-tasks" style="text-decoration:none"><div class="sm">AI Tasks</div><b>{ait_waiting}</b><div class="sm">{"to review" if ait_waiting else "nothing to review"}</div></a>
    <div class="tile"><div class="sm muted">App switches</div><b>{switches:,}</b>
      <div class="sm muted">{f'most: {esc(top_pair[0][0])} ⇄ {esc(top_pair[0][1])} ({top_pair[1]})' if top_pair else '–'}</div></div>
  </div>
  {missing_note}
  <section class="panel" aria-labelledby="week-h">
    <div class="phead"><h2 id="week-h">Where your week went</h2>
      <div class="legend">{legend}<span class="lg"><span class="sw" style="background:var(--other)"></span>Other work</span></div></div>
    <div class="scroll"><div class="week">
      <div></div><div class="axis">{hours_html}</div><div class="sm muted" style="text-align:right">Active</div>
      {''.join(day_rows)}
    </div></div>
    <p class="sm muted" style="margin:12px 0 0">Colour is the area of work (hover for what was done). Grey is activity not labelled yet.
    The dark line under a block is a workflow run (click to jump to it). Gaps are time away.</p>
  </section>

  <section aria-labelledby="wf-h" style="display:flex; flex-direction:column; gap:12px">
    <div><h2 id="wf-h">What repeats</h2><div class="sm muted">Patterns in what you did this week, ranked by time spent. A record, not suggestions: the ones an AI could take over are in the <a href="#ai-tasks" style="color:var(--ok)">AI Tasks</a> tab.</div></div>
    {''.join(card_html) or '<p class="empty">No workflows found yet. Run <code>sh dev.sh surface --analyze</code>.</p>'}
  </section>

</main>
<main data-panel="agents" hidden>
  {agents_html}
</main>
<main data-panel="ai-tasks" hidden>
  {ait_html}
</main>
<script>
function showTab() {{
  const name = ['#ai-tasks', '#agents'].includes(location.hash) ? location.hash.slice(1) : 'surface';
  document.querySelectorAll('[data-panel]').forEach(p => p.hidden = p.dataset.panel !== name);
  document.querySelectorAll('[data-tab]').forEach(t => t.setAttribute('aria-selected', t.dataset.tab === name));
  document.title = {{'ai-tasks': 'AI Tasks', 'agents': 'Agents'}}[name] || 'Surface';
}}
addEventListener('hashchange', () => {{ showTab(); scrollTo(0, 0) }});
showTab();
// "Memory updated Xm ago": live from the local server, else the time baked in when the page was built
const memEl = document.getElementById('mem-status');
function agoText(ts) {{
  if (!ts) return 'Memory not updated yet';
  const m = Math.max(0, Math.round((Date.now() / 1000 - ts) / 60));
  return 'Memory updated ' + (m < 1 ? 'just now' : m < 60 ? m + 'm ago' : Math.floor(m / 60) + 'h ' + (m % 60) + 'm ago');
}}
async function memStatus() {{
  let ts = Number(memEl.dataset.updated), waiting = null;
  try {{ const r = await fetch('/memory-status', {{cache: 'no-store'}}); if (r.ok) {{ const s = await r.json(); ts = s.updated; waiting = s.waiting; }} }} catch (e) {{}}
  memEl.textContent = agoText(ts);
  memEl.title = waiting === null ? '' : waiting + ' captures waiting for the next update (every 15 minutes, or every 80 captures)';
}}
memStatus(); setInterval(memStatus, 60000);
// Timeline / By hour (remembered per viewer)
function setView(v) {{
  document.querySelectorAll('.tview [data-view]').forEach(b => b.setAttribute('aria-selected', b.dataset.view === v));
  document.querySelectorAll('[data-pane]').forEach(p => p.hidden = p.dataset.pane !== v);
  try {{ localStorage.setItem('dayView', v); }} catch (e) {{}}
}}
document.querySelectorAll('.tview [data-view]').forEach(b => b.addEventListener('click', () => setView(b.dataset.view)));
try {{ const v = localStorage.getItem('dayView'); if (v) setView(v); }} catch (e) {{}}
</script>""" + ai_tasks_page.JS + """</body></html>"""
    OUT.write_text(page)
    print(f"{OUT}  · {len(cards)} workflows, {total_runs} runs, {fmt_minutes(total_active / 60)} active")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    end = dt.date.fromisoformat(args[0]) if args else dt.date.today()
    build(end, analyze="--analyze" in sys.argv)
