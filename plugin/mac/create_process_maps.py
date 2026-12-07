"""Process maps: for one agent (data/inferred_agents.json, from discover_agents.py), turn its cases into one flow: what
sets it off, the usual steps, where it branches and what decided it, waits, and how it ends. Each route names the
cases it was seen in, so it can be checked.

  workflow agent       its cases (the threads it cites, and each block it cites on its own) as one way of working
  thread/matter agent  how the agent would carry the open work on from where it stands, each time it runs (OPEN_PROMPT)

Both give the same shape (trigger, routes, stages, decisions, gaps), so the Memory page draws them the same way.
Writes data/inferred_maps.json ({agent id: map}), then the agent's Examples (idea_examples.py). An old agent idea
(inferred_ideas.json) can still be mapped by its name.

    python create_process_maps.py "<agent id, or old idea name or number>" [--model opus|sonnet]
    python create_process_maps.py --stages        add stages, decision questions and step results to saved maps made before them
"""
import datetime as dt
import json
import sys
import time

import memory_build as M
import review
from workflows import claude, reply_json

MODEL = "sonnet"
MAPS_JSON = M.MAPS_JSON
MAX_CHARS = 60000

# model-facing words: "kind of work" reads more clearly to the model than "idea"; the pages call it an agent idea
PROMPT = """Below is one KIND OF WORK from a person's recorded work, and every CASE of it (a thread: its links, and the recorded \
steps behind them, each step: time | app or page | what was done | what was on screen | objects).

Draw its PROCESS MAP as ROUTES: every way a case of this kind of work can go, so someone could build an agent to do it.
- trigger: what sets a case off ("label" 2-4 words, "what", "where": the app or page they'd notice it in)
- routes: the first is the MAIN route: the steps most cases share, from start to finish. If the cases differ a \
lot, keep it to the shared skeleton in general words ("Investigate", "Hand to the team that can fix it", "Update \
the customer") and put each kind of case's own steps in its own route. Its "seen_in" lists every case that follows \
the skeleton. Keep routes short: about 3-8 steps. Then every other route:
    "kind": "seen" (at least one case went this way: list them in "seen_in"), "possible" (the record points to it \
but no case went all the way: one started down it, or someone raised it) or "assumed" (nothing in the record shows \
it, but cases of this kind plausibly go this way, e.g. an approval being refused)
    "label" (2-4 words) and "when": what sends a case this way
    "from": the label of the main-route step it splits off after, or "start" if it differs from the beginning
    "steps": its own steps, in order (for the main route: all of them)
    "rejoins": the label of the main-route step it joins back into, or "ends"; with "ends": how a case finishes \
when it ends here
    "seen_in": the ids of the cases that went this way (empty for possible and assumed)
    "basis": for possible and assumed routes, the evidence or reasoning, in one line
- Each step: "label" (2-4 words), "what" (general words: no customer names), "makes": what is true or in hand once \
it's done (2-4 words, e.g. "identity confirmed", "a reply to the user"), "where" (app or page), "does": "read", \
"write", "decide" or "wait", "who": "claude" (Claude could do it) or "other" (someone else: the customer, \
engineering, a manager; Claude waits), "minutes", and "check_in": true only where the decision can't be made when \
the person approves the case's plan and is risky (money whose amount isn't agreed, promising an unconfirmed date, \
changes to a customer's account or access, closing the case). Replies, updates, holding messages, chasing, \
notes and look-ups never check in.
- stages: the MAIN route's steps grouped, in order, into 2-5 STAGES a non-technical reader would recognise: "title" \
(3-5 everyday words, e.g. "Make sure it's really them"), "first": the label of its first main-route step, \
"achieves": what is true once it's done (2-4 words, e.g. "identity confirmed"). Every main-route step is in exactly \
one stage. A main route of 3 steps or fewer has no stages: [].
- decisions: one for each place where routes split off ("from" of the other routes, or "start"): "at" (that main-route \
step's label, exactly, or "start"), "question" (what decides the way, as a short plain question a non-technical \
reader would ask, 2-6 words, e.g. "Is it really them?")
- gaps: what the record doesn't show that someone building this would need to ask (rules, limits, who approves)

Every case must be on at least one seen route. Routes that differ only in the order of steps are the same route. \
Leave out work that belongs to a different kind of work.

Reply with ONLY JSON:
{"trigger": {"label": "", "what": "", "where": ""},
 "routes": [{"label": "", "kind": "seen | possible | assumed", "when": "", "from": "start", "rejoins": "ends", "ends": "",
             "seen_in": ["case id"], "basis": "",
             "steps": [{"label": "", "what": "", "makes": "", "where": "", "does": "read | write | decide | wait", "who": "claude | other",
                        "minutes": 0, "check_in": false}]}],
 "stages": [{"title": "", "first": "", "achieves": ""}],
 "decisions": [{"at": "", "question": ""}],
 "gaps": [""]}"""

