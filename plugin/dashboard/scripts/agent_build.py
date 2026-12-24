#!/usr/bin/env python3
"""Build a workflow from an agent idea's build.json, in one call (new_workflow.py from-agent <folder>).

The agent's folder (~/.delegate/memory/agents/<slug>/) gets build.json from the Investigate agent, with Ask you's
answers filled in. It holds the design and nothing the script can work out for itself:

    {"agent": "<the idea's name>", "agent_id": "<its id>",
     "design": {"verdict": "kept|changed", "does": "<one line: the agent's job>", "dropped": ["<step>"], "why": "…"},
     "trigger": {"kind": "schedule|event|on request", "when": "every day 08:00" (a schedule),
                 "name": "<a noun phrase: Advent planner>", "noun": "advent card", "one_item": true|false,
                 "reads": "<Source> · <what it reads>", "item_key": "…", "takes": "…", "summary": "<one sentence>",
                 "get": "<how to get the items, prose>", "keep": "<which to keep, prose>",
                 "get_title"?, "keep_title"?, "starts_on"?: ["<phrase>"],
                 "how_soon"?: "as soon as it arrives · <why>" (rule 36: once a day 08:30 · once a week mon 08:30 · at set
                 times), "watch_filter"?: "<words>", "watch"?: "<url> · keys <regex> · first <n>"},
               (an "event" trigger with no how_soon is watched, "as soon as it arrives": the watcher wakes it when its
                source has something new, so it never waits for a set time; "at set times" turns that off)
     "data": [{"what": "the 24 cards' text", "changes": "never|when you change it|every run",
               "read": "at build|on refresh|each run", "from": "<where>", "file"?: "cards.json",
               "refresh"?: "refresh the advent cards"}],
     "systems": [{"name": "claude", "way_in": "connector|browser|chrome|web", "why": "…", "needed": "each run|at build and refresh"}],
     "needs": {"<field>": {"required": true, "example": "…"}},
     "steps": [{"title", "type": "read|check|dec|act|send", "what", "makes"?, "text"?, "tip"?, "tag"?, "key"?,
                "alts"?: [{"when", "then", "k", "ends"?}], "on"?: {"step", "alt"}, "continues"?: "all"}],
               (a decision whose options don't all stop needs, for each that carries on, "on" on the later steps
                that belong to it, or "continues": "all" on the decision when every option runs the same steps after)
     "stages"?: [{"key", "title", "tip"}]   (3 to 7, and a "stage" on each step: needed once a thing has more than
                7 steps, counting the Sum up added when its trigger keeps several items; the Sum up gets a stage of its own
                when the last is inside the loop)
     "paths"?: [{"label": "If: …", "out": ["done|stop|…", "<what you get>"], "res"?: {}, "taken"?: {},
                 "results"?: [{"k", "t"}]}],
     "examples": [{"title": "<2 to 4 words>", "path"?, "gets", "ok", "does"?}],
     "rules": [{"rule": "Only you see it", "field"?: "privacy", "value"?: "me only", "by": "you" | "usual",
                "step"?: "<the step's title it belongs to>", "from"?: "<the cases or notes it came from, with their days>"}],
     "naming": {"category", "category_name"?, "category_meaning"?, "short"},
     "skill"?: {"title", "plain", "description", "report"}, "summary"?: "…", "asks_first"?: false,
     "open": []}

An agent that does several things (on case news, each morning, at 16:30, …) is still ONE workflow, with one start
per thing: build.json then holds what they share at the top (agent, agent_id, systems, rules, data, and "naming":
the one workflow's {category, short}) and "things": [{design, trigger, needs, steps, paths?, examples, naming, …},
…], each read as the whole file with that thing's fields over the shared ones. The first thing whose trigger is an
"event" (else the first) is the main start; each other thing becomes a start of the same workflow (its trigger, its
steps marked with that start, its paths and examples), so the person sees one workflow, one page with a tab per
start, one Publish. Each thing still needs its own naming.short (its steps' keys are prefixed with it); a thing's naming and skill
add to the shared ones, so it needs only its short name. Short names are slugged for keys and file names.

A file the agent keeps up to date itself (a case tracker's case file: every open case, who owes what, what you
promised) is data with "keeps": true and "shared": true: Investigate writes its first state in data/, it is copied
once to the agent's shared work folder (never over a copy runs have already changed), and every thing of the agent
reads it at the start of a run and writes it back at the end ("{shared}" in any text becomes that folder).

Data read "at build" (it never changes, or only when you change it) is kept: its file, written by Investigate in
the agent's data/ folder, is copied to the workflow's work folder and the steps read it from there ("{work}" in any
text becomes that folder). Only "each run" data is read on every run (rule 34 for where it lives).

A workflow that only reads and shows is published at once (its first run is its try); one that sends, posts, saves
or updates stops after create, to be tried first. Prints one JSON object, or {"error": …}.
"""
import json
import os
import re
import shutil
import time
import types

