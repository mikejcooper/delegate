#!/usr/bin/env python3
"""The words on a workflow's GOES IN and COMES OUT cards, written by one fixed prompt (prompts/cards.md) so every
workflow reads the same way (core-architect rule 31).

    cards.py write <skill or workflow id> [...]    write them, only where the start or endings changed ("--force": all)
    cards.py write --all                           every workflow whose card is missing or out of date
    cards.py status                                which are missing or out of date (no model call)

The model fills in a few blanks; the page builds the sentence and adds when it starts, from the live schedule or
watcher, so the words never go stale when a setting changes. Code checks every answer (word limits, banned words, each
ending in exactly one group) and asks again up to twice with what was wrong. Still wrong, or no claude command: nothing
is saved and the page falls back to a plain standard sentence. A card costs about a fifth of a cent (Haiku), added to
costs.jsonl as editing.

Kept in the board's page lines, so writing one never makes a draft:
    "cards": {"workflow:<id>": {"<start id, or - with none>": {
        "title", "item", "arrives", "place", "with",       the start's blanks
        "ends": [{"result", "when", "paths": [<path labels>]}],   its endings, grouped
        "of": {"start": <fingerprint>, "ends": <fingerprint>}}}}  the facts each part was written from
A part whose facts have changed since is left off the page by the build (fresh()), never shown wrong.
What each step says when it is opened is written and kept with them ("~steps", step_text.py).
"""
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import board_store  # noqa: E402
import entries  # noqa: E402
import paths  # noqa: E402

PROMPT = os.path.join(paths.CODE, "prompts", "cards.md")
MODEL, TRIES, NONE = "haiku", 3, "-"
START = ("title", "item", "arrives", "place", "with")
_S = {"type": "string"}


def _obj(**props):
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


SCHEMA = _obj(start=_obj(title=_S, item=_S, arrives={"type": "string", "enum": ["arrives in", "appears on", "is posted in", ""]},
                         place=_S, **{"with": _S}),
              ends={"type": "array", "items": _obj(result=_S, when=_S, endings={"type": "array", "items": {"type": "integer"}})})
BANNED = re.compile(r"\b(trigger|dispatcher|workflow id|runs?|path|ts|gist|item key|egress|residual|collector|zero-day|"
                    r"dms?|self-dm|urls?|json|api|schedule[ds]?|thin)\b", re.I)
TIMING = re.compile(r"\b((every|each) (hour|day|weekday|morning|evening|week|month|mon|tues|wednes|thurs|fri|satur|sun)\w*|"
                    r"daily|weekly|\d{1,2}:\d\d)\b", re.I)


# ---------------------------------------------------------------- the facts
def skill_of(w):
    return w.get("skill") or (w.get("match") or {}).get("skill") or ""


def starts_of(w):
    s = w.get("starts") or []
    return list(s) if len(s) > 1 else (w.get("entries") or [])[:1] or [NONE]


def facts(defs, w, start):
    """What the prompt is given about one start: {"workflow", "source", "endings"}, and the endings' labels."""
    many, main = len(w.get("starts") or []) > 1, start == starts_of(w)[0]
    defn = entries.definition(skill_of(w)) or {}
    if start == NONE:
        source = "none: the user hands it the item"
        gives = {k: {"required": r, "example": x} for k, (r, x) in entries.needs(defn).items()}
        src = {"source": source, "the user gives": gives}
    else:
        e = (defs.get("entries") or {}).get(start) or {}
        src = {"source": {"name": e.get("name"), "about": e.get("desc"),
                          "one item is called": e.get("noun"),
                          "steps": [s.get("what") or s.get("title") for s in e.get("steps") or []],
                          **({"reads": defn.get("reads"), "keeps": defn.get("takes")} if main else {})}}
    res = (defs.get("results") or {}).get("workflow:" + str(w.get("id"))) or {}
    sims = [p for p in w.get("simulated") or [] if len(p.get("out") or []) > 1 and p["out"][1]
            and (not many or p.get("start") == start)]
    ends = [{"number": i, "result": p["out"][1], "when": re.sub(r"^If:\s*", "", str(p.get("label") or "")),
             "what is true at the end": [x.get("t") for x in p.get("results") or res.get(p.get("label")) or []]}
            for i, p in enumerate(sims, 1)]
    about = (defs.get("summaries") or {}).get("workflow:" + str(w.get("id"))) or w.get("summary") or w.get("desc") or ""
    return {"workflow": about, **src, "endings": ends}, [p.get("label") for p in sims]


