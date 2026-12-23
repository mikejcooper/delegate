#!/usr/bin/env python3
"""One Path: the steps of a kind of case, of a workflow and of a run, in one shape the board draws one way
(path.js). A kind's steps come from its kind file (skill_kinds.py), a workflow's from its board definition.

    a Path is a list of steps, at most MAX_TOP at the top; a step's sub-steps (2.1) are the only nesting, and a
    decision's ways, a loop and a long stretch are all sub-steps.

    step = {"n": "2" | "2.1",            its number; never shifts
            "key": "<label>",            what a case's "step" names (a kind's step label, a workflow's step key)
            "title": "<up to 6 words>",
            "face": {"k": "ag" | "you" | "oth", "t": "✦" | "You" | "J", "name": "Jamie"},   who moves it
            "line": "<the grey line>",   who · how long · when it applies · whether it asks you; no tags
            "out": "3 steps", "4 ways"   what is inside (only the steps are said, after the title); else what it makes (not drawn)
            "ask": "handle" | "ask",     where its switch starts: decisions, replies and anything that always
                                         asks start on "ask"; it can always be switched
            "always": true,              its kind says it always asks (the switch still starts on "ask")
            "if_new": true,              it asks only when the case is new to the agent
            "prose": ["<sentence>", ...], a kind's opened step in plain words (**bold**, __underline__), no labels
            "learned": [{"t", "f", "tag", "guess", "key", "src", "v"?, "at"?}], a kind's step: each rule it keeps and where
                     it was learnt (the step's "What it learned" and the Playbook); v and at, the version that added it
            "meta": "<who · how long · asks>", a kind's: its grey line moves here; "line" is then its short explainer
            "why": [{"g", "t", "f"}],    what it is built from (rules, decisions, Knowledge, the reply it writes like):
                                         shown under the opened step as "Why it works this way"
            "told": {"says", "points": [[label, text]], "answers": [[if, then]]},   a workflow's opened step (step_text.py)
            "detail": {what, where, tracker, done_when, template},
            "kids": [step, ...]}

    python3 -I path_model.py kind <skill> [<kind label>]   a kind's Path as JSON
    python3 -I path_model.py workflow <workflow id>        a board workflow's Path as JSON
Read only.
"""
import json
import os
import re
import sys

MAX_TOP = 6
OWN = ("the tracker", "tracker", "claude", "the agent", "agent", "delegate")


def _cap(s):
    s = str(s or "").strip()
    return s[:1].upper() + s[1:]


def _low(s):
    s = str(s or "").strip()
    return s[:1].lower() + s[1:] if s[1:2].islower() or len(s) < 2 else s


def _plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def face(by):
    b = str(by or "").strip()
    low = b.lower()
    if low.startswith("you"):
        return {"k": "you", "t": "You", "name": "You"}
    if not low or low in OWN or re.search(r"tracker|claude|agent|delegate", low):
        return {"k": "ag", "t": "✦", "name": "The agent"}
    name = re.sub(r"^the\s+", "", b, flags=re.I)
    return {"k": "oth", "t": name[:1].upper(), "name": _cap(name)}


def _when(w):
    w = str(w or "").strip().rstrip(".")
    if not w:
        return ""
    return w if re.match(r"^(only|when|if|unless|after|before)\b", w, re.I) else "only for " + w


def _kind_line(st):
    f = face(st.get("by"))
    parts = []
    if f["k"] == "ag":
        parts.append(_low(st.get("tracker") or st.get("what") or ""))
    elif f["k"] == "you":
        lab = str(st.get("label") or "")
        parts.append(("you decide" if re.match(r"^(decide|choose|pick)\b", lab, re.I) else "you")
                     + (" · usually " + st["waits"] if st.get("waits") else ""))
    else:
        parts.append(str(st.get("by") or "").strip() + (" · " + st["waits"] if st.get("waits") else ""))
    if st.get("when"):
        parts.append(_when(st["when"]))
    if st.get("asks") == "if_new":
        parts.append("asks you first if it’s new")
    return " · ".join(p for p in parts if p)


