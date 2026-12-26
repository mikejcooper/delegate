"""Topics from block tags.

Each block is sorted within about an hour of being made (review.tag_day): it gets its topic, in the call that also
sums up the day. This module gives that call its list, reads its lines, and builds the topics by code alone:

  topic_list(day)       AREAS and TOPICS (T1…), with the next free code, and the codes' meaning
  read_lines(reply, …)  the call's lines that can be trusted, as (block, topic answer)
  apply(got, ...)       those answers → each block's topic id; new topics are registered (topics.json)
  build()               every day's sorted blocks → topics.json "days" (each block's topic)

Topics live in topics.json ({"areas", "topics": {id: {name, area, about, first_seen, last_seen}}, "days"}). Threads (a
piece of work followed over days) stopped being made on 22 Dec 2026; the old ones stay in inferred_threads.json.
"""
import contextlib
import datetime as dt
import fcntl
import json
import re

import memory_build as M

TOPICS_JSON = M.DATA_DIR / "topics.json"
TOPIC_DAYS = 14          # topics seen in the last two weeks are listed for sorting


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


def _slug(name, taken):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "x"
    s, n = base, 2
    while s in taken:
        s, n = f"{base}-{n}", n + 1
    return s


def _topic_line(t):
    return f"{t['name']} · {t.get('area', '')}" + (f" · {t['about']}" if t.get("about") else "")


ABOUT_MAX = 25           # topics listed in full when blocks are given (more for more than 8 blocks)


def _words(text):
    return {w for w in re.findall(r"\w+", (text or "").lower()) if len(w) > 2}


def _near(ts, blocks):
    """The topics that share the rarest words with these blocks, and the last few used: the ones worth reading about."""
    import math
    has = [_words(_topic_line(t)) for _, t in ts]
    n = {}
    for ws in has:
        for w in ws:
            n[w] = n.get(w, 0) + 1
    score = [0.0] * len(ts)
    for b in blocks:
        mine = _words(" ".join(str(b.get(k) or "") for k in ("title", "explainer", "description", "where", "objects")))
        one = sorted(((sum(math.log(1 + len(ts) / n[w]) for w in ws & mine), i) for i, ws in enumerate(has)), reverse=True)
        for rank, (x, i) in enumerate(one[:8]):            # each block's own best few, so a long block can't crowd out the rest
            score[i] = max(score[i], x / (rank + 1))
    best = sorted(range(len(ts)), key=lambda i: -score[i])
    return {i for i in best[:max(ABOUT_MAX, 3 * len(blocks))] if score[i]}


def topic_list(day, blocks=None):
    """-> (AREAS, TOPICS and the next free code, as text; {code: topic id}; {topic id: name}), most recent first.
    blocks: only the topics near them come with their area and about, the rest by name alone (a fifth of the text)."""
    tp, since = _load_topics(), str(day - dt.timedelta(days=TOPIC_DAYS))
    ts = sorted(((k, t) for k, t in tp["topics"].items() if k != "unsorted" and (t.get("last_seen") or "") >= since),
                key=lambda kv: kv[1].get("last_seen", ""), reverse=True)
    names = [a["name"] for a in tp["areas"] if a.get("name") != "Unsorted"]
    full = set(range(len(ts))) if blocks is None else _near(ts, blocks)
    text = (f"AREAS: {', '.join(names) or '(none yet)'}\n\nTOPICS (code · name · area · about{'' if blocks is None else '; the less likely ones by name alone'}):\n"
            + ("\n".join(f"T{i + 1} · {_topic_line(t) if i in full else t['name']}" for i, (_, t) in enumerate(ts)) or "(none yet)")
            + f"\n\nNEXT FREE CODE: T{len(ts) + 1}")
    return text, {f"T{i}": k for i, (k, _) in enumerate(ts, 1)}, {k: t.get("name", "") for k, t in ts}


def areas():
    """{topic id: its area}"""
    return {k: t.get("area", "") for k, t in _load_topics()["topics"].items()}


