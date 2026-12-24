#!/usr/bin/env python3
"""A workflow's kinds, knowledge and always-asks, read from its skill folder: the skill is the source of truth.

A case workflow is one readable folder (the agent's whole context; Delegate only adds the case, the input and the
report-back format):

    SKILL.md          the steps, the Definition, and `## Always asks` (actions that always wait for the user's yes)
    kinds/<kind>.md   one file per kind of case: how to spot it, its default path (steps, each with its mode), its
                      decisions, its rules and a short written example
    knowledge.md      what the workflow has learned from its cases: conclusions, each with where it applies and the
                      cases it came from (the evidence itself stays in the data folder)

The board's `case_kinds` is built from kinds/*.md (attach(), called by build_workflows.py), never written by hand.
A run reads these files and never edits them: what it learns comes back as a suggestion.

    skill_kinds.py kinds <skill>            the kinds as the board's case_kinds JSON
    skill_kinds.py knowledge <skill>        knowledge.md's entries as JSON
    skill_kinds.py asks <skill>             what always asks: {"actions": [...], "steps": {kind: {step: mode}}}
    skill_kinds.py files <skill> [--folder F]  the files a run reads, with an estimate of their size in tokens
    skill_kinds.py render <skill> --from-board  write kinds/*.md from the board's case_kinds (a one-time split)
    skill_kinds.py check <skill>            the kinds parse and render back the same (exit 1 when not)
    skill_kinds.py examples <skill>         each kind's `## Example`: the sample items its tests start from
    skill_kinds.py suggestions <skill>      what runs suggested the folder learn (Knowledge tab's "new")
    skill_kinds.py dismiss|drafted <skill> <ks-N>   a suggestion turned down, or put into a draft

Read only, except render.
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths  # noqa: E402
import path_model  # noqa: E402

MODES = {"no": "no", "if new": "if_new", "if_new": "if_new", "always": "always"}
MODE_WORDS = {"no": "no", "if_new": "if new", "always": "always"}
OWN = ("the tracker", "you")   # a step done by the tracker or you is drawn as Claude's; anyone else's as other


def skill_dir(skill, folder=None):
    if folder:
        return folder
    for base in (paths.USER_SKILLS if paths.PLUGIN else None, paths.SKILLS):
        if base and os.path.isdir(os.path.join(base, skill)):
            return os.path.join(base, skill)
    return os.path.join(paths.USER_SKILLS if paths.PLUGIN else paths.SKILLS, skill)


def slug(label):
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def _front(txt):
    """The `---` header's `key: value` lines, and the text after it."""
    m = re.match(r"^---\n(.*?)\n---\n?", txt, re.S)
    if not m:
        return {}, txt
    head = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            head[k.strip().lower()] = v.strip()
    return head, txt[m.end():]


def _sections(body):
    """{heading (lowercase): its text} for the `## ` sections, and the text before the first one."""
    parts = re.split(r"^## +(.+)$", body, flags=re.M)
    out = {"": parts[0]}
    for i in range(1, len(parts), 2):
        out[parts[i].strip().lower()] = parts[i + 1]
    return out