_ROUTE_RULES = PROMPT[PROMPT.index('    "kind": "seen"'):].replace(
    "Every case must be on at least one seen route.",
    "A case is on a seen route only where the record shows the person really did that in it; a case can be on none.")

OPEN_PROMPT = """Below is an AGENT someone could build to carry on open work for a person: one open piece of work (a \
THREAD), or a MATTER (several open threads that are one ongoing matter: the same other party, the same stakes). With \
it, every CASE behind it (a thread: its links, and the recorded blocks behind them), including where each stands now.

Draw the agent's PROCESS MAP as ROUTES: how the agent would carry this work on from where it stands, each time it \
runs, so someone could build it. It is not a map of how the work went so far: that is only the evidence. When the \
work is finished or was a one-off (nothing is left open, or the person built something once), don't draw carrying it \
on: draw the agent's own job that repeats, as AGENT names it (the reminder, the watcher, the brief it hands over), \
from what sets it off each time to what it hands back. Steps the person did once to set things up are not the agent's.
- trigger: what sets the agent off each time (a reply arriving, a date coming up, a new document, a set time to \
check) ("label" 2-4 words, "what", "where": the app or page it would notice it in)
- routes: the first is the MAIN route: what the agent does each time it runs, from what set it off to what it hands \
back (e.g. read what came in, update where each open item stands, work out what is due and who is waiting on whom, \
prepare the next step, hand the person a brief). About 3-8 steps, in general words. Its "seen_in" lists every case \
where the person did this themselves. Then every other route: the ways the work can go next (the other party \
replies, agrees or refuses, a date passes with no reply, a new item opens, an item is settled):
""" + _ROUTE_RULES


def as_agent(agent_id):
    """The agent (inferred_agents.json) with this id, or None."""
    import discover_agents
    return next((a for a in discover_agents.load().get("agents", []) if a.get("id") == agent_id), None)


def agent_cases(a, byid):
    """-> [(case id, text)]: each thread it cites, then each block it cites on its own."""
    ev = a.get("evidence") or {}
    out = [(t, case_text(byid[t])) for t in ev.get("threads") or [] if t in byid]
    in_threads = {(l.get("ids") or [None])[0] for t, _ in out for l in byid[t].get("links", [])}
    for x in ev.get("blocks") or []:
        n = int("".join(c for c in str(x) if c.isdigit()) or 0)
        if n and n not in in_threads:
            out.append((f"b{n}", f"CASE b{n} · one block\n    "
                        + review.read_block({"first": n}, steps=False).replace("\n", "\n    ")))
    return out


STAGES_PROMPT = """Below is the MAIN ROUTE of a process: its steps in order. Group them, in order, into 2-5 STAGES a \
non-technical reader would recognise: "title" (3-5 everyday words, e.g. "Make sure it's really them"), "first": the \
label of its first step, exactly as written, "achieves": what is true once it's done (2-4 words, e.g. "identity \
confirmed"). Every step is in exactly one stage.

Reply with ONLY JSON: {"stages": [{"title": "", "first": "", "achieves": ""}]}"""


DECISIONS_PROMPT = """Below are the places where a process can go different ways: for each, the step it splits off \
after (or "start") and the ways it can go. For each place, write what decides the way as a short plain question a \
non-technical reader would ask (2-6 words, e.g. "Is it really them?", "What's blocked?").

Reply with ONLY JSON: {"decisions": [{"at": "<the step label exactly as written, or start>", "question": ""}]}"""


MAKES_PROMPT = """Below are the steps of a process, in order. For each, write what is true or in hand once it's done, in \
2-4 everyday words a non-technical reader would understand (e.g. "identity confirmed", "a reply to the user", "a closed chat").

Reply with ONLY JSON: {"makes": [{"label": "<the step label exactly as written>", "makes": ""}]}"""


