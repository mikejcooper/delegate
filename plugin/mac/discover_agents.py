"""Agent discovery: reads every block in time order (each with its thread label and, where the block changed where
that thread stands, its "now" line, both from the tagging turn) and finds the agents worth building, of three kinds:

  workflow   a way of working that comes back, whatever it is about: the agent runs it the next time
  thread     one open piece of work an agent could carry on: keep track, chase, watch a date, prepare the next step
  matter     several open threads that are one ongoing matter (same other party, same stakes): one live file

The model finds the agents, says how sure it is (confidence high: ready to build; medium or low: keep watching, with
what would settle it in watch_for), and gives each a short plain title, a short line saying when it starts ("Whenever …"), and what goes in and what the person gets back (goes_in, you_get) for the page, its trigger, the steps the person worked through, what it would do,
what the person keeps, its case (why, and the best reason against), and how much of its time was the person's own
(your_share: block lengths include waiting for an AI or a tool to finish; each block line carries its start and end
so the model can read the waits, and "waiting" says how they went). Code counts the facts from the
blocks it cites (blocks, days, minutes, minutes a week and your_min_per_week = that × your_share, its open threads) and keeps each agent's id from run to run:
an agent keeps the id of the earlier agent whose evidence it shares most (MATCH of both sets together), so a reworded name
keeps its id. Topics, areas and the thread records aren't read: only the blocks and their tags.

It also asks, for each agent, how much of the person's own time could be handed over (handover: the doing, not the
deciding), whether each case starts from something that arrives or from the person's own idea (starts_from), what is
at stake (stakes, stakes_level) and whether something simpler would do (simpler). Code then works out what it could
save (could_save_per_week = your_min_per_week × handover), holds "high" to what it needs (check: two cases for a
workflow, half the time handed over, a start that arrives, nothing simpler; "capped" says what it missed), and ranks
on what it could save plus its stakes (score).

Writes (judgements, never facts):
  data/inferred_agents.json   {"found", "model", "days", "n_days", "cost", "agents": [{id, kind, name, …, facts}]}
  data/agent_ids.json         every id ever given, with its evidence: {id: {name, kind, blocks: [[day, first], …], first, last}}

    python discover_agents.py [--model sonnet|opus]
"""
import datetime as dt
import json
import re
import sys
import time

import memory_build as M
import review
from workflows import claude

MODEL = "sonnet"
AGENTS_JSON = M.DATA_DIR / "inferred_agents.json"
IDS_JSON = M.DATA_DIR / "agent_ids.json"
MATCH = 0.4               # this share of the evidence in common (of both sets together) keeps an earlier agent's id
DAYS = 7                  # the last week of recorded days: a busy day must not push out the start of the week
MAX_CHARS = 1_400_000     # about 350k tokens of blocks, a safety cap: past it, the oldest days are left out
KINDS = ("matter", "thread", "workflow")
CONFIDENCE = ("high", "medium", "low")
STAKES = {"high": 180, "some": 45, "none": 0}   # minutes a week a suggestion's stakes count for when ranking