def _labelled(text):
    """`Label: value` lines (one per line) as {label lowercase: value}."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^\s*([A-Za-z][A-Za-z ]{0,24}):\s+(.*\S)\s*$", line)
        if m:
            out[m.group(1).strip().lower()] = m.group(2).strip()
    return out


def _bullets(text):
    return [re.sub(r"^\s*[-*]\s+", "", x).strip() for x in text.splitlines() if re.match(r"^\s*[-*]\s+\S", x)]


def _split_list(s):
    return [x.strip() for x in s.split(",") if x.strip()]


STEP_ORDER = ["label", "short", "what", "where", "by", "tracker", "waits", "when", "done_when", "asks", "template", "who", "kids"]


def _step(label, head, body):
    """One step of a kind's ## Path (or one of its sub-steps): its head line's `by`, `waits` and `asks`, and its
    labelled lines (In short: what happens there in plain words, What, Where, Tracker, When: when it applies, Done
    when, Template, Drawn as)."""
    st = {"label": label.strip()}
    for b in [b.strip() for b in head.split("·") if b.strip()]:
        if b.startswith("by "):
            st["by"] = b[3:].strip()
        elif b.startswith("waits "):
            st["waits"] = b[6:].strip()
        elif b.startswith("asks:"):
            mode = MODES.get(b[5:].strip().lower())
            if mode and mode != "no":
                st["asks"] = mode
    fl = _labelled(body)
    for key, field in (("in short", "short"), ("what", "what"), ("where", "where"), ("tracker", "tracker"),
                       ("when", "when"), ("done when", "done_when")):
        if key in fl:
            st[field] = fl[key]
    if "template" in fl:
        tm = re.match(r"^«(.*)»(?:\s+\(from (.+)\))?$", fl["template"])
        if tm:
            st["template"] = {"pattern": tm.group(1), **({"from": tm.group(2)} if tm.group(2) else {})}
    st["who"] = fl.get("drawn as") or ("claude" if st.get("by") in OWN else "other")
    return {f: st[f] for f in STEP_ORDER if f in st}


def short_repeats(st):
    """What an In short line repeats of its step's row (core-architect rule 35), or "": the label, or its Tracker
    words (the row's grey line for a step the tracker does), when the line has them whole."""
    low = lambda t: re.sub(r"[*_]", "", str(t or "")).strip().lower().rstrip(".")
    sh = low(st.get("short"))
    if not sh:
        return ""
    if len(low(st.get("label"))) > 8 and low(st.get("label")) in sh:
        return "title"
    tr = low(st.get("tracker"))
    if len(tr) > 12 and tr in sh:
        return "grey line"
    return ""


# ---------- one kind ----------
def _steps_of(text):
    """The numbered steps of a `## Path`, or of one way under `## Other ways`."""
    steps = []
    for block in re.split(r"^(?=\d+\.\s)", text, flags=re.M):
        m = re.match(r"^(\d+)\.\s+\*\*(.+?)\*\*(.*)$", block.strip().splitlines()[0]) if block.strip() else None
        if not m:
            continue
        rest = block.strip().splitlines()[1:]
        # sub-steps (2.1): an indented "N.M **Title** · ..." line opens each; the lines under it are its own
        own, kids, cur = [], [], None
        for line in rest:
            km = re.match(r"^\s+(\d+\.\d+)\s+\*\*(.+?)\*\*(.*)$", line)
            if km:
                cur = [km.group(2), km.group(3), []]
                kids.append(cur)
            elif cur is not None:
                cur[2].append(line)
            else:
                own.append(line)
        st = _step(m.group(2), m.group(3), "\n".join(own))
        if kids:
            st["kids"] = [_step(t, h, "\n".join(b)) for t, h, b in kids]
        steps.append(st)
    return steps


def parse_kind(txt):
    head, body = _front(txt)
    sec = _sections(body)
    intro = sec.get("", "")
    lines = [x for x in intro.splitlines() if x.strip() and not x.startswith("# ")]
    lab = _labelled(intro)
    what = next((x.strip() for x in lines if not re.match(r"^\s*[A-Za-z][A-Za-z ]{0,24}:\s", x)), "")
    k = {"label": head.get("kind") or (re.search(r"^# +(.+)$", intro, re.M) or [None, ""])[1].strip(),
         "what": what.rstrip("."),
         "where": lab.get("where", ""),
         "takes": head.get("takes", ""),
         "handled_by": head.get("handled by", ""),
         "ends": lab.get("ends", "")}
    spot = sec.get("spot it", "")
    sl = _labelled(spot)
    k["spot"] = {"arrives": sl.get("arrives", ""), "signs": _bullets(spot), "not": sl.get("not this kind", "")}
    k["from_cases"] = _split_list(lab.get("learned from", ""))
    k["steps"] = _steps_of(sec.get("path", ""))
    k["ways"] = []
    parts = re.split(r"^### +(.+)$", sec.get("other ways", ""), flags=re.M)
    for title, wb in zip(parts[1::2], parts[2::2]):
        wl = _labelled(re.split(r"^\d+\.\s", wb, maxsplit=1, flags=re.M)[0])
        k["ways"].append({"label": title.strip(), "when": wl.get("when", ""), "from": wl.get("from", ""),
                          "rejoins": wl.get("back to", ""), "ends": wl.get("ends", ""), "steps": _steps_of(wb)})
    k["decisions"] = []
    for b in _bullets(sec.get("decisions", "")):
        m = re.match(r"^At \*\*(.+?)\*\*:\s*(.*)$", b)
        if m:
            k["decisions"].append({"at": m.group(1), "question": m.group(2)})
    k["assumed"] = []
    for b in _bullets(sec.get("rules", "")):
        m = re.match(r"^(?:At \*\*(.+?)\*\*)? ?(?:\(([^()]+?)\))?:\s*(.*?)(?:\s+\(from (.+)\))?"
                     r"(?:\s+\[(\w+)/(\w+)\])?$", b)
        if m:
            k["assumed"].append({**({"step": m.group(1)} if m.group(1) else {}), "tag": m.group(2) or "",
                                 "text": m.group(3), "kind": m.group(5) or "judges", "basis": m.group(6) or "yours",
                                 **({"from": m.group(4)} if m.group(4) else {})})
    k["found"] = []
    ex = sec.get("example", "").strip()
    if ex:
        k["example"] = ex
    return k


def _render_step(num, st, pad):
    head = [f"{num} **{st.get('label', '')}**", f"by {st.get('by', '')}"]
    if st.get("waits"):
        head.append(f"waits {st['waits']}")
    head.append(f"asks: {MODE_WORDS.get(st.get('asks') or 'no', 'no')}")
    out = [" · ".join(head)]
    for key, field in (("In short", "short"), ("What", "what"), ("Where", "where"), ("Tracker", "tracker"),
                       ("When", "when"), ("Done when", "done_when")):
        if st.get(field):
            out.append(f"{pad}{key}: {st[field]}")
    if st.get("template"):
        t = st["template"]
        out.append(f"{pad}Template: «{t.get('pattern', '')}»" + (f" (from {t['from']})" if t.get("from") else ""))
    if st.get("who") != ("claude" if st.get("by") in OWN else "other"):
        out.append(f"{pad}Drawn as: {st.get('who')}")
    return out


def render_kind(k):
    out = ["---", f"kind: {k.get('label', '')}", f"handled by: {k.get('handled_by', '')}",
           f"takes: {k.get('takes', '')}", "---", f"# {k.get('label', '')}", "",
           (k.get("what") or "").rstrip(".") + ".", "",
           f"Where: {k.get('where', '')}", f"Ends: {k.get('ends', '')}",
           f"Learned from: {', '.join(k.get('from_cases') or [])}", "", "## Spot it"]
    sp = k.get("spot") or {}
    out.append(f"Arrives: {sp.get('arrives', '')}")
    out += [f"- {s}" for s in sp.get("signs") or []]
    if sp.get("not"):
        out.append(f"Not this kind: {sp['not']}")
    out += ["", "## Path", "Each step: who does it, how long it usually waits, and whether it asks you first "
            "(no; if new: only when the case is new to the tracker; always)."]
    for i, st in enumerate(k.get("steps") or [], 1):
        out += _render_step(f"{i}.", st, "   ")
        for j, kid in enumerate(st.get("kids") or [], 1):
            out += _render_step(f"   {i}.{j}", kid, "       ")
    if k.get("ways"):
        out += ["", "## Other ways", "Routes that leave the path at a step. The case's \"step\" is then the way's own step."]
        for w in k["ways"]:
            out += ["", f"### {w.get('label', '')}", f"From: {w.get('from', '')}", f"When: {w.get('when', '')}"]
            for key, field in (("Back to", "rejoins"), ("Ends", "ends")):
                if w.get(field):
                    out.append(f"{key}: {w[field]}")
            for i, st in enumerate(w.get("steps") or [], 1):
                out += _render_step(f"{i}.", st, "   ")
    if k.get("decisions"):
        out += ["", "## Decisions"] + [f"- At **{d.get('at')}**: {d.get('question')}" for d in k["decisions"]]
    if k.get("assumed"):
        out += ["", "## Rules"]
        for a in k["assumed"]:
            line = ("- " + " ".join(x for x in ((f"At **{a['step']}**" if a.get("step") else ""),
                                                 (f"({a['tag']})" if a.get("tag") else "")) if x)
                    + f": {a.get('text')}")
            if a.get("from"):
                line += f" (from {a['from']})"
            if (a.get("kind") or "judges") != "judges" or (a.get("basis") or "yours") != "yours":
                line += f" [{a.get('kind') or 'judges'}/{a.get('basis') or 'yours'}]"
            out.append(line)
    if k.get("example"):
        out += ["", "## Example", k["example"]]
    return "\n".join(out).rstrip() + "\n"


# ---------- the folder ----------
def kind_files(folder):
    return sorted(glob.glob(os.path.join(folder, "kinds", "*.md")))


def order_of(folder):
    """The kinds in the order SKILL.md lists them (its `## Files` section), else by file name."""
    names = re.findall(r"kinds/([a-z0-9-]+)\.md", _read(os.path.join(folder, "SKILL.md")))
    return {n: i for i, n in enumerate(dict.fromkeys(names))}


def kinds(skill=None, folder=None):
    folder = skill_dir(skill, folder)
    order = order_of(folder)
    files = sorted(kind_files(folder), key=lambda f: (order.get(os.path.basename(f)[:-3], 999), f))
    return [dict(parse_kind(_read(f)), file="kinds/" + os.path.basename(f)) for f in files]


def knowledge(skill=None, folder=None):
    """knowledge.md: `## <conclusion>` entries, each with `Applies to:`, `Evidence:` and `Since:` lines and the
    text of what to do."""
    txt = _read(os.path.join(skill_dir(skill, folder), "knowledge.md"))
    out = []
    parts = re.split(r"^## +(.+)$", txt, flags=re.M)
    for title, body in zip(parts[1::2], parts[2::2]):
        lab = _labelled(body)
        text = "\n".join(x for x in body.strip().splitlines()
                         if not re.match(r"^(Applies to|Evidence|Since|Status):\s", x)).strip()
        applies = [x.strip() for x in lab.get("applies to", "").split(";") if x.strip()]
        out.append({"title": title.strip(), "text": " ".join(text.split()),
                    "applies": [{"kind": (a.split("·")[0]).strip(),
                                 **({"step": a.split("·", 1)[1].strip()} if "·" in a else {})} for a in applies],
                    "evidence": [x.strip() for x in lab.get("evidence", "").split(";") if x.strip()], "since": lab.get("since", ""),
                    "status": lab.get("status", "in use")})
    return out


def all_steps(k):
    """Every step a case of this kind can be on: its path's, their sub-steps, and its other ways'."""
    own = [x for st in k.get("steps") or [] for x in [st] + (st.get("kids") or [])]
    return own + [st for w in k.get("ways") or [] for st in w.get("steps") or []]


def always_asks(skill=None, folder=None):
    """What always waits for the user's yes, whatever Approve automatically says: SKILL.md's `## Always asks`
    bullets (actions, in plain words) and every kind step marked `asks: always`."""
    folder = skill_dir(skill, folder)
    sec = _sections(_front(_read(os.path.join(folder, "SKILL.md")))[1])
    actions = [b for b in _bullets(sec.get("always asks", "")) if "`" not in b]   # a kind step's mode: steps below
    steps = {}
    for k in kinds(folder=folder):
        for st in all_steps(k):
            steps.setdefault(k["label"], {})[st["label"]] = st.get("asks") or "no"
    return {"actions": actions, "steps": steps}


def _words(s):
    return set(re.findall(r"[a-z0-9£]+", str(s or "").lower())) - {"a", "an", "the", "to", "of", "for", "and", "or",
                                                                 "any", "every", "before", "it", "its", "on", "in"}


def needs_yes(skill, line, folder=None):
    """Whether an approval line is for something that waits for the user's own yes: the reason, or None.
    A case workflow (it has kinds/) asks only where its kind files say so: always, or when the case is new to it.
    That is its own rule, so Approve automatically never answers for it; only "On its own", set by the user on that
    case's step, does. Any other workflow: its always-asks actions, matched on their words (each action's own words
    all appear in the step, its result or the question)."""
    a = always_asks(skill, folder)
    kind, cstep = line.get("kind"), line.get("case_step")
    own = case_mode(skill, line.get("case"), cstep)
    if own == "own":
        return None if not _action(a["actions"], line) else f"{_action(a['actions'], line)!r} always asks"
    if own in ("ask", "mine", "off"):
        return f"case {line.get('case')}: at {cstep!r} you set it to {CASE_MODES[own]}"
    if a["steps"]:
        if (a["steps"].get(kind) or {}).get(cstep) == "always":
            return f"{kind}: {cstep!r} always asks"
        return "this agent asks you itself when a case is new to it"
    act = _action(a["actions"], line)
    return f"{act!r} always asks" if act else None


def _action(actions, line):
    said = _words(" ".join(str(line.get(k) or "") for k in ("step", "result", "case_step")) + " "
                  + str((line.get("ask") or {}).get("q") or ""))
    for act in actions:
        w = _words(re.split(r"[:(]", act)[0])
        if w and w <= said:
            return act
    return None


CASE_MODES = {"own": "go on its own", "ask": "ask you first", "off": "not do it", "mine": "leave it to you"}


def case_mode(skill, key, step):
    """Your own choice for one case at one step (case_file.py set --mode): own|ask|off|mine, or None."""
    if not (key and step):
        return None
    f = case_file(skill)
    try:
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError, TypeError):
        return None
    c = next((x for x in d.get("cases") or [] if isinstance(x, dict) and x.get("key") == key), None)
    return ((c or {}).get("modes") or {}).get(step)


