"""Today page: what you worked on by day / week / month, and the agent suggestions that came from that work.

Served by the board at /today (scripts/serve_board.py, its data through memory_api.py). The page (today.html) fetches /today-data, which is built here from the
memory files on every request: time blocks, day digests, work types and the agent items in the registry.
No AI calls here."""
import datetime as dt
import json
import re
import sqlite3
from pathlib import Path

import memory_build as M
import review
from workflows import claude

PAGE = Path(__file__).resolve().parent / "today.html"
from describe import DATA_DIR
PAUSED = DATA_DIR / "paused"                   # the recorder checks this file every loop (recorder.py)
DECISIONS = review.REG / "decisions.json"     # agent id -> "setup" | "watch" | "dismiss"
CHOICES = ("setup", "watch", "dismiss")



# the pattern agent's labels before 1 Dec, mapped to the current ones

def _hm(s):
    h, m = s.split(":")[:2]
    return int(h) * 60 + int(m)


def _sim_name(day):
    mk = M.day_dir(day) / "SIMULATED.json"
    if not mk.exists():
        return None
    try:
        return json.loads(mk.read_text()).get("sim") or "simulated"
    except Exception:
        return "simulated"


def day_steps(day, threads):
    """The day's steps (the facts: when, which app, what) with the thread each belongs to, if threaded."""
    ddir = M.day_dir(day)
    if not (ddir / "steps.tsv").exists():
        return []
    rows = [l.split("\t") for l in (ddir / "steps.tsv").read_text().splitlines()]
    rows = [f for f in rows if len(f) >= 3 and f[0][:2].isdigit()]
    tids = {}
    if (ddir / "step_threads.tsv").exists():                    # written in the same order as steps.tsv
        for k, l in enumerate((ddir / "step_threads.tsv").read_text().splitlines()):
            f = l.split("\t")
            if len(f) >= 3:
                tids[k] = f[2].strip()
    out = []
    for k, f in enumerate(rows):
        a, _, b = f[0].replace("-", "–").partition("–")
        try:
            s = _hm(a.strip())
            e = _hm(b.strip()) if b.strip()[:2].isdigit() else s + 1
        except ValueError:
            continue
        th = threads.get(tids.get(k, ""))
        out.append([s, max(s + 1, e), f[1], f[2], th["title"] if th else ""])
    return out


def memory_days():
    out = []
    return M.all_days()


def day_segments(day, area_index):
    """Non-overlapping [start_min, end_min, area_index] runs. Each minute is counted once: where blocks
    overlap, the one that started later wins (same rule as Surface's By hour view)."""
    owner = {}
    for b in sorted(review.read_blocks(day), key=lambda b: b["start"]):
        try:
            s, e = _hm(b["start"]), _hm(b["end"])
        except ValueError:
            continue
        for m in range(s, max(s + 1, e)):
            owner[m] = area_index(b["area"])
    segs = []
    for m in sorted(owner):
        i = owner[m]
        if segs and segs[-1][1] == m and segs[-1][2] == i:
            segs[-1][1] = m + 1
        else:
            segs.append([m, m + 1, i])
    return segs


def load_decisions():
    try:
        return json.loads(DECISIONS.read_text())
    except Exception:
        return {}


def set_decision(agent_id, choice):
    assert choice in CHOICES and (agent_id.startswith(("idea:", "job:")) or (review.ITEMS / f"{agent_id}.json").exists())
    d = load_decisions()
    d[agent_id] = {"choice": choice, "at": dt.datetime.now().isoformat(timespec="seconds")}
    DECISIONS.write_text(json.dumps(d, indent=1))


def agents():
    decisions = load_decisions()
    out = []
    for it in review.load_items().values():
        if it.get("type") != "agent":
            continue
        card = it.get("card") or {}
        out.append({
            "id": it["id"], "name": card.get("name") or it.get("name", it["id"]), "area": it.get("area", ""),
            "maturity": card.get("maturity") or it.get("maturity") or "emerging",
            "created": it.get("created") or it.get("first_seen"),
            "dates": sorted({r["date"] for r in it.get("runs", []) if r.get("date")}),
            "summary": card.get("summary") or it.get("summary", ""),
            "signals": it.get("signals", []),
            "watches": card.get("watches", []), "keeps": card.get("keeps", []),
            "does": card.get("does", []), "asks_you": card.get("asks_you", []),
            "why_now": card.get("why_now", ""), "to_mature": card.get("to_mature", ""),
            "minutes_per_week": card.get("minutes_per_week") or it.get("minutes_per_week"),
            "updates": it.get("card_updates", []),            # [{date, added: [...]}] (old registry, no longer written)
            "decision": (decisions.get(it["id"]) or {}).get("choice"),
        })
    return out


SIM_ROOT = Path.home() / ".day-recorder-sim"


def _roots(src=""):
    """(data dir, memory dir) for your own data, or for a simulation (?src=cs-week, like the /raw page)."""
    if not src:
        return M.DATA_DIR, M.MEMORY_DIR
    if "/" in src or src.startswith(".") or not (SIM_ROOT / src / "memory").is_dir():
        raise FileNotFoundError(src)
    return SIM_ROOT / src / "data", SIM_ROOT / src / "memory"


def _link(ln, franges):
    """A thread's link for its page: when, what, why, where, and the capture range of the block(s) behind it."""
    ids = [int(i) for i in ln.get("ids") or [] if str(i).isdigit()]
    rng = [r for i in ids for r in franges.get(ln.get("date"), []) if r[0] <= i <= r[1]]
    return {"d": ln.get("date", ""), "t": ln.get("time", ""), "what": ln.get("what", ""), "why": ln.get("reason", ""),
            "where": ln.get("where", ""), "step": "step" in str(ln.get("evidence", "")),
            "lo": min((r[0] for r in rng), default=min(ids, default=0)), "hi": max((r[1] for r in rng), default=max(ids, default=0))}


def _read_day_md(f):
    """One memory day file (memory/days/<date>.md): its header, headline and the "Blocks at a glance" lines.
    Each block line: "HH:MM–HH:MM  Title — what was done · #first–#last"."""
    lines = f.read_text().splitlines()
    out = {"active": "", "headline": "", "blocks": []}
    if lines and lines[0].startswith("# "):
        for part in lines[0].split(" · "):
            if part.startswith("active "):
                out["active"] = part[7:]
    i = 1
    while i < len(lines) and not lines[i].startswith("Blocks at a glance"):
        t = lines[i].strip()
        if t and not t.startswith("Week:") and not out["headline"]:
            out["headline"] = t
        i += 1
    for l in lines[i + 1:]:
        if not l.strip():
            break
        m = re.match(r"(\d\d:\d\d)[–-](\d\d:\d\d)\s+(.*)$", l)
        if not m:
            continue
        rest, first, last = m.group(3), None, None
        c = re.search(r"\s·\s#(\w+)[–-]#(\w+)\s*$", rest)
        if c:
            rest = rest[:c.start()]
            first = int(c.group(1)) if c.group(1).isdigit() else None
            last = int(c.group(2)) if c.group(2).isdigit() else None
        title, _, what = rest.partition(" — ")
        out["blocks"].append({"start": _hm(m.group(1)), "end": _hm(m.group(2)), "title": title.strip(),
                              "what": what.strip(), "first": first, "last": last})
    return out


def _steps(data_dir, day):
    """The day's steps (data/days/<date>/steps.tsv): [start_min, end_min, app, what]."""
    f = data_dir / "days" / day / "steps.tsv"
    out = []
    for l in (f.read_text().splitlines() if f.exists() else []):
        x = l.split("\t")
        if len(x) < 3 or not x[0][:2].isdigit():
            continue
        a, _, b = x[0].replace("-", "–").partition("–")
        try:
            st = _hm(a.strip())
            en = _hm(b.strip()) if b.strip()[:2].isdigit() else st + 1
        except ValueError:
            continue
        out.append([st, max(st + 1, en), x[1], x[2]])
    return out


def _json(f, default):
    try:
        return json.loads(f.read_text())
    except Exception:
        return default


NOT_IN_A_THREAD = "other work, not in a thread"


CALL_RE = re.compile(r"\b(Zoom|Microsoft Teams|Teams|Google Meet|Meet –|FaceTime|Webex|[Hh]uddle)\b")


BROWSERS = ("Google Chrome", "Chrome", "Safari", "Arc", "Firefox", "Microsoft Edge", "Brave Browser")
SITES = [("salesforce", "Salesforce"), ("force.com", "Salesforce"), ("intercom", "Intercom"), ("atlassian", "Jira"),
         ("jira", "Jira"), ("mail.google", "Gmail"), ("docs.google", "Google Docs"), ("sheets.google", "Google Sheets"),
         ("calendar.google", "Google Calendar"), ("drive.google", "Google Drive"), ("notion", "Notion"),
         ("zendesk", "Zendesk"), ("stripe", "Stripe"), ("claude.ai", "Claude"), ("chatgpt", "ChatGPT"),
         ("github", "GitHub"), ("linkedin", "LinkedIn"), ("youtube", "YouTube"), ("bbc.co", "BBC"),
         ("outlook.office", "Outlook"), ("teams.microsoft", "Teams"), ("slack.com", "Slack"), ("figma", "Figma")]


def _app_name(app, url):
    """One name per app, and per website inside a browser (by its host)."""
    if app not in BROWSERS:
        return {"zoom.us": "Zoom", "Microsoft Outlook": "Outlook", "Microsoft Excel": "Excel",
                "Microsoft Word": "Word", "Microsoft Teams": "Teams"}.get(app, app)
    m = re.search(r"https?://([^/:]+)", url or "")
    host = m.group(1).lower() if m else ""
    for k, v in SITES:
        if k in host:
            return v
    host = re.sub(r"^www\d?\.", "", host)
    return host or app


def _apps(data_dir, day, active):
    """Minutes per app (and per website) on a day: the time from each capture to the next (at most 5 minutes) goes
    to its app, then the day is scaled to its active time, like the rest of the page."""
    db = data_dir / "events.db"
    if not db.exists():
        return {}
    # a finished day's seconds per app never change: kept in cache/apps/<day>.json (the events table has no time
    # index, so reading a day scans every capture); today's is always read fresh
    cf = data_dir / "cache" / "apps" / f"{day}.json"
    done = day < dt.date.today().isoformat()
    sec = _json(cf, None) if done else None
    if sec is None:
        import sqlite3
        t0 = dt.datetime.fromisoformat(day).timestamp()
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
            rows = con.execute("select ts, app, url from events where ts >= ? and ts < ? and app is not null and app != '' "
                               "order by ts", (t0, t0 + 86400)).fetchall()
            con.close()
        except Exception:
            return {}
        sec = {}
        for (t, app, url), (t2, _, _) in zip(rows, rows[1:]):
            n = _app_name(app, url)
            sec[n] = sec.get(n, 0) + min(t2 - t, 300)
        if done:
            try:
                cf.parent.mkdir(parents=True, exist_ok=True)
                tmp = cf.with_suffix(".tmp")
                tmp.write_text(json.dumps(sec))
                tmp.replace(cf)
            except OSError:
                pass
    tot = sum(sec.values())
    if not tot:
        return {}
    out = {n: round(active * v / tot) for n, v in sec.items()}
    return {n: v for n, v in sorted(out.items(), key=lambda x: -x[1]) if v}


def _auto(data_dir, src):
    """The automatic runs' last check (auto.py) and today's AI spend: real data only."""
    if src:
        return None
    try:
        import spend
        st = _json(data_dir / "auto_state.json", {})
        return {"spent": spend.today_total(), "by": spend.by_stage(),
                "notes": {k: (st.get(k) or {}).get("note", "") for k in ("day", "threads", "agents", "maps")},
                "at": {k: (st.get(k) or {}).get("at", "") for k in ("day", "threads", "agents", "maps")},
                "find": _find_status()}
    except Exception:
        return None


def _first_topics(data_dir, src, days):
    """Before the first day has any topics: when they are expected (epoch seconds), or None."""
    if src or days:
        return None
    try:
        import live_status
        return live_status.live(data_dir=data_dir)["topics_at"]
    except Exception:
        return None