import paths
import board_store
import new_workflow as N

TAGS = {"read": "Read", "check": "Check", "dec": "Decide", "act": "Draft", "send": "Send"}
WRITES = {"Send", "Post", "Update", "Save"}


def slug(t, n=24):
    return re.sub(r"[^a-z0-9]+", "-", str(t).lower()).strip("-")[:n].strip("-") or "step"


def words(t, n):
    w = str(t or "").split()
    return " ".join(w[:n]) + ("…" if len(w) > n else "")


def _sub(x, work, shared=""):
    """{work} in any text becomes the workflow's kept-data folder; {shared} the folder all the agent's things share."""
    if isinstance(x, str):
        # a kept file named in a step reads as "the kept `bills.json`": where it lives is the skill's Kept data
        # section's job, so the steps the board shows carry no folder path
        x = re.sub(r"\{(?:work|shared)\}/([\w.\-]+)", r"the kept `\1`", x)
        return x.replace("{work}", work).replace("{shared}", shared or work)
    if isinstance(x, list):
        return [_sub(v, work, shared) for v in x]
    if isinstance(x, dict):
        return {k: _sub(v, work, shared) for k, v in x.items()}
    return x


def shared_folder(B, agent_id):
    """The work folder every thing of one agent shares (its kept case file): named after the agent."""
    return "agent-" + slug(B.get("agent") or agent_id, 40)


