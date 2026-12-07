"""Today page: what you worked on by day / week / month, and the agent suggestions that came from that work.

Served by the board at /today (scripts/serve_board.py, its data through memory_api.py). The page (today.html) fetches /today-data, which is built here from the
memory files on every request: time blocks, day digests, work types and the agent items in the registry.
No AI calls here."""
import datetime as dt
import json
import re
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
OLD_LABELS = {"suggested": "routine", "too early": "possible routine", "too small": "routine but small"}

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


def data(src=""):
    """The Memory tab, read from the memory folder as it is now laid out:
         memory/days/<date>.md        header (active time), headline, "Blocks at a glance"
         data/days/<date>/steps.tsv   the steps behind them
         data/inferred_threads.json   the look-back agent's threads (memory/inferred/threads/*.md, structured)
         data/inferred_ideas.json     the pattern agent's agent ideas (memory/inferred/ideas.md, structured)
       (both read through memory_build.load_threads / load_ideas, which fall back to the old inferred_paths.json /
       inferred_jobs.json). The page's older shape is kept so the UI stays the same: a block's "area" is now the
       bucket of the thread that cites it (or the thread's kind when it has no bucket, or "Not in a thread");
       the suggestions are agent ideas. Day files have no per-area summaries or scores any more."""
    data_dir, mem = _roots(src)
    threads = M.load_threads(data_dir).get("threads", [])
    ideas = M.load_ideas(data_dir).get("ideas", [])
    for j in ideas:                              # results written before the labels were renamed (1 Dec)
        j["label"] = OLD_LABELS.get(j.get("label", ""), j.get("label", ""))
    maps = M.load_maps(data_dir)
    names = []

    def area_index(name):
        if name not in names:
            names.append(name)
        return names.index(name)

    handable = {i: j.get("name", "") for j in ideas if j.get("label") == "routine" and not j.get("stage") for i in j.get("threads", [])}
    cites = {}                                   # (date, capture id) -> thread, from each link's block ids
    for p in threads:
        p["group"] = p.get("bucket") or p.get("kind") or "Other threads"
        for ln in p.get("links", []):
            for i in ln.get("ids", []):
                cites.setdefault((ln.get("date"), i), p)

    def thread_of(day, b):
        if b["first"] is None:
            return None
        for (d, i), p in cites.items():
            if d == day and b["first"] <= i <= (b["last"] or b["first"]):
                return p
        return None

    days = {}
    for f in sorted((mem / "days").glob("????-??-??.md")):
        day = f.stem
        md = _read_day_md(f)
        blocks, owner, groups, mins = [], {}, {}, {}
        for b in sorted(md["blocks"], key=lambda b: b["start"]):
            p = thread_of(day, b)
            gi = area_index(p["group"] if p else NOT_IN_A_THREAD)
            blocks.append([b["start"], b["end"], gi, (b["title"] + " — " if b["title"] else "") + b["what"]] + ([p["title"]] if p else []))
            for m in range(b["start"], max(b["start"] + 1, b["end"])):
                owner[m] = gi                                   # where blocks overlap, the later one wins
            mm = mins.setdefault(names[gi], [0, 0, set()])         # minutes, minutes in a routine idea's threads, ideas
            mm[0] += max(1, b["end"] - b["start"])
            if p and p["id"] in handable:
                mm[1] += max(1, b["end"] - b["start"])
                mm[2].add(handable[p["id"]])
            g = groups.setdefault(names[gi], [])
            t = p["title"] if p else b["title"]
            if t and t not in g:
                g.append(t)
        segs = []
        for m in sorted(owner):
            if segs and segs[-1][1] == m and segs[-1][2] == owner[m]:
                segs[-1][1] = m + 1
            else:
                segs.append([m, m + 1, owner[m]])
        steps = []
        for st in _steps(data_dir, day):                        # a step belongs to the thread of the block it falls in
            th = next((b[4] for b in blocks if len(b) > 4 and b[0] <= st[0] < max(b[1], b[0] + 1)), "")
            steps.append(st + [th])
        days[day] = {"segs": segs, "blocks": blocks, "steps": steps, "headline": md["headline"], "active": md["active"],
                     "sim": src or _sim_name(dt.date.fromisoformat(day)),
                     "areas": {k: {"summary": " · ".join(v[:4]) + (f" +{len(v) - 4} more" if len(v) > 4 else ""),
                                   # share of this group's block time that sits in threads of an idea labelled "routine"
                                   "score": round(100 * mins[k][1] / mins[k][0]) if ideas and mins[k][0] else None,
                                   "why": ("In agent ideas Claude could take on: " + ", ".join(sorted(mins[k][2]))) if mins[k][2] else ""}
                               for k, v in groups.items()}}

    decisions = load_decisions()
    agents = []
    for j in ideas:
        slug = re.sub(r"[^a-z0-9]+", "-", j.get("name", "").lower()).strip("-")
        jid = "idea:" + slug
        m = maps.get(j.get("name")) or {}
        rs = m.get("routes") or []
        steps_all = [s for r in rs for s in r.get("steps", [])]
        ps = [p for p in threads if p["id"] in set(j.get("threads", []))]
        area = j.get("bucket") or (ps[0]["group"] if ps else "") or NOT_IN_A_THREAD
        area_index(area)
        nd = max(1, j.get("n_days") or len(j.get("days", [])) or 1)
        agents.append({
            "id": jid, "name": j.get("name", ""), "area": area,
            "maturity": {"routine": "likely", "possible routine": "emerging", "routine but small": "emerging"}.get(j.get("label", ""), "emerging"),
            "created": (j.get("days") or [None])[0], "dates": sorted(j.get("days", [])),
            "summary": j.get("pitch") or j.get("why", ""), "why_now": j.get("why", "") if j.get("pitch") else "",
            "signals": [{"signal": "Varies", "evidence": v} for v in j.get("variations", [])],
            "watches": [(m.get("trigger") or {}).get("label") or "New cases of this idea"] if m else [p["title"] for p in ps[:4]],
            "keeps": [f"{j.get('count', len(ps))} case(s) so far"],
            "does": [s.get("label", "") for s in (rs[0].get("steps", []) if rs else [])],
            "asks_you": sorted({s.get("label", "") for s in steps_all if s.get("check_in")}),
            "why_label": j.get("label", ""), "to_mature": "Label: " + j.get("label", ""),
            "minutes_per_week": round((j.get("minutes_total") or 0) * 5 / nd) or None,
            "updates": [], "decision": (decisions.get(jid) or decisions.get("job:" + slug) or {}).get("choice"),   # (saved as "job:" before Dec)
        })

    status = _json(M.STATUS, {}) if not src else {}
    home, folder = str(Path.home()), str(mem)
    last = max(days) if days else dt.date.today().isoformat()
    return {"today": dt.date.today().isoformat() if not src else last, "areas": names,
            "threads": {p["title"]: {"id": p["id"], "status": p.get("status", ""), "kind": p.get("kind", ""), "keys": []}
                        for p in threads if p.get("title")},
            "memory_dir": "~" + folder[len(home):] if folder.startswith(home) else folder, "days": days, "agents": agents,
            "memory_updated": status.get("updated"), "waiting": status.get("waiting"),
            "paused": PAUSED.exists(), "src": src}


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