def _find_status():
    """The suggested agents' schedule (auto.py), or None with an app from before it had one: no Run now then."""
    try:
        import auto
        return auto.find_status()
    except Exception:
        return None


def _parts(blocks, bullets):
    """The day page's parts of the day (review.PARTS, by when each block starts): [{name, start, end, min, bullets}].
    Bullets come from the day's digest (review.day_digest); a part it hasn't summarised yet (an older digest, or
    blocks since its last run) gets the titles of its longest blocks instead, with "auto": true."""
    out = []
    for b in blocks:                                   # [start, end, title, what, thread, topic], in time order
        name = review.part_of(b[0])
        if not out or out[-1]["name"] != name:
            out.append({"name": name, "start": b[0], "end": b[1], "min": 0, "_t": {}})
        p = out[-1]
        p["end"] = max(p["end"], b[1])
        p["min"] += max(0, b[1] - b[0])
        p["_t"][b[2]] = p["_t"].get(b[2], 0) + max(0, b[1] - b[0])
    for p in out:
        t = p.pop("_t")
        got = [str(x) for x in (bullets.get(p["name"]) or []) if str(x).strip()][:4]
        p["bullets"] = got or [k for k, _ in sorted(t.items(), key=lambda kv: -kv[1])[:3]]
        p["auto"] = not got
    return out


def _block_extras(data_dir, day):
    """start time -> (where, audio) from data/days/<date>/blocks.tsv, to spot calls and meetings."""
    f = data_dir / "days" / day / "blocks.tsv"
    out = {}
    for l in (f.read_text().splitlines() if f.exists() else []):
        x = l.split("\t")
        if len(x) > 9 and x[0][:2].isdigit():
            out.setdefault(x[0].strip(), (x[9].strip(), x[11].strip() if len(x) > 11 else ""))
    return out


def _active_min(s):
    m = re.match(r"(?:(\d+)h)?\s*(?:(\d+)m)?", (s or "").strip())
    return (int(m.group(1) or 0) * 60 + int(m.group(2) or 0)) if m else 0


def _not_in_blocks(data_dir, day, blocks, until):
    """The day's active minutes after its last block: work the hourly update hasn't put in blocks yet. Shown as not
    sorted yet, not spread over the topics from before it. Only a day that can still have some is looked up. until: when the day's file, and so its active time, was written."""
    last = max((b["last"] or b["first"] or 0 for b in blocks), default=0)
    if not last or day < (dt.date.today() - dt.timedelta(days=1)).isoformat():
        return 0
    d0 = dt.datetime.combine(dt.date.fromisoformat(day), dt.time()).timestamp()
    try:
        con = sqlite3.connect(f"file:{data_dir / 'events.db'}?mode=ro", uri=True, timeout=5)
        try:       # minutes as in the day's own active time (memory_build.write_day_views), without the last block's
            mins = lambda op: {m for m, in con.execute(
                f"select distinct cast(ts/60 as int) from events where ts>=? and ts<? and id{op}? and kind in "
                "('capture','click','switch','shortcut','copy')", (d0, min(d0 + 86400, until), last))}
            return len(mins(">") - mins("<="))
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def view(src=""):
    """The Watch tab (today.html): one week at a time, built from the memory files as they are laid out now.
         memory/days/<date>.md        active time, headline, "Blocks at a glance"
         data/days/<date>/blocks.tsv  where each block happened (to spot calls and meetings)
         data/inferred_threads.json   threads (the look-back agent's), with status, waiting on, now
         data/inferred_predictions.json  a likely next step per thread, used only if made after its last day
         data/agent_ideas.json        the suggested agents (mac/agent_ideas.py), each with its deep dive
       The threads and predictions are read through memory_build's load_* functions, which fall back to the old inferred_paths.json /
       inferred_jobs.json and old keys.
       Time: each minute of a day goes to the block that started last (blocks overlap), then the day is scaled so
       it adds up to the day's active time. A block belongs to the thread whose links cite its captures.
       Listening in the background (topics.json's "listened": a video or call playing while they did something
       else) is per topic on top of that, never in it: a topic's minutes when one of its sources played and none
       of its own blocks did (tlisten), and each source with when it played (heard)."""
    data_dir, mem = _roots(src)
    tj = M.load_threads(data_dir)
    threads, skipped = tj.get("threads", []), tj.get("skipped", [])
    preds = M.load_predictions(data_dir)
    topics = _json(data_dir / "topics.json", {})       # tags.py: every tagged block -> one topic -> one area
    tdays = topics.get("days", {})
    cites = {}
    for p in threads:
        for ln in p.get("links", []):
            for i in ln.get("ids", []):
                cites.setdefault(ln.get("date"), []).append((i, p["id"]))

    def thread_of(day, b):
        if b["first"] is None:
            return ""
        for i, pid in cites.get(day, []):
            if b["first"] <= i <= (b["last"] or b["first"]):
                return pid
        return ""

    days, mins = {}, {}
    franges = {}                                         # day -> [(first, last) capture of each block]: a link's block
    ptopic = {}                                          # thread -> {topic: blocks}, from its linked blocks
    for f in sorted((mem / "days").glob("????-??-??.md")):
        day = f.stem
        md = _read_day_md(f)
        extras = _block_extras(data_dir, day)
        blocks, owner, towner, calls = [], {}, {}, []
        franges[day] = [(b["first"], b["last"] or b["first"]) for b in md["blocks"] if b["first"] is not None]
        assigned = (tdays.get(day) or {}).get("assigned", {})
        for b in sorted(md["blocks"], key=lambda b: b["start"]):
            pid = thread_of(day, b)
            tid = assigned.get(str(b["first"]), "") if b["first"] is not None else "unsorted"   # no capture: can't be sorted
            if pid and tid:
                ptopic.setdefault(pid, {})[tid] = ptopic.setdefault(pid, {}).get(tid, 0) + 1
            blocks.append([b["start"], b["end"], b["title"], b["what"], pid, tid, ""])
            for m in range(b["start"], max(b["start"] + 1, b["end"])):
                owner[m] = pid
                towner[m] = tid
            where, audio = extras.get(f"{b['start'] // 60:02d}:{b['start'] % 60:02d}", ("", ""))
            if CALL_RE.search(where) or "on the call" in audio:
                calls.append([b["start"], b["end"], b["title"], where.split(" | ")[0]])
        active = _active_min(md["active"]) or len(owner)
        late = min(active, _not_in_blocks(data_dir, day, md["blocks"], f.stat().st_mtime)) if owner else 0
        k = (active - late) / max(1, len(owner))
        per = {"": late} if late else {}
        for m, pid in owner.items():
            per[pid] = per.get(pid, 0) + k
        per = {pid: round(v) for pid, v in per.items()}
        tper = {"": late} if late else {}
        for m, tid in towner.items():
            tper[tid] = tper.get(tid, 0) + k
        tper = {tid: round(v) for tid, v in tper.items()}
        tl, heard = {}, []
        for h in (tdays.get(day) or {}).get("listened") or []:
            tid, spans = h.get("topic"), h.get("spans") or []
            if not tid or not spans:
                continue
            tl.setdefault(tid, set()).update(m for a, z in spans for m in range(a, z) if towner.get(m) != tid)
            heard.append([tid, h.get("app", ""), h.get("title", ""), spans[0][0], spans[-1][1], h.get("min", 0)])
        tlisten = {tid: len(ms) for tid, ms in tl.items() if ms}
        for pid, v in per.items():
            mins[pid] = mins.get(pid, 0) + v
        first = min((b["start"] for b in md["blocks"]), default=0)
        last = max((b["end"] for b in md["blocks"]), default=0)
        dg = _json(data_dir / "days" / day / "digest.json", {})
        days[day] = {"active": active, "span": [first, last], "headline": md["headline"] or dg.get("headline", ""), "blocks": blocks,
                     "parts": _parts(blocks, dg.get("parts") or {}),
                     "calls": calls, "per": per, "tper": tper, "tlisten": tlisten, "heard": heard, "apps": _apps(data_dir, day, active), "topics_done": day in tdays, "sim": bool(src) or bool(_sim_name(dt.date.fromisoformat(day)))}

    out_threads = []
    for p in threads:
        st = (p.get("status") or "").strip()
        state = "done" if st == "done" else "wait" if st.startswith("waiting") else "you"
        pr = preds.get(p["id"]) or {}
        likely = (pr.get("likely") or [{}])[0]
        fresh = str(pr.get("asof") or "")[:10] >= max(p.get("days") or [""])
        out_threads.append({"id": p["id"], "title": p.get("title", ""), "state": state,
                       "waiting_on": p.get("waiting_on") or (st[len("waiting on "):] if st.startswith("waiting on ") else ""),
                       "now": p.get("now", ""), "bucket": p.get("bucket") or "", "kind": p.get("kind", ""),
                       "days": sorted(p.get("days", [])), "min": mins.get(p["id"], 0),
                       "topic": max(ptopic[p["id"]], key=ptopic[p["id"]].get) if p["id"] in ptopic else "",
                       "next": likely.get("label", "") if likely and fresh else "",
                       "topics": ptopic.get(p["id"], {}), "links": [_link(ln, franges) for ln in p.get("links", [])]})
    by_id = {x["id"]: x for x in out_threads}
    status = _json(M.STATUS, {}) if not src else {}
    home, folder = str(Path.home()), str(mem)
    last = max(days) if days else dt.date.today().isoformat()
    return {"today": dt.date.today().isoformat() if not src else last, "src": src, "days": days, "threads": out_threads,
            "agent_ideas": with_deep(ideas_now(data_dir, mem), mem, _json(data_dir / "agent_ideas_weeks.json", {}), data_dir),   # the weekly agent finder (mac/agent_ideas.py), each with its deep dive
            "topics": {k: {"name": v.get("name", ""), "area": v.get("area", ""), "about": v.get("about", "")}
                       for k, v in topics.get("topics", {}).items()},
            "areas": [a.get("name", "") for a in topics.get("areas", [])],
            "skipped": [{"date": x.get("date", ""), "time": x.get("time", ""), "title": x.get("title", ""), "why": x.get("why", "")} for x in skipped],
            "runs": {"lookback": tj.get("found")},
            "auto": _auto(data_dir, src),
            "first_topics": _first_topics(data_dir, src, days),
            "memory_dir": "~" + folder[len(home):] if folder.startswith(home) else folder,
            # how to run an agent by hand on this data (the idea page's "Copy the command")
            "run_prefix": "cd " + _tilde(Path(__file__).resolve().parent) + " && DAY_RECORDER_DATA=" + _tilde(data_dir)
                          + " " + _tilde(Path.home() / ".delegate" / ".venv" / "bin" / "python"),
            # the toolbar's "Install on a Mac": one command that installs Delegate from this folder
            "install_cmd": "sh " + _tilde(Path(__file__).resolve().parent / "v2" / "install.sh").replace(" ", "\\ "),
            "memory_updated": status.get("updated"), "paused": PAUSED.exists(), "paused_until": paused_until()}


# ---- the agent being built from an idea: its own folder in the memory folder, worked on by the Investigate and
# Ask you agents (prompts/investigate.md, prompts/ask-you.md), which the user starts by pasting one line into Claude.
#   memory/agents/<slug>/agent.json           the idea and its map, written when Investigate is started
#   memory/agents/<slug>/cases.json           the threads it was learned from, written then too
#   memory/agents/<slug>/INVESTIGATION.md     the Investigate agent's plan, findings, questions and log
#   memory/agents/<slug>/investigation.json   what the page shows; the Ask you agent adds each answer to it
#   memory/agents/<slug>/ANSWERS.md           the user's answers, as rules
PROMPTS = Path(__file__).resolve().parent / "prompts"
AGENT_FILES = ("INVESTIGATION.md", "ANSWERS.md")


def agent_slug(name):
    import re
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "agent"


