#!/usr/bin/env python3
"""Share memory for event mining: your work steps as an object-centric event log, in one zip you pass on by hand.

Nothing decides what a "case" is. Each step becomes one event, linked to every object it touched (a ticket, an
email, a document, a person, a site), with the same made-up id for the same object across apps and days, plus the
groupings the memory already has (thread, topic, area, session) as objects too. Whoever mines it picks the case
notion: per ticket, per document, per thread, per session, or object-centric.

What goes in: the steps of the chosen days whose area is shared (default: every area but Personal and Family). A
step is left out when its block or its own capture is tagged with a left-out area, and every step heard (audio) is
left out. Never in the zip: screenshots, screen text, what was heard, full links, page titles, step descriptions,
real names (people, documents, threads and topics become Person 3, Doc 12, Thread 4, Topic 2; sites keep their
domain only). Activities are plain words from one short list ("Reply to a message"): a model (share_labels.py)
reads each step's description on this Mac and picks one, so no name can come through; the rule's "reply · email"
stays as the step's `action`, and is the activity for a step the model couldn't place (or with --no-labels).

    memory_share.py preview [--days 14] [--to DATE] [--leave-out AREA ...] [--only AREA ...] [--views FILE]
                            what would go in, as JSON (writes nothing): per area, totals, an example case
    memory_share.py make    [same options] [--out DIR] [--titles]
                            writes memory-share-<to>.zip (default ~/Downloads); --titles keeps thread and topic
                            titles (off by default: they can name people)
                            --page FILE (both): also write the board's Share page state there (what was
                            asked, the views, the zip made); --ask "<their words>" goes on the page
    memory_share.py history                          every recorded day's minutes per area (the Share page's timeline)
    memory_share.py topics                           every topic, newest first, and the saved collections

--topics ID ...: a custom pick: only those topics' steps, over the days they span, whatever their area (the user
picked each one); with make, --save-as NAME keeps the pick in <data>/share/collections.json to share again.
    memory_share.py inspect <zip>                    what a memory share holds (writes nothing)
    memory_share.py open <zip> --into DIR            unpacks a memory share there, checked first

Agents: every agent idea the memory found (agent_ideas.json) whose topics have steps going in comes along: an
"suggested agent" object linked to those steps ("for agent"), and agents.json with its name, what it does, its options and
apps, in its own words but with known names swapped for the zip's made-up ones; its keywords, goals, case details
and stakes stay out. --no-agents leaves them out.

--views FILE: suggested starting views for whoever mines it, e.g. [{"name": "Customer service cases",
"case": "ticket", "topics": ["support-tickets"], "threads": ["reply-to-..."]}]; real topic and thread ids are
mapped to the zip's made-up ones, unknown ones are dropped. A view never limits what is in the zip.

Data: $DAY_RECORDER_DATA or ~/.delegate/data. Standard library only. Every command prints one JSON object; an
"error" key means nothing was written.
"""
import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import share_labels  # noqa: E402  plain-words activities (a model names each step once; kept in <data>/share)

FORMAT = "delegate-memory-share"
FORMAT_VERSION = 1
LEAVE_OUT = ("Personal", "Family")
SESSION_GAP_MIN = 15
BROWSERS = {"chrome", "google chrome", "safari", "arc", "firefox", "microsoft edge", "edge", "brave", "brave browser", "opera", "dia"}
MAX_UNPACKED = 200 * 1024 * 1024
FILES = ("README.md", "manifest.json", "ocel.json", "events.csv", "objects.csv", "relations.csv", "views.json", "agents.json")

# past tense (or other forms) -> the activity's verb
VERBS = {
    "opened": "open", "reopened": "open", "scrolled": "scroll", "switched": "switch", "typed": "type", "clicked": "click",
    "read": "read", "watched": "watch", "pasted": "paste", "sent": "send", "searched": "search", "checked": "check",
    "asked": "ask", "viewed": "view", "reviewed": "review", "browsed": "browse", "reloaded": "reload", "went": "go",
    "waited": "wait", "toggled": "toggle", "pressed": "press", "drafted": "draft", "copied": "copy", "returned": "return",
    "entered": "enter", "dictated": "dictate", "answered": "answer", "worked": "work", "turned": "turn", "ticked": "tick",
    "tested": "test", "replied": "reply", "wrote": "write", "edited": "edit", "closed": "close", "created": "create",
    "downloaded": "download", "uploaded": "upload", "selected": "select", "saved": "save", "ran": "run", "joined": "join",
    "called": "call", "deleted": "delete", "added": "add", "moved": "move", "dragged": "drag", "posted": "post",
    "commented": "comment", "liked": "like", "signed": "sign in", "logged": "log in", "filled": "fill in",
    "submitted": "submit", "approved": "approve", "paid": "pay", "booked": "book", "shared": "share", "renamed": "rename",
    "looked": "look", "listened": "listen", "started": "start", "stopped": "stop", "zoomed": "zoom", "played": "play",
    "paused": "pause", "accepted": "accept", "declined": "decline", "forwarded": "forward", "archived": "archive",
    "printed": "print", "exported": "export", "imported": "import", "installed": "install", "updated": "update",
    "changed": "change", "set": "set", "used": "use", "followed": "follow", "expanded": "expand", "collapsed": "collapse",
    "pinned": "pin", "highlighted": "highlight", "compared": "compare", "filtered": "filter", "sorted": "sort",
    "navigated": "navigate", "hovered": "hover", "minimised": "minimise", "minimized": "minimise", "dismissed": "dismiss",
    "confirmed": "confirm", "chose": "choose", "picked": "pick", "found": "find", "made": "make", "took": "take",
    "gave": "give", "put": "put", "left": "leave", "tried": "try", "spoke": "speak", "messaged": "message",
}
# object types that say what the work was on (first found names the activity's object), most specific first
WORK_TYPES = ("ticket", "case", "invoice", "order", "email", "doc", "file", "spreadsheet", "chat", "post", "article",
              "video", "artifact", "workflow", "agent", "product", "folder", "search", "org", "person", "app")