# the apps an agent's work happens in, from where its map's steps say they happen ("Outlook, Slack", "Notion case
# page", "Claude Code session"): the three named on the most steps. Websites count too (X, LinkedIn); a generic
# place ("email", "agent brief") does not.
# Claude chat and Claude Code are one app here, so one icon.
IDEA_APPS = [(r"\bclaude\b", "Claude"), (r"\boutlook\b", "Outlook"),
             (r"\bslack\b", "Slack"), (r"\bnotion\b", "Notion"), (r"\bchrome\b", "Chrome"), (r"\bterminal\b", "Terminal"),
             (r"\blinkedin\b", "LinkedIn"), (r"\bx\b", "X"), (r"\bairbnb\b", "Airbnb"), (r"\bdocusign\b", "DocuSign"),
             (r"\bcalendar\b", "Calendar"), (r"\bfigma\b", "Figma"), (r"\bgithub\b", "GitHub"), (r"\bgmail\b", "Gmail"),
             (r"\bgoogle (?:search|reviews|docs|sheets)\b", "Google"), (r"\bwhatsapp\b", "WhatsApp")]


def _idea_apps(m, most=3):
    n = {}
    for r in (m or {}).get("routes", []):
        for st in r.get("steps", []):
            w = str(st.get("where") or "").lower()
            for pat, name in IDEA_APPS:
                if re.search(pat, w):
                    n[name] = n.get(name, 0) + 1
    return [k for k, _ in sorted(n.items(), key=lambda x: -x[1])][:most]