def _kind_why(k, st, knowledge):
    lab, out = st.get("label"), []
    for a in k.get("assumed") or []:
        if a.get("step") == lab:
            out.append({"g": a.get("tag") or "Rule", "t": a.get("text", ""), "f": a.get("from", "")})
    for d in k.get("decisions") or []:
        if d.get("at") == lab:
            out.append({"g": "Decides", "t": d.get("question") or d.get("text") or "", "f": ""})
    for e in knowledge or []:
        ap = e.get("applies") or []
        if any(a.get("kind") == k.get("label") and (not a.get("step") or a.get("step") == lab) for a in ap):
            out.append({"g": "Knowledge", "t": e.get("title", ""),
                        "f": "; ".join(e.get("evidence") or [])})
    t = st.get("template") or {}
    if t.get("from"):
        out.append({"g": "Writes like", "t": "your reply to " + t["from"], "f": ""})
    return out


def _sentence(s):
    s = _cap(s)
    return s if not s or s[-1] in ".?!»”" else s + "."


def _bold_when(text):
    """'Within 30 days: refund. Over 30: credit.' → each sentence's 'when' in bold"""
    out = []
    for part in re.split(r"(?<=\.)\s+", str(text or "").strip()):
        m = re.match(r"^([^:*]{2,60}):\s+(.+)$", part)
        out.append(f"**{m.group(1)}**: {m.group(2)}" if m else part)
    return " ".join(p for p in out if p)


def _kind_prose(k, st, knowledge):
    """An opened step in plain sentences (Core steps UI 15): what happens, Claude's part, what it decides, the rules
    it keeps (where each was learnt underlined), how it writes, where, and when it is done. **bold**, __underline__;
    no labels. Built here, never at view time."""
    lab, P = st.get("label"), []
    what, when = str(st.get("what") or "").strip(), _when(st.get("when"))
    m = re.match(r"^(only when [^:]+):\s*\1:\s*", what, re.I)          # a repeated "Only when …:" prefix
    if m:
        what = what[m.end() - len(what):] if False else m.group(1) + ": " + what[m.end():]
    first = _sentence(what)
    if when and not what.lower().startswith(when.lower()):
        first = _cap(when) + ": " + _low(first)
    if st.get("where"):
        W = [f"__{w.strip()}__" for w in str(st["where"]).split(";") if w.strip()]
        first += " In " + (", ".join(W[:-1]) + " and " + W[-1] if len(W) > 1 else W[0]) + "."
    if first:
        P.append(first)
    if st.get("tracker"):
        tr = str(st["tracker"]).strip().rstrip(".")
        P.append("✦ Claude " + tr[:1].lower() + tr[1:] + ".")
    dec = [d for d in k.get("decisions") or [] if d.get("at") == lab]
    for d in dec:
        P.append(_bold_when(d.get("text") or d.get("question") or ""))
    rules = []
    for a in k.get("assumed") or []:
        if a.get("step") != lab or (dec and (a.get("tag") or "").lower() == "yardstick"):
            continue
        # where each rule was learnt is no longer in the sentence: it is the step's "What it learned" list
        rules.append(_sentence(a.get("text", "")))
    for e in knowledge or []:
        if any(x.get("kind") == k.get("label") and x.get("step") == lab for x in e.get("applies") or []):
            rules.append(_sentence(e.get("title", "")))
    if rules:
        P.append(" ".join(rules[:3]))
    t = st.get("template") or {}
    if t.get("pattern"):
        P.append("It writes like " + (f"__your reply to {t['from']}__" if t.get("from") else "this") + f": “{t['pattern']}”")
    if st.get("done_when"):
        P.append("Done when **" + str(st["done_when"]).strip().rstrip(".") + "**.")
    return P