def agent_dir(mem, aid):
    """An older agent idea's folder (memory/agents/, from the agent finder before agent_ideas.py): the real folder
    whose agent.json names this id, or None. Read only: kept for the workflows built from one (the Build page's
    "How it was built", under Versions)."""
    root = mem / "agents"
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        if d.is_dir() and not d.is_symlink() and _owner(d) == aid:
            return d
    d = mem / "agent-ideas" / aid   # an idea built from the Agents page: build.json's agent_id is its folder's name
    if "/" not in aid and not aid.startswith(".") and (d / "agent.json").is_file() and not d.is_symlink():
        if (_json(d / "build.json", {}) or {}).get("change") or not (d / "build.json").exists():
            # an improvement's deep dive has since started there: the build's own one was kept in earlier/
            for e in sorted((d / "earlier").glob("*/build.json"), reverse=True):
                if not (_json(e, {}) or {}).get("change"):
                    return e.parent
        return d
    return None


def _owner(d):
    """The agent id a folder belongs to (its agent.json), or "" when it has none."""
    try:
        return json.loads((d / "agent.json").read_text()).get("id") or ""
    except (OSError, ValueError):
        return ""


def _still_built(built):
    """build.json's "built", only while that workflow's skill is still there: a workflow deleted since is ready to
    build again, not a link to nothing on the Build page."""
    if isinstance(built, list):   # an agent that does several things: built while every one of them is
        return built if built and all(_still_built(x) for x in built) else None
    if not built or not built.get("skill"):
        return built
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import paths
    except Exception:
        return built
    dirs = [getattr(paths, k, None) for k in ("USER_SKILLS", "SKILLS")]
    return built if any(d and (Path(d) / built["skill"] / "SKILL.md").exists() for d in dirs) else None


def _built_from(aid):
    """A workflow built from this agent some other way (the Build page's "add workflow … (from agent idea …)", or by
    hand): its board definition names the agent in from_agent. Only while its skill is still there."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import paths
        defs = Path(paths.BOARD_DEFS or "")
    except Exception:
        return None
    if not aid or not defs.is_dir():
        return None
    for f in sorted(defs.glob("*.json")):
        try:
            ws = (json.loads(f.read_text()).get("workflows") or [])
        except Exception:
            continue
        for w in ws:
            if isinstance(w, dict) and w.get("from_agent") == aid:
                b = _still_built({"workflow": w.get("id") or f.stem, "skill": f.stem, "version": "",
                                  "name": w.get("name") or "", "desc": w.get("desc") or "",
                                  "steps": [x.get("title") for x in w.get("steps") or [] if isinstance(x, dict) and x.get("title") and not x.get("on")]})
                if b:
                    return b
    return None


def built_story(src, aid):
    """The Build page's Versions tab (How it was built) and suggested updates, for a workflow built from an agent idea (its board definition's from_agent): how it
    was built, read from the agent's folder (agent.json, investigation.json, build.json), and the updates Memory
    suggests for it (suggestions.json in the folder: {"items": [{"id", "title", "detail", "step", "status"}]}, open
    ones only). None when the folder isn't there."""
    data_dir, mem = _roots(src)
    d = agent_dir(mem, aid)
    if not d:
        return None
    a = _json(d / "agent.json", {})
    if d.parent.name == "agent-ideas" or d.parent.name == "earlier":
        return _built_from_idea(d, a)
    idea, inv, b = a.get("idea") or {}, _json(d / "investigation.json", {}), _json(d / "build.json", {})
    f = idea.get("facts") or {}
    cases = [c.get("title") for c in _json(d / "cases.json", {}).get("cases", []) if c.get("title")]
    built_at = dt.datetime.fromtimestamp((d / "build.json").stat().st_mtime).isoformat(timespec="minutes") \
        if (d / "build.json").exists() else ""
    sg = [s for s in _json(d / "suggestions.json", {}).get("items", []) if s.get("status", "open") == "open"]
    return {
        "agent": idea.get("title") or idea.get("name") or aid, "folder": _tilde(d) + "/",
        "files": [x for x in AGENT_FILES if (d / x).exists()],
        "observed": {"first": f.get("first") or "", "last": f.get("last") or "", "blocks": f.get("blocks") or 0,
                     "min_per_week": f.get("your_min_per_week") or f.get("min_per_week") or 0, "cases": cases},
        "investigated": {"started": inv.get("started") or "", "updated": inv.get("updated") or "",
                         "sources": [s.get("name") for s in inv.get("sources") or [] if s.get("use", True) and s.get("name")],
                         "found": [k.get("text") for k in inv.get("key_findings") or [] if k.get("text")]},
        "asked": [{"q": q.get("q"), "a": q.get("answer") or "", "by": q.get("by") or ""}
                  for q in inv.get("questions") or [] if q.get("q")],
        "built": {"at": built_at, "when": (b.get("trigger") or {}).get("when") or "",
                  "steps": [x for x in [(b.get("trigger") or {}).get("get_title")] + [s.get("title") for s in b.get("steps") or []] if x],
                  "dropped": (b.get("design") or {}).get("dropped") or []},
        "suggestions": sg, "past": past_items(d)}


def _built_from_idea(d, a):
    """built_story for an idea built from the Agents page: agent.json (the finder's idea), deep_dive.json (what the
    deep dive found) and build.json (one or several things, each with its trigger and steps)."""
    if d.parent.name == "earlier":   # the build's deep dive, kept when an improvement's started
        a = _json(d / "agent.json", None) or _json(d.parent.parent / "agent.json", {}) or a
    idea, dd, b = a.get("idea") or {}, _json(d / "deep_dive.json", {}), _json(d / "build.json", {})
    days = sorted(idea.get("days") or [])
    mins = sum((idea.get("minutes") or {}).values()) if isinstance(idea.get("minutes"), dict) else 0
    weeks = max(1, len(days) / 5) if days else 1
    things = b.get("things") or ([b] if b else [])
    when = " · ".join(x for x in ((t.get("trigger") or {}).get("when") or (t.get("trigger") or {}).get("name") or ""
                                  for t in things) if x)
    built_at = dt.datetime.fromtimestamp((d / "build.json").stat().st_mtime).isoformat(timespec="minutes") \
        if (d / "build.json").exists() else ""
    sg = [s for s in _json(d / "suggestions.json", {}).get("items", []) if s.get("status", "open") == "open"]
    return {
        "agent": b.get("agent") or a.get("name") or idea.get("name") or d.name, "folder": _tilde(d) + "/",
        "files": [x for x in ("deep_dive.json", "build.json") if (d / x).exists()],
        "observed": {"first": days[0] if days else "", "last": days[-1] if days else "",
                     "blocks": len(idea.get("covers") or []), "min_per_week": round(mins / weeks),
                     "cases": [f"{c.get('key', '')}: {c.get('what', '')}".strip(": ") for c in dd.get("cases") or []
                               if c.get("key") or c.get("what")]},
        "investigated": {"started": dd.get("started") or "", "updated": dd.get("updated") or "",
                         "sources": list(dict.fromkeys(w.get("source") for w in dd.get("work") or [] if w.get("source"))),
                         "found": [f.get("text") for f in dd.get("found") or [] if f.get("text")]},
        "asked": [{"q": x.get("text"), "a": "", "by": "a guess to check"} for x in dd.get("assumed") or []
                  if x.get("text") and x.get("basis") != "yours"],
        "built": {"at": built_at, "when": when,
                  "steps": [s.get("title") for t in things for s in t.get("steps") or [] if s.get("title")],
                  "dropped": []},
        "suggestions": sg, "past": past_items(d)}


def improving(src, skill):
    """The Build page's side of an improvement: the agent finder's ideas that change this workflow (agent_ideas.json,
    target kind workflow, name = its skill), each with what it would change and the link to its idea page."""
    data_dir, mem = _roots(src)
    ai = with_deep(_json(data_dir / "agent_ideas.json", {}), mem, None, data_dir)
    out = []
    for a in ai.get("agents", []):
        t = a.get("target") or {}
        if t.get("kind") != "workflow" or t.get("name") != skill or a.get("made"):
            continue
        dd = a.get("deep") or {}
        sug = dd.get("suggest") or {}
        u = a.get("update")
        if a.get("dismissed"):
            continue
        out.append({"name": a.get("name", ""), "summary": sug.get("short") or a.get("summary", ""), "update": u,
                    # the strip's Draft N changes: make_start writes the ticked ones and the note, this line starts it
                    "line": make_line(a.get("name", ""), deep_folder(mem, a.get("name", ""))) if u else "",
                    "make": made_of(data_dir, deep_folder(mem, a.get("name", "")), u) if u else None,
                    "missing": a.get("missing", ""), "changes": [o.get("do") for o in a.get("options") or [] if o.get("do")],
                    "saves_min_week": a.get("min_per_week") or 0, "deep": bool(dd.get("done") or sug)})
    return out


def skill_names(data_dir, skill):
    """A workflow's skill name and the ones it had before (a new workflow is renamed when it is published), so what the
    person turned down stays turned down."""
    out = {skill}
    for f in sorted((data_dir / "known_workflows").glob("*.json")):
        for w in _json(f, {}).get("workflows") or []:
            if w.get("skill") == skill:
                out |= set(w.get("was") or [])
    return out


def dismissed(mem, names):
    """The changes the person dismissed on a workflow's Suggested update: agent-ideas/dismissed.json, one {skill, what,
    where, why, at} each. The agent finder reads it too, so it doesn't suggest them again."""
    return [x for x in _json(mem / "agent-ideas" / "dismissed.json", []) if x.get("skill") in names and x.get("what")]


def _same(a, b):
    return " ".join(str(a).lower().split()).rstrip(".") == " ".join(str(b).lower().split()).rstrip(".")


def _run_suggestion(data_dir, skill, what, status):
    """The same choice on a suggestion one of the agent's own runs made (its folder's knowledge-suggestions): the
    Overview lists those beside Memory's, so dismissing or bringing one back is kept there too."""
    for f in sorted((data_dir / "known_workflows").glob("*.json")):
        d = _json(f, {})
        if not any(w.get("skill") == skill for w in d.get("workflows") or []):
            continue
        p = Path(d.get("project") or "") / ".delegate-data" / "history" / "knowledge-suggestions" / f"{skill}.json"
        xs = _json(p, [])
        hit = [x for x in xs if _same(x.get("text", ""), what) and x.get("status") in ("new", "dismissed") and x.get("status") != status]
        if hit:
            for x in hit:
                x["status"] = status
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(xs, indent=1, ensure_ascii=False))
            tmp.replace(p)


def set_change(src, skill, what, status, why="", where=""):
    """Dismiss one change of a suggested update (again with a why: its reason), or open: bring it back. Says whether the
    change is in what Memory suggests now ("now"): one brought back after the finder moved on isn't."""
    import fcntl
    what = what.strip()
    if status not in ("dismissed", "open") or not skill or not what:
        raise ValueError(status)
    data_dir, mem = _roots(src)
    f, names = mem / "agent-ideas" / "dismissed.json", skill_names(data_dir, skill)
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f.with_suffix(".lock"), "w") as lock:   # each request is its own process: one at a time
        fcntl.flock(lock, fcntl.LOCK_EX)
        xs = _json(f, [])
        old = next((x for x in xs if x.get("skill") in names and _same(x.get("what", ""), what)), None)
        xs = [x for x in xs if x is not old]
        if status == "dismissed":
            xs.append({"skill": skill, "what": what, "where": where or (old or {}).get("where", ""), "why": why,
                       "at": (old or {}).get("at") or dt.datetime.now().isoformat(timespec="seconds")})
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(xs, indent=1, ensure_ascii=False))
        tmp.replace(f)
    _run_suggestion(data_dir, skill, what, "dismissed" if status == "dismissed" else "new")
    return {"ok": True, "now": any(_same(what, w) for x in improving(src, skill)
                                   for w in [r["what"] for r in (x["update"] or {}).get("changes") or []] + [x["summary"]])}