def _apps(data_dir, day, active):
    """Minutes per app (and per website) on a day: the time from each capture to the next (at most 5 minutes) goes
    to its app, then the day is scaled to its active time, like the rest of the page."""
    db = data_dir / "events.db"
    if not db.exists():
        return {}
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
                "at": {k: (st.get(k) or {}).get("at", "") for k in ("day", "threads", "agents", "maps")}}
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


def view(src=""):
    """The Memory tab (today.html): one week at a time, built from the memory files as they are laid out now.
         memory/days/<date>.md        active time, headline, "Blocks at a glance"
         data/days/<date>/blocks.tsv  where each block happened (to spot calls and meetings)
         data/inferred_threads.json   threads (the look-back agent's), with status, waiting on, now
         data/inferred_agents.json    the agents worth building (mac/discover_agents.py), each with the blocks and
                                      threads it was found from; served as "ideas", keyed by the agent's id
         data/inferred_maps.json      which agents have a process map (by id)
         data/inferred_predictions.json  a likely next step per thread, used only if made after its last day
       All four are read through memory_build's load_* functions, which fall back to the old inferred_paths.json /
       inferred_jobs.json and old keys.
       Time: each minute of a day goes to the block that started last (blocks overlap), then the day is scaled so
       it adds up to the day's active time. A block belongs to the thread whose links cite its captures.
       Listening in the background (topics.json's "listened": a video or call playing while they did something
       else) is per topic on top of that, never in it: a topic's minutes when one of its sources played and none
       of its own blocks did (tlisten), and each source with when it played (heard)."""
    data_dir, mem = _roots(src)
    tj = M.load_threads(data_dir)
    threads, skipped = tj.get("threads", []), tj.get("skipped", [])
    aj = _json(data_dir / "inferred_agents.json", {})        # the agent finder (mac/discover_agents.py)
    agents = [a for a in aj.get("agents", []) if a.get("id")]
    maps = M.load_maps(data_dir)
    exs = _json(data_dir / "idea_examples.json", {})        # each time it was done, stage by stage (mac/idea_examples.py)
    preds = M.load_predictions(data_dir)
    # each block -> the agents whose evidence it is, workflow agents first (a block's "agent" is the first one)
    kind_of = {a["id"]: a.get("kind", "") for a in agents}
    ev_of = {}
    for a in sorted(agents, key=lambda a: a.get("kind") != "workflow"):
        for d, f in a.get("evidence_blocks") or []:
            ev_of.setdefault((d, f), []).append(a["id"])
    # each thread -> the agent it is in: the matter or thread agent that carries it on, else a workflow agent
    order = {"matter": 0, "thread": 1, "workflow": 2}
    idea_of = {}
    for a in sorted(agents, key=lambda a: order.get(a.get("kind"), 3)):
        for t in (a.get("evidence") or {}).get("threads") or []:
            idea_of.setdefault(t, a["id"])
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
        blocks, owner, towner, kowner, calls, smin = [], {}, {}, {}, [], {}
        franges[day] = [(b["first"], b["last"] or b["first"]) for b in md["blocks"] if b["first"] is not None]
        assigned = (tdays.get(day) or {}).get("assigned", {})
        for b in sorted(md["blocks"], key=lambda b: b["start"]):
            pid = thread_of(day, b)
            tid = assigned.get(str(b["first"]), "") if b["first"] is not None else ""
            if pid and tid:
                ptopic.setdefault(pid, {})[tid] = ptopic.setdefault(pid, {}).get(tid, 0) + 1
            ags = ev_of.get((day, b["first"]), []) if b["first"] is not None else []
            for aid in ags:                              # every agent it is evidence for: [minutes, blocks]
                x = smin.setdefault(aid, [0, 0])
                x[0] += max(1, b["end"] - b["start"])
                x[1] += 1
            stg = ags[0] if ags else ""
            blocks.append([b["start"], b["end"], b["title"], b["what"], pid, tid, stg])
            for m in range(b["start"], max(b["start"] + 1, b["end"])):
                owner[m] = pid
                towner[m] = tid
                kowner[m] = kind_of.get(stg, "")
            where, audio = extras.get(f"{b['start'] // 60:02d}:{b['start'] % 60:02d}", ("", ""))
            if CALL_RE.search(where) or "on the call" in audio:
                calls.append([b["start"], b["end"], b["title"], where.split(" | ")[0]])
        active = _active_min(md["active"]) or len(owner)
        k = active / max(1, len(owner))
        per = {}
        for m, pid in owner.items():
            per[pid] = per.get(pid, 0) + k
        per = {pid: round(v) for pid, v in per.items()}
        tper = {}
        for m, tid in towner.items():
            tper[tid] = tper.get(tid, 0) + k
        tper = {tid: round(v) for tid, v in tper.items()}
        kper = {}
        for m, kd in kowner.items():
            kper[kd] = kper.get(kd, 0) + k
        kper = {kd: round(v) for kd, v in kper.items()}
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
                     "stage": {n: [round(m * k), c] for n, (m, c) in smin.items()},     # agent id -> [minutes, blocks]
                     "kind": kper,                                  # agent kind -> minutes, each minute once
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
                       "idea": idea_of.get(p["id"], ""), "days": sorted(p.get("days", [])), "min": mins.get(p["id"], 0),
                       "topic": max(ptopic[p["id"]], key=ptopic[p["id"]].get) if p["id"] in ptopic else "",
                       "next": likely.get("label", "") if likely and fresh else "",
                       "topics": ptopic.get(p["id"], {}), "links": [_link(ln, franges) for ln in p.get("links", [])]})
    by_id = {x["id"]: x for x in out_threads}
    out_ideas = []                                       # the agents, in the shape the page's "ideas" had
    for a in agents:
        aid, ev = a["id"], a.get("evidence") or {}
        ps = [by_id[i] for i in ev.get("threads") or [] if i in by_id]
        mapped = aid in maps
        stale = map_stale(maps.get(aid), a)
        f = a.get("facts") or {}
        opened = []
        for o in f.get("open") or []:
            x = by_id.get(o["thread"]) or {}
            opened.append({"thread": o["thread"], "title": x.get("title") or o.get("title", ""), "state": x.get("state", ""),
                           "now": x.get("now") or o.get("now", ""), "waiting_on": x.get("waiting_on", "")})
        out_ideas.append({"name": aid, "id": aid, "agent_name": a.get("name", ""), "title": a.get("title", ""), "subtitle": a.get("subtitle", ""), "goes_in": a.get("goes_in", ""), "you_get": a.get("you_get", ""), "label": a.get("kind", ""),
                          "kind": a.get("kind", ""), "bucket": ps[0]["bucket"] if ps else "",
                          "threads": [x["id"] for x in ps], "loose": len(ev.get("blocks") or []),
                          "min": sum((d.get("stage") or {}).get(aid, [0])[0] for d in days.values()),
                          "mapped": mapped, "next": "Investigate" if mapped else "Map it",
                          "pitch": a.get("does", ""), "same": a.get("does", ""), "varies": a.get("person_keeps", ""),
                          "why": a.get("case") or a.get("why", ""), "case": a.get("case", ""),
                          "against": a.get("against", ""), "confidence": a.get("confidence", ""),
                          "watch_for": a.get("watch_for", ""), "trigger": a.get("trigger") or a.get("starts_when", ""),
                          "steps": a.get("steps", ""), "does": a.get("does", ""),
                          "hands_back": a.get("hands_back", ""), "person_keeps": a.get("person_keeps", ""),
                          "facts": {k: f.get(k) for k in ("blocks", "threads", "days", "minutes", "min_per_week",
                                                          "your_share", "your_min_per_week", "handover",
                                                          "could_save_per_week", "first", "last", "partly_blocks")},
                          "starts_from": a.get("starts_from", ""), "stakes": a.get("stakes", ""),
                          "stakes_level": a.get("stakes_level", ""), "simpler": a.get("simpler", ""),
                          "capped": a.get("capped", ""), "score": a.get("score"),
                          "waiting": a.get("waiting", ""),
                          "rank": a.get("rank"), "parts": a.get("parts") or [], "why_here": a.get("why_here", ""),
                          "agent_needs": a.get("agent_needs", ""), "did": a.get("did", ""), "goal": a.get("goal", ""), "keep_watch": a.get("keep_watch") or [],
                          "open": opened, "variations": [], "judgement": "", "judgement_why": "",
                          "stage": False, "part_of": [], "own_blocks": True, "topics": [],
                          "map": maps.get(aid) or None, "map_stale": stale,
                          "apps": _idea_apps(maps.get(aid)),
                          "examples": (exs.get(aid) or {}).get("examples") if mapped else None,
                          "agent": agent_info(mem, aid, a.get("title") or a.get("name") or "") if mapped else None})
    status = _json(M.STATUS, {}) if not src else {}
    home, folder = str(Path.home()), str(mem)
    last = max(days) if days else dt.date.today().isoformat()
    return {"today": dt.date.today().isoformat() if not src else last, "src": src, "days": days, "threads": out_threads,
            "ideas": out_ideas, "patterns": aj.get("patterns") or [], "other_min": mins.get("", 0),
            "topics": {k: {"name": v.get("name", ""), "area": v.get("area", ""), "about": v.get("about", "")}
                       for k, v in topics.get("topics", {}).items()},
            "areas": [a.get("name", "") for a in topics.get("areas", [])],
            "skipped": [{"date": x.get("date", ""), "time": x.get("time", ""), "title": x.get("title", ""), "why": x.get("why", "")} for x in skipped],
            "runs": {"lookback": tj.get("found"), "ideas": aj.get("found"), "maps": sum(1 for j in out_ideas if j["mapped"]),
                     "suggested": len(out_ideas)},
            "auto": _auto(data_dir, src),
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


def map_stale(m, a):
    """Why an idea's map no longer fits it ("" when it does): the finder renamed the agent, or its cases changed,
    since the map was drawn. Maps are kept by agent id across finder runs, so nothing else notices."""
    if not m or not a:
        return ""
    if m.get("idea") and a.get("name") and m["idea"].strip() != a["name"].strip():
        return f"drawn for \u201c{m['idea']}\u201d"
    key = lambda xs: {json.dumps(x, sort_keys=True) for x in xs or []}   # blocks can be lists or objects
    old, new = key(m.get("evidence")), key(a.get("evidence_blocks"))
    if old and new and old != new:
        return f"its cases changed ({len(new - old)} new, {len(old - new)} gone)"
    return ""


def agent_slug(name):
    import re
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "agent"


def agent_dir(mem, aid, title=""):
    """The agent's folder, named after its current name (its title), so it reads like the page. The id stays the
    same through the finder's renames; the folder follows the name: one found under an older name (its agent.json
    has this id, or it is named after the id) is moved, and a link is left at the old name, so a chat still
    writing there (Investigate running) lands in the same folder. Another agent already has the name: the id's
    first word is added."""
    root = mem / "agents"
    want = root / agent_slug(title or aid)
    if want.exists() and _owner(want) not in ("", aid):
        want = root / (agent_slug(title or aid)[:50] + "-" + agent_slug(aid)[:9].strip("-"))
    if want.is_dir():
        return want
    old = next((d for d in ([root / agent_slug(aid)] + (sorted(root.iterdir()) if root.is_dir() else []))
                if d.is_dir() and not d.is_symlink() and d != want and (d.name == agent_slug(aid) or _owner(d) == aid)), None)
    if old:
        try:
            old.rename(want)
            old.symlink_to(want.name)
        except OSError:
            return old
    return want


def _owner(d):
    """The agent id a folder belongs to (its agent.json), or "" when it has none."""
    try:
        return json.loads((d / "agent.json").read_text()).get("id") or ""
    except (OSError, ValueError):
        return ""


def _title(data_dir, aid):
    a = next((x for x in _json(data_dir / "inferred_agents.json", {}).get("agents", []) if x.get("id") == aid), None) or {}
    return a.get("title") or a.get("name") or ""


def _still_built(built):
    """build.json's "built", only while that workflow's skill is still there: a workflow deleted since is ready to
    build again, not a link to nothing in the Builder."""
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
    """A workflow built from this agent some other way (the Builder's "add workflow … (from agent idea …)", or by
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
    """The Builder's Memory tab for a workflow built from an agent idea (its board definition's from_agent): how it
    was built, read from the agent's folder (agent.json, investigation.json, build.json), and the updates Memory
    suggests for it (suggestions.json in the folder: {"items": [{"id", "title", "detail", "step", "status"}]}, open
    ones only). None when the folder isn't there."""
    data_dir, mem = _roots(src)
    d = agent_dir(mem, aid, _title(data_dir, aid))
    if not (d / "agent.json").exists():
        return None
    a = _json(d / "agent.json", {})
    idea, inv, b = a.get("idea") or {}, _json(d / "investigation.json", {}), _json(d / "build.json", {})
    f = idea.get("facts") or {}
    cases = [c.get("title") for c in _json(d / "cases.json", {}).get("cases", []) if c.get("title")]
    built_at = dt.datetime.fromtimestamp((d / "build.json").stat().st_mtime).isoformat(timespec="minutes") \
        if (d / "build.json").exists() else ""
    _mark_built(d, aid)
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
        "suggestions": sg}


