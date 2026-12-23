"""What a step says when it is opened, written by one fixed prompt (prompts/steps.md) so every workflow reads the same
way (core-architect rule 31): one plain sentence, then either its possible answers or up to three short points. The
page draws the bullets and the bold, so the words hold no markup.

cards.py writes these with a workflow's start and end cards ("cards.py write <skill>") and asks again when code finds
something wrong with an answer. Only the steps whose facts changed are asked about. Kept in the workflow's page lines,
under "cards": {"workflow:<id>": {"~steps": {"<step key>": {"says", "points": [[label, text]], "answers": [[if, then]],
"of": <fingerprint of the facts>}}}}, a case kind's step under "kind:<kind>/<step>" (its facts come from the skill's
kinds/ files), so writing one never makes a draft. A step with no words, or old ones, shows its
own "what" and its answers as they are.
"""
import json
import os
import re

import cards
import paths

KEY, BATCH = "~steps", 8
PROMPT = os.path.join(paths.CODE, "prompts", "steps.md")
_S = {"type": "string"}
SCHEMA = cards._obj(steps={"type": "array", "items": cards._obj(
    number={"type": "integer"}, says=_S,
    points={"type": "array", "items": cards._obj(label=_S, text=_S)},
    answers={"type": "array", "items": cards._obj(**{"if": _S, "then": _S})})})
CODE = re.compile(r"`|<[^>]*>|\w_\w|\b[\w-]+\.(json|jsonl|py|js|md|html|csv|txt|sh)\b|\*\*|~/|\w/\w+/")
BANNED = re.compile(r"\b(triggers?|dispatcher|runs?|paths?|parses?|payload|api|json|urls?|dms?|self-dm|the user|gist|item key|"
                    r"egress|residuals?|collectors?|metadata|regex|the system|the workflow|work (?:stops|carries|waits|continues|ends))\b", re.I)


def answers_of(w, s):
    """[(if, then)] of a step, each with the titles of the steps only that answer leads to."""
    out = []
    for j, a in enumerate(s.get("alts") or []):
        then = [b.get("title", "") for b in w.get("steps") or [] if (b.get("on") or {}).get("step") == s.get("key")
                and j in (b["on"]["alt"] if isinstance(b["on"].get("alt"), list) else [b["on"].get("alt")])]
        end = a.get("then", "") + (" (the work ends here)" if a.get("ends") or a.get("k") == "stop" else
                                   " (it waits for the person)" if a.get("k") == "ask" else "")
        out.append((a.get("when", ""), "; then ".join([x for x in then if x] + [end])))
    return out


def kind_steps(w):
    """The steps of a case workflow's kinds, each as {"key", "title", "facts"}, read from its skill's files."""
    import path_model
    import skill_kinds
    folder = skill_kinds.skill_dir(cards.skill_of(w))
    if not os.path.isdir(os.path.join(folder, "kinds")):
        return []
    know, out = skill_kinds.knowledge(folder=folder), []

    def add(k, st):
        lab, who = st.get("label", ""), path_model.face(st.get("by"))
        rules = [a["text"] for a in k.get("assumed") or [] if a.get("step") == lab and a.get("text")]
        rules += [e.get("title", "") for e in know or [] if any(
            x.get("kind") == k.get("label") and x.get("step") == lab for x in e.get("applies") or [])]
        choice = " ".join(d.get("text") or d.get("question") or "" for d in k.get("decisions") or [] if d.get("at") == lab).strip()
        parts = [re.match(r"^([^:]{2,60}):\s+(.+)$", x) for x in re.split(r"(?<=\.)\s+", choice) if x]
        f = {"part of": f"{k.get('label')} cases", "title": lab, "hint": re.sub(r"\*\*|__", "", st.get("short") or ""),
             "who does it": {"ag": "Claude", "you": "you"}.get(who["k"], who["name"]), "does": st.get("what") or "",
             "only when": st.get("when") or "", "where": st.get("where") or "", "Claude's part": st.get("tracker") or "",
             "needs your yes": {"always": "every time, once it is drafted and before anything goes out", "if_new": "only when the case is new to it; otherwise it goes ahead"}.get(st.get("asks"), ""),
             "how long": st.get("waits") or "", "rules it keeps": rules, "done when": st.get("done_when") or ""}
        if len(parts) > 1 and all(parts):
            f["answers"] = [{"if": m.group(1), "then": m.group(2)} for m in parts]
        elif choice:
            f["decides"] = choice
        out.append({"key": f"kind:{k.get('label')}/{lab}", "title": lab, "facts": {a: b for a, b in f.items() if b}})
        for x in st.get("kids") or []:
            add(k, x)
    for k in skill_kinds.kinds(folder=folder):
        for st in k.get("steps") or []:
            add(k, st)
    return out


