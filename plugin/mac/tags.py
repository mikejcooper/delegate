"""Topics and threads from block tags.

Each block is tagged as it is made (review.py, the second turn of block making): its topic, its thread (a piece of
work, which can run over days) and, when the block changes where that thread stands, a status line ("thread_now").
This module gives that turn its lists, reads its answer, and builds topics and threads from the tags by code alone:

  lists(day, earlier)   TOPICS (T1…), THREADS (H1…) and EARLIER TODAY for the tagging turn, with the codes' meaning
  apply(reply, ...)     the tagging turn's lines → each block's topic id, thread id and status line; new topics and
                        threads are registered (topics.json, inferred_threads.json)
  build()               every day's tagged blocks → topics.json "days" (each block's topic) and the threads' links,
                        days, status and "now" (inferred_threads.json), in the formats the pages and agents read

Topics live in topics.json ({"areas", "topics": {id: {name, area, about, first_seen, last_seen}}, "days"}); threads in
inferred_threads.json ({"threads": [{id, title, kind, bucket, status, now, waiting_on, links, days, found}]}).
"""
import contextlib
import datetime as dt
import fcntl
import json
import re

import memory_build as M

TOPICS_JSON = M.DATA_DIR / "topics.json"
TOPIC_DAYS = 14          # topics seen in the last two weeks are listed for tagging
DONE_DAYS = 7            # threads done in the last week are listed too (work can be taken up again)
EARLIER = 40             # the day's earlier blocks shown with their tags