def draft_of(B, stem, agent_id):
    """The draft new_workflow.py create reads (its docstring's shape), from build.json."""
    if B.get("open"):
        raise N.Stop("build.json still has open questions: " + "; ".join(str(q) for q in B["open"]))
    for k in ("design", "trigger", "needs", "steps", "examples", "naming"):
        if not B.get(k):
            raise N.Stop(f"build.json needs {k!r}")
    D, T, nm = B["design"], B["trigger"], B["naming"]
    if not (nm.get("category") and nm.get("short")):
        raise N.Stop("build.json's naming needs category and short")
    does = D.get("does") or ""

    steps, keys = [], set()
    for i, s in enumerate(B["steps"], 1):
        if not s.get("title"):
            raise N.Stop(f"step {i} needs a title")
        typ = s.get("type") or "check"
        k = s.get("key") or slug(" ".join(s["title"].split()[:3]), 20)   # whole words: work-out-what
        while k in keys:
            k += "2"
        keys.add(k)
        st = {"key": k, "type": typ, "tag": s.get("tag") or TAGS.get(typ, "Check"), "title": s["title"],
              "what": s.get("what") or s["title"], "tip": s.get("tip") or words(s.get("what") or s["title"], 13),
              "text": (lambda t: t if t.rstrip()[-1:] in ".?!" else t.rstrip() + ".")(s.get("text") or s.get("what") or s["title"])}
        if typ != "dec":
            st["makes"] = s.get("makes") or "its answer"
        for x in ("alts", "on", "combines", "sk", "continues", "stage", "mark"):   # mark "chg": changed in the plan, shown UPDATED
            if s.get(x):
                st[x] = s[x]
        steps.append(st)

    noun = T.get("noun") or "item"
    one = bool(T.get("one_item"))
    loops = []
    if not one:   # rule 33: several items a run, so the steps are a loop closed by a Sum up
        loops = [{"key": "each", "each": noun, "title": f"For each {noun}", "over": "trigger",
                  "steps": [s["key"] for s in steps]}]
        steps.append({"key": "sumup", "type": "act", "tag": "Combine", "title": f"Sum up the {N.plural(noun)}",
                      "what": f"What happened to each {noun}, listing any that stopped",
                      "tip": f"One line per {noun}: what it found.", "makes": "a summary", "combines": "each",
                      "text": f"Sum up what happened to each {noun}, in one line each, listing any that stopped."})

    stages = [{"key": x.get("key") or slug(x["title"], 20), "title": x["title"], "tip": x.get("tip") or x["title"],
               **({"makes": x["makes"]} if x.get("makes") else {})} for x in B.get("stages") or [] if x.get("title")]
    if stages:   # a step names its stage by key or title
        by = {**{x["title"].lower(): x["key"] for x in stages}, **{x["key"]: x["key"] for x in stages}}
        inloop = {k for lp in loops for k in lp["steps"]}
        for st in steps:
            if not st.get("combines"):
                st["stage"] = by.get(str(st.get("stage", "")).lower(), st.get("stage"))
        last = stages[-1]["key"]
        if loops and any(st.get("stage") == last and st["key"] in inloop for st in steps):
            # the Sum up runs once, after the loop: a stage is wholly inside a loop or outside it (rule 33)
            stages.append({"key": "sumup", "title": f"Sum up the {N.plural(noun)}", "tip": f"One line per {noun}."})
            last = "sumup"
        for st in steps:
            if st.get("combines"):
                st["stage"] = last
        for sg in stages:   # what a stage makes is what its last step makes, when the plan doesn't say (rule 23)
            if not sg.get("makes"):
                mk = [st["makes"] for st in steps if st.get("stage") == sg["key"] and st.get("makes")]
                if mk:
                    sg["makes"] = mk[-1]
    elif len(steps) > 7:
        raise N.Stop(f"{len(steps)} steps" + (" with the Sum up the loop adds" if loops else "")
                     + ': over 7, give "stages" (3 to 7: key, title, tip) and each step\'s "stage"')

    sims = []
    for p in B.get("paths") or [{"label": f"If: {words(T.get('takes') or noun, 6)}", "out": ["done", does]}]:
        sims.append({"label": p["label"], "res": p.get("res") or {s["key"]: s.get("makes", "") for s in steps},
                     "taken": p.get("taken") or {}, "out": p.get("out") or ["done", does],
                     **({"results": p["results"]} if p.get("results") else {})})
    results = {p["label"]: p.get("results") or [{"k": "stop" if (p["out"][0] == "stop") else "shown",
                                                  "t": p["out"][1] if len(p["out"]) > 1 else does}] for p in sims}
    exs = []
    for x in B["examples"]:
        path = x.get("path") or sims[0]["label"]
        p = next((q for q in sims if q["label"] == path), sims[0])
        exs.append({"title": x["title"], "path": p["label"], "gets": x["gets"], "ok": x["ok"],
                    "does": x.get("does") or [t for t in N.route_steps({"steps": steps}, p) if not t.endswith("?")][:3]})

    name = T.get("name") or noun.capitalize()
    tid = T.get("id") or slug(stem, 40)   # the workflow's own name: unique on the board, as a trigger id must be
    starts = T.get("starts_on") or [f"check {name[:1].lower() + name[1:]}"]
    tr = {"id": tid, "name": name, "summary": T.get("summary") or f"Keeps {T.get('takes')} from {T.get('reads')}.",
          "starts_on": starts, "in_run_all": T.get("in_run_all", True), "reads": T["reads"],
          "item_key": T["item_key"], "takes": T["takes"], "noun": noun, "when": T.get("when_text") or T.get("takes"),
          "get": T.get("get"), "keep": T.get("keep"),
          "steps": [{"key": "get", "title": T.get("get_title") or f"Read {words(T['reads'].split('·')[-1].strip(), 5)}",
                     "tip": words(T.get("get") or T["reads"], 13), "what": T.get("get") or T["reads"]},
                    {"key": "keep", "title": T.get("keep_title") or f"Keep {words(T['takes'], 4)}",
                     "tip": words(T["takes"], 13), "what": T.get("keep") or T["takes"]}]}
    if one:
        tr["one_item"] = True
    # rule 36: how soon it runs when something new arrives, so the watcher wakes it (the Definition's how soon line)
    soon = T.get("how_soon") or (f"as soon as it arrives · each new {noun} is picked up when it comes in, not at a set time"
                                 if T.get("kind") == "event" else "")
    if soon and soon.split("·")[0].strip().lower() != "at set times":
        tr["how_soon"] = soon
    for k in ("watch_filter", "watch"):
        if T.get(k):
            tr[k] = T[k]

    uses = [{"name": slug(x["name"], 40), "what": x.get("what") or x.get("why") or ""} for x in B.get("systems") or []
            if x.get("way_in") != "web"]
    if any(x.get("way_in") == "web" for x in B.get("systems") or []):
        uses.append({"name": "web", "what": "read public pages"})

    work, sh = f"`work`/{stem}", shared_folder(B, agent_id)
    stored = [dict(x, folder=sh if x.get("shared") else stem) for x in B.get("data") or []
              if x.get("file") and (x.get("keeps") or x.get("read") in ("at build", "on refresh"))]
    sk = B.get("skill") or {}
    fields = ", ".join(B["needs"])
    skill = {"title": sk.get("title") or B.get("agent") or nm["short"],
             "plain": sk.get("plain") or does,
             "description": sk.get("description") or (f"{does} Takes one {noun} as plain details ({fields}). Use when the "
                                                       f"user says \"{starts[0]}\"" + (f", or \"{stored[0]['refresh']}\" to refresh its kept data" if stored and stored[0].get("refresh") else "") + "."),
             "report": sk.get("report") or f"{does.rstrip('.')}, in plain words."}
    cat = nm["category"]
    draft = {"short": nm["short"], "name": f"{nm['short']}: {words(does, 8)}", "desc": does, "summary": B.get("summary") or does,
             "steps": steps, "simulated": sims, **({"loops": loops} if loops else {}), **({"stages": stages} if stages else {}),
             "draft": {"kind": "new", "request": f"Built from the agent idea \"{B.get('agent', '')}\"",
                       "from_agent": agent_id, "trigger": tr, "needs": B["needs"], "uses": uses, "skill": skill,
                       "examples": exs, "results": results, "rules": B.get("rules") or [], "stored": stored,
                       **({"asks_first": True} if B.get("asks_first") else {}),
                       "naming": {"category": cat, "short": nm["short"], **{k: nm[k] for k in ("category_name", "category_meaning", "category_new") if nm.get(k)},
                                  "skills": {"workflow": f"workflow-{cat}-{slug(nm['short'], 40)}"}}}}
    return _sub(draft, work, f"`work`/{sh}"), stored