PROMPT = """Below is a log of one person's work over several days. Each line is one block of work: what they did, then "about: …", what it was about (what the pages, emails and videos said, and what was heard). Blocks that belong to the same piece of work share a "thread: …" label, and "now: …" shows where that piece stands.

Suggest every way an AI agent could help this person. Anything counts: a piece of work it could carry on, something they do more than once, something it could watch, remind them of, prepare, look up, draft or check. Small or large, sure or unsure. This is a list of suggestions for the person to pick from, so err on the side of including things. Don't filter.

Keep work for the same other party and the same stakes together as one suggestion, and list its parts inside it (the case file, the claim response, the call prep, the shortlist), unless a part has its own hard date.

For each suggestion, before placing it, work out from its blocks:
- did: what the person actually did, in a few words
- seen: how many separate times it shows up in the log
- starts_from: "arrives" (an email, message, link or date) or "person" (the person's own idea)
- agent_needs: what the agent would need, and whether it is in the emails, files and pages ("in reach") or only in the person's head ("in your head")
- person_keeps: the calls that stay with the person
- stakes: money, a date or someone waiting, with any sum or date; or "none"

Then order the list, best first, using these: stakes, "in reach", "arrives" and seen more than once count most. Put first the ones that score well on most of these:
- stakes: money, a legal or hard deadline, or someone waiting on the person;
- the agent could really do it: what it needs is in the emails, files, pages and past cases, not only in the person's head (their taste, what they want, a choice written down nowhere);
- it starts from something that arrives (an email, a message, a link, a date), not the person's own idea each time;
- it is real work left or work that comes round again, seen in the log more than once;
- it would give back real time.
Put last the ones that are mostly the person's own judgement or curiosity, one-offs, or that a reminder or alert would cover.

Reply with ONLY JSON, in that order:
{"agents": [{"kind": "repeats | in progress", "name": "what it does, starting with a verb", "title": "what it takes off their plate, in at most 5 plain words", "subtitle": "when it runs, in at most 8 words, beginning \"Whenever …\" (or \"Each …\" for a date or schedule)", "does": "what the agent would do, in one sentence", "parts": ["its parts, if it groups several"], "did": "", "seen": 1, "starts_from": "arrives | person", "agent_needs": "", "person_keeps": "", "stakes": "", "stakes_level": "high | some | none", "your_share": "of the time in its blocks, how much was the person's own, 0 to 1", "handover": "of that time, how much the agent could do, 0 to 1", "why_here": "in a few words, why it sits at this place in the order", "evidence": {"threads": [], "blocks": []}}]}"""


def _line(b, threads):
    # Both of the block's descriptions go in whole: what the person did, and what it was about (what the pages, emails
    # and videos said, and what was heard). About 300k tokens a week, about $1 a run. To improve later: a short summary
    # field written with each block (say 200 characters, both parts in one) would keep the meaning at a third of the size.
    when = f"{b.get('start', '')}–{b['end']}" if b.get("end") else b.get("start", "")
    about = (b.get("content_description") or "").strip()
    s = (f"[b{b['first']}] {b['_day']} {when} · {(b.get('explainer') or '').strip()}"
         + (f" · about: {about}" if about else "") + f" · in: {(b.get('where') or '-')[:80]}")
    if b.get("thread") in threads:
        s += f" · thread: {b['thread']}" + (f" · now: {b['thread_now'][:160]}" if b.get("thread_now") else "")
    return s


def gather():
    """-> (blocks oldest first, each with "_day"; the thread records by id; the days sent). Leaves out the oldest
    days past the last DAYS, and more when the lines would pass MAX_CHARS."""
    threads = {p["id"]: p for p in M.load_threads().get("threads", []) if isinstance(p, dict) and p.get("id")}
    by_day = {str(d): [dict(b, _day=str(d)) for b in review.read_blocks(d) if b.get("first")] for d in M.all_days()}
    days = sorted(d for d, bs in by_day.items() if bs)
    days = days[-DAYS:]
    while len(days) > 1 and sum(len(_line(b, threads)) + 1 for d in days for b in by_day[d]) > MAX_CHARS:
        days = days[1:]
    blocks = sorted((b for d in days for b in by_day[d]), key=lambda b: (b["_day"], b.get("start", "")))
    return blocks, threads, days


class Evidence:
    """Resolves what an agent cites ([b…] numbers, thread labels) to blocks, as (day, first) pairs. A [b…] number
    names a block by its first step; numbers start again on a reinstall, so a number on two days means the newer."""

    def __init__(self, blocks):
        self.by_first, self.by_thread = {}, {}
        for b in blocks:
            self.by_first[b["first"]] = b
            self.by_thread.setdefault(b.get("thread"), []).append(b)

    @staticmethod
    def _num(x):
        m = re.search(r"\d+", str(x))
        return int(m.group()) if m else None

    def blocks(self, cited):
        cited = cited or {}
        out = {}
        for x in cited.get("blocks") or []:
            b = self.by_first.get(self._num(x))
            if b:
                out[(b["_day"], b["first"])] = b
        for t in cited.get("threads") or []:
            for b in self.by_thread.get(t, []):
                out[(b["_day"], b["first"])] = b
        return [out[k] for k in sorted(out)]