def past_changes(src, skill):
    """A workflow's Past suggestions from the agent finder, newest first: the changes dismissed (dismissed.json) and the
    ones made (each idea folder's made.json; its make.json says which changes, when it is that one)."""
    data_dir, mem = _roots(src)
    names = skill_names(data_dir, skill)
    out = [{"what": x["what"], "where": x.get("where", ""), "why": x.get("why", ""), "at": x.get("at", ""), "status": "dismissed"}
           for x in dismissed(mem, names)]
    for f in sorted((mem / "agent-ideas").glob("*/made.json")):
        items = [x for x in (_json(f, {}) or {}).get("items") or [] if x.get("skill") in names]
        mk = _json(f.parent / "make.json", {}) or {}
        for i, x in enumerate(items):
            at, rows = str(x.get("at", "")), []
            if i == len(items) - 1 and mk.get("skill") in names and mk.get("status") == "done" and str(mk.get("started", ""))[:16] <= at[:16]:
                gone = set((mk.get("implement") or {}).get("off") or [])
                rows = [{"what": c["what"], "where": " \u00b7 ".join(y for y in (c.get("for"), c.get("step")) if y)}
                        for c in mk.get("changes") or [] if c.get("what") and c["what"] not in gone and not c.get("already")]
            for r in rows or ([{"what": x["summary"], "where": ""}] if x.get("summary") else []):
                out.append({**r, "why": "", "at": at, "status": "used"})
    return sorted(out, key=lambda x: x["at"], reverse=True)


def past_items(d):
    """The same, for a built agent's own suggestions.json: the ones dismissed or fixed."""
    xs = _json(d / "suggestions.json", {}).get("items", [])
    return [{"id": x.get("id"), "what": x.get("title", ""), "where": x.get("step", ""), "why": x.get("why", ""), "at": x.get("at", ""),
             "status": "used" if x["status"] == "fixed" else "dismissed"} for x in xs if x.get("status") in ("dismissed", "fixed")]


def set_suggestion(src, aid, sid, status, why=""):
    """Dismiss (or mark fixed) one of Memory's suggestions for a built agent: its status and why stay in
    suggestions.json, so the suggest stage won't raise the same thing again."""
    if status not in ("dismissed", "fixed", "open"):
        raise ValueError(status)
    data_dir, mem = _roots(src)
    d = agent_dir(mem, aid)
    if not d:
        raise KeyError(aid)
    f = d / "suggestions.json"
    S = _json(f, {})
    hit = next((x for x in S.get("items", []) if x.get("id") == sid), None)
    if not hit:
        raise KeyError(sid)
    hit.update(status=status, why=why[:300], at=dt.datetime.now().isoformat(timespec="minutes"))
    f.write_text(json.dumps(S, indent=1, ensure_ascii=False))
    return hit


def ready_to_build(src=""):
    """+ Build's From your memory: the suggested agents (agent_ideas.py) whose deep dive has written build.json for a
    new workflow (not a change to one) and that aren't built yet, each with its Build it line's folder."""
    data_dir, mem = _roots(src)
    out = []
    for a in ideas_now(data_dir, mem).get("agents") or []:
        d = deep_folder(mem, a.get("name") or "")
        b = _json(d / "build.json", None)
        if not b or b.get("change") or _still_built(b.get("built")) or _built_from(a["name"]):
            continue
        sug = (_json(d / "deep_dive.json", {}) or {}).get("suggest") or {}
        out.append({"id": a["name"], "name": a["name"], "folder": _tilde(d) + "/",
                    "does": sug.get("short") or sug.get("does") or a.get("summary", ""),
                    "when": (b.get("trigger") or {}).get("when") or ""})
    return out


def _idea_kinds(m):
    """A deep dive's kinds, as the Watch page splits them (agThings): the map's first route under its trigger, then
    each route with a trigger of its own; the other routes are their off-path ways (by "of", else the first)."""
    routes = (m or {}).get("routes") or []
    if not routes:
        return []
    main, rest = routes[0], routes[1:]
    own = [r for r in rest if r.get("trigger")]
    things = [((m.get("trigger") or {}), main)] + [(r["trigger"], r) for r in own]
    out = []
    for i, (t, r) in enumerate(things):
        label = t.get("label") or r.get("label") or "Usually"
        ways = [w.get("label", "") for w in rest if not w.get("trigger") and ((w.get("of") == label) if w.get("of") else i == 0)]
        out.append({"label": label, "what": t.get("what", ""), "where": t.get("where", ""), "takes": r.get("takes", ""),
                    "ends": r.get("ends", ""), "by": r.get("handled_by", ""), "from_cases": r.get("from_cases") or r.get("seen_in") or [],
                    "ways": [w for w in ways if w],
                    "steps": [{"label": x.get("label", ""), "by": x.get("by", ""), "who": x.get("who", ""), "what": x.get("what", ""),
                               "where": x.get("where", ""), "asks": x.get("asks", ""), "waits": x.get("waits", "")}
                              for x in r.get("steps") or [] if isinstance(x, dict)]})
    return out


def _idea_paths(m):
    """A deep dive's paths, every route of its map as the Build page's idea page shows a job's: when it starts (its own
    trigger, else the map's for the first route, else the moment it branches), its steps, where it ends and the days
    it was seen on (the times it learned from)."""
    m = m or {}
    out = []
    for i, r in enumerate(m.get("routes") or []):
        if not isinstance(r, dict):
            continue
        t = r.get("trigger") or (m.get("trigger") if i == 0 else None) or {}
        out.append({"label": r.get("label") or "Usually", "when": t.get("label") or r.get("when") or "",
                    "own": bool(r.get("trigger")) or i == 0, "from": r.get("from", ""), "rejoins": r.get("rejoins", ""),
                    "ends": r.get("ends", ""), "seen_in": [x for x in r.get("seen_in") or r.get("from_cases") or [] if isinstance(x, str)],
                    "steps": [{"label": x.get("label", ""), "by": x.get("by", ""), "who": x.get("who", ""), "what": x.get("what", ""),
                               "where": x.get("where", ""), "asks": x.get("asks", ""), "waits": x.get("waits", "")}
                              for x in r.get("steps") or [] if isinstance(x, dict)]})
    return out


def builder_ideas(src=""):
    """The Build page's Ideas: every suggested agent (agent_ideas.py) as its page there needs it, before it is built.
    stage 1 = Look into it (no deep dive yet, or one under way), 2 = What I'd build (the deep dive is done). "listed":
    shown under Ideas in the side bar (a deep dive started); the rest open from Memory's cards. An idea built into a
    workflow (its skill still there) is left out: the Build page shows the workflow instead, unless the idea now changes a
    workflow (the finder's "improves"): then it is that update's page, kind "change". Reads only."""
    data_dir, mem = _roots(src)
    ai = with_deep(ideas_now(data_dir, mem), mem, None, data_dir)
    out = []
    for a in ai.get("agents") or []:
        nm = a.get("name") or ""
        d = deep_folder(mem, nm)
        b = _json(d / "build.json", None)
        imp = a.get("status") == "improves" and (a.get("target") or {}).get("kind") == "workflow"
        if not imp and ((b and not b.get("change") and _still_built(b.get("built"))) or _built_from(d.name)):
            continue   # built, and nothing to change: the Build page shows the workflow; an update to it has its own page here
        dd = a.get("deep") or {}
        sug, case, ic = dd.get("suggest") or {}, dd.get("case") or {}, a.get("case") or {}
        stage = 2 if dd.get("status") == "done" else 1
        L = a.get("lines") or {}
        build = ""
        if not (a.get("change") or {}).get("skill"):
            build = (f'delegate build agent "{nm.replace(chr(34), chr(39))}": folder {a.get("folder", "")}' if b
                     else (L.get("chat", "").replace("Let's talk about the agent idea", "Build the agent idea").replace("(chat).", "(chat): build it.") if L.get("chat") else ""))
        cases = dd.get("cases") or [{"key": x.get("key", ""), "what": x.get("what", ""), "kind": x.get("kind", ""), "status": x.get("status", ""),
                                     "waiting_on": x.get("waiting_on", ""), "owed": x.get("owed", ""), "since": x.get("since", "")}
                                    for x in ic.get("list") or [] if isinstance(x, dict)]
        dd_cases = [x for x in dd.get("cases") or [] if isinstance(x, dict)]   # once the deep dive read the cases, its counts
        rough = []
        for k in ic.get("kinds") or []:
            if not isinstance(k, dict):
                continue
            n = sum(1 for x in dd_cases if str(x.get("kind", "")).lower() == str(k.get("name", "")).lower())
            rough.append({"label": k.get("name", ""), "n": n or k.get("cases", ""), "rough": not n})   # none under that name: the finder's
        kinds = _idea_kinds(dd.get("map")) if stage == 2 else []
        out.append({
            "name": nm, "slug": d.name, "folder": a.get("folder", ""), "topic": a.get("topic", ""), "business": a.get("business", ""), "shape": a.get("shape", ""),
            "status": a.get("status", ""), "summary": a.get("summary", ""), "stakes": a.get("stakes") or {},
            "seen_days": len(a.get("days") or []) if isinstance(a.get("days"), list) else a.get("n_days") or 0,
            "stage": stage, "deep": dd.get("status", "") if dd else "", "deep_now": dd.get("now", ""), "listed": bool(dd) or bool(b),
            "first_goal": (nm + ": " + (a.get("summary") or "")[:1].lower() + (a.get("summary") or "")[1:]).rstrip("."),
            "goal": dd.get("goal") or (nm + ": " + (a.get("summary") or "")[:1].lower() + (a.get("summary") or "")[1:]).rstrip("."),
            "note": dd.get("note", ""), "short": sug.get("short", ""), "explainer": sug.get("explainer", ""), "saves": sug.get("saves", ""),
            "needs": [{"app": x.get("app", ""), "ok": bool(x.get("ok"))} for x in sug.get("needs") or [] if isinstance(x, dict)],
            "runs": [{"when": x.get("when", ""), "does": x.get("does", ""), "why": x.get("why", ""), "how_soon": x.get("how_soon", ""), "watches": x.get("watches", "")} for x in case.get("runs") or [] if isinstance(x, dict)],
            "kinds": kinds, "rough_kinds": rough,
            "cases": [{k: x.get(k, "") for k in ("key", "what", "kind", "status", "waiting_on", "owed", "since", "due")} for x in cases if isinstance(x, dict)],
            # the deep dive as it goes and what it settled: its plan (each step todo / now / done / blocked), what it
            # noticed, and each decision with its reason ("yours": your work settles it; "mine": nothing to go on)
            "plan": [{"t": x.get("t", ""), "d": x.get("d", ""), "st": x.get("st", "")} for x in dd.get("plan") or [] if isinstance(x, dict)],
            "found": [{"text": x.get("text", ""), "source": x.get("source", "")} for x in dd.get("found") or [] if isinstance(x, dict) and x.get("text")],
            "decided": [{k: x.get(k, "") for k in ("tag", "text", "kind", "basis", "from", "step")} for x in dd.get("assumed") or [] if isinstance(x, dict) and x.get("text")],
            "started": dd.get("started", ""),
            "seen": a.get("seen") or [], "ideas": [{"do": o.get("do", ""), "when": o.get("when", "")} for o in a.get("options") or [] if isinstance(o, dict)],
            "lines": {"chat": L.get("chat", ""), "deep": L.get("deep", ""), "build": build, "change": L.get("implement", ""),
                      # build.json written, not built: its plan on the board first (new_workflow.py from-agent --draft-only)
                      "plan": f'delegate draft agent "{nm.replace(chr(34), chr(39))}": folder {a.get("folder", "")}' if b and build else ""},
            # the default page fits every shape: a case tracker shows kinds and cases, a job its paths and the times it
            # happened, a change (to a workflow or something outside) what it would change and where that was seen
            "kind": "change" if a.get("status") == "improves" and a.get("target") else "case" if (a.get("shape") == "case" or cases) else "job",
            "paths": _idea_paths(dd.get("map")) if stage == 2 else [],
            "target": {k: (a.get("target") or {}).get(k, "") for k in ("kind", "name", "title", "board_id", "what")} if a.get("target") else None,
            "changes": [{"what": c.get("what", ""), "step": c.get("step", ""), "for": c.get("for", ""),
                         "read": c.get("read", ""), "read_check": c.get("read_check") or None,
                         "seen": [{"did": x.get("did", ""), "at": x.get("at", ""), "case": x.get("case", "")} for x in c.get("seen") or [] if isinstance(x, dict)]}
                        for c in a.get("changes") or [] if isinstance(c, dict) and c.get("what")],
            "deep_changes": [{"step": c.get("step", ""), "text": c.get("text", ""), "was": c.get("was", "")} for c in dd.get("changes") or [] if isinstance(c, dict)],
        })
        if imp:   # it now suggests a change: the research its workflow was built from, still in its folder, for the
            #       workflow's Seen and Research (the create track) to open again
            od, oa = _json(d / "deep_dive.json", None) or {}, _json(d / "agent.json", None) or {}
            if od.get("status") == "done" and od.get("map"):
                osug, ocase = od.get("suggest") or {}, od.get("case") or {}
                out[-1]["orig"] = {
                    "stage": 2, "deep": "done", "kind": "case" if (a.get("shape") == "case" or od.get("cases")) else "job",
                    "target": None, "goal": od.get("goal", ""), "note": od.get("note", ""), "short": osug.get("short", ""),
                    "explainer": osug.get("explainer", ""), "saves": osug.get("saves", ""),
                    "needs": [{"app": x.get("app", ""), "ok": bool(x.get("ok"))} for x in osug.get("needs") or [] if isinstance(x, dict)],
                    "runs": [{"when": x.get("when", ""), "does": x.get("does", ""), "why": x.get("why", ""), "how_soon": x.get("how_soon", ""), "watches": x.get("watches", "")} for x in ocase.get("runs") or [] if isinstance(x, dict)],
                    "kinds": _idea_kinds(od.get("map")), "paths": _idea_paths(od.get("map")),
                    "cases": [{k: x.get(k, "") for k in ("key", "what", "kind", "status", "waiting_on", "owed", "since", "due")} for x in od.get("cases") or [] if isinstance(x, dict)],
                    "plan": [{"t": x.get("t", ""), "d": x.get("d", ""), "st": x.get("st", "")} for x in od.get("plan") or [] if isinstance(x, dict)],
                    "found": [{"text": x.get("text", ""), "source": x.get("source", "")} for x in od.get("found") or [] if isinstance(x, dict) and x.get("text")],
                    "decided": [{k: x.get(k, "") for k in ("tag", "text", "kind", "basis", "from", "step")} for x in od.get("assumed") or [] if isinstance(x, dict) and x.get("text")],
                    "started": od.get("started", ""), "seen": oa.get("seen") or a.get("seen") or [], "changes": [], "deep_changes": []}
    return out