def missing_connections(B):
    """The systems build.json reaches that have no connection- skill yet, as (connection name, system, way in)."""
    have = lambda n: any(os.path.isfile(os.path.join(d, "connection-" + n, "SKILL.md")) for d in (paths.SKILLS, N.SKILLS))
    return [(slug(x["name"], 40), x["name"], x.get("way_in")) for x in B.get("systems") or []
            if x.get("way_in") != "web" and not have(slug(x["name"], 40))]


def bundle_of(B, agent_id):
    """One workflow from every thing of an agent: the main thing's draft with the others as more starts.
    Returns (stem, draft, stored)."""
    parts = things_of(B)
    main = next((T for T in parts if (T.get("trigger") or {}).get("kind") == "event"), parts[0])
    parts = [main] + [T for T in parts if T is not main]
    nm = dict(B.get("naming") or {})
    cat = nm.get("category") or main["naming"]["category"]
    stem = slug(nm.get("short") or B.get("agent") or main["naming"]["short"], 28)   # a file name: never a space
    drafts, stored = [], []
    used = set((board_store.load_all().get("entries") or {}))   # trigger ids other workflows have
    for i, T in enumerate(parts):
        d, st = draft_of(T, slug(T["naming"]["short"], 40), agent_id)   # its trigger's id: the thing's own short name,
        tr0 = d["draft"]["trigger"]
        if tr0["id"] in used:                    # with this agent's name in front when another workflow has it
            tr0["id"] = slug(stem + "-" + tr0["id"], 40)
        used.add(tr0["id"])
        drafts.append((T, d))
        stored += [x for x in st if x["file"] not in {y["file"] for y in stored}]
    out = json.loads(json.dumps(drafts[0][1]))
    D, steps, loops, sims, exs, res, starts = out["draft"], [], [], [], [], {}, []
    stages = []
    labels = set()
    shorts = [d["draft"]["trigger"]["id"] for _, d in drafts]
    lead = shorts[0].split("-")[0] + "-"
    cut = len(lead) if all(x.startswith(lead) for x in shorts) else 0   # case-morning-list -> morning-list
    for i, (T, d) in enumerate(drafts):
        tr = d["draft"]["trigger"]
        pre = "" if i == 0 else shorts[i][cut:].split("-")[0] + "-"
        rk = lambda k: pre + k if k else k
        for st in d["steps"]:
            st = dict(st, key=rk(st["key"]), start=tr["id"])
            if st.get("on"):
                st["on"] = dict(st["on"], step=rk(st["on"]["step"]))
            if st.get("combines"):
                st["combines"] = rk(st["combines"])
            if st.get("stage"):
                st["stage"] = rk(st["stage"])
            steps.append(st)
        stages += [dict(sg, key=rk(sg["key"]), start=tr["id"]) for sg in d.get("stages") or []]
        for lp in d.get("loops") or []:
            loops.append(dict(lp, key=rk(lp["key"]), steps=[rk(k) for k in lp["steps"]], **({"in": rk(lp["in"])} if lp.get("in") else {})))
        rename = {}
        for p in d["simulated"]:
            lab = p["label"] if p["label"] not in labels else f"{p['label']} ({tr['name']})"
            labels.add(lab)
            rename[p["label"]] = lab
            sims.append(dict(p, label=lab, start=tr["id"], res={rk(k): v for k, v in p["res"].items()},
                             taken={rk(k): v for k, v in (p.get("taken") or {}).items()}))
        for x in d["draft"]["examples"][:2 if i else 4]:
            exs.append(dict(x, path=rename.get(x["path"], x["path"]), start=tr["id"]))
        for k, v in (d["draft"].get("results") or {}).items():
            res[rename.get(k, k)] = v
        if i:
            starts.append(dict(tr, when=(T["trigger"].get("when") if T["trigger"].get("kind") == "schedule" else None),
                               needs=d["draft"]["needs"], summary=d["draft"]["trigger"].get("summary") or T["design"].get("does")))
    uses = []
    for _, d in drafts:
        uses += [u for u in d["draft"]["uses"] if u["name"] not in {x["name"] for x in uses}]
    does = [T["design"].get("does", "").rstrip(".") for T, _ in drafts]
    title = (B.get("agent") or stem)[:32]
    out.update(steps=steps, simulated=sims, short=title, name=title, desc=B.get("summary") or does[0] + ".",
               summary=B.get("summary") or does[0] + ".")
    if loops:
        out["loops"] = loops
    out.pop("stages", None)
    if stages:
        out["stages"] = stages
    sk = B.get("skill") or {}
    phrases = [(T["trigger"].get("starts_on") or [d["draft"]["trigger"]["starts_on"][0]])[0] for T, d in drafts]
    D.update(starts=starts, examples=exs, results=res, uses=uses, stored=stored,
             rules=B.get("rules") or D.get("rules") or [],
             asks_first=any(T.get("asks_first") for T, _ in drafts) or None,
             skill={"title": sk.get("title") or B.get("agent") or stem,
                    "plain": sk.get("plain") or ". ".join(does) + ".",
                    "description": sk.get("description") or (f"{B.get('agent') or stem}: " + "; ".join(does) + ". Use when the user says "
                                                              + ", ".join(f'\"{p}\"' for p in phrases) + "."),
                    "report": sk.get("report") or D["skill"]["report"]},
             naming={"category": cat, "short": title, **{k: nm[k] for k in ("category_name", "category_meaning", "category_new") if nm.get(k)}, "skills": {"workflow": f"workflow-{cat}-{stem}"}})
    if not D["asks_first"]:
        D.pop("asks_first")
    return stem, out, stored