def facts(a, ev, threads, n_days):
    """What the agent's evidence shows, counted from the blocks: never the model's own numbers."""
    bs = ev.blocks(a.get("evidence"))
    days = sorted({b["_day"] for b in bs})
    mins = sum(round(review.block_minutes(b)) for b in bs)
    try:                                               # the model's estimate of how much of that time was the person's
        share = max(0.0, min(1.0, float(a.get("your_share"))))
    except (TypeError, ValueError):
        share = 1.0
    try:                                               # the model's estimate of how much of the person's time could be handed over
        hand = max(0.0, min(1.0, float(a.get("handover"))))
    except (TypeError, ValueError):
        hand = 0.5
    per_week = round(mins / max(1.0, n_days / 7))
    ts = [t for t in (a.get("evidence") or {}).get("threads") or [] if t in threads]
    loose = sum(1 for b in ev.blocks({"blocks": (a.get("evidence") or {}).get("blocks")}) if b.get("thread") not in ts)
    return {"blocks": len(bs), "threads": len(ts), "loose": loose, "days": len(days), "minutes": mins,
            "min_per_week": per_week, "your_share": share, "your_min_per_week": round(per_week * share),
            "handover": hand, "could_save_per_week": round(per_week * share * hand), "first": days[0] if days else "",
            "last": days[-1] if days else "", "partly_blocks": len(ev.blocks(a.get("partly"))),
            "open": [{"thread": t, "title": threads[t].get("title", ""), "status": threads[t].get("status", ""),
                      "now": threads[t].get("now", "")}
                     for t in ts if not str(threads[t].get("status", "")).startswith("done")]}


def check(a):
    """Holds "high" to what it needs (the prompt asks for the same; this is the check): a workflow seen in at least two
    separate cases, at least half the person's own time could be handed over, it starts from something that arrives,
    and nothing simpler would do. A suggestion that misses one drops to "medium", and "capped" says why."""
    f, why = a["facts"], []
    if a["kind"] == "workflow" and max(f["threads"], 1 if f["loose"] else 0) < 2:
        why.append("seen in only one case")
    if f["handover"] < 0.5:
        why.append(f"only about {round(100 * f['handover'])}% of your time could be handed over")
    if a.get("starts_from") == "person":
        why.append("it starts from your own idea or question")
    if (a.get("simpler") or "").strip():
        why.append("simpler: " + a["simpler"].strip())
    a["capped"] = "; ".join(why)
    if why and a["confidence"] == "high":
        a["confidence"] = "medium"
        a["watch_for"] = a.get("watch_for") or ("Ready once: " + a["capped"])
    if a.get("stakes_level") not in STAKES:
        a["stakes_level"] = "none"
    a["score"] = f["could_save_per_week"] + STAKES[a["stakes_level"]]
    return a


def _slug(name, taken):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "agent"
    s, n = base, 2
    while s in taken:
        s, n = f"{base}-{n}", n + 1
    return s


def keep_ids(agents, reg):
    """Each agent keeps the id of the registered agent whose evidence it shares most (at least MATCH of both sets
    together, each id once); otherwise a new id from its name. The register keeps every id ever given, with its latest
    evidence."""
    pairs = []
    for i, a in enumerate(agents):
        mine = {tuple(k) for k in a["_ev"]}
        for k, r in reg.items():
            theirs = {tuple(x) for x in r.get("blocks", [])}
            if mine and theirs:
                share = len(mine & theirs) / len(mine | theirs)    # of both: a small agent inside a big one isn't it
                if share >= MATCH:
                    pairs.append((share, i, k))
    used_a, used_k = set(), set()
    for share, i, k in sorted(pairs, reverse=True):
        if i not in used_a and k not in used_k:
            agents[i]["id"], agents[i]["kept"] = k, round(share, 2)
            used_a.add(i)
            used_k.add(k)
    for a in agents:
        if "id" not in a:
            a["id"], a["kept"] = _slug(a["name"], set(reg)), None
        reg[a["id"]] = {"name": a["name"], "kind": a["kind"], "blocks": [list(k) for k in a["_ev"]],
                        "first": reg.get(a["id"], {}).get("first") or a["facts"]["first"], "last": a["facts"]["last"]}
    return agents