# ---- an agent idea from the weekly finder (mac/agent_ideas.py), taken further on its own page: Observe, then a
# deep dive that the chat runs (prompts/deep-dive.md), then what it found and the agent's steps, changed by talking
# in the chat. Its folder, apart from the older ideas' agents/:
#   memory/agent-ideas/<slug>/agent.json        the idea as the finder wrote it, the user's note, and how to search memory
#   memory/agent-ideas/<slug>/deep_dive.json    what the page shows; the chat rewrites it as it goes
DEEP_PROMPT = PROMPTS / "deep-dive.md"


def deep_folder(mem, name):
    return mem / "agent-ideas" / agent_slug(name)


def deep_lines(name, folder):
    """The two lines the page copies for the chat: talk about the idea, or start its deep dive."""
    q, f, p = name.replace('"', "'"), _tilde(folder) + "/", _tilde(DEEP_PROMPT)
    # "deep" is the page's Start research: the deep dive, then its plan drafted on the board (not built: the draft's
    # Carry on builds it); "deep_only" stops after the deep dive, for shaping the steps first
    return {"chat": f'Let\'s talk about the agent idea "{q}". Follow {p}, folder {f} (chat).',
            "deep": f'Research the agent idea "{q}", then draft its plan. Follow {p}, folder {f} (research, then plan).',
            "deep_only": f'Deep dive on the agent idea "{q}". Follow {p}, folder {f} (deep dive).'}


def week_notes(weeks):
    """The finder's weekly note on each pattern, by its tag ("W1 #3"): its title, what was done and where it stands.
    The notes are its own markdown ("## [W1 #3] Title", then "- **What they did:** …" lines); times in brackets go."""
    out = {}
    for part in (weeks or {}).get("parts") or []:
        for m in re.finditer(r"^## \[([^\]]+)\]\s*(.+?)\n(.*?)(?=^## \[|\Z)", str(part), re.S | re.M):
            f = dict((k.strip().lower(), v.strip()) for k, v in re.findall(r"^- \*\*([^*:]+):\*\*\s*(.+)$", m.group(3), re.M))
            clean = lambda t: re.sub(r"\s*\((?:[^()]*\d{1,2}[:.]\d{2}[^()]*)\)", "", t or "").strip()
            out[m.group(1).strip()] = {"title": m.group(2).strip(), "did": clean(f.get("what they did")),
                                       "stands": clean(f.get("where it stands"))}
    return out


def built_its_target(a, d):
    """The idea now improves a workflow, but its folder holds the deep dive that built a new agent (no "change" in
    build.json, no "improves" in the deep dive): that design is the built version's, not this improvement's."""
    if a.get("status") != "improves" or (a.get("target") or {}).get("kind") != "workflow":
        return False
    dd, b = _json(d / "deep_dive.json", None), _json(d / "build.json", None)
    return bool(dd) and not dd.get("improves") and not (b or {}).get("change") and (b is not None or dd.get("status") == "done")


def fresh_target(data_dir, t):
    """An improvement's workflow as it is now, not as the finder last saw it: its runs, tries and whether it is
    published, from the board's known_workflows export (the finder runs weekly; a workflow changes daily)."""
    if not data_dir or (t or {}).get("kind") != "workflow":
        return t
    for f in sorted((data_dir / "known_workflows").glob("*.json")):
        w = next((x for x in _json(f, {}).get("workflows") or [] if x.get("skill") == t.get("name")), None)
        if w:
            t = {**t, "runs": w.get("runs", 0), "last_run": w.get("last_run", ""), "published": w.get("published", True),
                 "tries": w.get("tries", 0), "schedule": w.get("schedule", "")}
            if w.get("published") is False:
                t.pop("stopped", None)   # a draft hasn't stopped running: it hasn't started
            elif w.get("last_run") and t.get("stopped") == "never ran":
                t.pop("stopped", None)
            return t
    return t


def made_since(d, a, found):
    """An improvement whose change was made (made.json in its folder, from made.py) after the finder found it: the
    latest such {skill, at, summary}, else None. It is no longer offered; the next run finds what is still missing."""
    t = (a.get("target") or {}).get("name")
    if a.get("status") != "improves" or not t or not d:
        return None
    found = str(found or "").replace(" ", "T")
    xs = [x for x in (_json(d / "made.json", {}) or {}).get("items") or [] if x.get("skill") == t and str(x.get("at", "")) >= found]
    return xs[-1] if xs else None


def with_deep(ai, mem, weeks=None, data_dir=None):
    """The finder's ideas, each with its folder, the lines to copy, its deep dive so far (None before one), and the
    weekly notes on the patterns it covers ("seen", for What I saw)."""
    notes = week_notes(weeks)
    for a in ai.get("agents") or []:
        if a.get("target"):
            a["target"] = fresh_target(data_dir, a["target"])
        tags = [t for c in a.get("covers") or [] for t in c.get("tags") or []]
        a["seen"] = [notes[t] for t in dict.fromkeys(tags) if t in notes and (notes[t]["did"] or notes[t]["stands"])] or a.get("notes") or []
        d = deep_folder(mem, a.get("name") or "")
        a["folder"], a["lines"] = _tilde(d) + "/", deep_lines(a.get("name") or "", d)
        if data_dir is not None:
            t = a.get("target") or {}
            gone = dismissed(mem, skill_names(data_dir, t.get("name", ""))) if a.get("status") == "improves" and t.get("kind") == "workflow" else []
            a["update"] = update_of(data_dir, a, gone)
            whole = not (a["update"] or {}).get("changes")   # nothing left to suggest: no longer offered
            a["dismissed"] = bool(gone) and whole and (bool(a.get("changes")) or any(
                _same(x["what"], w) for x in gone for w in (a.get("summary", ""), a.get("name", ""))))
            if a["update"]:
                a["lines"]["make"] = make_line(a.get("name") or "", d)
                a["lines"]["implement"] = implement_line(a.get("name") or "", d)
                a["make"] = made_of(data_dir, d, a["update"])
        a["made"] = made_since(d, a, ai.get("found", ""))
        if built_its_target(a, d):   # its earlier deep dive built the workflow it now improves: start afresh
            a["deep"], a["deep_examples"], a["built"], a["change"], a["built_earlier"] = None, [], False, None, True
            continue
        a["deep"] = _json(d / "deep_dive.json", None)
        a["deep_examples"] = (_json(d / "examples.json", {}) or {}).get("examples") or []
        a["built"] = (d / "build.json").exists()
        # an improvement's build.json holds the change to its workflow, not a new workflow's design
        a["change"] = (_json(d / "build.json", {}) or {}).get("change") if a["built"] else None
    if ai.get("agents"):   # every change of an improvement dismissed: it leaves the Agents page too, unless it's being made
        ai["agents"] = [a for a in ai["agents"] if not a.get("dismissed") or a.get("make")]
    return ai


# Look into it, on a goal or pattern with no agent: the same deep-dive prompt, started from that row. Its folder is
# agent-ideas/look-<the row's words>/ (look.json in, result.json out); a result that says "agent" joins the ideas.
LOOK_KEYS = (("goal", "no_agent", "goal"), ("pattern", "other_patterns", "pattern"))


def look_folder(mem, text):
    return mem / "agent-ideas" / agent_slug("look " + text)


def look_line(kind, text, folder):
    q = text.replace('"', "'")
    return f'Look into the {kind} "{q}". Follow {_tilde(DEEP_PROMPT)}, folder {_tilde(folder)}/ (look into).'


def with_looks(ai, mem):
    """Each goal and pattern with no agent gets its Look into it line and how far that got; an "agent" result is
    added to the ideas (and its agent.json written, so the finder knows it next week)."""
    names = {(a.get("name") or "").lower() for a in ai.get("agents") or []}
    for kind, key, field in LOOK_KEYS:
        for r in ai.get(key) or []:
            text = r.get(field) or ""
            d = look_folder(mem, text)
            res = _json(d / "result.json", None)
            r["look"] = {"line": look_line(kind, text, d), "status": (_json(d / "look.json", {}) or {}).get("status", ""),
                         "result": res}
            g = (res or {}).get("agent") if (res or {}).get("verdict") == "agent" else None
            if g and g.get("name") and g["name"].lower() not in names:
                names.add(g["name"].lower())
                a = {"status": "improves" if g.get("improves") else "new", "kind": "general", "topics": [], "covers": [],
                     "days": r.get("days") or [], "n_days": len(r.get("days") or []), "from_look": text, **g}
                ai.setdefault("agents", []).append(a)
                ad = deep_folder(mem, g["name"])
                if not (ad / "agent.json").exists():
                    ad.mkdir(parents=True, exist_ok=True)
                    (ad / "agent.json").write_text(json.dumps({"name": g["name"], "folder": _tilde(ad) + "/", "idea": a}, indent=2, ensure_ascii=False))
    return ai


def ideas_now(data_dir, mem):
    """agent_ideas.json as the page shows it: the finder's ideas plus those a Look into it turned up, and what it left
    out as a test marked real as soon as you say so."""
    ai = with_looks(_json(data_dir / "agent_ideas.json", {}), mem)
    real = {str(x.get("what", "")).strip().lower() for x in _json(mem / "agent-ideas" / "real.json", [])}
    for x in ai.get("left_out") or []:
        x["real"] = bool(x.get("real")) or str(x.get("what", "")).strip().lower() in real
    later = {str(x.get("name", "")) for x in _json(mem / "agent-ideas" / "not-now.json", [])}
    for a in ai.get("agents") or []:
        a["not_now"] = a.get("name") in later
    return ai