def _hash(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def prints(f):
    return {"start": _hash({k: v for k, v in f.items() if k not in ("workflow", "endings")}), "ends": _hash(f["endings"])}


def fresh(defs, w):
    """{start: card} with every part that is still true, for the page; and whether any part is missing or old."""
    have, out, old = (defs.get("cards") or {}).get("workflow:" + str(w.get("id"))) or {}, {}, False
    for s in starts_of(w):
        c, now = have.get(s) or {}, prints(facts(defs, w, s)[0])
        of, keep = c.get("of") or {}, {}
        if of.get("start") == now["start"]:
            keep.update({k: c.get(k, "") for k in START})
        if of.get("ends") == now["ends"]:
            keep["ends"] = c.get("ends") or []
        old = old or of != now
        if keep:
            out[s] = keep
    return out, old


# ---------------------------------------------------------------- checking an answer
def problems(f, a):
    s, errs = a["start"], []

    def field(k, v, lo, hi, timed=False):
        n = len(v.split())
        if not lo <= n <= hi:
            errs.append(f'{k} is {n} words, must be {lo} to {hi}: "{v}"')
        for rx, why in ((BANNED, "never use"),) + (((TIMING, "never say when it runs:"),) if timed else ()):
            m = rx.search(v)
            if m:
                errs.append(f'{k}: {why} "{m.group(0)}"')
        if v.rstrip().endswith("."):
            errs.append(f"{k} ends with a full stop")

    field("title", s["title"], 2, 5, True)
    field("with", s["with"], 1, 14, True)
    if re.match(r"(starts?|when|with)\b", s["with"], re.I):
        errs.append("with must be the things only, not a sentence")
    if re.search(r"\bdate\b", s["with"], re.I) or re.match(r"(today|this \w+day)\b", s["with"], re.I):
        errs.append("with must say what it works through, not a date")
    trio = [s["item"], s["arrives"], s["place"]]
    if isinstance(f["source"], str) and any(trio):
        errs.append("there is no source: item, arrives and place must be empty")
    elif any(trio):
        if not all(trio):
            errs.append("item, arrives and place go together: all three, or none")
        field("item", s["item"], 2, 8, True)
        field("place", s["place"], 1, 4)
        for p in re.split(r"\s+(?:or|and)\s+", s["place"]):
            if p.strip() and re.search(r"\b" + re.escape(p.strip()) + r"\b", s["item"], re.I):
                errs.append(f'item names the place ("{p.strip()}"): say it only in place')
        if " or " in s["place"] and re.search(r"\bemail\b", s["item"], re.I) and " or " not in s["item"]:
            errs.append('it arrives in two places, so item must cover both ("an email or post about ...")')
        if not re.match(r"an? ", s["item"], re.I):
            errs.append('item must start "a" or "an"')
    if len(a["ends"]) > 4:
        errs.append(f"{len(a['ends'])} groups of endings, must be 4 at most")
    for g in a["ends"]:
        field("result", g["result"], 1, 10)
        field("when", g["when"], 1, 8, True)
    if len({g["result"].strip().lower() for g in a["ends"]}) < len(a["ends"]):
        errs.append("two groups have the same result: join them, with the reason they share")
    if sorted(n for g in a["ends"] for n in g["endings"]) != [e["number"] for e in f["endings"]]:
        errs.append("every ending number must be in exactly one group")
    return errs


# ---------------------------------------------------------------- asking
def claude_bin():
    import watch
    return watch.claude_bin()


def ask(message, prompt=PROMPT, schema=SCHEMA):
    """One headless answer: (the filled blanks or None, cost, why not)."""
    exe = claude_bin()
    if not exe:
        return None, 0, "the claude command isn't installed"
    with open(prompt, encoding="utf-8") as fh:
        system = fh.read()
    # low: filling in blanks, checked and asked again when wrong. Left to itself it thought for a minute over 8 steps
    cmd = [exe, "-p", "--model", MODEL, "--effort", "low", "--output-format", "json", "--json-schema", json.dumps(schema),
           "--system-prompt", system, "--tools", "", "--setting-sources", "", "--strict-mcp-config",
           "--no-session-persistence", "--disable-slash-commands", "--", message]
    try:   # nothing of this project is needed or loaded: it runs in the temp folder with no tools
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                           cwd=tempfile.gettempdir())
        j = json.loads(r.stdout)
    except subprocess.TimeoutExpired:
        return None, 0, "it took over 2 minutes"
    except (OSError, ValueError):
        return None, 0, "no answer from the claude command"
    return j.get("structured_output"), j.get("total_cost_usd") or 0, "" if j.get("structured_output") else str(j.get("result"))[:160]


def low(s):
    """A phrase that goes inside a sentence: its first letter small, unless the word is a name ("BBC", "iPhone")."""
    s = s.strip()
    return s[:1].lower() + s[1:] if re.match(r"(An?|The|Any|All|Each|Every|No|Emails?|Messages?|Articles?|Posts?|Links?|Listing|Last|Your|Top|Open|Current|"
                                        r"Company|Business|Customer|Support|Contractor|New|You|When|Item|Alert|Account|Deadline|Bid|Something|Property)\b", s) else s


def up(s):
    s = s.strip()
    return s[:1].upper() + s[1:]