DROP_TYPES = {"", "—", "-", "objects", "topic", "thread", "note", "time"}
# the recorder names many kinds of thing; the zip keeps these and calls the rest "item"
TYPE_MAP = {"message": "chat", "channel": "chat", "sms": "chat", "message draft": "email", "draft": "doc",
            "page": "doc", "sheet": "spreadsheet", "table": "spreadsheet", "design": "doc", "canvas": "doc",
            "artboard": "doc", "repo": "repo", "commit": "repo", "branch": "repo", "meeting": "meeting",
            "booking": "order", "payment": "invoice", "account": "org", "fund": "org", "company": "org",
            "agent idea": "agent", "routine": "workflow", "skill": "workflow", "job": "workflow", "run": "workflow",
            "task": "task", "scheduled task": "task", "project": "project", "property": "property"}
KEEP_TYPES = set(WORK_TYPES) | {"site", "repo", "meeting", "task", "project", "property", "spreadsheet"}


def data_dir(arg=None):
    return Path(arg or os.environ.get("DAY_RECORDER_DATA") or Path.home() / ".delegate" / "data").expanduser()


def out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1))


# ---------- reading the memory ----------

def _times(day, text):
    """A step's 'HH:MM–HH:MM', 'HH:MM:SS–HH:MM:SS' or 'HH:MM:SS–MM:SS' (end in the start's hour) -> (start, end)."""
    base = dt.datetime.fromisoformat(day)
    text = next((t for t in reversed(text.split()) if ":" in t), "")      # "84136–84138 15:54:13–54:16": the time is last
    a, _, b =re.sub(r"\s", "", text).partition("–") if "–" in text else re.sub(r"\s", "", text).partition("-")
    sa = [int(x) for x in a.split(":")]
    if len(sa) == 2:
        sa.append(0)
    if len(sa) != 3 or not (0 <= sa[0] < 24 and 0 <= sa[1] < 60 and 0 <= sa[2] < 60):
        raise ValueError(f"not a time: {text}")
    start = base + dt.timedelta(hours=sa[0], minutes=sa[1], seconds=sa[2])
    if not b:
        return start, start
    sb = [int(x) for x in b.split(":")]
    if len(sb) == 3:
        end = base + dt.timedelta(hours=sb[0], minutes=sb[1], seconds=sb[2])
    elif len(a.split(":")) == 3:                       # MM:SS in the start's hour
        end = base + dt.timedelta(hours=sa[0], minutes=sb[0], seconds=sb[1])
        if end < start:
            end += dt.timedelta(hours=1)
    else:
        end = base + dt.timedelta(hours=sb[0], minutes=sb[1])
    return start, max(end, start)


def _range(s):
    """'122230-122240' or '#402-#406' -> (first, last) capture ids, or None."""
    m = re.findall(r"(\d+)", s or "")
    if not m:
        return None
    return int(m[0]), int(m[-1])


def _objects(text):
    """'type: label [id]; …' -> [(type, label, id)]."""
    got = []
    for part in re.split(r";\s*", text or ""):
        part = part.strip()
        m = re.match(r"^([A-Za-z][A-Za-z ]{0,20}):\s*(.+)$", part)
        if not m:
            continue
        typ = m.group(1).strip().lower()
        rest = m.group(2).strip()
        idm = re.search(r"\[([^\]]+)\]\s*$", rest)
        ident = idm.group(1).strip() if idm else ""
        label = rest[:idm.start()].strip() if idm else rest
        label = re.sub(r"\s*\([^)]*\)\s*$", "", label).strip()        # "(scorer)", "(Claude chat)": a role, not the name
        if typ in DROP_TYPES or not (label or ident):
            continue
        if typ != "url":
            typ = TYPE_MAP.get(typ, typ)
            if typ not in KEEP_TYPES:
                typ = "item"
        got.append((typ, label, ident))
    return got


def _site(text):
    m = re.search(r"https?://([^/\s\]]+)", text or "")
    if m:
        return m.group(1).lower().removeprefix("www.")
    return ""