def _mark_built(d, aid):
    """built.json in the agent's folder: which workflow it became and that workflow's steps now, so the Mac app's
    suggest stage (mac/suggest_updates.py), which can't see the board, knows what to compare your work with.
    Removed once the workflow is gone."""
    w, f = _built_from(aid), d / "built.json"
    try:
        if not w:
            f.unlink(missing_ok=True)
            return
        old = _json(f, {})
        new = {**w, "agent": aid, "since": old.get("since") or (dt.datetime.fromtimestamp((d / "build.json").stat().st_mtime)
                                                                 if (d / "build.json").exists() else dt.datetime.now()).isoformat(timespec="minutes")}
        if {k: old.get(k) for k in new} != new:
            f.write_text(json.dumps(new, indent=1, ensure_ascii=False))
    except OSError:
        pass


def set_suggestion(src, aid, sid, status, why=""):
    """Dismiss (or mark fixed) one of Memory's suggestions for a built agent: its status and why stay in
    suggestions.json, so the suggest stage won't raise the same thing again."""
    if status not in ("dismissed", "fixed", "open"):
        raise ValueError(status)
    data_dir, mem = _roots(src)
    f = agent_dir(mem, aid, _title(data_dir, aid)) / "suggestions.json"
    S = _json(f, {})
    hit = next((x for x in S.get("items", []) if x.get("id") == sid), None)
    if not hit:
        raise KeyError(sid)
    hit.update(status=status, why=why[:300], at=dt.datetime.now().isoformat(timespec="minutes"))
    f.write_text(json.dumps(S, indent=1, ensure_ascii=False))
    return hit