WRITE_TYPES = re.compile(r"(Sent|Posted|Reply|Updated|Created|Drafted|Changed|Approved Automatically)$")


def held_back(skill, line):
    """A write logged at a case step you turned off or kept for yourself (case_file.py set --mode off|mine): the
    reason it is refused, or None. Asking you (needs_user) and reads are never held back."""
    mode = case_mode(skill, line.get("case"), line.get("case_step"))
    if mode in ("off", "mine") and line.get("status") != "needs_user" and WRITE_TYPES.search(str(line.get("type") or "")):
        return f"case {line.get('case')}: at {line.get('case_step')!r} you set it to {CASE_MODES[mode]}"
    return None


def case_file(skill=None, folder=None):
    """The skill's case file, or None. Its `## Kept data` names it, as "`work`/<folder>/cases.json" or, as the
    builder writes it, "`cases.json` (in `paths.py` `work`/<folder>)"."""
    txt = _read(os.path.join(skill_dir(skill, folder), "SKILL.md"))
    m = re.search(r"`work`/([A-Za-z0-9_./-]*cases\.json)", txt)
    if m:
        return os.path.join(paths.WORK, m.group(1))
    m = re.search(r"`cases\.json`[^\n]{0,40}?`work`/([A-Za-z0-9_./-]*[A-Za-z0-9_-])", txt)
    return os.path.join(paths.WORK, m.group(1), "cases.json") if m else None