def load(data, first, last):
    """Every step of the days first..last (dates), with its block's topic, thread and area attached."""
    topics_doc = {}
    tp = data / "topics.json"
    if tp.exists():
        topics_doc = json.loads(tp.read_text())
    topic_area = {k: (v.get("area") or "") for k, v in (topics_doc.get("topics") or {}).items()}
    topic_name = {k: (v.get("name") or k) for k, v in (topics_doc.get("topics") or {}).items()}
    assigned_by_day = {d: (v.get("assigned") or {}) for d, v in (topics_doc.get("days") or {}).items()}
    thread_title = {}
    th = data / "inferred_threads.json"
    if th.exists():
        for t in json.loads(th.read_text()).get("threads", []):
            thread_title[t.get("id")] = t.get("title") or t.get("id")

    steps = []
    day = first
    while day <= last:
        d = day.isoformat()
        folder = data / "days" / d
        blocks = []
        bp = folder / "blocks.tsv"
        if bp.exists():
            for line in bp.read_text().splitlines():
                if not line.strip() or line.startswith("#"):
                    continue
                c = line.split("\t")
                r = _range(c[5] if len(c) > 5 else "")
                if r:
                    blocks.append((r[0], r[1], (c[12] if len(c) > 12 else "").strip(), (c[6] if len(c) > 6 else "").strip()))
        assigned = assigned_by_day.get(d, {})
        sp = folder / "steps.tsv"
        if sp.exists():
            for n, line in enumerate(sp.read_text().splitlines()):
                if not line.strip() or line.startswith("#"):
                    continue
                c = line.split("\t") + [""] * 6
                try:
                    start, end = _times(d, c[0])
                except (ValueError, IndexError):
                    continue
                r = _range(c[5])
                topic = thread = ""
                own_topic = ""
                if r:
                    for b0, b1, btopic, bthread in blocks:
                        if b0 <= r[0] <= b1:
                            topic, thread = btopic, bthread
                            break
                    own_topic = assigned.get(str(r[0]), "")
                steps.append({
                    "day": d, "n": n, "start": start, "end": end, "where": c[1], "action": c[2].strip(),
                    "objects": c[4], "topic": topic, "thread": thread,
                    "area": topic_area.get(topic, ""), "own_area": topic_area.get(own_topic, ""),
                    "own_topic": own_topic,
                })
        day += dt.timedelta(days=1)
    return steps, topic_name, thread_title, sorted({a for a in topic_area.values() if a})


# ---------- turning steps into events ----------

def _app_place(where):
    parts = [p.strip() for p in (where or "").split("·")]
    app = parts[0] if parts else ""
    place = ""
    if app.lower() in BROWSERS and len(parts) > 1:
        place = parts[1].split("/")[0].lower().removeprefix("www.")    # the site's domain, never its path or title
        if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}|localhost|127\.0\.0\.1|(\d+\.){3}\d+", place.split(":")[0]):
            place = ""                                                  # a description ("notion (x workspace)"), not a domain
    return app or "unknown", place


def _activity(action, objs, app):
    words = re.findall(r"[A-Za-z]+", action or "")
    verb = ""
    for w in words[:3]:
        v = VERBS.get(w.lower())
        if v:
            verb = v
            break
    if not verb and words:
        w = words[0].lower()
        verb = VERBS.get(w) or "other"
    kinds = [t for t, _, _ in objs]
    what = next((t for t in WORK_TYPES if t in kinds), "")
    return f"{verb or 'other'} · {what or 'app'}"


class Names:
    """The same real thing always gets the same made-up name: Person 3, Doc 12, Thread 4."""

    def __init__(self):
        self.ids = {}
        self.count = Counter()

    def get(self, typ, key):
        k = (typ, key.strip().lower())
        if k not in self.ids:
            self.count[typ] += 1
            self.ids[k] = f"{typ.capitalize()} {self.count[typ]}"
        return self.ids[k]


def keep(steps, leave_out, only, unknown=False, topics=None):
    """The steps that go in, in order, and why the others don't. With topics (a custom pick), only the steps of those
    topics go in, whatever their area: the user picked each one."""
    pick = set(topics or [])
    leave = {a.lower() for a in leave_out}
    keep_only = {a.lower() for a in only} if only else None
    kept, dropped = [], Counter()
    for s in sorted(steps, key=lambda x: (x["start"], x["day"], x["n"])):
        if s["action"].startswith("🎙") or s["action"].lower().startswith(("heard", "said", "dictated")):
            dropped["heard (audio)"] += 1
            continue
        if pick:
            if s["topic"] in pick or s["own_topic"] in pick:
                kept.append(s)
            else:
                dropped["not in the picked topics"] += 1
            continue
        areas = {s["area"].lower(), s["own_area"].lower()} - {""}
        if not areas and not unknown:
            dropped["no area, so it can't be checked"] += 1
            continue
        if areas & leave:
            dropped["left-out area"] += 1
            continue
        if keep_only is not None and not (areas & keep_only):
            dropped["not in the chosen areas"] += 1
            continue
        kept.append(s)

    return kept, dropped


def load_agents(data):
    """The agent ideas the memory found (mac/agent_ideas.py), each with the topics it came from."""
    try:
        return json.loads((data / "agent_ideas.json").read_text()).get("agents") or []
    except (OSError, ValueError, AttributeError):
        return []


def _scrub(text, swaps):
    """Known real names (people, documents, topics, the agent's own proper-noun keywords) swapped for made-up ones."""
    text = str(text or "")
    low = text.lower()
    # only the names that appear at all, longest first, in one pattern: hundreds of names stay cheap
    hit = sorted((r for r in swaps if len(r) >= 3 and r in low), key=len, reverse=True)
    if not hit:
        return text
    pat = re.compile(r"(?<![\w])(" + "|".join(re.escape(r) for r in hit) + r")(?![\w])", re.I)
    return pat.sub(lambda m: swaps[m.group(1).lower()], text)