def things_of(B):
    """Each thing the agent does, as a whole build.json of its own (the shared fields, with the thing's over them)."""
    common = {k: v for k, v in B.items() if k not in ("things", "built")}
    if not B.get("things"):
        return [common]
    merge = ("naming", "skill")   # a thing's own short name over the shared category, not in place of it
    return [{**common, **T, **{k: {**common[k], **T[k]} for k in merge
                               if isinstance(common.get(k), dict) and isinstance(T.get(k), dict)}} for T in B["things"]]


def build(folder, draft_only=False, stem=None):
    """Builds every thing build.json holds, in one call. One thing: its result as before; several: {"things": [...]}."""
    folder = os.path.expanduser(folder.rstrip("/"))
    try:
        B = N.load(os.path.join(folder, "build.json"))
    except (OSError, ValueError) as e:
        raise N.Stop(f"can't read {folder}/build.json: {e}")
    try:
        agent = N.load(os.path.join(folder, "agent.json"))
    except (OSError, ValueError):
        agent = {}
    agent_id = B.get("agent_id") or agent.get("id") or os.path.basename(folder)
    miss = [] if draft_only else missing_connections(B)
    if miss:
        raise N.Stop("no connection- skill yet for: " + ", ".join(f"{s} (connection-{n}, way in: {w})" for n, s, w in miss)
                     + ". Write each from connection-template.md with that way in, then build again")
    parts = things_of(B)
    if len(parts) == 1:
        out, built = _build_one(folder, parts[0], agent_id, draft_only, stem)
        if built:
            B["built"] = built
            N.save_json(os.path.join(folder, "build.json"), B)
        return out
    shorts = [slug((T.get("naming") or {}).get("short") or "", 40) for T in parts]
    if not all(shorts) or len(set(shorts)) != len(shorts):
        raise N.Stop("each thing in build.json needs its own naming.short")
    for T in parts:   # check them all before building any, so a mistake doesn't leave half an agent
        draft_of(T, slug(T["naming"]["short"], 40), agent_id)
    stem2, draft, stored = bundle_of(B, agent_id)
    common = dict({k: v for k, v in B.items() if k not in ("things", "built")}, trigger=parts[0]["trigger"],
                  steps=[s for T in parts for s in T["steps"]])
    out, built = _build_one(folder, common, agent_id, draft_only, stem or stem2, pre=(draft, stored),
                            schedules=[(t["id"], t["when"]) for t in draft["draft"]["starts"] if t.get("when")])
    if built:
        B["built"] = built
        N.save_json(os.path.join(folder, "build.json"), B)
    return dict(out, starts=[draft["draft"]["trigger"]["id"]] + [t["id"] for t in draft["draft"]["starts"]])