def add_makes(m, model=MODEL):
    """For a map made before step results: one small call that says what each main-route step leaves. Returns the cost."""
    steps = ((m.get("routes") or [{}])[0].get("steps")) or []
    if not steps:
        return 0.0
    body = "\n".join(f"{i + 1}. {s.get('label')}: {s.get('what', '')}" for i, s in enumerate(steps))
    text, _, _, cost = claude(model, MAKES_PROMPT, body)
    got = {d.get("label"): str(d.get("makes") or "").strip()[:40] for d in (reply_json(text) or {}).get("makes") or [] if isinstance(d, dict)}
    for st in steps:
        if got.get(st.get("label")):
            st["makes"] = got[st["label"]]
    return cost


def split_points(m):
    """{main step label or "start": [its other routes]}, in main-route order."""
    main, *rest = m.get("routes") or [{}]
    labels = [s.get("label") for s in main.get("steps") or []]
    out = {}
    for r in rest:
        at = r.get("from") if r.get("from") in labels else "start"
        out.setdefault(at, []).append(r)
    return dict(sorted(out.items(), key=lambda kv: -1 if kv[0] == "start" else labels.index(kv[0])))


def clean_decisions(m):
    """Keeps one question per split point that has other routes."""
    pts, out, seen = split_points(m), [], set()
    for d in m.get("decisions") or []:
        at = d.get("at") if isinstance(d, dict) else None
        q = str((d or {}).get("question") or "").strip() if isinstance(d, dict) else ""
        if at in pts and at not in seen and q:
            seen.add(at)
            out.append({"at": at, "question": q[:80]})
    order = list(pts)
    m["decisions"] = sorted(out, key=lambda d: order.index(d["at"]))
    return m


def add_decisions(m, model=MODEL):
    """For a map made before decision questions: one small call that names each split point. Returns the cost."""
    pts = split_points(m)
    if not pts:
        m["decisions"] = []
        return 0.0
    body = "\n\n".join(f"AFTER: {at}\n  usually: carries on\n" + "\n".join(f"  or: {r.get('label')}: {r.get('when', '')}" for r in rs)
                        for at, rs in pts.items())
    text, _, _, cost = claude(model, DECISIONS_PROMPT, body)
    m["decisions"] = (reply_json(text) or {}).get("decisions") or []
    clean_decisions(m)
    return cost


def clean_stages(m):
    """Keeps the stages that start on a main-route step, in that step order; the first always starts at step one.
    Fewer than 2 left, or a main route of 3 steps or fewer: none."""
    steps = [s.get("label") for s in ((m.get("routes") or [{}])[0].get("steps") or [])]
    seen, out = set(), []
    for st in m.get("stages") or []:
        if isinstance(st, dict) and st.get("first") in steps and st["first"] not in seen and str(st.get("title") or "").strip():
            seen.add(st["first"])
            out.append({"title": str(st["title"]).strip()[:60], "first": st["first"], "achieves": str(st.get("achieves") or "").strip()[:60]})
    out.sort(key=lambda st: steps.index(st["first"]))
    if out:
        out[0]["first"] = steps[0]
    m["stages"] = out if len(out) >= 2 and len(steps) > 3 else []
    return m


def add_stages(m, model=MODEL):
    """For a map made before stages: one small call that groups its main route's steps. Returns the cost."""
    steps = ((m.get("routes") or [{}])[0].get("steps")) or []
    if len(steps) <= 3:
        m["stages"] = []
        return 0.0
    body = "\n".join(f"{i + 1}. {s.get('label')}: {s.get('what', '')}" for i, s in enumerate(steps))
    text, _, _, cost = claude(model, STAGES_PROMPT, body)
    m["stages"] = (reply_json(text) or {}).get("stages") or []
    clean_stages(m)
    return cost


def case_text(p, only=None):
    """One case: its links, then each block it links, in full (each block once). Blocks are about one thing each and
    say what was done, what was on screen and how it ended, so the steps aren't sent.
    only: block first ids to keep (a stage idea maps only the blocks where the stage happened)."""
    out, seen = [f"CASE {p['id']} · {p.get('title', '')} · status: {p.get('status', '')}"], set()
    for l in p.get("links", []):
        if only is not None and (l.get("ids") or [None])[0] not in only:
            continue
        out.append(f"  link {l.get('date', '')} {l.get('time', '')} · {l.get('what', '')}")
        first = (l.get("ids") or [None])[0]
        if first and first not in seen:
            seen.add(first)
            out.append("    " + review.read_block({"first": first}, steps=False).replace("\n", "\n    "))
    return "\n".join(out)