def link_agents(agents, events, rel, objects, names, ev_topics, topic_name, titles):
    """Each agent whose topics have steps going in: an object of type "suggested agent", linked to those steps, and its entry
    for agents.json. Pure."""
    out = []
    by_topic = defaultdict(list)
    for e, ts in zip(events, ev_topics):
        for t in ts:
            by_topic[t].append(e)
    swaps = {real: fake for (typ, real), fake in names.ids.items() if typ in ("person", "email")}
    if not titles:
        swaps.update({str(n).lower(): names.ids[("topic", k.lower())] for k, n in topic_name.items()
                      if ("topic", k.lower()) in names.ids and n})
    for ag in agents:
        own = [t for t in ag.get("topics") or [] if by_topic.get(t)]
        if not own:
            continue
        aid = f"Suggested agent {len(out) + 1}"      # not "Agent N": agents the steps touched already use that
        sw = dict(swaps)
        for k in ag.get("keywords") or []:         # its own proper nouns (a person, a company): never in the zip
            if isinstance(k, str) and k[:1].isupper():
                sw[k.lower()] = "[name]"
        evs, seen = [], set()
        for t in own:
            for e in by_topic[t]:
                if e["id"] not in seen:
                    seen.add(e["id"])
                    evs.append(e)
        name = _scrub(ag.get("name"), sw)
        objects[aid] = {"id": aid, "type": "suggested agent", "label": name}
        for e in evs:
            e["links"].append((aid, "for agent"))
            rel.append((e["id"], aid, "for agent"))
        out.append({
            "id": aid, "name": name, "summary": _scrub(ag.get("summary"), sw),
            "shape": ag.get("shape") or "", "apps": [a for a in ag.get("apps") or [] if isinstance(a, str)],
            "options": [{"do": _scrub(o.get("do"), sw), "when": _scrub(o.get("when"), sw)}
                        for o in ag.get("options") or [] if isinstance(o, dict) and o.get("do")],
            "topics": sorted({names.ids[("topic", t.lower())] for t in own if ("topic", t.lower()) in names.ids}),
            "events": len(evs), "minutes": round(sum(e["minutes"] for e in evs)),
            "days": sorted({e["start"].date().isoformat() for e in evs}),
        })
    return out


def build(steps, leave_out, only, topic_name, thread_title, titles=False, views=None, unknown=False, labels=None,
          topics=None, agents=None):
    """Events, objects, relations, what was left out, the mapped views and the agents. Pure: nothing is written. With
    agents (load_agents), the ones whose topics have steps going in are linked to those steps (link_agents)."""
    kept, dropped = keep(steps, leave_out, only, unknown, topics)
    names = Names()
    ev_topics = []

    events, objects, rel = [], {}, []
    session = 0
    last_end = None
    for i, s in enumerate(kept, 1):
        if last_end is None or (s["start"] - last_end).total_seconds() > SESSION_GAP_MIN * 60 or s["start"].date() != last_end.date():
            session += 1
        last_end = max(s["end"], last_end or s["end"])
        app, place = _app_place(s["where"])
        objs = _objects(s["objects"])
        eid = f"e{i}"
        links = []

        def link(oid, otype, qualifier, label=None):
            if oid not in objects:
                objects[oid] = {"id": oid, "type": otype, "label": label or oid}
            links.append((oid, qualifier))

        for typ, label, ident in objs:
            if typ == "url":
                site = _site(ident or label)
                if site:
                    link(f"site:{site}", "site", "on", site)
                continue
            oid = names.get(typ, ident or label)
            link(oid, typ, "touched")
        if place:
            link(f"site:{place}", "site", "on", place)
        link(f"app:{app}", "app", "in", app)
        if s["thread"]:
            tid = names.get("thread", s["thread"])
            link(tid, "thread", "part of", thread_title.get(s["thread"], s["thread"]) if titles else tid)
        if s["topic"]:
            pid = names.get("topic", s["topic"])
            link(pid, "topic", "about", topic_name.get(s["topic"], s["topic"]) if titles else pid)
        if s["area"]:
            link(f"area:{s['area']}", "area", "in area", s["area"])
        link(f"Session {session}", "session", "in session")
        seen, uniq = set(), []
        for oid, q in links:
            if oid not in seen:
                seen.add(oid)
                uniq.append((oid, q))
        mins = round((s["end"] - s["start"]).total_seconds() / 60, 1)
        events.append({
            "id": eid, "activity": (labels or {}).get(share_labels.step_key(s)) or _activity(s["action"], objs, app),
            "action": _activity(s["action"], objs, app), "start": s["start"], "end": s["end"],
            "minutes": mins, "app": app, "site": place, "area": s["area"],
            "thread": next((o for o, q in uniq if q == "part of"), ""),
            "topic": next((o for o, q in uniq if q == "about"), ""),
            "session": f"Session {session}", "links": uniq,
        })
        rel.extend((eid, o, q) for o, q in uniq)
        ev_topics.append({t for t in (s["topic"], s.get("own_topic")) if t})

    mapped_views = []
    for v in views or []:
        mv = {"name": v.get("name") or "View", "case": v.get("case") or "thread"}
        for key, typ in (("topics", "topic"), ("threads", "thread")):
            ids = [names.ids.get((typ, x.lower())) for x in v.get(key) or []]
            ids = [x for x in ids if x and x in objects]
            if ids:
                mv[key] = ids
        if v.get("note"):
            mv["note"] = v["note"]
        mapped_views.append(mv)
    found = link_agents(agents or [], events, rel, objects, names, ev_topics, topic_name, titles)
    return events, objects, rel, dropped, mapped_views, found


# ---------- what it holds, in numbers ----------