def set_not_now(src, name, on=True):
    """Not now, on a suggested agent: kept in agent-ideas/not-now.json, so it is set aside on every page and after the next
    look too. on=False brings it back."""
    if not name.strip():
        raise ValueError("no name")
    _, mem = _roots(src)
    f = mem / "agent-ideas" / "not-now.json"
    xs = [x for x in _json(f, []) if x.get("name") != name]
    if on:
        xs.append({"name": name, "at": dt.datetime.now().isoformat(timespec="seconds")})
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(xs, indent=1, ensure_ascii=False))
    tmp.replace(f)
    return {"ok": True, "not_now": on}


def mark_real(src, what, when="", on=True):
    """It's real, on work the agent finder left out as a test: kept in agent-ideas/real.json, which the finder's weeks
    read, so from its next run that work counts. on=False takes the mark back."""
    _, mem = _roots(src)
    f = mem / "agent-ideas" / "real.json"
    xs = [x for x in _json(f, []) if str(x.get("what", "")).strip().lower() != what.strip().lower()]
    if on:
        xs.append({"what": what.strip(), "when": when.strip(), "at": dt.datetime.now().isoformat(timespec="seconds")})
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(xs, indent=1, ensure_ascii=False))
    tmp.replace(f)
    return {"ok": True, "real": on, "marked": len(xs)}


def missed(src, skill):
    """What the person said this workflow missed (its page's You missed this), newest last."""
    _, mem = _roots(src)
    return [x for x in _json(mem / "agent-ideas" / "missed.json", []) if x.get("skill") == skill]


def mark_missed(src, skill, text, remove=False):
    """You missed this, on a workflow's page: kept in agent-ideas/missed.json, which the agent finder reads with the
    workflow, so its next run weighs it as a change. remove takes one back (by its text)."""
    _, mem = _roots(src)
    f = mem / "agent-ideas" / "missed.json"
    xs = [x for x in _json(f, []) if not (x.get("skill") == skill and x.get("text", "").strip().lower() == text.strip().lower())]
    if not remove and text.strip():
        xs.append({"skill": skill, "text": text.strip(), "at": dt.datetime.now().isoformat(timespec="seconds")})
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(xs, indent=1, ensure_ascii=False))
    tmp.replace(f)
    return {"ok": True, "missed": [x for x in xs if x.get("skill") == skill]}


def look_start(src, kind, text, stop=False):
    """Look into it: write the row's folder (look.json: the row, the weekly notes on its days, how to search memory)
    and hand back the line to copy. stop: clear the folder, so the row shows Look into it again."""
    import datetime as dt
    data_dir, mem = _roots(src)
    if stop:
        import shutil
        d = look_folder(mem, text)
        if d.is_dir() and d.parent.name == "agent-ideas":
            shutil.rmtree(d)
        return {"stopped": True}
    ai = _json(data_dir / "agent_ideas.json", {})
    k = next(x for x in LOOK_KEYS if x[0] == kind)
    r = next((x for x in ai.get(k[1]) or [] if (x.get(k[2]) or "") == text), None)
    if not r:
        raise KeyError(text)
    d = look_folder(mem, text)
    d.mkdir(parents=True, exist_ok=True)
    notes = week_notes(_json(data_dir / "agent_ideas_weeks.json", {}))
    run = "cd " + _tilde(Path(M.__file__).resolve().parent) + " && DAY_RECORDER_DATA=" + _tilde(data_dir) + " " + _tilde(Path.home() / ".delegate" / ".venv" / "bin" / "python")
    now = dt.datetime.now().isoformat(timespec="seconds")
    look = {"kind": kind, "text": text, "row": r, "folder": _tilde(d) + "/",
            "seen": [notes[t] for t in dict.fromkeys(r.get("tags") or []) if t in notes],
            "agents_now": [{"name": a.get("name"), "summary": a.get("summary", "")} for a in ai.get("agents") or []],
            "memory_search": run + ' search.py "<words>"   (add --steps, --screen, --app <name>, --days <n>)',
            "status": "ready", "started": now}   # "looking" once the chat starts on it (the prompt sets it)
    (d / "look.json").write_text(json.dumps(look, indent=2, ensure_ascii=False))
    return {"folder": _tilde(d) + "/", "line": look_line(kind, text, d)}


def improves_of(data_dir, a):
    """For an idea that improves something already built (the finder's status "improves"): where that is, so the
    deep dive starts from it. A Delegate workflow: its skill file, runs folder and schedule, from the board's
    known_workflows export. Something outside Delegate (or removed): its name and what it did."""
    t = a.get("target") or {}
    if a.get("status") != "improves" or not t:
        return None
    if t.get("kind") != "workflow":
        return {"kind": t.get("kind", ""), "name": t.get("name", ""), "what": t.get("what", "")}
    for f in sorted((data_dir / "known_workflows").glob("*.json")):
        k = _json(f, {})
        w = next((x for x in k.get("workflows") or [] if x.get("skill") == t.get("name")), None)
        if w:
            proj = Path(k.get("project", ""))
            return {"kind": "workflow", "skill": w["skill"], "title": w.get("title", ""), "board_id": w.get("board_id", ""), "already": a.get("already", ""),
                    "missing": a.get("missing", ""), "project": _tilde(proj),
                    "skill_file": _tilde(proj / ".claude" / "skills" / w["skill"] / "SKILL.md"),
                    "runs": _tilde(proj / ".delegate-data" / "history" / "runs") + f"/  (each .jsonl: first line names its skill; {w.get('runs', 0)} runs, last {w.get('last_run') or 'never'})",
                    "schedule": w.get("schedule", "")}
    return {"kind": "workflow", "skill": t.get("name", ""), "title": t.get("title", "")}


MAKE_PROMPT = PROMPTS / "make-change.md"
_AT = re.compile(r",?\s*(\d{1,2} [A-Z][a-z]{2}(?: \d{1,2}:\d{2})?)\s*$")
_WHO = re.compile(r"(?<!^)\b([A-Z][a-z]+ [A-Z][a-z]+(?:-[A-Z][a-z]+)?)(?:'s)?\b")


def update_of(data_dir, a, gone=()):
    """An idea that changes a Delegate workflow, as its card and update page show it: the workflow's steps by
    start, and one row per change (the finder's rows that say the same change are one), each under the step it
    changes with the times the person did it by hand and which items it is for, without the ones they dismissed (gone).
    None for any other idea."""
    t = a.get("target") or {}
    if a.get("status") != "improves" or t.get("kind") != "workflow":
        return None
    w = {}
    for f in sorted((data_dir / "known_workflows").glob("*.json")):
        w = next((x for x in _json(f, {}).get("workflows") or [] if x.get("skill") == t.get("name")), None) or {}
        if w:
            break
    starts = [{"name": x.get("name") or "", "when": x.get("when") or "", "steps": list(x.get("steps") or [])} for x in w.get("starts") or []]
    keys = [str((c or {}).get("key", "")) for c in ((a.get("case") or {}).get("list") or [])]

    def moment(x):
        if isinstance(x, str):
            x = {"did": x}
        did, at, case = str(x.get("did", "")).strip(), str(x.get("at", "")).strip(), str(x.get("case", "")).strip()
        m = _AT.search(did)
        if m and not at:
            at, did = m.group(1), did[:m.start()].rstrip(" ,")
        if not case:
            case = next((k for k in keys if k and k.split(" KO-")[0] and k.split(" KO-")[0] in did), "")
            if not case:
                n = _WHO.search(did)
                case = n.group(1) if n else ""
        return {"case": case, "did": did, "at": at}

    def place(step):
        lo = step.lower().strip()
        after = lo.startswith("new after ")
        lo = lo[10:].strip() if after else lo
        for i, x in enumerate(starts):
            for j, n in enumerate(x["steps"]):
                if n.lower() == lo:
                    return i, j, after
        return -1, -1, after

    rows, by = [], {}
    for c in a.get("changes") or []:
        what = str(c.get("what", "")).strip()
        if not what:
            continue
        sn = c.get("seen")
        sn = sn if isinstance(sn, list) else [sn] if sn else []
        k = what.lower()
        if k not in by:
            i, j, after = place(str(c.get("step", "")))
            by[k] = {"what": what, "step": c.get("step", ""), "start": i, "n": j + 1 if j >= 0 else 0, "new": after,
                     "for": c.get("for") or ("" if not c.get("touches") or c["touches"].lower() == "the tracker" else c["touches"]),
                     "read": c.get("read", ""), "read_check": c.get("read_check") or None, "now": c.get("now", ""), "seen": []}
            rows.append(by[k])
        by[k]["seen"] += [moment(x) for x in sn if x]
    rows.sort(key=lambda r: (r["start"] if r["start"] >= 0 else 99, r["n"]))
    for i, r in enumerate(rows):
        r["i"] = i   # before the dismissed ones come out, so a page still open on them ticks the right rows
    rows = [r for r in rows if not any(_same(r["what"], x["what"]) for x in gone)]
    days = sorted({m["at"].split(" ")[0] + " " + m["at"].split(" ")[1] for r in rows for m in r["seen"] if len(m["at"].split(" ")) >= 2})
    span = ""
    if days:
        mon = days[0].split(" ")[1]
        nums = sorted(int(d.split(" ")[0]) for d in days if d.split(" ")[1] == mon)
        span = (f"{nums[0]}–{nums[-1]} {mon}" if nums and nums[0] != nums[-1] else days[0]) if all(d.split(" ")[1] == mon for d in days) else f"{days[0]} – {days[-1]}"
    people = {m["case"].split(" KO-")[0] for r in rows for m in r["seen"] if m["case"]}
    return {"skill": t.get("name", ""), "title": w.get("title") or t.get("title") or a.get("same_as") or a.get("name", ""),
            "board_id": w.get("board_id", ""), "version": w.get("version", ""), "starts": starts, "changes": rows,
            "span": span, "times": sum(len(r["seen"]) for r in rows), "people": len(people)}


def make_line(name, folder):
    q = name.replace('"', "'")
    return f'Make the change from the agent idea "{q}". Follow {_tilde(MAKE_PROMPT)}, folder {_tilde(folder)}/ (make the change).'


def make_start(src, name, picks, note=""):
    """The update page's Start the deep dive: its changes (by their row, all of them), written to make.json in the idea's folder with
    the workflow's version now, so the copied line is enough. The chat fills in the rest as it goes."""
    import datetime as dt
    data_dir, mem = _roots(src)
    a = next((x for x in ideas_now(data_dir, mem).get("agents", []) if x.get("name") == name), None)
    if not a:
        raise KeyError(name)
    u = update_of(data_dir, a, dismissed(mem, skill_names(data_dir, (a.get("target") or {}).get("name", ""))))
    if not u:
        raise KeyError(name)
    if picks == "reset":   # Start over: Look into it comes back (the change made so far, if any, is kept)
        f = deep_folder(mem, name) / "make.json"
        if f.exists():
            f.rename(f.with_name("make.stopped.json"))
        return {"reset": True}
    keep = [r for r in u["changes"] if picks.get(str(r["i"])) == "tick"]
    if not keep:
        raise ValueError("nothing ticked")
    d = deep_folder(mem, name)
    d.mkdir(parents=True, exist_ok=True)
    deep_start(src, name, mode="chat")   # agent.json: the idea and the workflow it changes
    now = dt.datetime.now().isoformat(timespec="seconds")
    plan = [{"t": "Read what you did", "st": "todo"}, {"t": "Wrote them into a draft", "st": "todo"},
            {"t": "Checked it still fits together", "st": "todo"}, {"t": "Read it against earlier runs", "st": "todo"}]
    m = {"status": "starting", "skill": u["skill"], "title": u["title"], "base": u["version"], "started": now, "updated": now,
         "changes": [{k: r[k] for k in ("what", "now", "step", "for", "seen", "read") if r.get(k) or k not in ("read", "now")} for r in keep],
         "left_out": [r["what"] for r in u["changes"] if picks.get(str(r["i"])) == "cross"],
         "plan": plan, "now": "Waiting for the chat to start", **({"note": note} if note else {})}
    tmp = (d / "make.json").with_suffix(".tmp")
    tmp.write_text(json.dumps(m, indent=2, ensure_ascii=False))
    tmp.replace(d / "make.json")
    return {"folder": _tilde(d) + "/", "line": make_line(name, d)}