def _parse(text):
    """The reply's agents. One agent per line is usual, so a line that doesn't parse (a stray brace) loses only itself."""
    try:
        return json.loads(text[text.find("{"): text.rfind("}") + 1])["agents"]
    except (ValueError, KeyError):
        pass
    out = []
    for ln in text.splitlines():
        i = ln.find('{"kind"')
        if i < 0:
            continue
        s = ln[i:].rstrip().rstrip(",").rstrip("]").rstrip("}")
        for k in range(5):
            try:
                out.append(json.loads(s + "}" * k))
                break
            except ValueError:
                pass
    if not out:
        raise ValueError("no agents in the reply")
    return out


def decide(blocks, threads, days, model=MODEL, prompt=PROMPT):
    """The judgement alone: blocks in, agents out (with facts; nothing written). -> (agents, cost)."""
    body = (f"DAYS COVERED: {len(days)} ({days[0]} to {days[-1]})\n\nBLOCKS:\n"
            + "\n".join(_line(b, threads) for b in blocks))
    text, _, _, cost = claude(model, prompt, body, effort="high")   # never the CLI default: it changed under us (6 Dec)
    ev = Evidence(blocks)
    agents = []
    for rank, a in enumerate(_parse(text), 1):
        a["rank"] = rank                                   # the model's own order, best first
        if a.get("confidence") not in CONFIDENCE:          # from its reasoning: stakes, in reach, arrives
            reach = "in reach" in (a.get("agent_needs") or "").lower()
            stakes = a.get("stakes_level") in ("high", "some")
            a["confidence"] = ("high" if reach and stakes and a.get("starts_from") == "arrives"
                               else "medium" if reach or stakes else "low")
        if a.get("kind") == "repeats":                     # the prompt's two kinds -> the page's three
            a["kind"] = "workflow"
        elif a.get("kind") == "in progress":
            a["kind"] = "matter" if len((a.get("evidence") or {}).get("threads") or []) > 1 else "thread"
        if a.get("kind") not in KINDS or not a.get("name"):
            continue
        if a.get("confidence") not in CONFIDENCE:
            a["confidence"] = "low"
        a["facts"] = facts(a, ev, threads, len(days))
        if not a["facts"]["blocks"]:                       # cites nothing that exists: not an agent
            continue
        check(a)
        a["_ev"] = [(b["_day"], b["first"]) for b in ev.blocks(a.get("evidence"))]
        a["evidence_blocks"] = [list(k) for k in a["_ev"]]
        a["partly_blocks"] = [[b["_day"], b["first"]] for b in ev.blocks(a.get("partly"))]
        agents.append(a)
    return agents, cost


def run(model=MODEL, log=lambda *a: print(*a, flush=True)):
    blocks, threads, days = gather()
    if not blocks:
        raise SystemExit("no blocks yet")
    log(f"agents from {len(blocks)} blocks over {len(days)} day(s) ({days[0]} to {days[-1]}) · model {model}")
    t0 = time.time()
    agents, cost = decide(blocks, threads, days, model)
    try:
        reg = json.loads(IDS_JSON.read_text())
    except (OSError, ValueError):
        reg = {}
    keep_ids(agents, reg)
    for a in agents:
        a.pop("_ev", None)
    agents.sort(key=lambda a: a.get("rank", 99))   # the model's order, best first
    IDS_JSON.write_text(json.dumps(reg, indent=1, ensure_ascii=False))
    AGENTS_JSON.write_text(json.dumps({"found": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "model": model,
                                       "days": [days[0], days[-1]], "n_days": len(days), "cost": round(cost, 4),
                                       "agents": agents}, indent=1, ensure_ascii=False))
    log(f"done · {len(agents)} agent(s) · " + ", ".join(f"{sum(a['kind'] == k for a in agents)} {k}" for k in KINDS)
        + " · " + ", ".join(f"{sum(a['confidence'] == c for a in agents)} {c}" for c in CONFIDENCE)
        + f" · {sum(a['kept'] is not None for a in agents)} kept their id · ${cost:.3f} · {time.time() - t0:.0f}s")
    return agents


def load():
    try:
        return json.loads(AGENTS_JSON.read_text())
    except (OSError, ValueError):
        return {}


if __name__ == "__main__":
    run("opus" if "opus" in sys.argv else MODEL)