def summary(steps, events, objects, dropped, all_areas, leave_out, only, first, last):
    by_area = defaultdict(lambda: {"steps": 0, "minutes": 0})
    for s in steps:
        a = s["area"] or "(no area)"
        by_area[a]["steps"] += 1
        by_area[a]["minutes"] += (s["end"] - s["start"]).total_seconds() / 60
    shared = Counter(e["area"] or "(no area)" for e in events)
    leave = {a.lower() for a in leave_out}
    areas = []
    for a, v in sorted(by_area.items(), key=lambda kv: -kv[1]["minutes"]):
        inc = shared.get(a, 0)
        areas.append({"area": a, "steps": v["steps"], "minutes": round(v["minutes"]), "shared_steps": inc,
                      "left_out": inc == 0})
    types = Counter(o["type"] for o in objects.values())
    acts = Counter(e["activity"] for e in events)
    with_obj = sum(1 for e in events if any(q == "touched" for _, q in e["links"]))
    threads = Counter(e["thread"] for e in events if e["thread"])
    example = None
    if threads:
        tid = max(threads, key=lambda t: (len({e["activity"] for e in events if e["thread"] == t}) if threads[t] <= 60 else 0, threads[t]))
        seq = [e for e in events if e["thread"] == tid][:12]
        example = {"case": tid, "steps": threads[tid],
                   "first": [{"time": e["start"].strftime("%d %b %H:%M"), "activity": e["activity"], "app": e["app"],
                              "objects": [o for o, q in e["links"] if q == "touched"][:3]} for e in seq]}
    return {
        "window": [first.isoformat(), last.isoformat()],
        "events": len(events), "steps_recorded": len(steps),
        "left_out": dict(dropped), "areas": areas, "all_areas": all_areas,
        "events_with_objects": with_obj,
        "objects": dict(types.most_common()),
        "activities": len(acts), "top_activities": acts.most_common(12),
        "threads": len(threads), "sessions": len({e["session"] for e in events}),
        "example": example,
    }


def page_extras(steps, events, mviews, topic_name, leave_out, unknown=False):
    """What the board's Share page draws, beyond the summary: hours per day by area, what an area left out would add,
    the biggest topics (suggestions), and for each focus view the apps its steps go through. For the user's own page
    only: never written into the zip (topic names can name people)."""
    days = defaultdict(lambda: defaultdict(float))
    could = Counter()
    topics = defaultdict(lambda: {"steps": 0, "minutes": 0.0, "area": ""})
    for s in steps:
        a = s["area"] or "(no area)"
        days[s["day"]][a] += (s["end"] - s["start"]).total_seconds() / 60
        heard = s["action"].startswith("🎙") or s["action"].lower().startswith(("heard", "said", "dictated"))
        if not heard:
            could[a] += 1
        if s["topic"] and s["area"] and not heard:
            t = topics[s["topic"]]
            t["steps"] += 1
            t["minutes"] += (s["end"] - s["start"]).total_seconds() / 60
            t["area"] = s["area"]
    leave = {x.lower() for x in leave_out}
    top = sorted(((k, v) for k, v in topics.items() if v["area"].lower() not in leave), key=lambda kv: -kv[1]["minutes"])
    flows = []
    for v in mviews:
        want = set(v.get("topics") or []) | set(v.get("threads") or [])
        evs = [e for e in events if e["topic"] in want or e["thread"] in want]
        if not evs:
            flows.append({"name": v["name"], "steps": 0, "threads": 0, "apps": []})
            continue
        by_case = defaultdict(list)
        for e in evs:
            by_case[e["thread"] or e["session"]].append(e)
        pos = defaultdict(list)                       # where each app usually comes in a case, 0 first .. 1 last
        for case in by_case.values():
            seen = []
            for e in case:
                if e["app"] not in seen:
                    seen.append(e["app"])
            for i, ap in enumerate(seen):
                pos[ap].append(i / max(1, len(seen) - 1))
        n = Counter(e["app"] for e in evs)
        apps = sorted(n.most_common(6), key=lambda kv: sum(pos[kv[0]]) / len(pos[kv[0]]))
        acts = Counter(e["activity"] for e in evs).most_common(4)
        flows.append({"name": v["name"], "case": v.get("case"), "steps": len(evs),
                      "threads": len({e["thread"] for e in evs if e["thread"]}),
                      "apps": [{"app": ap, "steps": c} for ap, c in apps], "activities": acts})
    return {
        "days": [{"date": d, "areas": {a: round(m) for a, m in sorted(days[d].items())}} for d in sorted(days)],
        "could_share": dict(could),
        "suggestions": [{"id": k, "name": topic_name.get(k, k), "area": v["area"], "steps": v["steps"],
                         "minutes": round(v["minutes"])} for k, v in top[:6]],
        "flows": flows, "unknown": bool(unknown),
    }