def implement_line(name, folder):
    q = name.replace('"', "'")
    return f'Implement the change from the agent idea "{q}". Follow {_tilde(MAKE_PROMPT)}, folder {_tilde(folder)}/ (implement).'


def implement_start(src, name, off):
    """What I'd change's Implement: the changes the user unticked (by their wording) and the plan the chat follows,
    written under make.json's `implement`, so the copied line is enough. Only once the deep dive is done."""
    import datetime as dt
    data_dir, mem = _roots(src)
    d = deep_folder(mem, name)
    f = d / "make.json"
    m = _json(f, None)
    if not m or m.get("status") != "done":
        raise ValueError("the deep dive isn't done")
    keep = [c for c in m.get("changes", []) if c.get("what") not in off]
    if not keep:
        raise ValueError("nothing ticked")
    now = dt.datetime.now().isoformat(timespec="seconds")
    plan = ([{"t": "Took out the ones you unticked", "st": "todo"}] if off else []) + [
        {"t": "Checked it against earlier runs", "st": "todo"}, {"t": f"Published {m.get('version') or 'it'}", "st": "todo"},
        {"t": "Opened it on the Build page", "st": "todo"}]
    m["implement"] = {"status": "starting", "started": now, "updated": now, "off": [c["what"] for c in m.get("changes", []) if c.get("what") in off],
                      "plan": plan, "now": "Waiting for the chat to start"}
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, indent=2, ensure_ascii=False))
    tmp.replace(f)
    return {"line": implement_line(name, d)}


def made_of(data_dir, d, u):
    """The change being made (make.json), and whether it's published: the workflow's version moved on from the one
    it was made against, or Implement finished (Memory's copy of the workflows can be a day behind)."""
    m = _json(d / "make.json", None)
    if m and u and m.get("base") and u.get("version") and u["version"] != m["base"] and m.get("status") == "done":
        m["published"] = u["version"]
    elif m and (m.get("implement") or {}).get("status") == "done" and m.get("version"):   # Implement published it; Memory's
        m["published"] = m["version"]                                                     # copy of the workflows may lag
    return m


def deep_start(src, name, note="", mode="chat", goal="", skip=None, again=False):
    """The page's Chat about this agent (mode chat), Start the deep dive (mode deep) or Start over (mode reset).
    Chat and deep write the idea's folder so the copied line is enough. A deep start only copies the line: it starts
    nothing, so the page doesn't move until the chat does. It leaves the goal the user confirmed and their note in
    start.json ("again": run it again, the last deep dive moved to earlier/ by the chat as it starts); a deep dive
    already under way gets the two straight away. Start over moves what the deep dive wrote to earlier/<time>/ in
    the folder, so it can begin again."""
    import datetime as dt
    data_dir, mem = _roots(src)
    a = next((x for x in ideas_now(data_dir, mem).get("agents", []) if x.get("name") == name), None)
    if not a:
        raise KeyError(name)
    d = deep_folder(mem, name)
    d.mkdir(parents=True, exist_ok=True)
    if mode == "reset" or (mode == "deep" and built_its_target(a, d)):   # the build's deep dive is kept in earlier/
        import shutil, time
        old = [d / f for f in ("deep_dive.json", "examples.json", "build.json") if (d / f).exists()]
        if old:
            keep = d / "earlier" / time.strftime("%Y%m%d-%H%M%S")
            keep.mkdir(parents=True, exist_ok=True)
            for f in old:
                shutil.move(str(f), str(keep / f.name))
            if (d / "agent.json").exists():   # the idea as it was built from, before this start rewrites it
                shutil.copy2(str(d / "agent.json"), str(keep / "agent.json"))
        if mode == "reset":
            return {"folder": _tilde(d) + "/", "lines": deep_lines(name, d)}
    run = "cd " + _tilde(Path(M.__file__).resolve().parent) + " && DAY_RECORDER_DATA=" + _tilde(data_dir) + " " + _tilde(Path.home() / ".delegate" / ".venv" / "bin" / "python")
    notes = week_notes(_json(data_dir / "agent_ideas_weeks.json", {}))
    tags = [t for c in a.get("covers") or [] for t in c.get("tags") or []]
    agent = {"name": name, "folder": _tilde(d) + "/", "idea": a,
             "seen": [notes[t] for t in dict.fromkeys(tags) if t in notes] or a.get("notes") or [],   # notes: from an earlier run, no work since
             "memory_search": run + ' search.py "<words>"   (add --steps, --screen, --app <name>, --days <n>)',
             "examples": run + " idea_examples.py --deep " + _tilde(d)}
    spec = Path(__file__).resolve().parents[1] / "scripts" / "agent_build.py"
    if spec.is_file():
        agent["build_spec"] = _tilde(spec)
    imp = improves_of(data_dir, a)
    if imp:
        agent["improves"] = imp
    (d / "agent.json").write_text(json.dumps(agent, indent=2, ensure_ascii=False))
    if mode == "deep":
        f, now = d / "deep_dive.json", dt.datetime.now().isoformat(timespec="seconds")
        cur = _json(f, None)
        if cur and cur.get("status") not in (None, "", "starting", "done"):
            cur.update(note=note, goal=goal or cur.get("goal", ""))
        else:   # nothing starts until the chat does: the goal and note wait in start.json
            f, cur = d / "start.json", {"goal": goal, "note": note, "skip": list(skip or []), "again": bool(again), "at": now}
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=2, ensure_ascii=False))
        tmp.replace(f)
    return {"folder": _tilde(d) + "/", "lines": deep_lines(name, d)}


def deep_mark(src, name, kind, i, on=True):
    """The Steps page's Fine on one of the deep dive's choices (kind "agree") or No on a step it suggests adding
    (kind "decline"): kept in deep_dive.json, so the page and the chat both see it."""
    _, mem = _roots(src)
    f = deep_folder(mem, name) / "deep_dive.json"
    cur = _json(f, None)
    key = {"agree": ("assumed", "agreed"), "decline": ("add", "declined")}[kind]
    xs = (cur or {}).get(key[0]) or []
    if not 0 <= i < len(xs):
        raise KeyError(i)
    xs[i][key[1]] = bool(on)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=2, ensure_ascii=False))
    tmp.replace(f)
    return {"ok": True}


def agent_file(src, name, f):
    """One of the agents' markdown files, for the page's Open buttons."""
    if f not in AGENT_FILES + ("deep_dive.json", "build.json"):
        raise KeyError(f)
    data_dir, mem = _roots(src)
    d = agent_dir(mem, name)
    if not d:
        raise KeyError(name)
    return (d / f).read_text()


def _tilde(p):
    p, home = str(p), str(Path.home())
    return "~" + p[len(home):] if p.startswith(home) else p


# ---------------------------------------------------------------------------------------------- actions
# One-click asks about the period on screen (Summarise / Draft a standup). Sonnet, from memory files only;
# each result is kept in features/actions/ so reopening the page shows it without another call.

ACTIONS_DIR = review.REG.parent / "actions"
ACTION_MODEL = "sonnet"
ACTIONS = {
    "summary": """Below is one person's work record for {period}, from their own memory: time blocks or, for longer \
periods, each day's headline and areas with minutes. Write a short summary of what they did, for them to read.

Format: 3 to 6 bullets ("- "), most time first, each max 20 words, plain language, outcomes over activities. \
Then one line starting "Most time:" naming where the time went. No heading, no preamble. Leave out personal \
browsing unless it took most of the time. Use only what is in the record.""",
    "standup": """Below is one person's work record for {period}, from their own memory, plus their OPEN ITEMS. \
Write a standup update they could paste into their team chat.

Format exactly:
**Done**
- outcome, max 15 words (3 to 5 bullets, most important first)
**Next**
- likely next step, from the open items and where the work stopped (2 to 3 bullets)
**Waiting on**
- only if the record shows they are waiting on someone; otherwise leave this section out

First person, no names of the tool or of this record, no preamble, under 120 words. Leave out personal \
browsing and private matters (family, legal, health) unless they are clearly work. Use only what is in the record.""",
}


def _period_text(start, end):
    days = [d for d in memory_days() if start <= d <= end]
    if not days:
        return ""
    if start == end:
        d = days[0]
        dg = {}
        try:
            dg = json.loads(review.digest_path(d).read_text())
        except Exception:
            pass
        lines = [f"{b['start']}-{b['end']} | {b['area']} | {b['activity']} | {b['explainer']}" for b in review.read_blocks(d)]
        return f"DAY {d:%A %d %B}\nHeadline: {dg.get('headline', '')}\nTIME BLOCKS (start-end | area | activity | what was done):\n" + "\n".join(lines)
    out = []
    for d in days:
        per = {}
        for b in review.read_blocks(d):
            per[b["area"]] = per.get(b["area"], 0) + review.block_minutes(b)
        try:
            dg = json.loads(review.digest_path(d).read_text())
        except Exception:
            dg = {}
        summ = {a.get("area"): a.get("summary", "") for a in dg.get("areas", [])}
        rows = "\n".join(f"  - {a} ({m:.0f}m): {summ.get(a, '')}" for a, m in sorted(per.items(), key=lambda x: -x[1]))
        out.append(f"{d:%A %d %B}: {dg.get('headline', '')}\n{rows}")
    return "\n\n".join(out)


def _open_items():
    out = []
    for it in review.load_items().values():
        if it.get("type") == "task" and it.get("status") == "open":
            out.append(f"- task: {it.get('name')}: next step {it.get('next_step') or '?'}"
                       + (f", waiting on {it['waiting_on']}" if it.get("waiting_on") else "")
                       + (f", deadline {it['deadline']}" if it.get("deadline") else ""))
    return "\n".join(out) or "(none)"


def _action_file(action, start, end):
    return ACTIONS_DIR / f"{action}-{start.isoformat()}-{end.isoformat()}.json"


def cached_actions(start, end):
    out = {}
    for a in ACTIONS:
        f = _action_file(a, start, end)
        if f.exists():
            out[a] = json.loads(f.read_text())
    return out


def run_action(action, start, end, label):
    """Run one action over [start, end]; the result is saved and returned. Raises on unknown action or no data."""
    assert action in ACTIONS and start <= end and (end - start).days <= 31
    text = _period_text(start, end)
    if not text:
        raise ValueError("Nothing recorded in this period yet")
    period = label or (f"{start:%A %d %B}" if start == end else f"{start:%d %b} to {end:%d %b}")
    body = text + ("\n\nOPEN ITEMS:\n" + _open_items() if action == "standup" else "")
    result, _, _, cost = claude(ACTION_MODEL, ACTIONS[action].format(period=period), body)
    rec = {"action": action, "start": start.isoformat(), "end": end.isoformat(), "text": result.strip(),
           "made": dt.datetime.now().isoformat(timespec="minutes"), "cost": round(cost, 4)}
    ACTIONS_DIR.mkdir(parents=True, exist_ok=True)
    _action_file(action, start, end).write_text(json.dumps(rec, indent=1, ensure_ascii=False))
    return rec


def set_paused(paused, minutes=None):
    """Pause for `minutes` (Delegate.app ends it then), or until resumed when None; or resume. The file holds
    when the pause ends, in epoch seconds, or nothing: the same as the menu's Pause… writes."""
    if paused:
        PAUSED.write_text(str(int(dt.datetime.now().timestamp() + minutes * 60)) if minutes else "")
    else:
        PAUSED.unlink(missing_ok=True)


CATCHUP = DATA_DIR / "catchup"                 # memory's next tick reviews everything waiting now (memory_build.live_tick)


def request_catchup():
    """Catch up now, on the Watch tab when memory is behind: the recorder's next memory tick (within a minute, idle
    or not) sends every step waiting, a last small batch included, instead of waiting for it to be 15 minutes old."""
    CATCHUP.write_text(str(int(dt.datetime.now().timestamp())))
    return {"ok": True}