def fill(defs, w, start):
    """One start's card: (card or None, cost, why not)."""
    f, labels = facts(defs, w, start)
    msg, spent, errs = "Facts:\n" + json.dumps(f, ensure_ascii=False, indent=1), 0, []
    for _ in range(TRIES):
        a, usd, why = ask(msg)
        spent += usd
        if a is None:
            errs = [why]
            if not usd:
                break
            continue
        errs = problems(f, a)
        if not errs:
            s = a["start"]
            return {"title": up(s["title"]), "item": low(s["item"]), "arrives": s["arrives"], "place": s["place"].strip(),
                    "with": low(s["with"]),
                    "ends": [{"result": up(g["result"]), "when": low(re.sub(r"^when\s+", "", g["when"], flags=re.I)), "paths": [labels[n - 1] for n in g["endings"]]}
                             for g in a["ends"]], "of": prints(f)}, spent, ""
        msg += "\n\nYour last answer:\n" + json.dumps(a, ensure_ascii=False) + "\nFix these and answer again:\n- " + "\n- ".join(errs)
    return None, spent, "; ".join(errs)


def spend(skills, usd):
    if not usd or not paths.HISTORY:
        return
    now = dt.datetime.now(dt.timezone.utc)
    row = {"t": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "day": dt.date.today().isoformat(), "session": "cards",
           "turn": now.strftime("cards-%Y%m%dT%H%M%S%f"), "kind": "edit", "skills": ["core-architect"], "workflows": skills,
           "runs": [], "what": "Card text", "tokens": {}, "usd": round(usd, 4)}
    try:
        with open(os.path.join(paths.HISTORY, "costs.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def write(names=None, force=False):
    """Write the cards of these workflows (None: every one). Never raises for a model that didn't answer."""
    defs = board_store.load_all()
    ws = [w for w in defs["workflows"] if skill_of(w).startswith("workflow-") and w.get("steps")]
    if names is not None:
        lost = [n for n in names if not any(n in (w["id"], skill_of(w)) for w in ws)]
        if lost:
            return {"error": "no workflow on the board called " + ", ".join(lost)}
        ws = [w for w in ws if w["id"] in names or skill_of(w) in names]
    have = defs.get("cards") or {}
    jobs = [(w, s) for w in ws for s in starts_of(w)
            if force or ((have.get("workflow:" + w["id"]) or {}).get(s) or {}).get("of") != prints(facts(defs, w, s)[0])]
    import step_text
    told = []   # a workflow's steps, a few at a time: only those that changed
    for w in ws:
        todo = step_text.all_steps(w) if force else step_text.stale(defs, w)
        told += [(w, todo[i:i + step_text.BATCH]) for i in range(0, len(todo), step_text.BATCH)]
    if not jobs and not told:
        return {"written": [], "note": "every card is up to date"}
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        words = ex.map(lambda j: step_text.fill(*j), told)
        got = list(ex.map(lambda j: fill(defs, *j), jobs))
        words = list(words)
    now = board_store.load_all()   # read again: another edit may have landed while the model wrote
    done, failed = [], {}
    for (w, s), (card, _usd, why) in zip(jobs, got):
        if card:
            was = ((have.get("workflow:" + w["id"]) or {}).get(s) or {}) if not force else {}
            of = was.get("of") or {}
            if of.get("start") == card["of"]["start"]:   # only its endings changed: the start keeps its words
                card.update({k: was[k] for k in START if k in was})
            elif of.get("ends") == card["of"]["ends"]:
                card["ends"] = was.get("ends") or card["ends"]
            now.setdefault("cards", {}).setdefault("workflow:" + w["id"], {})[s] = card
            done.append(w["id"] + ("" if s in (NONE, w["id"]) else " · " + s))
        else:
            failed[w["id"] + " · " + s] = why
    for (w, steps), (new, _usd, why) in zip(told, words):
        if new:
            kept = now.setdefault("cards", {}).setdefault("workflow:" + w["id"], {}).setdefault(step_text.KEY, {})
            kept.update(new)
            for k in [k for k in kept if k not in {s["key"] for s in step_text.all_steps(w)}]:   # a step that is gone
                del kept[k]
            done.append(f"{w['id']} · what {len(new)} step{'s' * (len(new) > 1)} say{'s' * (len(new) == 1)}")
        for s in steps:
            if s["key"] not in new:
                failed[f"{w['id']} · step {s['key']}"] = why
    if done:
        board_store.save_all(now)
    usd = sum(g[1] for g in got + words)
    spend(sorted({skill_of(w) for w, _ in jobs + told}), usd)
    return {"written": done, **({"failed": failed} if failed else {}), "usd": round(usd, 4)}


def main(argv):
    if argv[:1] == ["status"]:
        import step_text
        defs = board_store.load_all()
        out = {"to_write": [w["id"] for w in defs["workflows"] if skill_of(w).startswith("workflow-") and (fresh(defs, w)[1] or step_text.stale(defs, w))]}
    elif argv[:1] == ["write"] and len(argv) > 1:
        names = [a for a in argv[1:] if not a.startswith("--")]
        if not names and "--all" not in argv:
            out = {"error": "say which workflow, or --all"}
        else:
            out = write(None if "--all" in argv else names, "--force" in argv)
    else:
        print(__doc__)
        return 2
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 1 if out.get("error") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
