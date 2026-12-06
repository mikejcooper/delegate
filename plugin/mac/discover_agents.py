"""Agent discovery: reads every block of the last week in time order (both of its descriptions, its thread label and,
where the block changed where that thread stands, its "now" line) and finds the agents worth building. One
conversation of four turns (the log is sent once; the later turns read it from cache, and each goes back to the log
itself, not only the turn before it):

  1 inventory   every piece of work (goal; gap: what was still unknown, or the steps done by hand each time) and every
                habit seen across the work. Not parsed: the next turns read it in the conversation
  2 agents      a suggestion for each, built from its gap: when it comes to the person ("Whenever …"), what it does,
                what it needs, what the person keeps, the stakes; matters and ways of working ranked side by side
  3 helpers     up to three small helpers for every agent (keep_watch), each from "your work" or "your goal"
  4 patterns    ways of working seen in three or more pieces of work, each with one agent and the agents it covers

The model's two kinds become the page's three: repeats -> workflow; in progress -> matter (2+ threads) or thread. Code
counts the facts from the blocks each agent cites (blocks, days, minutes a week, your_min_per_week = that × your_share,
could_save_per_week = that × handover, its open threads), holds "high" to what it needs (check), and keeps each agent's
id from run to run: an agent keeps the id of the earlier agent whose evidence it shares most (MATCH of both sets
together), so a reworded name keeps its id.

Writes (judgements, never facts):
  data/inferred_agents.json   {"found", "model", "days", "n_days", "cost", "agents": [{id, kind, name, …, keep_watch,
                              facts}], "patterns": [{title, subtitle, pattern, does, covers, evidence}]}
  data/agent_ids.json         every id ever given, with its evidence: {id: {name, kind, blocks: [[day, first], …], first, last}}

    python discover_agents.py [--model sonnet|opus]
"""
import datetime as dt
import json
import re
import sys
import time
import uuid

import memory_build as M
import review
from workflows import claude, reply_json

MODEL = "sonnet"
AGENTS_JSON = M.DATA_DIR / "inferred_agents.json"
IDS_JSON = M.DATA_DIR / "agent_ids.json"
MATCH = 0.4               # this share of the evidence in common (of both sets together) keeps an earlier agent's id
DAYS = 7                  # the last week of recorded days: a busy day must not push out the start of the week
MAX_CHARS = 1_400_000     # about 350k tokens of blocks, a safety cap: past it, the oldest days are left out
KINDS = ("matter", "thread", "workflow")
CONFIDENCE = ("high", "medium", "low")
STAKES = {"high": 180, "some": 45, "none": 0}   # minutes a week a suggestion's stakes count for when ranking

# One conversation of four turns: the log is read once (turn 1 writes it to a 5-minute cache, the later turns read it
# from there for cents), and each turn has one job, so nothing competes for room: an inventory of the work and the
# habits (the reasoning: goal, gap), the agents from it, a few helpers for every agent, then the patterns. Each later turn
# goes back to the log itself, not only the turn before it (what it finds only there is marked from_log).
SYSTEM = """You help find the AI agents worth building for one person, from a log of their work over several days. Each line of the log is one block of work: what they did, then "about: …", what it was about (what the pages, emails and videos said, and what was heard). Blocks that belong to the same piece of work share a "thread: …" label, and "now: …" shows where that piece stands.

You will be asked in steps, one per message. Answer each with ONLY JSON."""

TURN_INVENTORY = """STEP 1, INVENTORY. Go through the whole log and make two lists. Include small and personal things; err on the side of including.

WORK: every piece of work, plan, interest and worry. Put related slices of one project in one entry, with its parts listed (so a product being built is one or a few entries, not one per screen). For each entry, reason from its blocks:
- goal: what the person was trying to reach or decide
- gap: either what was still unknown or undecided (something they were waiting to find out, someone else's move, a date), or, for work that comes back, the steps they do by hand each time. Name the concrete thing: who, which number or level, which date or sum. Checking or searching for an answer is not the gap; the answer they hoped for is
- did: what they actually did about that gap, in a few words
- seen: how many separate sittings or days it shows up on (blocks in one sitting count once)

HABITS: ways of working that show up across the log, whatever the work: how they read and sort what comes in, how they chase people, what they keep rechecking, how they research, how they build and check, what they leave half-done. For each: what they do, which work entries it shows up in, and how often.

Reply with ONLY JSON:
{"work": [{"name": "", "parts": [], "goal": "", "gap": "", "did": "", "seen": 1, "blocks": []}], "habits": [{"name": "", "does": "", "in": ["work entry names"], "seen": 1, "blocks": []}]}"""