def all_steps(w):
    return list(w.get("steps") or []) + kind_steps(w)


def facts(w, s):
    if "facts" in s:
        return s["facts"]
    f = {"title": s.get("title", ""), "hint": s.get("tip") or "", "does": s.get("what") or "", "makes": s.get("makes") or ""}
    al = answers_of(w, s)
    if al:
        f["answers"] = [{"if": a, "then": b} for a, b in al]
    return {k: v for k, v in f.items() if v}


def attach(defs, w):
    """Give each step its words ("told") for the page, only while its facts are the ones they were written from; a
    kind's steps get theirs from w["kind_told"] (skill_kinds.attach). True when any step has none or old ones."""
    have, old = ((defs.get("cards") or {}).get("workflow:" + str(w.get("id"))) or {}).get(KEY) or {}, False
    for s in all_steps(w):
        t = have.get(s.get("key")) or {}
        if t.get("of") == cards._hash(facts(w, s)):
            s["told"] = {k: t.get(k) or [] for k in ("points", "answers")}
            s["told"]["says"] = t.get("says", "")
            if "facts" in s:
                w.setdefault("kind_told", {})[s["key"]] = s["told"]
        else:
            old = True
    return old


def stale(defs, w):
    """The steps whose words are missing or out of date."""
    have = ((defs.get("cards") or {}).get("workflow:" + str(w.get("id"))) or {}).get(KEY) or {}
    return [s for s in all_steps(w) if (have.get(s.get("key")) or {}).get("of") != cards._hash(facts(w, s))]


def problems(f, a):
    """What is wrong with one step's answer."""
    errs, n = [], f"step {a.get('number')}"

    def field(k, v, lo, hi, stop=False):
        c = len(v.split())
        if not lo <= c <= hi:
            errs.append(f'{n}: {k} is {c} words, must be {lo} to {hi}: "{v}"')
        for rx in (CODE, BANNED):
            m = rx.search(v)
            if m:
                errs.append(f'{n}: {k}: never use "{m.group(0)}"')
        if v.rstrip().endswith(".") != stop:
            errs.append(f"{n}: {k} must {'' if stop else 'not '}end with a full stop")

    field("says", a["says"], 4, 20, True)
    same = lambda x: re.sub(r"\W+", " ", x).strip().lower()
    if same(a["says"]) in (same(f.get("title", "")), same(f.get("hint", ""))):
        errs.append(f"{n}: says only repeats its title or hint")
    if len(a["answers"]) != len(f.get("answers") or []):
        errs.append(f"{n}: {len(a['answers'])} answers, its facts have {len(f.get('answers') or [])}: one for each, in order")
    who = f.get("who does it", "")
    if who == "you" and not re.match(r"you\b", a["says"], re.I):
        errs.append(f'{n}: you do this step: says must start "You"')
    elif who not in ("", "you", "Claude") and who.lower() not in a["says"].lower():
        errs.append(f"{n}: {who} does this step: says must name them")
    if "part of" in f:   # a kind's step: Claude's part and when it is done are always said
        if len(a["points"]) > 4:
            errs.append(f"{n}: {len(a['points'])} points, must be 4 at most")
        have = [p["label"].strip().lower() for p in a["points"]]
        for want, on in (("Done when", f.get("done when")), ("Claude", f.get("Claude's part") and f.get("who does it") != "Claude")):
            if on and want.lower() not in have:
                errs.append(f'{n}: needs a point labelled "{want}"')
        if len(set(have)) < len(have):
            errs.append(f"{n}: two points have the same label")
    else:
        if a["answers"] and a["points"]:
            errs.append(f"{n}: a step with answers has no points")
        if len(a["points"]) not in (0, 2, 3):
            errs.append(f"{n}: {len(a['points'])} points, must be 2 or 3, or none")
    all_ = " ".join([a["says"]] + [p["label"] + " " + p["text"] for p in a["points"]] + [p["then"] for p in a["answers"]])
    if re.search(r"\bnever\b", " ".join([f.get("does", "")] + f.get("rules it keeps", [])), re.I) and not re.search(r"\b(never|not|no|nothing|only|until|leaves|left)\b", all_, re.I):
        errs.append(f"{n}: its facts say what it never does: keep that")
    if "part of" in f and (f.get("only when") or re.search(r"\bonly when\b", f.get("does", ""), re.I)):
        if not re.search(r"\b(only|if|once|unless)\b", all_, re.I):
            errs.append(f"{n}: its facts say it happens only in some cases: say when")
    for p in a["points"]:
        field("label", p["label"], 1, 3)
        field("text", p["text"], 1, 16)
    for p in a["answers"]:
        field("if", p["if"], 1, 10)
        field("then", p["then"], 1, 16)
    return errs


