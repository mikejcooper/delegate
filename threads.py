"""DEPRECATED (2026-11-30): switched off in the live pipeline and due to be removed. Finding pieces of work across
days is now the look-back agent's job (lookback.py → memory/inferred/). Kept for now only as a source of tools to
reuse; don't build on it.

Threads: the pieces of work blocks belong to, kept up to date as you work (horizontal, across days).

A block is a stretch of time with one purpose (vertical, within a day). A thread is the work that stretch was part
of: a document being built, an email conversation, a case, a feature, a routine. Threads carry the context a
block can't: what the thing is, what you're trying to do, where it stands.

After every memory update (review.live_review), the new blocks go to `update(day, blocks)`, which only MATCHES:
  narrow (code)  open threads of the last LOOKBACK_DAYS, best first: shared object ids, then shared words, then recency.
  match (Haiku)  each block → an existing thread or a new one (a new thread gets just a title and area).
Then the context finder (context_finder.after_update) writes what each touched thread is `about` and what's
happening `now`, reading the underlying screens when it needs to.

Files (memory/threads/):  <id>.json (source) · <id>.md (readable) · INDEX.md (one line per thread, newest first)
Each block's thread id is the `thread` column of blocks.tsv.

    python threads.py 2026-11-28      re-thread a whole day's blocks (replaces that day's assignments)
"""
import datetime as dt
import json
import re
import sys

import memory_build as M
from workflows import claude

TH = M.MEMORY_DIR / "threads"
MODEL = "haiku"          # matching only: the context finder writes what a thread is about
LOOKBACK_DAYS = 14
TOP = 12               # open threads shown to the model
CHUNK = 6              # blocks per call when re-threading a whole day

PROMPT = """You sort one person's work into THREADS. A thread is one piece of work with its own goal that they come \
back to across hours and days: a document they are building, an email conversation, a customer case, a feature, \
a decision, a purchase, a chore. Routines are threads too ("Personal browsing", "Inbox check"), reused every day.

Below: OPEN THREADS (id | title | objects | last seen) and NEW BLOCKS, numbered (time | area | title | \
action_description | content_description | where | objects). Only match blocks to threads; don't describe anything.

- The same object (same document, email, person in the same matter, same case or page) → the same thread. Object \
ids that match are strong evidence; matching names alone are weak (one person can be in several threads).
- Prefer an existing thread when the work continues, even days later. Never make two threads for one thing.
- A new thread is for a distinct piece of work with its own goal. Every block gets a thread.

Reply with ONLY a JSON object:
{"blocks": {"1": "<thread id or new:1>", ...every block...},
 "new": [{"ref": "new:1", "title": "2-6 words naming the specific thing", "area": "the block's area"}]}"""


# ---------------------------------------------------------------- storage
def load_all():
    out = {}
    for p in TH.glob("*.json"):
        try:
            t = json.loads(p.read_text())
        except Exception:
            continue
        if t.get("v") == 2:                 # threads from this module (older experiments live alongside)
            out[t["id"]] = t
    return out


def save(t):
    TH.mkdir(parents=True, exist_ok=True)
    (TH / f"{t['id']}.json").write_text(json.dumps(t, indent=1, ensure_ascii=False))
    days = {}
    for b in t.get("blocks", []):
        days.setdefault(b["day"], []).append(b)
    md = [f"# {t['title']}", f"area: {t.get('area', '')} · first seen {t.get('first_seen', '')} · last seen {t.get('last_seen', '')}",
          "", f"about: {t.get('about', '')}", "", f"now: {t.get('now', '')}", ""]
    if t.get("objects"):
        md += ["## Objects"] + [f"- {o}" for o in t["objects"]] + [""]
    md.append("## Blocks")
    for d in sorted(days):
        md.append(f"### {d}")
        md += [f"- {b['start']}–{b['end']} · {b['title']} · captures #{b['first']}–#{b['last']}" for b in days[d]]
    (TH / f"{t['id']}.md").write_text("\n".join(md) + "\n")


def write_index(threads):
    rows = sorted(threads.values(), key=lambda t: t.get("last_seen", ""), reverse=True)
    (TH / "INDEX.md").write_text(
        "# Threads · pieces of work across days, newest first\n"
        "Columns: id ⇥ title ⇥ now ⇥ area ⇥ blocks ⇥ first seen ⇥ last seen ⇥ about · open <id>.md for its blocks\n\n"
        + "".join(f"{t['id']}\t{t['title']}\t{' '.join(t.get('now', '').split())}\t{t.get('area', '')}\t{len(t.get('blocks', []))}\t"
                  f"{t.get('first_seen', '')}\t{t.get('last_seen', '')}\t{' '.join(t.get('about', '').split())}\n" for t in rows))


def new_id(title, threads):
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "thread"
    i, tid = 2, base
    while tid in threads:
        tid, i = f"{base}-{i}", i + 1
    return tid


# ---------------------------------------------------------------- narrowing
def _ids(objects):
    return {m.lower() for m in re.findall(r"\[([^\]]+)\]", objects or "")}


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]{4,}", (text or "").lower())}