TURN_AGENTS = """STEP 2, AGENTS. Turn both lists into suggestions for AI agents: every way an agent could help, small or large, sure or unsure. This is a list for the person to pick from, so don't filter. A habit can be a suggestion of its own (an agent that does that way of working for them), not only a part of the work it shows up in. Every work entry and every habit must end up in a suggestion (as the suggestion or a part of one), or in "unplaced" with why (finished, too small, nothing an agent could do).

Go back to the log itself as you do this, not only your lists: they are a start, not the whole. Add any work or habit the lists missed, and mark a suggestion found only in the log "from_log": true.

Keep work for the same other party and the same stakes together as one suggestion, and list its parts inside it (the case file, the claim response, the call prep, the shortlist), unless a part has its own hard date. Requests of one kind handled side by side (the legal paperwork across several property sales) can be one suggestion too, each as a part. Never put unrelated matters with money, dates or claims at stake in one suggestion (different people's disputes or claims). Small items of the same kind (friends to meet, small purchases, things to watch for, sports and news to follow) go together in one suggestion, as its parts. A grouped entry stays visible, as a part; never drop it.

For each suggestion, reason from its blocks in this order:
- goal: what the person was trying to reach or decide
- gap: either what was still unknown or undecided (something they were waiting to find out, someone else's move, a date), or, for work that comes back, the steps they do by hand each time. Checking or searching for an answer is not the gap; the answer they hoped for is
- did: what they actually did about that gap, in a few words (the evidence)
- seen: how many separate sittings or days it shows up on (blocks in one sitting count once)
- starts_from: "arrives" if the gap closes through something outside the person (a message, a reply, a date, a change they were waiting to learn about), "person" if only through their own effort or idea
- agent_needs: what the agent would need, and whether it is in the emails, files and pages ("in reach") or only in the person's head ("in your head")
- person_keeps: the calls that stay with the person
- stakes: money, a date or someone waiting, with any sum or date; or "none"

The agent is whatever closes the gap, not a copy of what the person did. Where they were waiting to learn something or for someone else's move, the agent starts when that happens, and does what the person would do next. Where the gap is their own work or steps they repeat by hand, the agent does that work.

Then order the list, best first. Two kinds of suggestion can sit at the top, equally:
- matters: stakes (money, a legal or hard deadline, someone waiting on the person), and what the agent needs is in reach;
- ways of working: a lot of the person's own time going on the same steps, done again and again, which an agent could mostly do.
Interleave the two by how much they matter; don't let one kind push the other down. Within each, these count for more: what the agent needs is in reach, not only in the person's head (their taste, what they want, a choice written down nowhere); it starts from something outside the person, or from a step the person always takes (approving, asking, finishing a change); it shows up on more than one sitting or day; it would give back real time.
Put last the ones that are mostly the person's own judgement or curiosity, one-offs, or that a reminder or alert would cover.

Last, "unplaced": every inventory entry that ended up in no suggestion or part, with why.

Reply with ONLY JSON, in that order:
{"agents": [{"kind": "repeats | in progress", "name": "what it does, starting with a verb", "title": "what it takes off their plate, in at most 5 plain words", "subtitle": "when it comes to the person, in at most 8 words, beginning \\"Whenever …\\": the event or change that makes it act or tell them (a message, a date, a change in what they were waiting to find out, a step they always take), not how often it checks", "does": "what the agent would do, in one sentence", "parts": ["its parts, if it groups several"], "goal": "", "gap": "", "did": "", "seen": 1, "starts_from": "arrives | person", "agent_needs": "", "person_keeps": "", "stakes": "", "stakes_level": "high | some | none", "your_share": "of the time in its blocks, how much was the person's own, 0 to 1", "handover": "of that time, how much the agent could do, 0 to 1", "from_log": false, "evidence": {"threads": [], "blocks": []}}], "unplaced": [{"name": "", "why": ""}]}"""

TURN_HELPERS = """STEP 3, HELPERS. For every suggestion, high or low in the list, add up to three small helpers that would serve its goal from now on, even if they go beyond what the person did: something that watches a source and says when it changes, a regular digest or ranking of the options, a tracker of a date or a price, a heads-up when the right moment comes, a ready-made comparison for when they next need it. Each runs on its own once set up. Leave out any that would only repeat a reminder the person could set in a minute; if none is worth having, leave the list empty. Mark each helper's "from": "your work" if it does, or keeps track of, something the person already did in the log; "your goal" if it is new, going beyond anything in the log. Draw them from the log itself, not only from the suggestion: what the person checked, read, waited on or asked for there. Do this for every suggestion from step 2, in the same order, by its title.

Reply with ONLY JSON:
{"helpers": [{"agent": "the suggestion's title", "keep_watch": [{"title": "at most 6 plain words", "does": "what it watches or produces, from where, and how often", "runs": "what makes it tell the person: the event or change, not how often it checks", "from": "your work | your goal"}]}]}"""

TURN_PATTERNS = """STEP 4, PATTERNS. Look across the log itself, as well as your lists, for ways of working that show up in three or more different pieces of work: the same habit, method or snag in different work. A way of working your habits list missed counts too; mark a pattern found only in the log "from_log": true. For each, suggest one agent for the pattern, and name the suggestions from step 2 it covers.

Reply with ONLY JSON:
{"patterns": [{"title": "at most 5 plain words", "subtitle": "when it comes to the person, beginning \\"Whenever …\\"", "pattern": "the habit, method or snag, in one sentence", "does": "what the agent would do across all of them, in one sentence", "covers": ["the titles of the suggestions it covers"], "from_log": false, "evidence": {"threads": [], "blocks": []}}]}"""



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


