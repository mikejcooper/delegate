"""Process maps: for one agent idea, turn its threads (cases) into one flow: what sets it off, the usual steps, where
it branches and what decided it, waits, and how it ends. Each step names the threads it was seen in, so it can be
checked.

Reads the idea (data/inferred_ideas.json), its threads (data/inferred_threads.json; both through memory_build's
loaders, which fall back to the old inferred_jobs.json / inferred_paths.json) and the steps behind their blocks.
Writes data/inferred_maps.json ({idea name: map}), kept apart from ideas so re-running identify_agent_ideas.py doesn't wipe the maps.

    python create_process_maps.py "<idea name or number>" [--model opus|sonnet]
"""
import datetime as dt
import json
import sys
import time

import identify_threads
import memory_build as M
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
- Each step: "label" (2-4 words), "what" (general words: no customer names), "where" (app or page), "does": "read", \
"write", "decide" or "wait", "who": "claude" (Claude could do it) or "other" (someone else: the customer, \
engineering, a manager; Claude waits), "minutes", and "check_in": true only where the decision can't be made when \
the person approves the case's plan and is risky (money whose amount isn't agreed, promising an unconfirmed date, \
changes to a customer's account or access, closing the case). Replies, updates, holding messages, chasing, \
notes and look-ups never check in.
- gaps: what the record doesn't show that someone building this would need to ask (rules, limits, who approves)

Every case must be on at least one seen route. Routes that differ only in the order of steps are the same route. \
Leave out work that belongs to a different kind of work.

Reply with ONLY JSON:
{"trigger": {"label": "", "what": "", "where": ""},
 "routes": [{"label": "", "kind": "seen | possible | assumed", "when": "", "from": "start", "rejoins": "ends", "ends": "",
             "seen_in": ["case id"], "basis": "",
             "steps": [{"label": "", "what": "", "where": "", "does": "read | write | decide | wait", "who": "claude | other",
                        "minutes": 0, "check_in": false}]}],
 "gaps": [""]}"""


def case_text(p):
    """One case: its links, then the steps of each block it links (each block once)."""
    out, seen = [f"CASE {p['id']} · {p.get('title', '')} · status: {p.get('status', '')}"], set()
    for l in p.get("links", []):
        out.append(f"  link {l.get('date', '')} {l.get('time', '')} · {l.get('what', '')}")
        first = (l.get("ids") or [None])[0]
        if first and first not in seen:
            seen.add(first)
            out.append("    " + identify_threads.read_block({"first": first}).replace("\n", "\n    "))
    return "\n".join(out)


def uncovered(m, ids):
    on = {i for r in m.get("routes", []) if r.get("kind") == "seen" for i in r.get("seen_in") or []}
    return [i for i in ids if i not in on]


def run(which, model=MODEL, exclude=(), key=None, log=lambda *a: print(*a, flush=True)):
    """exclude: thread ids to leave out (e.g. the case a prediction will be tested on); key: save under another name."""
    ideas = M.load_ideas()["ideas"]
    idea = ideas[int(which)] if str(which).isdigit() else next(j for j in ideas if j["name"] == which)
    byid = {p["id"]: p for p in M.load_threads()["threads"]}
    cases = [case_text(byid[i]) for i in idea["threads"] if i in byid and i not in exclude]
    body = f"KIND OF WORK: {idea['name']} · {idea['count']} case(s) · ~{idea['minutes_each']} min each\n\n"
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
    m.update(idea=idea["name"], n_cases=len(cases), found=dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
             model=model, cost=round(cost, 4))
    maps = M.load_maps()                                      # (old maps' "job" is rewritten as "idea")
    maps[key or idea["name"]] = m
    MAPS_JSON.write_text(json.dumps(maps, indent=1, ensure_ascii=False))
    kinds = [r.get("kind") for r in m.get("routes", [])]
    log(f"done · {len(kinds)} route(s): " + ", ".join(f"{kinds.count(k)} {k}" for k in ("seen", "possible", "assumed"))
        + f" · {len(m['not_covered'])} case(s) not covered · ${cost:.3f} · {time.time() - t0:.0f}s")
    return m


if __name__ == "__main__":
    a = sys.argv[1:]
    run(a[0], a[a.index("--model") + 1] if "--model" in a else MODEL,
        exclude=a[a.index("--exclude") + 1].split(",") if "--exclude" in a else (),
        key=a[a.index("--key") + 1] if "--key" in a else None)