def history(data):
    """Every recorded day with its minutes per area, for the Share page's timeline (writes nothing)."""
    folders = sorted(f.name for f in (data / "days").iterdir() if f.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", f.name))
    if not folders:
        return {"days": [], "first": None, "last": None}
    first, last = dt.date.fromisoformat(folders[0]), dt.date.fromisoformat(folders[-1])
    steps, topic_name, _, _ = load(data, first, last)
    tp = data / "topics.json"
    topic_area = {k: (v.get("area") or "") for k, v in ((json.loads(tp.read_text()).get("topics") or {}) if tp.exists() else {}).items()}
    per = defaultdict(lambda: defaultdict(float))
    tops = defaultdict(lambda: defaultdict(float))
    for s in steps:
        m = (s["end"] - s["start"]).total_seconds() / 60
        per[s["day"]][s["area"] or "(no area)"] += m
        t = s["topic"] or s["own_topic"]
        if t:
            tops[s["day"]][t] += m
    days, d = [], first
    while d <= last:                                   # every day, recorded or not, so the timeline keeps its scale
        k = d.isoformat()
        top = sorted(tops[k].items(), key=lambda kv: -kv[1])
        days.append({"date": k, "areas": {a: round(m) for a, m in sorted(per[k].items()) if round(m)},
                     "topics": [{"name": topic_name.get(t, t), "area": topic_area.get(t, ""), "minutes": round(m)}
                                for t, m in top if round(m)][:12]})   # the page's hover card only: never in a zip
        d += dt.timedelta(days=1)
    return {"days": days, "first": first.isoformat(), "last": last.isoformat()}


def all_topics(data):
    """Every topic in memory, newest first, for the Share page's custom pick: id, name, area, first and last day."""
    tp = data / "topics.json"
    doc = json.loads(tp.read_text()) if tp.exists() else {}
    rows = [{"id": k, "name": v.get("name") or k, "area": v.get("area") or "", "first": v.get("first_seen") or "",
             "last": v.get("last_seen") or ""} for k, v in (doc.get("topics") or {}).items() if isinstance(v, dict)]
    return sorted(rows, key=lambda r: (r["last"], r["first"]), reverse=True)


def collections_path(data):
    return data / "share" / "collections.json"


def load_collections(data):
    try:
        got = json.loads(collections_path(data).read_text()).get("collections")
        return [c for c in got if isinstance(c, dict) and c.get("name") and isinstance(c.get("topics"), list)]
    except (OSError, ValueError, AttributeError, TypeError):
        return []


def save_collection(data, name, topics):
    """A custom pick kept under its name, to share again (the newest first; the same name is replaced)."""
    name = re.sub(r"\s+", " ", name).strip()[:80]
    cols = [c for c in load_collections(data) if c["name"].lower() != name.lower()]
    cols.insert(0, {"name": name, "topics": list(topics), "t": dt.datetime.now().isoformat(timespec="seconds")})
    path = collections_path(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps({"collections": cols[:50]}, ensure_ascii=False, indent=1))
    tmp.replace(path)


def topic_window(data, topics):
    """The days a custom pick spans: its topics' first to last day."""
    rows = [r for r in all_topics(data) if r["id"] in set(topics)]
    firsts = [r["first"] for r in rows if r["first"]]
    lasts = [r["last"] for r in rows if r["last"]]
    if not firsts or not lasts:
        return None
    return dt.date.fromisoformat(min(firsts)), dt.date.fromisoformat(max(lasts))


def write_page(path, state):
    """The Share page's state (the board polls it): written whole, so the page never reads half of it."""
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    tmp.replace(path)


# ---------- the zip ----------

def _iso(t):
    """Local time with its offset (2026-12-03T09:12:00+00:00): mining tools read a time without one as text."""
    return t.astimezone().isoformat(timespec="seconds")


def ocel(events, objects):
    otypes = sorted({o["type"] for o in objects.values()})
    etypes = sorted({e["activity"] for e in events})
    attrs = [{"name": n, "type": "string"} for n in ("action", "app", "site", "area")] + [{"name": "minutes", "type": "float"},
                                                                                {"name": "end", "type": "time"}]
    return {
        "objectTypes": [{"name": t, "attributes": [{"name": "label", "type": "string"}]} for t in otypes],
        "eventTypes": [{"name": t, "attributes": attrs} for t in etypes],
        "objects": [{"id": o["id"], "type": o["type"],
                     "attributes": [{"name": "label", "time": "1970-01-01T00:00:00+00:00", "value": o["label"]}]}
                    for o in objects.values()],
        "events": [{"id": e["id"], "type": e["activity"], "time": _iso(e["start"]),
                    "attributes": [{"name": "action", "value": e["action"]}, {"name": "app", "value": e["app"]}, {"name": "site", "value": e["site"]},
                                   {"name": "area", "value": e["area"]}, {"name": "minutes", "value": e["minutes"]},
                                   {"name": "end", "value": _iso(e["end"])}],
                    "relationships": [{"objectId": o, "qualifier": q} for o, q in e["links"]]}
                   for e in events],
    }


def _csv(rows, header):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


README = """# Memory share: work steps for event mining

{events} events (one per recorded work step) from {first} to {last}, over {areas}.
Made with Delegate. Nothing here was chosen as "the case": pick the case notion that fits what you look for.

## Files
- `ocel.json`: OCEL 2.0 (object-centric event log). pm4py: `pm4py.read_ocel2_json("ocel.json")`; also Celonis
  object-centric, ocpa.
- `events.csv`: one row per event, with `thread`, `topic` and `session` columns ready as case ids (Disco, ProM,
  Celonis classic, pm4py `format_dataframe`), and the ids of the objects it touched.
- `relations.csv`: event to object, with how it was linked (touched, on, in, part of, about, in area, in session).
  Pick an object type (ticket, email, doc, person…) as the case: join on `object_id`.
- `objects.csv`: every object and its type.
- `views.json`: suggested starting views from the person who shared it (optional; they never limit what is here).
- `agents.json`: the agents Delegate suggested from this work ({agents}), each with what it would do, its apps and
  the made-up topics it came from. Each is also an object of type `suggested agent`, linked to its steps ("for agent"):
  pick it as the case to see the work it would take on.

## Object types
{types}

## How to read it
- `activity` is what the step was for, in plain words, from one fixed list of a few dozen ("Reply to a message",
  "Review a design mock"): the same kind of step has the same activity in every case. Use it as the activity.
  `action` is the finer hand-level label made by rule ("reply · email", "switch · chat"), for drilling down.
  Runs of the same activity in a row are one piece of the step: collapse them before discovering a model.
- People, documents, emails and other things have made-up names (Person 3, Doc 12): the same thing has the same
  name everywhere in this zip. Sites keep their domain only. Apps keep their name.
- `thread` is the recorder's guess at one piece of work from start to end, `topic` what it was about, `session`
  a stretch of work with no break over {gap} minutes. All are guesses: threads can miss steps, and a workflow can
  cross topics. Object ids (a ticket, an email) are often the better case.
- Times are local, to the second, with their offset. `minutes` is how long the step took; a step left open (a document on screen
  for hours) can be long, so cap durations before averaging.
- Areas keep the names the sharer gave them; apps keep theirs.

## Never in this zip
Screenshots, what was on screen, anything heard, full links, page titles, step descriptions, real names, and
every step in the areas left out ({left}).
"""


def make_zip(path, events, objects, rel, views, summ, leave_out, titles, agents=None):
    ev_rows = [[e["id"], e["activity"], e["action"], _iso(e["start"]), _iso(e["end"]), e["minutes"], e["app"], e["site"],
                e["area"], e["thread"], e["topic"], e["session"],
                ";".join(o for o, q in e["links"] if q == "touched")] for e in events]
    manifest = {"format": FORMAT, "format_version": FORMAT_VERSION, "kind": "memory",
                "made": dt.date.today().isoformat(), "window": summ["window"], "events": len(events),
                "objects": len(objects), "areas": sorted({e["area"] for e in events if e["area"]}),
                "left_out_areas": list(leave_out), "titles": bool(titles), "agents": len(agents or []),
                "files": list(FILES)}
    readme = README.format(events=len(events), first=summ["window"][0], last=summ["window"][1],
                           areas=", ".join(manifest["areas"]) or "no areas",
                           types="\n".join(f"- {t}: {n}" for t, n in summ["objects"].items()),
                           gap=SESSION_GAP_MIN, left=", ".join(leave_out) or "none",
                           agents=f"{len(agents or [])} of them" if agents else "none this time")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".zip.part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.md", readme)
        z.writestr("manifest.json", json.dumps(manifest, indent=1))
        z.writestr("ocel.json", json.dumps(ocel(events, objects), ensure_ascii=False))
        z.writestr("events.csv", _csv(ev_rows, ["event_id", "activity", "action", "start", "end", "minutes", "app", "site", "area",
                                                "thread", "topic", "session", "objects"]))
        z.writestr("objects.csv", _csv([[o["id"], o["type"], o["label"]] for o in objects.values()],
                                       ["object_id", "type", "label"]))
        z.writestr("relations.csv", _csv([list(r) for r in rel], ["event_id", "object_id", "qualifier"]))
        z.writestr("views.json", json.dumps(views, indent=1, ensure_ascii=False))
        z.writestr("agents.json", json.dumps(agents or [], indent=1, ensure_ascii=False))
    tmp.replace(path)
    return manifest