def ready_to_build(src=""):
    """Agent ideas Investigate has finished (build.json written) that aren't built: + Build's From your memory."""
    data_dir, mem = _roots(src)
    root = mem / "agents"
    out = []
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        if d.is_symlink() or not (d / "build.json").exists():
            continue
        b, aid = _json(d / "build.json", {}), _owner(d)
        if not aid or _still_built(b.get("built")) or _built_from(aid):
            continue
        out.append({"id": aid, "name": _title(data_dir, aid) or b.get("agent") or aid, "folder": _tilde(d) + "/",
                    "does": (b.get("design") or {}).get("does") or "", "when": (b.get("trigger") or {}).get("when") or ""})
    return out


def agent_info(mem, name, title=""):
    """What the idea page needs about its agent's folder: where it is, the two lines to copy, and the Investigate
    agent's latest investigation.json (None before it has written one)."""
    d = agent_dir(mem, name, title)
    q = name.replace('"', "'")
    folder = _tilde(d) + "/"
    return {"folder": folder,
            "lines": {"investigate": f'Investigate the agent idea "{q}". Follow {_tilde(PROMPTS / "investigate.md")}, folder {folder}',
                      "ask": f'Ask me the open questions for the agent idea "{q}". Follow {_tilde(PROMPTS / "ask-you.md")}, folder {folder}'},
            "inv": _json(d / "investigation.json", None),
            # Investigate's handover to the build (build.json): there once it has written one; "built" once built
            "build": (lambda b: b and {"open": len(b.get("open") or []), "built": _still_built(b.get("built")) or _built_from(name),
                                       "does": (b.get("design") or {}).get("does") or "",
                                       "when": (b.get("trigger") or {}).get("when") or "",
                                       "steps": [s.get("title") for s in b.get("steps") or [] if s.get("title")],
                                       "dropped": (b.get("design") or {}).get("dropped") or []})(_json(d / "build.json", None) or ({} if _built_from(name) else None)),
            "files": [f for f in AGENT_FILES if (d / f).exists()]}