def uncovered(m, ids):
    on = {i for r in m.get("routes", []) if r.get("kind") == "seen" for i in r.get("seen_in") or []}
    return [i for i in ids if i not in on]


def run(which, model=MODEL, exclude=(), key=None, log=lambda *a: print(*a, flush=True), examples=True):
    """exclude: thread ids to leave out (e.g. the case a prediction will be tested on); key: save under another name.
    The idea's Examples (idea_examples.py, Haiku) are made right after its map, from the map's stages."""
    agent = as_agent(which)
    if agent:
        return run_agent(agent, model, key=key, log=log, examples=examples)
    ideas = M.load_ideas()["ideas"]
    idea = ideas[int(which)] if str(which).isdigit() else next(j for j in ideas if j["name"] == which)
    byid = {p["id"]: p for p in M.load_threads()["threads"]}
    only = set(idea["blocks"]) if idea.get("stage") and idea.get("blocks") else None
    cases = [case_text(byid[i], only) for i in idea["threads"] if i in byid and i not in exclude]
    body = f"KIND OF WORK: {idea['name']} · {idea['count']} case(s) · ~{idea['minutes_each']} min each\n\n"
    if only is not None:                                      # a stage of bigger work: draw the stage, not the work
        body += (f"This is one stage that recurs inside bigger work ({', '.join(idea.get('part_of') or []) or 'other work'}). "
                 "Each case shows only the blocks where this stage happened: map this stage alone, from what starts "
                 "it to what it hands back, not the rest of the work.\n\n")
    for c in cases:                                           # keep within budget: drop cases past the cap, say so
        if len(body) + len(c) > MAX_CHARS:
            body += f"\n({len(cases) - body.count('CASE ')} more case(s) left out for length)"
            break
        body += c + "\n\n"
    log(f"mapping '{idea['name']}' · {len(cases)} case(s) · {len(body):,} chars · model {model}")
    t0 = time.time()
    ids = [i for i in idea["threads"] if i in byid and i not in exclude]
    text, _, _, cost = claude(model, PROMPT, body)
    m = reply_json(text)
    missing = uncovered(m, ids)
    if missing:                                               # one send-back: every case must be on a seen route
        log(f"  {len(missing)} case(s) on no seen route, sent back once: {', '.join(missing)}")
        text, _, _, c2 = claude(model, PROMPT, body + "\n\nYOUR LAST ANSWER:\n" + json.dumps(m, ensure_ascii=False)
                                + "\n\nThese cases are on no seen route. Add or change routes so each is on one, and "
                                  "reply with the whole map again: " + ", ".join(missing))
        cost += c2
        m = reply_json(text)
    for r in m.get("routes", []):                             # a "seen" route needs a case; otherwise it's only possible
        r["seen_in"] = [i for i in r.get("seen_in") or [] if i in ids]
        if r.get("kind") == "seen" and not r["seen_in"]:
            r["kind"] = "possible"
    m["not_covered"] = uncovered(m, ids)
    clean_stages(m)
    clean_decisions(m)
    m.update(idea=idea["name"], n_cases=len(cases), found=dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
             model=model, cost=round(cost, 4))
    maps = M.load_maps()                                      # (old maps' "job" is rewritten as "idea")
    maps[key or idea["name"]] = m
    MAPS_JSON.write_text(json.dumps(maps, indent=1, ensure_ascii=False))
    kinds = [r.get("kind") for r in m.get("routes", [])]
    log(f"done · {len(kinds)} route(s): " + ", ".join(f"{kinds.count(k)} {k}" for k in ("seen", "possible", "assumed"))
        + f" · {len(m['not_covered'])} case(s) not covered · ${cost:.3f} · {time.time() - t0:.0f}s")
    if key is None and examples:                              # the map and its examples go together: redo them now
        import idea_examples
        idea_examples.build(idea["name"], log=log)
    return m