# ---------- the other end ----------

def _read_manifest(z):
    try:
        m = json.loads(z.read("manifest.json"))
    except (KeyError, ValueError):
        return None
    return m if m.get("format") == FORMAT else None


def inspect(zpath):
    try:
        with zipfile.ZipFile(zpath) as z:
            m = _read_manifest(z)
            if not m:
                return {"error": "not a Delegate memory share (no manifest of that format)"}
            names = z.namelist()
            size = sum(i.file_size for i in z.infolist())
            odd = [n for n in names if n not in FILES]
    except (zipfile.BadZipFile, OSError) as e:
        return {"error": f"can't read the zip: {e}"}
    return {"kind": "memory", "manifest": m, "files": names, "unexpected_files": odd, "unpacked_bytes": size,
            "too_big": size > MAX_UNPACKED}


def open_share(zpath, into):
    info = inspect(zpath)
    if "error" in info:
        return info
    if info["too_big"]:
        return {"error": f"unpacks to {info['unpacked_bytes']} bytes, over the {MAX_UNPACKED} limit"}
    m = info["manifest"]
    name = f"memory-share-{m['window'][0]}-to-{m['window'][1]}"
    dest = Path(into).expanduser() / name
    k = 2
    while dest.exists():
        dest = Path(into).expanduser() / f"{name}-{k}"
        k += 1
    dest.mkdir(parents=True)
    with zipfile.ZipFile(zpath) as z:
        for n in FILES:                       # only the known files, flat: nothing else is unpacked
            if n in z.namelist():
                (dest / n).write_bytes(z.read(n))
    return {"opened": str(dest), "manifest": m, "files": sorted(p.name for p in dest.iterdir()), "skipped": info["unexpected_files"]}


# ---------- command line ----------