def _int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return 0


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
    """Holds "high" to what it needs: a workflow seen in at least two separate cases or on two days, at least half the
    person's own time could be handed over, it starts from something that arrives (a workflow may start from a step the
    person always takes), and nothing simpler would do. A suggestion that misses one drops to "medium", and "capped"
    says why."""
    f, why = a["facts"], []
    if a["kind"] == "workflow" and max(f["threads"], 1 if f["loose"] else 0, f["days"]) < 2:
        why.append("seen in only one case")
    if f["handover"] < 0.5:
        why.append(f"only about {round(100 * f['handover'])}% of your time could be handed over")
    if a.get("starts_from") == "person" and a["kind"] != "workflow":   # a way of working starts from a step you always take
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


def _turns(blocks, threads, days, model, log):
    """The four turns, one conversation. -> (agents as the model gave them, each with its helpers; patterns; cost).
    Turn 1 isn't parsed: the next turns read it in the conversation. A helpers or patterns turn that fails to parse
    costs only its own part."""
    body = (f"DAYS COVERED: {len(days)} ({days[0]} to {days[-1]})\n\nBLOCKS:\n"
            + "\n".join(_line(b, threads) for b in blocks))
    sid, cost, out = str(uuid.uuid4()), 0.0, {}
    for i, (name, msg) in enumerate((("inventory", body + "\n\n" + TURN_INVENTORY), ("agents", TURN_AGENTS),
                                     ("helpers", TURN_HELPERS), ("patterns", TURN_PATTERNS))):
        t0 = time.time()
        # effort: never the CLI default, which changed under us (6 Dec)
        out[name], _, _, c = claude(model, SYSTEM, msg, session=sid, resume=i > 0, effort="high")
        cost += c
        log(f"  {name}: ${c:.2f} · {time.time() - t0:.0f}s")
    agents = _parse(out["agents"])
    try:
        helpers = reply_json(out["helpers"]).get("helpers") or []
    except ValueError:
        helpers = []
        log("  helpers: the reply didn't parse; agents go without them")
    by_title = {str(h.get("agent", "")).strip().lower(): h.get("keep_watch") or [] for h in helpers if isinstance(h, dict)}
    for a in agents:
        a["keep_watch"] = by_title.get(str(a.get("title", "")).strip().lower(), [])
    try:
        patterns = reply_json(out["patterns"]).get("patterns") or []
    except ValueError:
        patterns = []
        log("  patterns: the reply didn't parse")
    return agents, patterns, cost


def decide(blocks, threads, days, model=MODEL, log=lambda *a: None):
    """The judgement alone: blocks in, agents and patterns out (with facts; nothing written). -> (agents, patterns, cost)."""
    raw, patterns, cost = _turns(blocks, threads, days, model, log)
    ev = Evidence(blocks)
    agents = []
    for rank, a in enumerate(raw, 1):
        a["rank"] = rank                                   # the model's own order, best first
        if a.get("confidence") not in CONFIDENCE:          # from its reasoning: stakes, in reach, arrives
            reach = "in reach" in (a.get("agent_needs") or "").lower()
            stakes = a.get("stakes_level") in ("high", "some")
            ways = a.get("kind") == "repeats" and _int(a.get("seen")) >= 2   # a way of working, on 2+ sittings
            a["confidence"] = ("high" if reach and (stakes and a.get("starts_from") == "arrives" or ways)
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
    return agents, patterns, cost


def run(model=MODEL, log=lambda *a: print(*a, flush=True)):
    blocks, threads, days = gather()
    if not blocks:
        raise SystemExit("no blocks yet")
    log(f"agents from {len(blocks)} blocks over {len(days)} day(s) ({days[0]} to {days[-1]}) · model {model}")
    t0 = time.time()
    agents, patterns, cost = decide(blocks, threads, days, model, log)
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
                                       "agents": agents, "patterns": patterns}, indent=1, ensure_ascii=False))
    log(f"done · {len(agents)} agent(s) · " + ", ".join(f"{sum(a['kind'] == k for a in agents)} {k}" for k in KINDS)
        + " · " + ", ".join(f"{sum(a['confidence'] == c for a in agents)} {c}" for c in CONFIDENCE)
        + f" · {sum(len(a.get('keep_watch') or []) for a in agents)} helpers · {len(patterns)} patterns"
        + f" · {sum(a['kept'] is not None for a in agents)} kept their id · ${cost:.3f} · {time.time() - t0:.0f}s")
    return agents


def load():
    try:
        return json.loads(AGENTS_JSON.read_text())
    except (OSError, ValueError):
        return {}


if __name__ == "__main__":
    run("opus" if "opus" in sys.argv else MODEL)