RULE = re.compile(r"^(?:At \*\*(.+?)\*\*)? ?(?:\(([^()]+?)\))?(?(1):|(?(2):|))\s*(.*?)(?:\s+\(from (.+)\))?"
                  r"(?:\s+\[(\w+)/(\w+)\])?$")
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
DAYS = re.compile(r"(?<![\d:])(\d{1,2}(?:\s*(?:,\s*and|,|and|to|-|–)\s*\d{1,2})*)\s+(" + "|".join(MONTHS) + r")[a-z]*\b")


def _days(src):
    """The days a source names, short: "4 Dec", "2 and 4 Dec", "2 to 8 Dec", "29 Nov to 4 Dec"."""
    ds, ranged = set(), False
    for m in DAYS.finditer(src):
        ranged = ranged or bool(re.search(r"\d\s*(?:to|-|–)\s*\d", m.group(1)))
        ds |= {(MONTHS.index(m.group(2)), int(n)) for n in re.findall(r"\d+", m.group(1))}
    ds = sorted(ds)
    if len(ds) > 1 and ds[0][0] == 0 and ds[-1][0] == 11:      # over the new year: December comes first
        ds = [d for d in ds if d[0] > 5] + [d for d in ds if d[0] <= 5]
    if not ds:
        return ""
    a, b = ds[0], ds[-1]
    one = f"{b[1]} {MONTHS[b[0]]}"
    if a == b:
        return one
    return f"{a[1]}{'' if a[0] == b[0] else ' ' + MONTHS[a[0]]} {'to' if ranged or len(ds) > 2 else 'and'} {one}"