def _window(a):
    last = dt.date.fromisoformat(a.to) if a.to else dt.date.today()
    return last - dt.timedelta(days=a.days - 1), last


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("preview", "make"):
        s = sub.add_parser(name)
        s.add_argument("--data")
        s.add_argument("--days", type=int, default=14)
        s.add_argument("--to", help="last day, YYYY-MM-DD (default today)")
        s.add_argument("--leave-out", nargs="*", default=list(LEAVE_OUT), metavar="AREA")
        s.add_argument("--only", nargs="*", default=[], metavar="AREA")
        s.add_argument("--views", help="a JSON file of suggested views")
        s.add_argument("--titles", action="store_true")
        s.add_argument("--with-unknown", action="store_true", default=True,
                       help="share steps with no area yet (the default: they fall between blocks of work)")
        s.add_argument("--no-unknown", dest="with_unknown", action="store_false",
                       help="leave out steps with no area yet (they can't be checked against the areas left out)")
        s.add_argument("--page", help="the board's Share page state file: what was asked, the views, the zip made")
        s.add_argument("--ask", default="", help="what the user asked to focus on, in their words (for the page)")
        s.add_argument("--no-labels", action="store_true", help="rule labels only (\"type · chat\"): no model call")
        s.add_argument("--no-agents", action="store_true", help="leave out the agents found in this work")
        s.add_argument("--topics", nargs="*", default=[], metavar="ID",
                       help="a custom pick: only these topics' steps, over the days they span (areas don't apply)")
        if name == "make":
            s.add_argument("--out", default=str(Path.home() / "Downloads"))
            s.add_argument("--save-as", default="", help="keep the custom pick under this name, to share again")
    s = sub.add_parser("history")
    s.add_argument("--data")
    s = sub.add_parser("topics")
    s.add_argument("--data")
    s = sub.add_parser("inspect")
    s.add_argument("zip")
    s = sub.add_parser("open")
    s.add_argument("zip")
    s.add_argument("--into", required=True)
    a = p.parse_args(argv)

    if a.cmd == "inspect":
        return out(inspect(a.zip))
    if a.cmd == "open":
        return out(open_share(a.zip, a.into))

    data = data_dir(a.data)
    if not (data / "days").is_dir():
        return out({"error": f"no memory found at {data}"})
    if a.cmd == "history":
        return out(history(data))
    if a.cmd == "topics":
        return out({"topics": all_topics(data), "collections": load_collections(data)})
    first, last = _window(a)
    known = {r["id"]: r for r in all_topics(data)}
    a.topics = [t for t in dict.fromkeys(a.topics) if t in known]
    if a.topics:
        first, last = topic_window(data, a.topics) or (first, last)
        a.leave_out = []
    views = []
    if a.views:
        try:
            views = json.loads(Path(a.views).read_text())
            assert isinstance(views, list)
        except (OSError, ValueError, AssertionError):
            return out({"error": "--views must be a JSON list"})
    steps, topic_name, thread_title, all_areas = load(data, first, last)
    if not steps:
        return out({"error": f"no steps recorded from {first} to {last}"})
    labels = {} if a.no_labels else share_labels.load_store(data)["labels"]
    if a.cmd == "make" and not a.no_labels:           # name the steps going in that have no plain-words label yet
        kept, _ = keep(steps, a.leave_out, a.only, a.with_unknown, a.topics)

        def progress(done, total):
            if a.page:
                write_page(a.page, {"ask": a.ask, "views": views, "days": a.days, "to": a.to or "",
                                    "leave_out": list(a.leave_out), "with_unknown": bool(a.with_unknown),
                                    "topics": a.topics, "phase": "naming", "done": done, "total": total,
                                    "t": dt.datetime.now().isoformat(timespec="seconds")})
        try:
            labels, _ = share_labels.label_steps(data, kept, progress=progress, log=lambda *x: print(*x, file=sys.stderr))
        except (RuntimeError, OSError) as err:
            print(f"plain-words labels failed ({err}); rule labels used", file=sys.stderr)
    events, objects, rel, dropped, mviews, agents = build(steps, a.leave_out, a.only, topic_name, thread_title, a.titles, views,
                                                  a.with_unknown, labels, a.topics,
                                                  [] if a.no_agents else load_agents(data))
    summ = summary(steps, events, objects, dropped, all_areas, a.leave_out, a.only, first, last)
    summ["views"] = mviews
    summ["labelled"] = sum(1 for e in events if e["activity"] != e["action"])
    summ["agents"] = agents
    state = {"ask": a.ask, "views": views, "days": a.days, "to": a.to or "", "leave_out": list(a.leave_out),
             "with_unknown": bool(a.with_unknown), "topics": a.topics, "agents": not a.no_agents,
             "t": dt.datetime.now().isoformat(timespec="seconds")}
    if a.cmd == "preview":
        summ.update(page_extras(steps, events, mviews, topic_name, a.leave_out, a.with_unknown))
        if a.topics:                                   # each picked topic: its steps going in and its days
            per = defaultdict(list)
            for st in keep(steps, [], [], True, a.topics)[0]:
                for t in {st["topic"], st["own_topic"]} & set(a.topics):
                    per[t].append(st["day"])
            summ["picked"] = [{"id": t, "name": known[t]["name"], "area": known[t]["area"], "steps": len(per[t]),
                               "first": min(per[t]) if per[t] else known[t]["first"],
                               "last": max(per[t]) if per[t] else known[t]["last"]} for t in a.topics]
        if a.page:
            write_page(a.page, dict(state, phase="preview"))
        return out(summ)
    if not events:
        return out({"error": "nothing to share: " + ("the picked topics have no steps to share" if a.topics
                                                     else "every step is in a left-out area")})
    if a.topics and a.save_as.strip():
        save_collection(data, a.save_as, a.topics)
    path = Path(a.out).expanduser() / f"memory-share-{last.isoformat()}.zip"
    k = 2
    while path.exists():
        path = Path(a.out).expanduser() / f"memory-share-{last.isoformat()}-{k}.zip"
        k += 1
    manifest = make_zip(path, events, objects, rel, mviews, summ, a.leave_out, a.titles, agents)
    summ.update({"zip": str(path), "bytes": path.stat().st_size, "manifest": manifest})
    if a.page:
        write_page(a.page, dict(state, phase="made", zip=str(path), bytes=summ["bytes"], events=len(events),
                                window=summ["window"]))
    return out(summ)


if __name__ == "__main__":
    sys.exit(main())