def run_agent(a, model=MODEL, key=None, log=lambda *a: print(*a, flush=True), examples=True):
    """A map for an agent (discover_agents.py), saved under its id. A workflow agent's map is the way of working its
    cases share (PROMPT); a thread or matter agent's is how it would carry the open work on (OPEN_PROMPT)."""
    byid = {p["id"]: p for p in M.load_threads()["threads"]}
    cases = agent_cases(a, byid)
    ids = [c for c, _ in cases]
    f = a.get("facts") or {}
    head = (f"KIND OF WORK: {a['name']} · {len(cases)} case(s)\n" if a["kind"] == "workflow" else
            f"AGENT ({a['kind']}): {a['name']}\n")
    body = head + (f"starts when: {a.get('trigger') or a.get('starts_when', '')}\n"
                   + (f"steps the person worked through: {a['steps']}\n" if a.get("steps") else "")
                   + f"does: {a.get('does', '')}\nthe person keeps: {a.get('person_keeps', '') or '-'}\n")
    for o in f.get("open") or []:
        body += f"open: {o['thread']} · {o.get('title', '')} · {o.get('status', '')} · now: {o.get('now', '')}\n"
    body += "\n"
    for i, (_, c) in enumerate(cases):
        if len(body) + len(c) > MAX_CHARS:
            body += f"\n({len(cases) - i} more case(s) left out for length)"
            break
        body += c + "\n\n"
    prompt = PROMPT if a["kind"] == "workflow" else OPEN_PROMPT
    log(f"mapping agent {a['id']} ({a['kind']}) · {len(cases)} case(s) · {len(body):,} chars · model {model}")
    t0 = time.time()
    text, _, _, cost = claude(model, prompt, body)
    m = reply_json(text)
    missing = uncovered(m, ids) if a["kind"] == "workflow" else []
    if missing:
        log(f"  {len(missing)} case(s) on no seen route, sent back once: {', '.join(missing)}")
        text, _, _, c2 = claude(model, prompt, body + "\n\nYOUR LAST ANSWER:\n" + json.dumps(m, ensure_ascii=False)
                                + "\n\nThese cases are on no seen route. Add or change routes so each is on one, and "
                                  "reply with the whole map again: " + ", ".join(missing))
        cost += c2
        m = reply_json(text)
    for r in m.get("routes", []):
        r["seen_in"] = [i for i in r.get("seen_in") or [] if i in ids]
        if r.get("kind") == "seen" and not r["seen_in"]:
            r["kind"] = "possible"
    m["not_covered"] = uncovered(m, ids)
    clean_stages(m)
    clean_decisions(m)
    n_cases = (f.get("threads") or 0) + (f.get("loose") or 0) if "loose" in f else len(cases)   # as auto.maps_due counts them
    m.update(idea=a["name"], agent=a["id"], agent_kind=a["kind"], n_cases=n_cases,
             evidence=a.get("evidence_blocks") or [], found=dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
             model=model, cost=round(cost, 4))
    maps = M.load_maps()
    maps[key or a["id"]] = m
    MAPS_JSON.write_text(json.dumps(maps, indent=1, ensure_ascii=False))
    kinds = [r.get("kind") for r in m.get("routes", [])]
    log(f"done · {len(kinds)} route(s): " + ", ".join(f"{kinds.count(k)} {k}" for k in ("seen", "possible", "assumed"))
        + f" · {len(m['not_covered'])} case(s) not covered · ${cost:.3f} · {time.time() - t0:.0f}s")
    if key is None and examples:
        import idea_examples
        idea_examples.build(a["id"], log=log)
    return m


def backfill_stages(model=MODEL, log=lambda *a: print(*a, flush=True)):
    """Adds stages, decision questions and step results to every saved map that has none yet."""
    maps = M.load_maps()
    for name, m in maps.items():
        main = ((m.get("routes") or [{}])[0].get("steps")) or []
        no_makes = bool(main) and not any(st.get("makes") for st in main)
        if "stages" in m and "decisions" in m and not no_makes:
            continue
        cost = ((0.0 if "stages" in m else add_stages(m, model)) + (0.0 if "decisions" in m else add_decisions(m, model))
                + (add_makes(m, model) if no_makes else 0.0))
        log(f"{name}: {len(m['stages'])} stage(s), {len(m['decisions'])} decision(s), "
            f"{sum(1 for st in main if st.get('makes'))}/{len(main)} step result(s) · ${cost:.3f}")
        MAPS_JSON.write_text(json.dumps(maps, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["--stages"]:
        backfill_stages(a[a.index("--model") + 1] if "--model" in a else MODEL)
        sys.exit()
    run(a[0], a[a.index("--model") + 1] if "--model" in a else MODEL,
        exclude=a[a.index("--exclude") + 1].split(",") if "--exclude" in a else (),
        key=a[a.index("--key") + 1] if "--key" in a else None)