def agent_start(src, name, again=False):
    """Investigate was started: write the agent's folder (agent.json, cases.json) so the one-line prompt is enough.
    name is the agent's id (inferred_agents.json). Never touches what the agents have written, except on again
    (Investigate again): their files then move to earlier/<time>/ in the folder, so the new run starts clean."""
    data_dir, mem = _roots(src)
    a = next((x for x in _json(data_dir / "inferred_agents.json", {}).get("agents", []) if x.get("id") == name), None)
    m = M.load_maps(data_dir).get(name)
    if not a or not m:
        raise KeyError(name)
    d = agent_dir(mem, name, a.get("title") or a.get("name") or "")
    d.mkdir(parents=True, exist_ok=True)
    if again:
        import shutil, time
        old = [d / f for f in ("investigation.json", "INVESTIGATION.md", "ANSWERS.md", "build.json", "data") if (d / f).exists()]
        if old:
            keep = d / "earlier" / time.strftime("%Y%m%d-%H%M%S")
            keep.mkdir(parents=True, exist_ok=True)
            for f in old:
                shutil.move(str(f), str(keep / f.name))
    ids = set((a.get("evidence") or {}).get("threads") or [])
    threads = [p for p in M.load_threads(data_dir).get("threads", []) if p.get("id") in ids]
    apps = sorted({str(s.get("where") or "").split("·")[0].split("(")[0].strip() for r in m.get("routes", []) for s in r.get("steps", [])} - {""})
    # search.py sits with the app's own code (memory_build's folder), not next to this page
    run = "cd " + _tilde(Path(M.__file__).resolve().parent) + " && DAY_RECORDER_DATA=" + _tilde(data_dir) + " " + _tilde(Path.home() / ".delegate" / ".venv" / "bin" / "python")
    # id and folder both written out: the folder's name drops the id's trailing hyphen, so neither is guessed from
    # the other. Every field the finder wrote about the job (does: the same each time; person_keeps: what varies and
    # stays with the person; starts_from, agent_needs, keep_watch: what starts it, what it reads, what it watches)
    agent = {"id": name, "folder": _tilde(d) + "/", **({"map_stale": map_stale(m, a)} if map_stale(m, a) else {}),
             "idea": {k: a.get(k) for k in ("id", "kind", "name", "title", "subtitle", "does", "parts", "goal", "gap",
                                             "did", "seen", "starts_from", "agent_needs", "person_keeps", "stakes",
                                             "handover", "keep_watch", "confidence", "facts") if a.get(k)},
             "map": m, "apps": apps, "cases": len(threads), "blocks": a.get("evidence_blocks") or [],
             "memory_search": run + ' search.py "<words>"   (add --steps, --screen, --app <name>, --days <n>)'}
    spec = Path(__file__).resolve().parents[1] / "scripts" / "agent_build.py"   # build.json's shape, in its docstring
    if spec.is_file():
        agent["build_spec"] = _tilde(spec)
    (d / "agent.json").write_text(json.dumps(agent, indent=2, ensure_ascii=False))
    (d / "cases.json").write_text(json.dumps({"cases": threads}, indent=2, ensure_ascii=False))
    return {"folder": _tilde(d) + "/"}


def agent_file(src, name, f):
    """One of the agents' markdown files, for the page's Open buttons."""
    if f not in AGENT_FILES:
        raise KeyError(f)
    data_dir, mem = _roots(src)
    return (agent_dir(mem, name, _title(data_dir, name)) / f).read_text()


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