def rule_source(src, guess=False, cases=()):
    """Where a rule came from, as the Playbook's label: {"label", "kind", "cases"?: [case keys], "runs"?: [wf ids]}.
    kind: cases, run, you (you decided it), asked (a change you asked for), other (something of yours it read),
    claude (Claude's own choice, nothing behind it), none (nobody saved it). cases: the workflow's known cases, each
    "<key>" or "<key> <name>". Never guessed: a source nobody wrote down is "Not recorded"."""
    src = re.sub(r"\s+", " ", str(src or "")).strip(" ;,")
    clear = re.sub(r"\s*\b\d{1,2}:\d\d\b", "", src)          # a time of day is not a date
    days = _days(clear)
    with_days = lambda t: t + (f", {days}" if days else "")
    if re.match(r"^claude\b(?=\s*[,:]|$)", src, re.I) or (guess and not src):
        return {"label": "Claude chose", "kind": "claude"}
    if not src:
        return {"label": "Not recorded", "kind": "none"}
    if re.match(r"^you\b(?=\s*[,:]|$)", src, re.I):
        return {"label": f"You asked, {days}", "kind": "asked"} if days else {"label": "You decided", "kind": "you"}
    runs = list(dict.fromkeys(re.findall(r"\bwf-[0-9a-f]{8}(?:-a\d+)?\b", src)))
    if runs:
        return {"label": ("Guess, " if guess else "") + _plural(len(runs), "run"), "kind": "run", "runs": runs}
    hit = []
    for c in cases:
        key, _, name = str(c).partition(" ")
        names = [str(c)] + ([key, name] if re.search(r"\d", key) else [])
        if c not in hit and any(n and re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", src) for n in names):
            hit.append(c)
    said = re.search(r"\b(\d+) (?:\w+ )?(cases?|claims?)\b", src)
    n = len(hit) or (int(said.group(1)) if said else 0)
    if n:
        t = with_days(_plural(n, "case"))
        return dict({"label": ("Guess, " if guess else "") + t, "kind": "cases"}, **({"cases": hit} if hit else {}))
    if guess:
        return {"label": with_days("Guess"), "kind": "guess"}
    head = re.sub(r"\s+", " ", re.split(r"[;:(]", DAYS.sub("", clear))[0]).strip(" ,")
    head = re.sub(r"\s+(?:on|from|in|at)$", "", re.sub(r"(?:\s*,)+", ",", head)).strip(" ,")
    head = re.sub(r",?\s+and$", "", head)
    if len(head) > 34:
        head = head[:34].rsplit(" ", 1)[0].rstrip(" ,") + "…"
    return {"label": with_days(_cap(head)) if head else "Your work, " + days, "kind": "other"}


def rule_line(b):
    """One "## Rules" bullet of a SKILL.md: "At **<step>**: <rule> (from <source>)", the step and the source
    optional; "[judges/mine]" at the end is Claude's own. -> {"step", "text", "from", "mine"}"""
    m = RULE.match(b.strip())
    return {"step": m.group(1) or "", "text": m.group(3), "from": m.group(4) or "", "mine": m.group(6) == "mine"}


def lesson(text, src, guess, tag="", cases=()):
    src = str(src or "").strip()
    # "my guess …" anywhere in the source is a guess, thin evidence or not: "Dev Patel 8 Dec, my guess from 1 case"
    guess = guess or bool(re.search(r"\bmy (?:guess|call)\b", src, re.I))
    src = re.sub(r"^my (?:guess|call)[,:]?\s*(from\s+)?", "", src, flags=re.I).strip(" ;,")
    return {"t": _sentence(text), "f": src, "tag": tag, "guess": guess, "key": str(text).strip(),
            "src": rule_source(src, guess, cases)}


def loose_rules(k):
    """A kind's rules that name no step it has (its limits, or a step since renamed): the Playbook lists them under
    the whole kind, so none is lost."""
    labels = set()

    def walk(steps):
        for st in steps or []:
            labels.add(st.get("label"))
            walk(st.get("kids"))
    walk(k.get("steps"))
    return [lesson(a["text"], a.get("from"), a.get("basis") == "mine", a.get("tag") or "", k.get("known_cases") or ())
            for a in k.get("assumed") or [] if a.get("text") and a.get("step") not in labels]


def _learned(k, st, knowledge):
    """What a kind's step learned (the step's "What it learned" and the Playbook): each rule it keeps, in a few
    words, with where it was learnt. A rule from "my guess" is a guess (shown amber, with Correct it). Its version
    is added later, by build_workflows.lesson_versions, from the skill's own history."""
    lab, out = st.get("label"), []
    for a in k.get("assumed") or []:
        if a.get("step") != lab or not a.get("text"):
            continue
        out.append(lesson(a["text"], a.get("from"), a.get("basis") == "mine", a.get("tag") or "", k.get("known_cases") or ()))
    for e in knowledge or []:
        if any(x.get("kind") == k.get("label") and x.get("step") == lab for x in e.get("applies") or []):
            out.append(lesson(e.get("title", ""), "; ".join(e.get("evidence") or []), False, "", k.get("known_cases") or ()))
    return out


def _kind_step(k, st, n, knowledge, told=None):
    f = face(st.get("by"))
    always = st.get("asks") == "always"
    node = {"n": n, "key": st.get("label", ""), "title": st.get("label", ""), "face": f,
            "line": _kind_line(st), "out": "",
            "ask": "ask" if always or f["k"] == "you" else "handle",
            "why": _kind_why(k, st, knowledge),
            "detail": {x: st[x] for x in ("what", "where", "tracker", "done_when", "template") if st.get(x)}}
    # an opened step's explainer (Core steps UI 1b): what happens there in plain words (its "In short:", else its
    # "What:"), then the facts the row doesn't already show: where, done when (who and how long are in its grey line)
    node["short"] = st.get("short") or st.get("what") or ""
    node["facts"] = [[k, st[x]] for k, x in (("Where", "where"), ("Done when", "done_when")) if st.get(x)]
    # closed, the grey line is the step's short explainer; who, how long and whether it asks move to the opened
    # step's last line (meta); a person's step Claude drafts or chases for carries a ✦ badge on its face (help)
    node["meta"] = node["line"] if f["k"] != "ag" else " · ".join(
        ["Claude"] + [p for p in node["line"].split(" · ")[1:] if p])
    if st.get("short"):
        node["line"] = st["short"]
    if f["k"] != "ag" and st.get("tracker"):
        node["face"] = dict(f, help=st["tracker"])
    node["prose"] = _kind_prose(k, st, knowledge)
    node["learned"] = _learned(k, st, knowledge)
    words = (told or {}).get(f"kind:{k.get('label')}/{st.get('label', '')}")   # its written words (step_text.py)
    if words:
        node["told"] = {a: b for a, b in words.items() if b}
    if always:
        node["always"] = True
    if st.get("asks") == "if_new":
        node["if_new"] = True
    kids = st.get("kids") or []
    if kids:
        node["kids"] = [_kind_step(k, x, f"{n}.{j}", knowledge, told) for j, x in enumerate(kids, 1)]
        node["out"] = _plural(len(kids), "step")
    elif any(d.get("at") == st.get("label") for d in k.get("decisions") or []):
        node["out"] = "decides"
    return node


def from_kind(k, knowledge=None, told=None):
    """A kind (skill_kinds.parse_kind) as a Path; told: its steps' written words, by step_text.py's keys."""
    return [_kind_step(k, st, str(i), knowledge, told) for i, st in enumerate(k.get("steps") or [], 1)]


def _wf_step(w, s, n):
    asks = s.get("type") == "ask" or any(a.get("k") == "ask" for a in s.get("alts") or [])
    tip, what = (s.get("tip") or "").strip(), (s.get("what") or "").strip()
    if tip.endswith("…") and what.lower().startswith(tip.rstrip("…").rstrip().lower()):
        tip = what   # a tip cut from its what: the whole sentence is the line
    node = {"n": n, "key": s.get("key", ""), "title": s.get("title", ""),
            "face": face("you" if s.get("type") == "ask" else ""),
            "line": tip or what, "out": s.get("makes") or "",
            "ask": "ask" if asks else "handle", "why": [], "detail": {}}
    if tip and what:   # the grey line says what it is for; opened, what exactly it does, never the line again
        t = tip.rstrip(". …").lower()
        more = what[len(t):].lstrip(" .:;,—-") if what.lower().startswith(t) else what
        if tip != what and more and more.rstrip(".").lower() != t:
            node["short"] = more[:1].upper() + more[1:]
    # opened: its written words (step_text.py), one sentence then its answers or a few points; with none, its answers
    # as they are, under the sentence above
    told = s.get("told") or ({"answers": [[a.get("when", ""), a.get("then", "")] for a in s["alts"]]} if s.get("alts") else {})
    if told:
        node["told"] = {k: v for k, v in told.items() if v}
    if s.get("type") == "dec" and s.get("alts"):
        branch = lambda j: [b for b in w.get("steps") or []
                            if (b.get("on") or {}).get("step") == s.get("key")
                            and j in ([b["on"]["alt"]] if not isinstance(b["on"].get("alt"), list) else b["on"]["alt"])]
        node["kids"] = []
        for j, a in enumerate(s["alts"]):
            then = [b.get("title", "") for b in branch(j)]
            node["kids"].append({"n": f"{n}.{j + 1}", "key": f"{s.get('key')}#{j}", "title": a.get("when", ""),
                                 "face": face(""), "line": " → ".join(then + [_low(a.get("then", ""))]).strip(" →"),
                                 "out": "ends" if a.get("ends") or a.get("k") == "stop" else "",
                                 "ask": "ask" if a.get("k") == "ask" else "handle", "why": [], "detail": {}})
        node["out"] = _plural(len(s["alts"]), "way")
    return node


def from_workflow(w):
    """A board workflow as a Path: its stages at the top with their steps as sub-steps (a stage of one step is that
    step), or, with one stage or none,
    its steps at the top with each decision's ways as sub-steps."""
    main = [s for s in w.get("steps") or [] if not s.get("on")]
    stages = [S for S in w.get("stages") or [] if any(s.get("stage") == S.get("key") for s in main)]
    if len(stages) > 1:
        out = []
        for i, S in enumerate(stages, 1):
            own = [s for s in main if s.get("stage") == S.get("key")]
            if len(own) == 1:   # a part of one step only repeats it: the step itself, in the part's place
                out.append(_wf_step(w, own[0], str(i)))
                continue
            kids = []
            for j, s in enumerate(own, 1):   # one level of nesting: a decision's ways stay its right side
                k = _wf_step(w, s, f"{i}.{j}")
                k.pop("kids", None)
                kids.append(k)
            node = {"n": str(i), "key": "stage:" + str(S.get("key")), "title": S.get("title", ""),
                    "face": face(""), "line": S.get("tip") or S.get("makes") or S.get("note") or "", "out": _plural(len(own), "step"),
                    "ask": "ask" if any(s.get("type") == "ask" for s in own) else "handle", "why": [], "detail": {},
                    "kids": kids}
            out.append(node)
        return out
    # a loop's steps are one step at the top ("For each saved link", N steps) and its steps are its sub-steps; a loop
    # inside a loop stays in its outer loop's sub-steps (one level of nesting)
    loops = w.get("loops") or []
    outer = {}
    for L in loops:
        if not L.get("in"):
            for k in L.get("steps") or []:
                outer[k] = L
    out, i, seen = [], 0, set()
    for s in main:
        L = outer.get(s.get("key"))
        if not L:
            i += 1
            out.append(_wf_step(w, s, str(i)))
            continue
        if L.get("key") in seen:
            continue
        seen.add(L.get("key"))
        i += 1
        own = [x for x in main if outer.get(x.get("key")) is L]
        kids = []
        for j, x in enumerate(own, 1):
            k = _wf_step(w, x, f"{i}.{j}")
            k.pop("kids", None)
            kids.append(k)
        each = L.get("each") or "item"
        out.append({"n": str(i), "key": "loop:" + str(L.get("key")), "title": L.get("title") or "For each " + each,
                    "face": face(""), "line": "Each " + each + " in turn" + (f", up to {L['max']}" if L.get("max") else "")
                    + (": " + " → ".join(k["title"] for k in kids if k["title"]) if any(k["title"] for k in kids) else ""),
                    "out": _plural(len(own), "step"), "ask": "ask" if any(k["ask"] == "ask" for k in kids) else "handle",
                    "why": [], "detail": {}, "kids": kids, "loop": True})
    return out


def too_long(path):
    return len(path) > MAX_TOP


def find(path, key):
    """The step (or sub-step) a case's step names, by key or title; None when it isn't on the Path."""
    for st in path:
        for x in [st] + (st.get("kids") or []):
            if key and key in (x.get("key"), x.get("title")):
                return x
    return None


def main(argv):
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    if len(argv) >= 2 and argv[0] == "kind":
        import skill_kinds
        ks = skill_kinds.kinds(argv[1])
        kn = skill_kinds.knowledge(argv[1])
        out = {k["label"]: from_kind(k, kn) for k in ks if len(argv) < 3 or k["label"] == argv[2]}
    elif len(argv) == 2 and argv[0] == "workflow":
        with open(os.path.join(os.path.dirname(here), "workflows.json"), encoding="utf-8") as fh:
            ws = [w for w in json.load(fh).get("workflows") or [] if w.get("id") == argv[1]]
        if not ws:
            sys.exit(f"no workflow {argv[1]!r} in workflows.json")
        out = from_workflow(ws[0])
    else:
        sys.exit(__doc__)
    print(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
