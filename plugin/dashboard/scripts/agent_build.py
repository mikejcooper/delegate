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
                 "get_title"?, "keep_title"?, "starts_on"?: ["<phrase>"]},
     "data": [{"what": "the 24 cards' text", "changes": "never|when you change it|every run",
               "read": "at build|on refresh|each run", "from": "<where>", "file"?: "cards.json",
               "refresh"?: "refresh the advent cards"}],
     "systems": [{"name": "claude", "way_in": "connector|browser|chrome|web", "why": "…", "needed": "each run|at build and refresh"}],
     "needs": {"<field>": {"required": true, "example": "…"}},
     "steps": [{"title", "type": "read|check|dec|act|send", "what", "makes"?, "text"?, "tip"?, "tag"?, "key"?,
                "alts"?: [{"when", "then", "k", "ends"?}], "on"?: {"step", "alt"}}],
     "paths"?: [{"label": "If: …", "out": ["done|stop|…", "<what you get>"], "res"?: {}, "taken"?: {},
                 "results"?: [{"k", "t"}]}],
     "examples": [{"title": "<2 to 4 words>", "path"?, "gets", "ok", "does"?}],
     "rules": [{"rule": "Only you see it", "field"?: "privacy", "value"?: "me only", "by": "you"}],
     "naming": {"category", "category_name"?, "category_meaning"?, "short"},
     "skill"?: {"title", "plain", "description", "report"}, "summary"?: "…", "asks_first"?: false,
     "open": []}

An agent that does several things (a different start, or a different thing handed back) is one workflow per thing,
all built in this one call: build.json then holds what they share at the top (agent, agent_id, systems, rules, …)
and "things": [{design, trigger, needs, steps, paths?, examples, data?, naming, …}, …], each read as the whole
file with that thing's fields over the shared ones. Each thing needs its own naming.short. "built" becomes a list.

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
import types

import paths
import new_workflow as N

TAGS = {"read": "Read", "check": "Check", "dec": "Decide", "act": "Draft", "send": "Send"}
WRITES = {"Send", "Post", "Update", "Save"}


def slug(t, n=24):
    return re.sub(r"[^a-z0-9]+", "-", str(t).lower()).strip("-")[:n].strip("-") or "step"


def words(t, n):
    w = str(t or "").split()
    return " ".join(w[:n]) + ("…" if len(w) > n else "")


def _sub(x, work):
    """{work} in any text becomes the workflow's kept-data folder."""
    if isinstance(x, str):
        return x.replace("{work}", work)
    if isinstance(x, list):
        return [_sub(v, work) for v in x]
    if isinstance(x, dict):
        return {k: _sub(v, work) for k, v in x.items()}
    return x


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
        for x in ("alts", "on", "combines", "sk"):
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
    tid = T.get("id") or stem   # the workflow's own name: unique on the board, as a trigger id must be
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

    uses = [{"name": x["name"], "what": x.get("what") or x.get("why") or ""} for x in B.get("systems") or []
            if x.get("way_in") != "web"]
    if any(x.get("way_in") == "web" for x in B.get("systems") or []):
        uses.append({"name": "web", "what": "read public pages"})

    work = f"`work`/{stem}"
    stored = [dict(x, folder=stem) for x in B.get("data") or [] if x.get("read") in ("at build", "on refresh") and x.get("file")]
    sk = B.get("skill") or {}
    fields = ", ".join(B["needs"])
    skill = {"title": sk.get("title") or B.get("agent") or nm["short"],
             "plain": sk.get("plain") or does,
             "description": sk.get("description") or (f"{does} Takes one {noun} as plain details ({fields}). Use when the "
                                                       f"user says \"{starts[0]}\"" + (f", or \"{stored[0]['refresh']}\" to refresh its kept data" if stored and stored[0].get("refresh") else "") + "."),
             "report": sk.get("report") or f"{does.rstrip('.')}, in plain words."}
    cat = nm["category"]
    draft = {"short": stem, "name": f"{stem}: {words(does, 8)}", "desc": does, "summary": B.get("summary") or does,
             "steps": steps, "simulated": sims, **({"loops": loops} if loops else {}),
             "draft": {"kind": "new", "request": f"Built from the agent idea \"{B.get('agent', '')}\"",
                       "from_agent": agent_id, "trigger": tr, "needs": B["needs"], "uses": uses, "skill": skill,
                       "examples": exs, "results": results, "rules": B.get("rules") or [], "stored": stored,
                       **({"asks_first": True} if B.get("asks_first") else {}),
                       "naming": {"category": cat, "short": nm["short"], **{k: nm[k] for k in ("category_name", "category_meaning", "category_new") if nm.get(k)},
                                  "skills": {"workflow": f"workflow-{cat}-{nm['short']}"}}}}
    return _sub(draft, work), stored