def run_files(skill=None, folder=None):
    """The files a run reads, in order, with a rough size in tokens (4 characters a token)."""
    folder = skill_dir(skill, folder)
    out = []
    for rel in ["SKILL.md", "knowledge.md"] + ["kinds/" + os.path.basename(f) for f in kind_files(folder)]:
        p = os.path.join(folder, rel)
        if os.path.exists(p):
            out.append({"file": rel, "tokens": (len(_read(p)) + 3) // 4})
    return out


# ---------- suggestions: what a run learned, kept as data until you put it in the skill ----------
def _sugg_path(skill):
    return os.path.join(paths.HISTORY, "knowledge-suggestions", skill + ".json")


def suggestions(skill):
    try:
        with open(_sugg_path(skill), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def _save_sugg(skill, items):
    p = _sugg_path(skill)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(items, fh, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)


def suggest(skill, run, case, items, version=""):
    """Keep a run's suggestions (each {kind, step, text, now, saw}), with the case and run as their evidence. The same text
    for the same kind and step again adds this case to its evidence instead of a second entry."""
    have = suggestions(skill)
    added = 0
    for it in items or []:
        if not isinstance(it, dict) or not str(it.get("text") or "").strip():
            continue
        same = next((x for x in have if x.get("status") == "new" and x.get("kind") == it.get("kind")
                     and x.get("step") == it.get("step") and _words(x["text"]) == _words(it["text"])), None)
        ev = {"case": case, "run": run, "version": version}
        if same:
            if ev not in same["evidence"]:
                same["evidence"].append(ev)
            continue
        have.append({"id": f"ks-{len(have) + 1}", "kind": it.get("kind") or "", "step": it.get("step") or "",
                     "text": it["text"].strip(), "evidence": [ev], "status": "new",
                     **{k: str(it[k]).strip() for k in ("now", "saw") if str(it.get(k) or "").strip()}})
        added += 1
    _save_sugg(skill, have)
    return added


def set_suggestion(skill, sid, status):
    """dismissed, or drafted (put into knowledge.md in a draft, through the architect's change)."""
    have = suggestions(skill)
    for x in have:
        if x.get("id") == sid:
            x["status"] = status
            _save_sugg(skill, have)
            return x
    return None


def check_case(skill, case, folder=None):
    """The report-back's case against the kind files: a list of problems (empty when it fits)."""
    if not isinstance(case, dict):
        return ["`case` must be an object with key, kind and step"]
    errs = [f"`case` needs {f!r}" for f in ("key", "kind", "step") if not case.get(f)]
    ks = {k["label"]: [x["label"] for x in all_steps(k)] for k in kinds(skill, folder)}
    if case.get("kind") and ks and case["kind"] not in ks:
        errs.append(f"kind {case['kind']!r} is none of the kind files: {sorted(ks)}")
    elif case.get("step") and case.get("kind") in ks and case["step"] not in ks[case["kind"]]:
        errs.append(f"step {case['step']!r} is not on the {case['kind']} path: {ks[case['kind']]}")
    if "suggest" in case and not isinstance(case["suggest"], list):
        errs.append("`suggest` must be a list")
    kids = {k["label"]: {st["label"]: [x["label"] for x in st.get("kids") or []] for st in k.get("steps") or []}
            for k in kinds(skill, folder)}
    if case.get("sub") and case.get("kind") in kids and case.get("step") in kids[case["kind"]] \
            and case["sub"] not in kids[case["kind"]][case["step"]]:
        errs.append(f"sub-step {case['sub']!r} is not under {case['step']!r}: {kids[case['kind']][case['step']]}")
    if "drafts" in case and (not isinstance(case["drafts"], list)
                             or any(not isinstance(d, dict) or not d.get("text") for d in case["drafts"])):
        errs.append("`drafts` must be a list of {to, via, step, text}, each with the text word for word")
    tr = case.get("trail")
    if tr is not None:
        if not isinstance(tr, list) or any(not isinstance(x, dict) or not x.get("step") or not x.get("text") for x in tr):
            errs.append("`trail` must be a list of {step, text, at?, details?: [[label, value]], quote?, files?, tone?}")
        elif case.get("kind") in ks:
            for x in tr:
                if x["step"] not in ks[case["kind"]]:
                    errs.append(f"trail step {x['step']!r} is not on the {case['kind']} path: {ks[case['kind']]}")
                if "details" in x and (not isinstance(x["details"], list)
                                       or any(not isinstance(d, list) or len(d) != 2 for d in x["details"])):
                    errs.append(f"trail details at {x['step']!r} must be [[label, value], …]")
    call = case.get("call")
    if call is not None:
        if not isinstance(call, dict) or not isinstance(call.get("changes"), list) or not call["changes"]:
            errs.append("`call` must be {title, why, used, changes: [{step, what, was, now}]} with at least one change")
        else:
            for x in call["changes"]:
                if not isinstance(x, dict) or not x.get("step") or x.get("what") not in CALL_CHANGES:
                    errs.append(f"each change of `call` needs a step and `what` one of {list(CALL_CHANGES)}: {x!r}")
                elif x["what"] == "added" and not x.get("after"):
                    errs.append(f"an added step needs `after`: the step it comes after ({x['step']!r})")
    return errs


CALL_CHANGES = ("when", "how", "what", "who", "says", "way", "order", "added", "skipped", "ask")


def attach(defs):
    """build_workflows.py: each user workflow whose skill folder has kinds/ gets its case_kinds, knowledge and
    skill files from the folder, replacing any copy in its board definition (the skill is the source)."""
    for w in defs.get("workflows") or []:
        sk = (w.get("match") or {}).get("skill")
        if not sk:
            continue
        folder = skill_dir(sk)
        if not os.path.isdir(os.path.join(folder, "kinds")):
            continue
        found = {k.get("label"): k.get("found") or [] for k in w.get("case_kinds") or []}   # evidence: data
        w["case_kinds"] = [dict(k, found=found.get(k["label"], [])) for k in kinds(folder=folder)]
        w["knowledge"] = knowledge(folder=folder)
        w["skill_files"] = run_files(folder=folder)
        w["kinds_from"] = "skill"
        known = list(dict.fromkeys(c for k in w["case_kinds"] for c in k.get("from_cases") or []))
        for k in w["case_kinds"]:
            full = dict(k, known_cases=known)      # so a rule's source can name the cases it came from
            k["path"] = path_model.from_kind(full, w["knowledge"], w.get("kind_told"))
            for way in k.get("ways") or []:
                way["path"] = path_model.from_kind(dict(full, steps=way.get("steps") or []), w["knowledge"], None)
            k["loose"] = path_model.loose_rules(full)
        w.pop("kind_told", None)
        w["knowledge_new"] = [x for x in suggestions(sk) if x.get("status") == "new"]


def _board_kinds(skill):
    path = os.path.join(paths.BOARD_DEFS, skill + ".json") if paths.PLUGIN else None
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    for w in d.get("workflows") or []:
        if w.get("case_kinds"):
            return w["case_kinds"]
    return []


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    cmd, skill = argv[0], argv[1]
    folder = argv[argv.index("--folder") + 1] if "--folder" in argv else None
    if cmd == "kinds":
        out = kinds(skill, folder)
    elif cmd == "knowledge":
        out = knowledge(skill, folder)
    elif cmd == "asks":
        out = always_asks(skill, folder)
    elif cmd == "files":
        f = run_files(skill, folder)
        out = {"files": f, "tokens": sum(x["tokens"] for x in f)}
    elif cmd == "examples":   # each kind's written example: a sample item for a test (decision 13)
        out = [{"kind": k["label"], "file": k["file"], "example": k["example"]} for k in kinds(skill, folder)
               if k.get("example")]
    elif cmd == "suggestions":
        out = suggestions(skill)
    elif cmd in ("dismiss", "drafted"):
        out = set_suggestion(skill, argv[2], "dismissed" if cmd == "dismiss" else "drafted") or {"error": "no such"}
    elif cmd == "render" and "--from-board" in argv:
        d = os.path.join(skill_dir(skill, folder), "kinds")
        os.makedirs(d, exist_ok=True)
        written = []
        for k in _board_kinds(skill):
            p = os.path.join(d, slug(k["label"]) + ".md")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(render_kind(k))
            written.append(paths.rel(p))
        out = {"written": written}
    elif cmd == "check":
        bad, long_, no_short, repeats, ways_off = [], [], [], [], []
        no_file = bool(kind_files(skill_dir(skill, folder))) and not case_file(skill, folder)
        for f in kind_files(skill_dir(skill, folder)):
            t = _read(f)
            k = parse_kind(t)
            if render_kind(k) != t:
                bad.append(os.path.basename(f))
            for w in k.get("ways") or []:
                if w.get("from") not in [x["label"] for x in k.get("steps") or []]:
                    ways_off.append(f"{os.path.basename(f)}: {w.get('label')} leaves from {w.get('from')!r}, no step of its path")
            if len(k.get("steps") or []) > path_model.MAX_TOP:
                long_.append(f"{os.path.basename(f)}: {len(k['steps'])} steps (at most {path_model.MAX_TOP} at the top; "
                             "nest the rest as sub-steps under the step they make)")
            for st in [x for s0 in k.get("steps") or [] for x in [s0] + (s0.get("kids") or [])]:
                where = f"{os.path.basename(f)}: {st.get('label', '')}"
                if not st.get("short"):
                    no_short.append(where)
                else:
                    r = short_repeats(st)
                    if r:
                        repeats.append(f"{where}: repeats its {r}")
        # warnings, not failures: a step with no In short shows its What; one that repeats its row says it twice
        # and a path longer than MAX_TOP reads long on the board but runs the same
        out = {"ok": not bad and not ways_off and not no_file, "differ": bad, "ways": ways_off, "too_long": long_,
               "no_short": no_short, "repeats": repeats,
               **({"case_file": "its ## Kept data names no case file (`cases.json`): approvals and drafts can't reach the case"}
                  if no_file else {})}
        print(json.dumps(out, indent=1, ensure_ascii=False))
        sys.exit(0 if out["ok"] else 1)
    else:
        sys.exit(__doc__)
    print(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