def request_find():
    """Run now, on Suggested agents: the recorder's next automatic check (within a minute) looks through the last two
    weeks again (auto.py). Asked twice, it runs once."""
    import auto
    if auto.find_status()["state"] not in ("asked", "running"):
        auto.FIND_NOW.write_text(str(int(dt.datetime.now().timestamp())))
    return {"ok": True}


def paused_until():
    """When the pause ends (epoch seconds), 0 for until resumed, None when not paused."""
    try:
        t = PAUSED.read_text().strip()
    except OSError:
        return None
    try:
        return int(float(t))
    except ValueError:
        return 0


# ---------------------------------------------------------------------------------------------- demo
# A made-up case-work Monday (Outlook, Salesforce, Intercom) to see how the page holds up. Only shown with
# /today?demo=1; never written to memory.

DEMO_DAY = "2026-11-23"
DEMO_CASES = [
    ("Acme Logistics", "#48213", "a double charge to refund"),
    ("Brightwell Health", "#48219", "SSO login failing since the update"),
    ("Northwind Foods", "#48230", "an invoice address change"),
    ("Kestrel Partners", "#48197", "CSV export timing out"),
    ("Halcyon Retail", "#48241", "a cancellation, asking for a discount"),
    ("Orbit Media", "#48244", "API rate limit questions"),
    ("Pinecrest Schools", "#48202", "a GDPR data deletion request"),
    ("Sable & Co", "#48250", "follow-up from the onboarding call"),
]
DEMO_STEPS = [
    (6, "Read {c}'s new message on {n} in Intercom: {t}."),
    (8, "Looked up {c}'s account, plan and past cases in Salesforce for {n}."),
    (9, "Drafted and sent a reply to {c} on {n} in Intercom."),
    (4, "Updated {n} in Salesforce: status, notes and next step."),
    (5, "Emailed {c}'s account manager in Outlook about {n}."),
]


def demo_day(area_index):
    import random
    r = random.Random(23)
    support, team, kb, mail = (area_index(a) for a in ("Customer support cases", "Team and internal", "Help centre articles", "Email and admin"))
    blocks, t = [], 8 * 60 + 30

    def add(i, m, text, thread=""):
        nonlocal t
        blocks.append([t, t + m, i, text, thread])
        t += m

    add(mail, 22, "Cleared the overnight Outlook inbox and flagged three customer emails to pick up.")
    k, done = 0, set()
    while t < 17 * 60 + 20:
        if t >= 10 * 60 and "standup" not in done:
            done.add("standup"); add(team, 15, "Team standup on Slack huddle: queue size, two escalations and who covers chat.")
            continue
        if t >= 12 * 60 + 30 and "lunch" not in done:
            done.add("lunch"); t += 45
            continue
        if t >= 14 * 60 + 30 and "kb" not in done:
            done.add("kb"); add(kb, 28, "Updated the help-centre article on SSO setup after the third similar case this week.")
            continue
        if t >= 16 * 60 + 50 and "handover" not in done:
            done.add("handover"); add(team, 14, "Wrote the end-of-day handover in Slack with the open cases and who is waiting on whom.")
            continue
        c, n, topic = DEMO_CASES[k % len(DEMO_CASES)]
        k += 1
        steps = DEMO_STEPS[:3] + ([DEMO_STEPS[3]] if r.random() < .8 else []) + ([DEMO_STEPS[4]] if r.random() < .3 else [])
        if n == "#48219" and k > 8:
            steps = steps + [(7, "Escalated {n} to engineering in Slack with the steps to reproduce.")]
        if n == "#48213" and k > 8:
            steps = steps + [(3, "Approved the duplicate £1,240 refund for {c} in Salesforce.")]
        if n == "#48241":
            steps = steps[:3] + [(4, "Offered {c} 20% off for three months instead of cancelling, in Intercom.")] + steps[3:]
        for m, text in steps:
            add(support, m + r.randint(-2, 3), text.format(c=c, n=n, t=topic), f"{c} {n}")
        if r.random() < .25:
            add(mail, 4, "Checked Outlook for replies from customers and account managers.")
        t += r.randint(0, 3)
    segs = [[b[0], b[1], b[2]] for b in blocks]
    decisions = {
        "Brightwell Health #48219": [
            {"id": "d-esc", "what": "Escalated to engineering", "status": "known",
             "why": "The same SSO error came back after the 22 Nov release, and engineering already had a ticket open",
             "next": "yes", "data": "Release date, error and ticket are all in Salesforce and Jira",
             "rule": "Escalate when an error matches an open engineering ticket"},
            {"id": "d-hold", "what": "Sent a holding reply before escalating", "status": "guess",
             "why": "The whole team was locked out, so they needed an answer fast", "next": "partly",
             "data": "Urgency read from the customer's message. Watching for more cases like this"}],
        "Acme Logistics #48213": [
            {"id": "d-refund", "what": "Approved a £1,240 refund straight away", "status": "unknown",
             "why": "Not clear from the screen. No check with finance, no look at their history", "next": "no",
             "data": "The reason wasn't on screen",
             "question": "Why did you refund Acme straight away?",
             "options": [["It was clearly a duplicate charge", "Duplicate charges: refund, then tell you"],
                         ["It was under my approval limit", "Refunds under your limit: approve, then tell you"],
                         ["They're an important customer", "Ask you before refunding a key account"],
                         ["Something else", "Keep asking you about refunds"]]}],
        "Halcyon Retail #48241": [
            {"id": "d-discount", "what": "Offered 20% off for three months instead of letting them cancel", "status": "unknown",
             "why": "Not clear. A standing policy, or a judgment about this customer?", "next": "no",
             "data": "No discount policy seen anywhere on screen",
             "question": "When do you offer a discount to someone who wants to cancel?",
             "options": [["Always, before any cancellation", "Offer 20% off when someone asks to cancel"],
                         ["Only for bigger accounts", "Offer 20% to bigger accounts; ask you about the rest"],
                         ["It was a one-off", "Never offer discounts; always ask you"]]}],
        "Kestrel Partners #48197": [
            {"id": "d-skip", "what": "Replied once without checking Salesforce", "status": "guess",
             "why": "A known contact with a simple question", "next": "partly",
             "data": "Seen once. Watching before drafting without the look-up"}],
    }
    # intent per thread: what they're trying to achieve, as goal-level steps (done / now / next)
    intents = {
        "Brightwell Health #48219": {"goal": "Get their team back in", "steps": [["Find the cause", "done"], ["Give a workaround", "done"], ["Fix with engineering", "now"], ["Confirm it's fixed", "next"]]},
        "Acme Logistics #48213": {"goal": "Sort out the double charge", "steps": [["Confirm it's a duplicate", "done"], ["Refund it", "done"], ["Tell them", "done"]]},
        "Halcyon Retail #48241": {"goal": "Keep them as a customer", "steps": [["Understand why they're leaving", "done"], ["Make an offer", "done"], ["Hear back", "now"]]},
        "Kestrel Partners #48197": {"goal": "Get their CSV export working", "steps": [["Reproduce it", "done"], ["Give a workaround", "now"], ["Hand to engineering", "next"]]},
        "Northwind Foods #48230": {"goal": "Change their invoice address", "steps": [["Confirm the new address", "done"], ["Update billing", "done"]]},
        "Orbit Media #48244": {"goal": "Answer their API limit questions", "steps": [["Check their plan's limits", "done"], ["Explain the limits", "done"], ["Offer a higher plan", "next"]]},
        "Pinecrest Schools #48202": {"goal": "Delete their data (GDPR)", "steps": [["Verify the request", "done"], ["Delete the data", "now"], ["Confirm in writing", "next"]]},
        "Sable & Co #48250": {"goal": "Finish their onboarding", "steps": [["Recap the call", "done"], ["Send the setup guide", "now"], ["Check in next week", "next"]]},
    }
    day = {"segs": segs, "blocks": blocks, "decisions": decisions, "intents": intents, "headline": "Customer cases across Intercom, Salesforce and Outlook",
           "areas": {
               "Customer support cases": {"summary": "Worked 8 customer cases, from refunds to an SSO escalation", "score": 70,
                                          "why": "Looking up accounts and drafting replies yes; refunds and tone are yours"},
               "Team and internal": {"summary": "Standup and the end-of-day handover", "score": 35, "why": "Handover could be drafted; standup is yours"},
               "Help centre articles": {"summary": "Updated the SSO setup article", "score": 55, "why": "First draft from the cases yes; review is yours"},
               "Email and admin": {"summary": "Cleared the inbox and chased replies", "score": 60, "why": "Sorting and flagging follow your rules"}}}
    agent = {"id": "demo-case-prep", "name": "Case prep and reply drafts", "area": "Customer support cases", "maturity": "likely",
             "created": DEMO_DAY, "dates": [DEMO_DAY], "updates": [], "decision": None, "minutes_per_week": 720,
             "summary": "When a case comes in or gets a reply, pulls the customer's account and past cases from Salesforce, and drafts the reply in Intercom for you to check and send.",
             "why_now": "You opened Salesforce before nearly every reply, and the same three steps repeated across 8 cases.",
             "signals": [{"signal": "New input arrives on its own", "evidence": "Intercom messages and Outlook replies all day"},
                         {"signal": "Same steps each time", "evidence": "Read in Intercom → look up in Salesforce → reply → update the case"},
                         {"signal": "Context it can reach", "evidence": "Account, plan and past cases are all in Salesforce"}],
             "watches": ["New Intercom messages assigned to you", "Customer replies in Outlook"],
             "keeps": ["Each customer's plan, past cases and open promises", "Which cases are waiting on whom"],
             "does": ["Pulls the account and case history before you open the case", "Drafts the reply and the Salesforce update"],
             "asks_you": ["Refunds, discounts and exceptions", "Anything that sounds upset", "Every send"],
             "to_mature": "A week of drafts you send with few edits would make it clear.",
             "recipe": ["New message in Intercom", "Look up the account in Salesforce", "Draft the reply", "Send", "Update the case"],
             "sizing": {"per_week": 720, "line": "~12h a week of looking up accounts and drafting replies, across about 35 cases",
                        "each": "about 20m of each 45m case is lookup and drafting"},
             "needs": [["Salesforce", "read accounts and cases"], ["Intercom", "draft replies, never send"], ["Outlook", "read replies"]],
             "replay": [
                 {"thread": "Brightwell Health #48219", "at": "15:18",
                  "came_in": "“Still can't log in with SSO since your update this morning. Whole team is locked out.”",
                  "pulled": ["Enterprise plan, 140 seats, renews in March", "2 past SSO cases (#47810, #48011), both fixed by re-uploading the IdP certificate", "Open engineering ticket ENG-2291 on SSO after the 22 Nov release"],
                  "draft": "Hi Priya, sorry about this. Today's update changed how we read SSO certificates, and engineering is already on it (ENG-2291). In the meantime your admin can sign in with the backup link I've just sent them. I'll update you by 3pm at the latest.",
                  "case_update": "Status: escalated · linked ENG-2291 · next update due 15:00",
                  "you_sent": "Sent a similar reply at 15:31 without the backup sign-in link, then escalated at 15:45."},
                 {"thread": "Acme Logistics #48213", "at": "08:52",
                  "came_in": "“We've been charged twice for November. Can you sort this out?”",
                  "pulled": ["Two charges of £1,240 on 1 Nov, 3 minutes apart", "Card payment, Growth plan, no past billing issues"],
                  "draft": "Hi Tom, you're right, you were charged twice on 1 November. I've asked for the duplicate £1,240 to be refunded; it should reach your card in 3–5 working days.",
                  "case_update": "Status: waiting on refund approval",
                  "note": "The refund itself stays yours: it drafts the message and holds the case until you approve."}]}
    return day, agent


def data_with_demo():
    d = data()
    names = d["areas"]

    def area_index(name):
        if name not in names:
            names.append(name)
        return names.index(name)

    day, agent = demo_day(area_index)
    d["days"][DEMO_DAY] = day
    d["agents"].append(agent)
    d["demo"] = True
    return d