def candidates(threads, day, blocks):
    since = (day - dt.timedelta(days=LOOKBACK_DAYS)).isoformat()
    pool = [t for t in threads.values() if t.get("last_seen", "")[:10] >= since]
    ids = set().union(*(_ids(b.get("objects")) for b in blocks)) if blocks else set()
    words = set().union(*(_words(" ".join([b.get("title", ""), b.get("explainer", ""), b.get("where", ""), b.get("objects", "")]))
                          for b in blocks)) if blocks else set()

    def score(t):
        tids = _ids("; ".join(t.get("objects", [])))
        tw = _words(" ".join([t["title"], t.get("about", "")] + t.get("objects", [])))
        return (len(tids & ids) * 10 + len(tw & words) + (3 if t.get("last_seen", "")[:10] == day.isoformat() else 0),
                t.get("last_seen", ""))
    return sorted(pool, key=score, reverse=True)[:TOP]


# ---------------------------------------------------------------- the update
def _line(t):
    return f"{t['id']} | {t['title']} | {'; '.join(t.get('objects', [])[:6]) or '-'} | last {t.get('last_seen', '')}"


def update(day, blocks, log=print):
    """Put these blocks (dicts as review.read_blocks gives them) into threads; sets b["thread"]. One Haiku call.
    Returns the cost."""
    blocks = [b for b in blocks if b.get("first")]
    if not blocks:
        return 0.0
    threads = load_all()
    cands = candidates(threads, day, blocks)
    body = ("OPEN THREADS:\n" + ("\n".join(_line(t) for t in cands) or "(none yet)")
            + "\n\nNEW BLOCKS:\n" + "\n".join(
                f"{n}. {b['start']}–{b['end']} | {b['area']} | {b.get('title', '')} | {b['explainer']} | {b.get('description', '') or '-'} | "
                f"{b.get('where', '') or '-'} | {b.get('objects', '') or '-'}" for n, b in enumerate(blocks, 1)))
    text, _, _, cost = claude(MODEL, PROMPT, body)
    r = json.loads(text[text.find("{"): text.rfind("}") + 1])
    d = day.isoformat()
    refs = {}
    for x in r.get("new", []):
        if not x.get("title"):
            continue
        t = {"v": 2, "id": new_id(x["title"], threads), "title": " ".join(str(x["title"]).split()),
             "area": x.get("area", ""), "first_seen": d, "blocks": [], "about": "", "now": ""}
        threads[t["id"]] = t
        refs[(x.get("ref") or "").strip()] = t["id"]
    for n, b in enumerate(blocks, 1):
        v = ((r.get("blocks") or {}).get(str(n)) or "").strip()
        tid = v if v in threads else refs.get(v)
        b["thread"] = tid or ""
        if not tid:
            continue
        t = threads[tid]
        t["blocks"] = [x for x in t.get("blocks", []) if not (x["day"] == d and x["first"] == b["first"])] + [
            {"day": d, "first": b["first"], "last": b["last"], "start": b["start"], "end": b["end"], "title": b.get("title") or b["explainer"]}]
        t["blocks"].sort(key=lambda x: (x["day"], x["first"]))
        t["last_seen"] = max(t.get("last_seen", ""), f"{d} {b['end']}")
        for o in (b.get("objects") or "").split("; "):           # objects: code collects them from the blocks
            o = o.strip()
            if o and o not in t.setdefault("objects", []):
                t["objects"] = (t["objects"] + [o])[-12:]
    for t in threads.values():
        save(t)
    write_index(threads)
    log(f"threads · {len(blocks)} block(s) → {len({b['thread'] for b in blocks if b.get('thread')})} thread(s), "
        f"{len(refs)} new · ${cost:.3f}")
    return cost


def rethread_day(day, log=print):
    """Re-thread every block of a day, in order, a few at a time (as it would have gone live)."""
    import review
    threads = load_all()
    d = day.isoformat()
    for t in list(threads.values()):                 # forget this day's earlier assignments
        before = len(t.get("blocks", []))
        t["blocks"] = [x for x in t.get("blocks", []) if x["day"] != d]
        if before and not t["blocks"]:
            for ext in ("json", "md"):
                (TH / f"{t['id']}.{ext}").unlink(missing_ok=True)
            del threads[t["id"]]
        elif len(t["blocks"]) != before:
            t["last_seen"] = max(f"{x['day']} {x['end']}" for x in t["blocks"])
            save(t)
    write_index(threads)
    blocks = review.read_blocks(day)
    cost = 0.0
    for k in range(0, len(blocks), CHUNK):
        cost += update(day, blocks[k:k + CHUNK], log)
    review.write_blocks(day, blocks)
    import context_finder
    cost += context_finder.after_update(day, [b["thread"] for b in blocks if b.get("thread")], log, cap=False)
    M.write_day_views(day)
    log(f"{day}: {len(blocks)} blocks threaded · ${cost:.3f}")
    return cost


if __name__ == "__main__":
    rethread_day(dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today())