def read_lines(reply, blocks, codes, names, strict=True):
    """The sorting call's lines (n · #id · topic) -> [(block, topic answer)]. A line counts only when its number and
    #id name the same block. strict: nor when it gives a new topic the reply never writes out ("T61=<name>=…")."""
    out, seen, written = [], set(), set(re.findall(r"(T\d+)\s*=\s*[^=\t\n]+=", reply))
    for ln in reply.splitlines():
        c = [x.strip() for x in ln.split("\t")]
        c[2:] = [x for x in c[2:] if re.search(r"T\d+", x)][-1:] or c[2:]     # sometimes with the block's title before it
        m = re.match(r"(?:BLOCK\s*)?(\d+)$", c[0])
        if not m or len(c) < 3 or not c[2] or not 1 <= int(m.group(1)) <= len(blocks):
            continue
        b = blocks[int(m.group(1)) - 1]
        if re.sub(r"\D", "", c[1]) != str(b["first"]) or b["first"] in seen:
            continue
        code = re.search(r"T\d+$", c[2])
        if strict and "=" not in c[2] and _by_name(c[2], codes, names) not in codes and not (code and code.group() in written):
            continue
        seen.add(b["first"])
        out.append((b, c[2]))
    return out


def _plain(name):
    return " ".join(re.findall(r"\w+", (name or "").lower()))


def _by_name(tag, codes, names):
    """A known topic is answered as "<name> · T3": asked for the code alone, the model often gave another line's.
    -> the name's code, when the name is a known one; else the code given. A new one is returned as "T61=…", anything
    else as it is."""
    new = re.match(r"(?:[^=]*·\s*)?(T\d+\s*=.*?)(?:\s*·\s*T\d+)?$", tag)
    if new:                                        # a new one ("T61=<name>=…"), sometimes with its name or code repeated
        return new.group(1)
    m = re.match(r"(.+?)\s*·\s*(T\d+)$", tag)
    if not m:
        return tag
    name, code = _plain(m.group(1)), m.group(2)
    if _plain(names.get(codes.get(code))) == name:
        return code
    return next((c for c, k in codes.items() if _plain(names.get(k)) == name), code)


def apply(got, day, codes):
    """Put each answer (read_lines) on its block as its "topic" id, and register the new topics. codes: {code: topic
    id}, which the new ones join."""
    with _locked():
        tp = _load_topics()
        topics = tp["topics"]
        for b, topic in got:
            names = {k: t.get("name", "") for k, t in topics.items()}
            topic = _by_name(topic, codes, names)
            m = re.match(r"(T\d+)\s*=\s*([^=]+?)\s*(?:=\s*([^=]+?))?\s*(?:=\s*(.+))?$", topic)
            about = (m.group(4) or "").strip() if m else ""
            if m and m.group(1) not in codes:                          # a new topic: T61=<name>=<area>=<about>
                name, area = m.group(2).strip(), (m.group(3) or "").strip() or "Unsorted"
                tid = next((k for k, x in names.items() if _plain(x) == _plain(name)), None)   # not new after all
                if tid is None:
                    tid = _slug(name, set(topics))
                    if area not in {a["name"] for a in tp["areas"]}:
                        tp["areas"].append({"name": area, "about": ""})
                    topics[tid] = {"name": name, "area": area, "about": about, "first_seen": str(day)}
                codes[m.group(1)] = tid
            elif m and about and codes[m.group(1)] in topics and _plain(names[codes[m.group(1)]]) == _plain(m.group(2)):
                topics[codes[m.group(1)]]["about"] = about             # a known topic under a new name: its about grows
            b["topic"] = codes.get(m.group(1) if m else topic.split("=")[0].strip(), "unsorted")
            if b["topic"] in topics:
                topics[b["topic"]]["last_seen"] = max(topics[b["topic"]].get("last_seen", ""), str(day))
        TOPICS_JSON.write_text(json.dumps(tp, indent=1, ensure_ascii=False))


def build(log=None):
    """Every day's sorted blocks → topics.json "days"."""
    import review
    with _locked():
        tp = _load_topics()
        at = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        for d in M.all_days():
            got = {str(b["first"]): b["topic"] for b in review.read_blocks(d) if b.get("first") and b.get("topic")}
            if got:
                tp["days"][str(d)] = {**(tp["days"].get(str(d)) or {}), "assigned": got, "model": "tagged", "at": at}
        if any("unsorted" in x.get("assigned", {}).values() for x in tp["days"].values()):
            tp["topics"].setdefault("unsorted", {"name": "Unsorted", "area": "Unsorted", "about": "Not decided yet", "first_seen": at[:10]})
        TOPICS_JSON.write_text(json.dumps(tp, indent=1, ensure_ascii=False))
    if log:
        log(f"topics from tags · {len(tp['topics'])} topic(s)")