@contextlib.contextmanager
def _locked():
    """One writer at a time across processes (the app's live tick and a rebuild run by hand)."""
    with open(M.DATA_DIR / "tags.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _load_topics():
    try:
        d = json.loads(TOPICS_JSON.read_text())
    except (OSError, ValueError):
        d = {}
    for k, v in (("areas", []), ("topics", {}), ("days", {})):
        d.setdefault(k, v)
    return d


def _load_threads():
    return M.load_threads() or {"threads": [], "runs": [], "skipped": []}


def _slug(name, taken):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "x"
    s, n = base, 2
    while s in taken:
        s, n = f"{base}-{n}", n + 1
    return s


def lists(day, earlier=()):
    """-> (text for the tagging turn, {code: topic id}, {code: thread id}, next free T number, next free H number).
    earlier: the day's blocks already tagged, oldest first."""
    tp, th = _load_topics(), _load_threads()
    since = str(day - dt.timedelta(days=TOPIC_DAYS))
    ts = sorted(((k, t) for k, t in tp["topics"].items() if k != "unsorted" and (t.get("last_seen") or "") >= since),
                key=lambda kv: kv[1].get("last_seen", ""), reverse=True)
    done_since = str(day - dt.timedelta(days=DONE_DAYS))
    hs = [p for p in th["threads"] if p.get("id") and (not str(p.get("status", "")).startswith("done")
                                                        or ((p.get("days") or [""])[-1] >= done_since))]
    hs.sort(key=lambda p: (p.get("days") or [""])[-1], reverse=True)
    T = {f"T{i}": k for i, (k, _) in enumerate(ts, 1)}
    H = {f"H{i}": p["id"] for i, p in enumerate(hs, 1)}
    tcode = {v: k for k, v in T.items()}
    hcode = {v: k for k, v in H.items()}
    areas = ", ".join(a["name"] for a in tp["areas"] if a.get("name") != "Unsorted") or "(none yet)"
    text = (f"AREAS: {areas}\n\nTOPICS (code · name · area · about):\n"
            + ("\n".join(f"{c} · {tp['topics'][k]['name']} · {tp['topics'][k].get('area', '')}"
                         + (f" · {tp['topics'][k]['about']}" if tp['topics'][k].get('about') else "") for c, k in T.items())
               or "(none yet)")
            + "\n\nTHREADS (code · title · where it stands · last seen):\n"
            + ("\n".join(f"{hcode[p['id']]} · {p.get('title', '')} · {p.get('status', '')}"
                         + (f": {str(p.get('now', ''))[:120]}" if p.get("now") else "") + f" · {(p.get('days') or [''])[-1]}"
                         for p in hs) or "(none yet)")
            + "\n\nEARLIER TODAY (time · title → topic · thread):\n"
            + ("\n".join(f"{b.get('start', '')} · {b.get('title', '')} → {tcode.get(b.get('topic'), b.get('topic') or '-')} · "
                         f"{hcode.get(b.get('thread'), b.get('thread') or '-')}" for b in list(earlier)[-EARLIER:]) or "(none)"))
    return text, T, H, len(T) + 1, len(H) + 1


def apply(reply, blocks, day, T, H):
    """Read the tagging turn's lines (n · topic · thread · now) onto blocks (in the order they were given): sets each
    block's "topic", "thread" (ids) and "thread_now", and registers new topics and threads. -> how many were new."""
    with _locked():
        return _apply(reply, blocks, day, T, H)


def _apply(reply, blocks, day, T, H):
    tp, th = _load_topics(), _load_threads()
    byid = {p["id"]: p for p in th["threads"] if p.get("id")}
    rows = {}
    for ln in reply.splitlines():
        c = [x.strip() for x in ln.split("\t")]
        if c and c[0].isdigit():
            rows[int(c[0])] = (c + ["", "", ""])[1:4]
    new_t, new_h = 0, 0
    for i, b in enumerate(blocks, 1):
        topic, thread, now = rows.get(i, ("", "", ""))
        m = re.match(r"(T\d+)\s*=\s*([^=]+?)\s*(?:=\s*([^=]+?))?\s*(?:=\s*(.+))?$", topic)
        about = (m.group(4) or "").strip() if m else ""
        if m and m.group(1) not in T:                              # a new topic: T61=<name>=<area>=<about>
            name, area = m.group(2).strip(), (m.group(3) or "").strip() or "Unsorted"
            tid = _slug(name, set(tp["topics"]))
            if area not in {a["name"] for a in tp["areas"]}:
                tp["areas"].append({"name": area, "about": ""})
            tp["topics"][tid] = {"name": name, "area": area, "about": about, "first_seen": str(day)}
            T[m.group(1)] = tid
            new_t += 1
        elif m and about and T[m.group(1)] in tp["topics"]:       # a known topic under a new name: its about grows
            tp["topics"][T[m.group(1)]]["about"] = about
        code = m.group(1) if m else topic.split("=")[0].strip()
        b["topic"] = T.get(code, "unsorted")
        m = re.match(r"(H\d+)\s*=\s*([^=]+?)\s*(?:=\s*(.+))?$", thread)
        if m and m.group(1) not in H:                              # a new thread: H31=<title>=<kind>
            hid = _slug(m.group(2), set(byid))
            byid[hid] = {"id": hid, "title": m.group(2).strip(), "kind": (m.group(3) or "").strip(), "bucket": "",
                         "status": "open", "now": "", "waiting_on": "", "links": [], "days": [str(day)],
                         "found": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
            th["threads"].append(byid[hid])
            H[m.group(1)] = hid
            new_h += 1
        code = m.group(1) if m else thread.split("=")[0].strip()
        b["thread"] = H.get(code, "")
        b["thread_now"] = now if b["thread"] and re.match(r"(done|waiting on [^:]+|open)\s*:", now, re.I) else ""
        if b["topic"] in tp["topics"]:
            tp["topics"][b["topic"]]["last_seen"] = max(tp["topics"][b["topic"]].get("last_seen", ""), str(day))
    if "unsorted" in {b["topic"] for b in blocks} and "unsorted" not in tp["topics"]:
        tp["topics"]["unsorted"] = {"name": "Unsorted", "area": "Unsorted", "about": "Not decided yet", "first_seen": str(day)}
    TOPICS_JSON.write_text(json.dumps(tp, indent=1, ensure_ascii=False))
    M.THREADS_JSON.write_text(json.dumps(th, indent=1, ensure_ascii=False))
    return new_t, new_h


def build(log=None):
    """Every day's tagged blocks → topics.json "days" and the threads' links, days, status and now."""
    with _locked():
        return _build(log)


def _build(log=None):
    import review
    tp, th = _load_topics(), _load_threads()
    days = {d: [b for b in review.read_blocks(d) if b.get("first")] for d in M.all_days()}
    tagged = {str(d) for d, bl in days.items() if any(b.get("topic") for b in bl)}
    # a day made before tagging keeps the links it had (from the old look-back agent)
    byid = {p["id"]: dict(p, links=[l for l in p.get("links", []) if l.get("date") not in tagged], days=[])
            for p in th["threads"] if p.get("id")}
    last_now = {}
    for day, bl in days.items():
        if str(day) not in tagged:
            continue
        old = tp["days"].get(str(day)) or {}
        tp["days"][str(day)] = {**old, "assigned": {str(b["first"]): b.get("topic") or "unsorted" for b in bl},
                                "model": "tagged", "at": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
        for b in bl:
            p = byid.get(b.get("thread"))
            if not p:
                continue
            p["links"].append({"evidence": f"block #{b['first']}", "what": (b.get("explainer") or "")[:220],
                               "reason": b.get("thread_now") or "", "date": str(day), "time": b.get("start", ""),
                               "where": (b.get("where") or "")[:60], "ids": [b["first"]]})
            if b.get("thread_now"):
                last_now[p["id"]] = b["thread_now"]
    out = []
    for p in byid.values():
        if not p["links"]:
            continue
        p["days"] = sorted({l["date"] for l in p["links"]})
        st, _, now = last_now.get(p["id"], p.get("status", "open") + ": " + (p.get("now") or "")).partition(":")
        st = re.sub(r"^(done|waiting on|open)", lambda m: m.group(1).lower(), st.strip(), flags=re.I)
        p["status"], p["now"] = st or "open", now.strip()
        p["waiting_on"] = st[len("waiting on "):].strip() if st.startswith("waiting on") else ""
        out.append(p)
    out.sort(key=lambda p: p["days"][0])
    TOPICS_JSON.write_text(json.dumps(tp, indent=1, ensure_ascii=False))
    M.THREADS_JSON.write_text(json.dumps({**th, "threads": out, "found": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                                          "window": [out[0]["days"][0], max(p["days"][-1] for p in out)] if out else []},
                                         indent=1, ensure_ascii=False))
    if log:
        log(f"topics and threads from tags · {len(out)} thread(s)")
    return out