def case_noun(folder):
    """The user's own word for a case tracker's cases (deep_dive.json "case" "noun": {"one", "many"}), which the board
    shows in place of "case" ("deal", "candidate"); None when the deep dive gave none (the board says "case")."""
    try:
        n = (N.load(os.path.join(folder, "deep_dive.json")).get("case") or {}).get("noun") or {}
    except (OSError, ValueError, AttributeError):
        return None
    one = str(n.get("one") or "").strip().lower() if isinstance(n, dict) else ""
    if not one or one == "case":
        return None
    return {"one": one, "many": str(n.get("many") or one + "s").strip().lower()}


def case_kinds(folder):
    """A case tracker's kinds of case, from its deep dive (deep_dive.json "map" and "case"): one entry per kind, with
    its spot rule, the cases it was learned from, its route step by step, its other ways, and the decisions and
    findings about it. The workflow's page draws a tab per kind from these, as the agent page did. [] for any
    other agent."""
    try:
        D = N.load(os.path.join(folder, "deep_dive.json"))
    except (OSError, ValueError):
        return []
    if not D.get("case"):
        return []
    routes = (D.get("map") or {}).get("routes") or []
    low = lambda t: str(t or "").strip().lower()
    keep = ("label", "short", "what", "where", "by", "tracker", "waits", "done_when", "asks", "template", "who")
    stp = lambda ss: [{k: s[k] for k in keep if s.get(k)} for s in ss or []]
    decs = (D.get("map") or {}).get("decisions") or []
    out = []
    first = routes[0] if routes and not routes[0].get("trigger") else None   # the first kind starts on the map's
    for r in routes:                                                          # own trigger (deep-dive.md)
        T = r.get("trigger") or ((D.get("map") or {}).get("trigger") if r is first else None)
        if not T or not T.get("label"):
            continue
        lab = T["label"]
        ways = [{"label": o.get("label", ""), "when": o.get("when", ""), "from": o.get("from", ""),
                 "rejoins": o.get("rejoins", ""), "ends": o.get("ends", ""), "steps": stp(o.get("steps"))}
                for o in routes if o is not r and not o.get("trigger")
                and (low(o.get("of")) == low(lab) or (r is first and not o.get("of")))]   # no "of": the first's
        labels = {s.get("label") for s in r.get("steps") or []} | {s.get("label") for w in ways for s in w["steps"]}
        out.append({"label": lab, "what": T.get("what", ""), "where": T.get("where", ""), "takes": r.get("takes", ""),
                    "handled_by": r.get("handled_by", ""), "ends": r.get("ends", ""), "spot": r.get("spot") or {},
                    "from_cases": r.get("from_cases") or r.get("seen_in") or [], "steps": stp(r.get("steps")), "ways": ways,
                    "decisions": [x for x in decs if x.get("at") in labels],
                    "assumed": [{k: x[k] for k in ("step", "tag", "text", "kind", "basis", "from") if x.get(k)}
                                for x in D.get("assumed") or [] if low(x.get("case_kind")) == low(lab)],
                    "found": [{k: x[k] for k in ("text", "source", "step") if x.get(k)}
                              for x in D.get("found") or [] if low(x.get("case_kind")) == low(lab)]})
    return out