NAMES = set("Slack Outlook Gmail Google Notion Instagram Airtable Azure Microsoft Claude Revolut Stripe Anthropic Apple Chrome "
            "Monday Tuesday Wednesday Thursday Friday Saturday Sunday January February March April May June July August "
            "September October November December I".split())


def _low(s, f):
    """After an arrow or a colon a phrase starts small, unless its first word is a name: one we know, one with another
    capital in it (BBC, LinkedIn), or one the facts write with a capital inside a sentence."""
    s = s.strip()
    word = (re.match(r"[\w']+", s) or [""])[0]
    facts_ = json.dumps(f, ensure_ascii=False)
    word = re.sub(r"'s$", "", word)   # "Jo's reply": the name is Jo
    name = word in NAMES or re.search(r"[A-Z]", word[1:]) or (
        re.search(r"(?:[a-z] |\()" + re.escape(word) + r"\b", facts_)
        and not re.search(r"\b" + re.escape(word.lower()) + r"\b", facts_))
    return s if not word or name else s[:1].lower() + s[1:]


def fill(w, steps):
    """The words of these steps, asked for together: ({key: words}, cost, why not). A step still wrong after the last
    try is left out; the others are kept."""
    fs, got, spent, errs = [facts(w, s) for s in steps], {}, 0, []
    about = w.get("summary") or w.get("desc") or ""
    left = list(range(len(steps)))
    msg = ""
    for _ in range(cards.TRIES):
        ask = {"workflow": about, "steps": [{"number": i + 1, **fs[i]} for i in left]}
        a, usd, why = cards.ask("Facts:\n" + json.dumps(ask, ensure_ascii=False, indent=1) + msg, PROMPT, SCHEMA)
        spent += usd
        if a is None:
            errs = [why]
            if not usd:
                break
            continue
        by, errs, bad = {x["number"] - 1: x for x in a["steps"]}, [], []
        for i in left:
            e = problems(fs[i], by[i]) if i in by else [f"step {i + 1} is missing"]
            if e:
                errs += e
                bad.append(by.get(i))
                continue
            x = by[i]
            got[steps[i]["key"]] = {"says": cards.up(x["says"]), "points": [[cards.up(p["label"]), _low(p["text"], fs[i])] for p in x["points"]],
                                    "answers": [[cards.up(p["if"]), _low(p["then"], fs[i])] for p in x["answers"]], "of": cards._hash(fs[i])}
        left = [i for i in left if steps[i]["key"] not in got]
        if not left:
            return got, spent, ""
        msg = "\n\nYour last answer for these:\n" + json.dumps([b for b in bad if b], ensure_ascii=False) + "\nFix these and answer again:\n- " + "\n- ".join(errs)
    return got, spent, "; ".join(errs)