def things_of(B):
    """Each thing the agent does, as a whole build.json of its own (the shared fields, with the thing's over them)."""
    common = {k: v for k, v in B.items() if k not in ("things", "built")}
    return [dict(common, **T) for T in B["things"]] if B.get("things") else [common]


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
    parts = things_of(B)
    if len(parts) == 1:
        out, built = _build_one(folder, parts[0], agent_id, draft_only, stem)
        if built:
            B["built"] = built
            N.save_json(os.path.join(folder, "build.json"), B)
        return out
    shorts = [(T.get("naming") or {}).get("short") for T in parts]
    if not all(shorts) or len(set(shorts)) != len(shorts):
        raise N.Stop("each thing in build.json needs its own naming.short")
    for T in parts:   # check them all before building any, so a mistake doesn't leave half an agent
        draft_of(T, T["naming"]["short"], agent_id)
    outs, built = [], []
    for T in parts:
        out, b = _build_one(folder, T, agent_id, draft_only, None)
        outs.append(out)
        if b:
            built.append(b)
    if built:
        B["built"] = built
        N.save_json(os.path.join(folder, "build.json"), B)
    return {"things": outs}


def _build_one(folder, B, agent_id, draft_only=False, stem=None):
    """One workflow from one thing's build.json: (its result, its "built" once published, else None)."""
    stem = stem or B["naming"]["short"]
    draft, stored = draft_of(B, stem, agent_id)
    os.makedirs(paths.DRAFTS, exist_ok=True)
    dpath = os.path.join(paths.DRAFTS, stem + ".json")
    N.save_json(dpath, draft)
    if draft_only:
        N.build()
        return {"draft": paths.rel(dpath), "page": f"workflow-viewer.html?w=draft-{stem}"}, None

    # the data kept at build: Investigate wrote each file in the agent's data/ folder
    dest = os.path.join(paths.WORK, stem)
    for x in stored:
        src = os.path.join(folder, "data", x["file"])
        if not os.path.isfile(src):
            raise N.Stop(f"build.json keeps {x['file']!r} ({x['what']}), but {src} isn't there: read it into that file first")
        os.makedirs(dest, exist_ok=True)
        shutil.copyfile(src, os.path.join(dest, x["file"]))

    # the inner steps (checkpoint, save, schedule) each rebuilt the board too: they leave it to the one build at the end
    os.environ["DELEGATE_BUILD_LATER"] = "1"
    made = N.cmd_create(stem)
    out = {"created": made["created"], "workflow": stem, "kept": [x["file"] for x in stored], "page": made["page"]}
    if made.get("build") != "clean":
        return dict(out, errors=made.get("errors"), next="fix the build errors, then publish workflow " + stem), None
    writes = [s["title"] for s in draft["steps"] if s.get("type") == "send" or s.get("tag") in WRITES]
    if writes and not B.get("publish_without_try"):   # it changes something: try it once before it's published
        return dict(out, next="Try it first (it " + ", ".join(w[:1].lower() + w[1:] for w in writes) + "): "
                    + draft["draft"]["trigger"]["starts_on"][0]), None
    nm = draft["draft"]["naming"]
    pub = N.cmd_publish(types.SimpleNamespace(workflow=stem, category=None, category_name=None, category_meaning=None,
                                              short=None, skill=None, message=f"New workflow, built from the agent idea \"{B.get('agent', '')}\""))
    out.update(published=pub["published"], version=pub["version"], page=pub["page"],
               saved_connections=pub.get("saved_connections", []))
    when = B["trigger"].get("when") if B["trigger"].get("kind") == "schedule" else None
    if when:
        code, so, se = N.run(os.path.join(N.HERE, "schedules.py"), "set", stem, when)
        try:
            out["schedule"] = json.loads(so)
        except ValueError:
            out["schedule"] = {"error": (se or so).strip()[-300:]}
    os.environ.pop("DELEGATE_BUILD_LATER", None)
    N.build()
    return out, {"workflow": stem, "skill": pub["published"], "version": pub["version"]}