def seed_trails(rows, kinds):
    """A case tracker's first cases (deep-dive.md "trail"): what was seen at each step becomes the case's trail, one
    line per step, so its page shows it on the steps instead of "Nothing recorded". Each line names a step of its
    kind's route; "where" becomes the line's detail, and its run is "memory" (no run to open). Returns what is wrong,
    or None: a case past its kind's first step with no trail, or a line on a step its kind doesn't have."""
    low = lambda t: str(t or "").strip().lower()
    steps = {low(k["label"]): [s.get("label") for s in k.get("steps") or []]
             + [s.get("label") for w in k.get("ways") or [] for s in w.get("steps") or []] for k in kinds}
    bad = []
    for c in rows:
        names = steps.get(low(c.get("kind")))
        if names is None:
            continue   # a kind the build doesn't know: nothing to check it against
        T = c.get("trail") if isinstance(c.get("trail"), list) else []
        if not T and (c.get("status") == "closed" or (names and low(c.get("step")) not in ("", low(names[0])))):
            bad.append(f"{c['key']} has no \"trail\" (what you saw at each step it has passed)")
            continue
        out = []
        for x in T:
            if not isinstance(x, dict) or not x.get("step") or not x.get("text"):
                continue
            step = next((n for n in names if low(n) == low(x["step"])), None)
            if step is None:
                bad.append(f"{c['key']}: its trail names \"{x['step']}\", which isn't a step of {c.get('kind')}")
                continue
            line = {"step": step, "at": x.get("at") or c.get("since") or "", "text": x["text"], "run": "memory"}
            if x.get("where"):
                line["details"] = [["Seen in", x["where"]]]
            out.append(line)
        if out:
            c["trail"] = sorted(out, key=lambda y: str(y["at"]))
    return "; ".join(bad) or None


def set_aside_earlier(stem, agent_id):
    """Build it again after a build that failed its checks (or after changing the design): the earlier build of this
    agent, still unpublished, is set aside in history/deleted/ (its skill folder and board file) and built afresh,
    rather than refused because its folder exists, which left the board on the earlier build and the new design as a
    stale draft beside it. Anything else already under that name is refused, before any draft is written."""
    skill = "workflow-new-" + stem
    folder = os.path.join(N.SKILLS, skill)
    w = next((x for x in board_store.load_all()["workflows"] if x.get("id") == stem), None)
    if not w and not os.path.exists(folder):
        return None
    if not w or w.get("category") != "new" or w.get("from_agent") != agent_id or (w.get("match") or {}).get("skill") != skill:
        raise N.Stop(f"{skill} is already on the board and isn't an unpublished build of this agent idea: "
                     "discard it or pick another name first")
    files = board_store.user_files()
    if not board_store.layered() or skill not in files:
        raise N.Stop(f"{skill} is already built (unpublished): discard it first, then build again")
    dest = os.path.join(paths.HISTORY, "deleted", time.strftime("%Y%m%d-%H%M%S") + "-rebuild-" + skill)
    os.makedirs(dest)
    if os.path.exists(folder):
        shutil.move(folder, os.path.join(dest, "skill"))
    shutil.move(files[skill], os.path.join(dest, "board.json"))
    return dest


