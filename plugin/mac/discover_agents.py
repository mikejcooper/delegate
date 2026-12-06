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
MAX_CHARS = 720_000       # about 175k tokens of blocks: past it, the oldest days are left out
KINDS = ("matter", "thread", "workflow")
CONFIDENCE = ("high", "medium", "low")
STAKES = {"high": 180, "some": 45, "none": 0}   # minutes a week a suggestion's stakes count for when ranking

PROMPT = """Below is one person's recorded work over several days: every block of it in time order, one line each: its number, day, start and end time, what happened, the apps it happened in, and, when it is part of a longer piece of work, that piece's label ("thread: …", the same label on every block of it, across days) and, when the block changed where that piece stands, "now: …" (open, waiting on someone, or done).

Find the agents worth building for this person. An agent can be larger or smaller. Some take on a job likely to come round again: the same kind of start, steps and result each time, even when the subjects differ ("repeats"). Others take on a piece of work already in progress and carry it on from where it stands: keeping track, chasing, watching for a reply or a date, preparing the next step ("in progress"). Several pieces of work with the same other party and the same stakes can be one agent. A job seen only once still counts as "repeats" if it clearly has a shape that will come round again; reflect that in your confidence.

Time: size an agent by the time the work took from the person. Read the blocks around each one: a request typed, then nothing until the reply, means they sat and waited; that time was idle, but it was still theirs, and an agent that runs the work in the background gives it back. A request, then other work in between, then the reply means they went off and used that time: the wait stops counting.

Handing over: almost every step involves some judgement. What matters is where the answer lives. If it could be found somewhere else (the emails and documents, earlier cases, a rule the person follows, a website, what they said last time), an agent can make that call. If it lives only in the person's head (their taste, what they want, what they know of the people involved, a choice written down nowhere), the step stays with them. Size handover by the steps whose answers live outside their head. When in-head calls run through every step, it is the person thinking with a tool's help, not an agent. When they sit at a few clear points (a yes or no, a choice between drafts), the agent does the rest and stops at those points. Long time on something is not a reason on its own; time that could be handed over is.

What starts it: an agent needs something that arrives ready to work on (an email, a message, a link, a form, a file, a date). Check this against how each case really began. When the cases began from the person's own idea, hunch or question, say so: then the person still has to start every run.

Stakes: some work takes little time but matters a lot: money owed or claimed, a deadline, someone waiting on the person. Say so; a short piece of work with real stakes is worth suggesting.

Simpler: when a calendar reminder, an existing alert service, a saved search or a filter would do the job, say which. That is not an agent.

Only suggest an agent when you can make the case for it from what the work shows. Most of the work will be in no agent; that is fine.

Confidence "high" means ready to build, and needs all of: real work left or seen again (a "repeats" job in at least two separate cases), at least half of the person's own time could be handed over, it starts from something that arrives or a date, and nothing simpler would do. Otherwise "medium" or "low".

Suggestions fall into two groups: agents you are confident in and that are ready to build, and patterns you have noticed but want to keep watching. List the high-confidence ones first.

For each agent:
- kind: "repeats" or "in progress"
- name: what it does, starting with a verb, 3 to 6 words
- title: what it takes off the person's plate, as they would say it: at most 5 plain everyday words, none of your own labels or jargon
- subtitle: when it starts, in at most 8 words, beginning "Whenever …"; one that runs on a date or a schedule says that instead ("Each …, until …", "Every morning …")
- goes_in: what arrives to start each run, in 2 to 4 words
- you_get: what the person gets back each time, in 2 to 4 words
- trigger: what sets it off
- steps: the high-level steps the person worked through, joined with arrows (e.g. "Enquiry arrives → check stock → draft quote → send for sign-off"); for work in progress, end with where it stands now
- does: what the agent would do and what it hands back, in one or two sentences
- person_keeps: the calls whose answers live only in the person's head, that stay with them in each run; empty if none
- handover: of the person's own time in its blocks, about how much went on steps whose answers live outside their head, so an agent could do them: a number from 0 to 1
- starts_from: "arrives" when each case began with something that arrived (a message, a link, a file, a date), or "person" when it began from the person's own idea or question
- stakes: what is at risk if it slips, in a few words with any sum or date ("£12,934 claim due 14 Dec"); empty if nothing beyond time
- stakes_level: "high" (money, a legal or hard deadline, or someone blocked), "some", or "none"
- simpler: a simpler thing that would do this instead (a reminder, an alert, a filter), in a few words; empty if none
- case: why it's worth building and the best reason it might not be, in two or three sentences
- confidence: "high" (ready to build), "medium" or "low"
- watch_for: if not high, what you'd need to see to be sure; empty if high
- your_share: of the time in its blocks, about how much was the person's own: typing, reading, deciding, and waits they sat through; not waits they used for other work: a number from 0 to 1
- waiting: how the waits went, in a few words ("sat and waited", "went off to …", or "little waiting")
- evidence: the thread labels and [b…] block numbers it's based on

Reply with ONLY JSON:
{"agents": [{"kind": "repeats | in progress", "name": "", "title": "", "subtitle": "", "goes_in": "", "you_get": "", "trigger": "", "steps": "", "does": "", "person_keeps": "", "case": "", "confidence": "high | medium | low", "watch_for": "", "your_share": 1.0, "waiting": "", "handover": 0.5, "starts_from": "arrives | person", "stakes": "", "stakes_level": "high | some | none", "simpler": "", "evidence": {"threads": [], "blocks": []}}]}"""


def _line(b, threads):
    when = f"{b.get('start', '')}–{b['end']}" if b.get("end") else b.get("start", "")
    s = (f"[b{b['first']}] {b['_day']} {when} · {(b.get('explainer') or '')[:220]} · "
         f"in: {(b.get('where') or '-')[:80]}")
    if b.get("thread") in threads:
        s += f" · thread: {b['thread']}" + (f" · now: {b['thread_now'][:160]}" if b.get("thread_now") else "")
    return s


def gather():
    """-> (blocks oldest first, each with "_day"; the thread records by id; the days sent). Leaves out the oldest
    days when the lines would pass MAX_CHARS."""
    threads = {p["id"]: p for p in M.load_threads().get("threads", []) if isinstance(p, dict) and p.get("id")}
    by_day = {str(d): [dict(b, _day=str(d)) for b in review.read_blocks(d) if b.get("first")] for d in M.all_days()}
    days = sorted(d for d, bs in by_day.items() if bs)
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
    for a in _parse(text):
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
    agents.sort(key=lambda a: (CONFIDENCE.index(a["confidence"]), -a["score"]))   # sure first, then what it could save and what's at stake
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