def _build_one(folder, B, agent_id, draft_only=False, stem=None, pre=None, schedules=()):
    """One workflow from one thing's build.json, or from a bundled draft (pre): (its result, its "built" once
    published, else None)."""
    stem = slug(stem or B["naming"]["short"], 40)
    draft, stored = pre or draft_of(B, stem, agent_id)
    kinds = case_kinds(folder)   # a case tracker: its page shows a page per kind of case
    if kinds:
        draft["draft"]["case_kinds"] = kinds
        noun = case_noun(folder)
        if noun:
            draft["draft"]["case_noun"] = noun
    earlier = None if draft_only else set_aside_earlier(stem, agent_id)
    os.makedirs(paths.DRAFTS, exist_ok=True)
    dpath = os.path.join(paths.DRAFTS, stem + ".json")
    N.save_json(dpath, draft)
    if draft_only:
        N.build()
        return {"draft": paths.rel(dpath), "page": f"workflow-viewer.html?w=draft-{stem}"}, None

    # the data kept at build: Investigate wrote each file in the agent's data/ folder
    for x in stored:
        src, dest = os.path.join(folder, "data", x["file"]), os.path.join(paths.WORK, x["folder"])
        if not os.path.isfile(src):
            raise N.Stop(f"build.json keeps {x['file']!r} ({x['what']}), but {src} isn't there: read it into that file first")
        if x.get("keeps") and x["file"].endswith(".json"):   # runs update it through case_file.py, case by case
            try:
                kept = json.load(open(src))
            except ValueError:
                raise N.Stop(f"{src} isn't valid JSON")
            rows = kept.get("cases") if isinstance(kept, dict) else None
            if not isinstance(rows, list) or not all(isinstance(c, dict) and str(c.get("key") or "").strip() for c in rows):
                raise N.Stop(f"{x['file']} is kept up to date by the runs, so its first state needs every entry in a "
                             f"\"cases\" list, each with its own \"key\" (e.g. the bill's sender and date): fix {src}")
            if len({c["key"] for c in rows}) != len(rows):
                raise N.Stop(f"{x['file']}: two entries share a \"key\"; each needs its own")
            wrong = seed_trails(rows, case_kinds(folder))
            if wrong:
                raise N.Stop(f"{x['file']}: {wrong}. Add each case's trail from what you read (deep-dive.md), in {src}")
        os.makedirs(dest, exist_ok=True)
        if x.get("keeps") and os.path.isfile(os.path.join(dest, x["file"])):
            continue   # runs keep it up to date: a rebuild never puts the first state back over it
        if x.get("keeps") and x["file"].endswith(".json"):
            N.save_json(os.path.join(dest, x["file"]), kept)   # with each case's trail seeded
            continue
        shutil.copyfile(src, os.path.join(dest, x["file"]))

    # the inner steps (checkpoint, save, schedule) each rebuilt the board too: they leave it to the one build at the end
    os.environ["DELEGATE_BUILD_LATER"] = "1"
    made = N.cmd_create(stem)
    out = {"created": made["created"], "workflow": stem, "kept": [x["file"] for x in stored], "page": made["page"]}
    if earlier:
        out["set_aside"] = paths.rel(earlier)   # the earlier, unpublished build of this agent
    if made.get("build") != "clean":
        return dict(out, errors=made.get("errors"), next="fix the build errors, then publish workflow " + stem), None
    writes = [s["title"] for s in draft["steps"] if s.get("type") == "send" or s.get("tag") in WRITES]
    if writes and not B.get("publish_without_try"):   # it changes something: try it once before it's published
        return dict(out, next="Try it first, as it changes things (" + "; ".join(writes) + "): "
                    + draft["draft"]["trigger"]["starts_on"][0]), None
    nm = draft["draft"]["naming"]
    pub = N.cmd_publish(types.SimpleNamespace(workflow=stem, category=None, category_name=None, category_meaning=None,
                                              short=None, skill=None, message=f"New agent, built from the agent idea \"{B.get('agent', '')}\""))
    out.update(published=pub["published"], version=pub["version"], page=pub["page"],
               saved_connections=pub.get("saved_connections", []))
    when = B["trigger"].get("when") if B["trigger"].get("kind") == "schedule" else None
    for tid, w in ([(stem, when)] if when else []) + list(schedules):
        code, so, se = N.run(os.path.join(N.HERE, "schedules.py"), "set", tid, w)
        try:
            out.setdefault("schedules", []).append(json.loads(so))
        except ValueError:
            out.setdefault("schedules", []).append({"error": (se or so).strip()[-300:]})
    os.environ.pop("DELEGATE_BUILD_LATER", None)
    N.build()
    return out, {"workflow": stem, "skill": pub["published"], "version": pub["version"]}
