#!/usr/bin/env python3
"""An agent's case file: the state its runs keep between them (<work>/agent-<agent id>/cases.json).

Several runs of one agent can be going at once (a case update arrives while the morning list runs), so a run never
writes the whole file back from what it read earlier: it hands over only the cases it changed, and this script
merges them in under a lock, case by case, onto the file as it is now. Nothing another run wrote in between is lost.

    case_file.py read <file>                     print the file (under the lock, so never half-written)
    case_file.py update <file> --run <run id> --cases '<JSON list of cases>' [--set '<JSON of top-level fields>']
        each case is matched by "key" and its fields are written over the stored ones (a new key is added); each
        touched case gets "last_run" (this run) and "updated" (now), and a line at the top of its "history" (newest
        first, the last 50): {"at", "run", "text", "step"}, the text being the case's "last_event" when the run gave
        one, else what changed ("Opened as <kind>", "Moved to <step>", "Closed"). A case's page on the board shows it.
        A case may also carry "did": [{"step", "text", "at"}], one per step the run saw happen (what that step did, in
        a few words, and when, from the email or message): each becomes its own history line at that step, so the
        case page shows what each done step did, not its usual description. "did" itself is never stored. --set writes top-level fields the same way
        (e.g. a kind's "seen" count: '{"kinds": {"Plan changes": {"seen": 3}}}', merged one level down).
        In test mode (test_mode.py on) nothing is written: it prints what it would have written.
        Each touched case also gets "version": the skill version the run used (its done-list row), so a case says
        which version of its kind's path it is on.
    case_file.py move <file> --skill <skill> --version <vN> [--check]
        Publish moves every open case to the new version: each gets "version", and a "clash" when its kind or its
        step is no longer in the skill's kind files (it stays where it was, flagged on the board for you); a clash
        that is gone is cleared. --check prints what would move, writing nothing.

    case_file.py set --skill <skill> --key <case> [--step "<step>" --mode own|ask|off|mine] [--note "<text>"]
                     [--way "<another way>"|path] [--kind "<kind>"] [--close|--reopen] [--file <cases.json>]
        A change you make to one case by hand (the case page's switches, through the dispatcher's "delegate case …"
        line): your choices for this case only, kept on it and read by its next run, never by the skill's kinds.
        --mode at a step of its kind: own (goes on its own), ask (asks you first), off (doesn't do it), mine (you do
        it; it waits on you there); a step whose kind says it always asks starts on ask and can still be switched,
        but an action under the skill's `## Always asks` still waits for your yes. --note: what
        to do differently, for its next run (at --step when given). --way: one of its kind's other ways (path: back
        to the usual one). --kind: another kind, the case starting again at that kind's first step. Each change adds
        a line by you to its history. Checked against the published kind files; in test mode nothing is written.
    case_file.py waiting --skill <skill> --key <case> [--file <cases.json>]
        The run this case waits on you in: the newest run in its history whose newest attempt ended needs_user, with
        what it waits for ({"wf", "attempt", "run", "waiting"}), or {"wf": null, "why": ...}.

Prints one JSON object: what it did, or {"error": ...}.
"""
import argparse
import datetime as dt
import fcntl
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402


def out(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False, indent=1))
    sys.exit(code)


def locked(path):
    fh = open(path + ".lock", "a+")
    fcntl.flock(fh, fcntl.LOCK_EX)   # waits for any other run writing this file
    return fh


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {"cases": []}


def merge(old, new):
    """new's fields over old's, one level down for dicts (a kind's fields)."""
    for k, v in new.items():
        if isinstance(v, dict) and isinstance(old.get(k), dict):
            for k2, v2 in v.items():
                if isinstance(v2, dict) and isinstance(old[k].get(k2), dict):
                    old[k][k2].update(v2)
                else:
                    old[k][k2] = v2
        else:
            old[k] = v
    return old


HISTORY_MAX = 50


def history_text(old, new):
    """One line for a case's history: what the run said happened, else what changed."""
    if new.get("last_event"):
        return new["last_event"]
    if old is None:
        return "Opened" + (f" as {new['kind']}" if new.get("kind") else "")
    if new.get("status") == "closed" and old.get("status") != "closed":
        return "Closed"
    if new.get("step") and new["step"] != old.get("step"):
        return f"Moved to {new['step']}"
    if new.get("kind") and new["kind"] != old.get("kind"):
        return f"Moved to the kind {new['kind']}"
    return "Updated"


def test_mode():
    try:
        import test_mode as T
        return T.state() is not None
    except Exception:
        return False


def run_version(run):
    """The skill version a run used, from its done-list row ("version"), or None."""
    try:
        with open(paths.DONE_LIST, encoding="utf-8") as fh:
            rows = [json.loads(x) for x in fh if x.strip()]
    except (OSError, ValueError):
        return None
    for r in reversed(rows):
        if r.get("trace") == run + ".jsonl" and r.get("version"):
            return r["version"]
    return None


def cmd_update(a):
    try:
        cases = json.loads(a.cases or "[]")
        top = json.loads(a.set or "{}")
    except ValueError as e:
        out({"error": f"--cases and --set must be JSON: {e}"}, 1)
    if not isinstance(cases, list) or any(not isinstance(c, dict) or not c.get("key") for c in cases):
        out({"error": "--cases must be a list of cases, each with its \"key\""}, 1)
    now = dt.datetime.now().isoformat(timespec="minutes")
    if test_mode():
        out({"test": True, "written": False, "would_update": [c["key"] for c in cases], "would_set": list(top)})
    path = os.path.abspath(a.file)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lk = locked(path)
    try:
        d = load(path)
        merge(d, top)
        by = {c.get("key"): c for c in d.setdefault("cases", []) if isinstance(c, dict)}
        added, changed, dated = [], [], []
        ver = run_version(a.run)
        for c in cases:
            c = dict(c, last_run=a.run, updated=now, **({"version": ver} if ver else {}))
            c.pop("history", None)  # history is only ever added to, here
            did = c.pop("did", None) or []   # what each step it saw happen did: one line each, under that step
            old = by.get(c["key"])
            now_ = dict(old or {}, **c)
            if str(now_.get("status") or "open").lower() != "closed" and now_.get("waiting_on") and not now_.get("due"):
                c["due"] = after_days(3)   # someone owes something and no date was given: the list chases it then
                dated.append({"key": c["key"], "due": c["due"]})
            line = {"at": now, "run": a.run, "text": history_text(old, c)}
            if old and old.get("last_event") and not c.get("last_event"):
                c["last_event"] = line["text"]   # never the last run's words ("waiting for your yes") after it moved on
            if c.get("step"):
                line["step"] = c["step"]
            lines = [{"at": str(x.get("at") or now), "run": a.run, "text": str(x["text"]).strip(), "step": str(x["step"])}
                     for x in did if isinstance(x, dict) and x.get("step") and str(x.get("text") or "").strip()]
            lines.sort(key=lambda x: x["at"], reverse=True)
            if old is not None:
                old.update(c)
                old["history"] = ([line] + lines + (old.get("history") or []))[:HISTORY_MAX]
                changed.append(c["key"])
            else:
                c["history"] = [line] + lines
                d["cases"].append(c)
                added.append(c["key"])
        d["updated"] = now
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    finally:
        fcntl.flock(lk, fcntl.LOCK_UN)
        lk.close()
    out({"file": paths.rel(path), "changed": changed, "added": added, "cases": len(d["cases"]),
         **({"due_set": dated} if dated else {})})


def after_days(n, day=None):
    """The date n working days from today, as the case file writes dates."""
    d = day or dt.date.today()
    while n:
        d += dt.timedelta(days=1)
        n -= d.weekday() < 5
    return d.isoformat()


CARRIED = ("drafts", "call", "sub", "new_to_me")
TRAIL_KEYS = ("step", "at", "text", "details", "quote", "files", "tone")
TRAIL_MAX = 200


def carry(path, key, case, run, waiting):
    """run_item.py end: what a case's report-back says for the board (Core steps UI) onto the case file, under the
    lock: "drafts" (what goes out at the step it waits for your yes on, word for word: what you approve is what is
    sent), "call" (its own call off the usual path), "sub" (the sub-step it is on) and "new_to_me"; and its "trail"
    lines (what happened at each step it moved), added to the case's trail with this run. A run that no
    longer waits on you clears its drafts; a sub-step it no longer names is cleared. No history line (the workflow's
    own update writes that). Returns the fields written, or None when the case isn't in the file."""
    if not path or test_mode():
        return None
    lk = locked(path)
    try:
        d = load(path)
        c = next((x for x in d.get("cases") or [] if isinstance(x, dict) and x.get("key") == key), None)
        if c is None:
            return None
        put = {k: case[k] for k in CARRIED if k in case}
        now = dt.datetime.now().isoformat(timespec="minutes")
        new = [dict({k: x[k] for k in TRAIL_KEYS if x.get(k)}, run=run, at=x.get("at") or now)
               for x in case.get("trail") or [] if isinstance(x, dict) and x.get("step") and x.get("text")]
        if new:   # what happened at each step, oldest first, kept across runs (a rerun's lines replace its own)
            c["trail"] = ([x for x in c.get("trail") or [] if x.get("run") != run] + new)[-TRAIL_MAX:]
        if (not waiting or case.get("replaces")) and "drafts" not in put:   # "replaces": the old draft is off, even when
            # this run waits on you for something else (closing the job)
            put["drafts"] = []
        put.setdefault("sub", None)
        for k, v in put.items():
            if v is None or v == []:
                c.pop(k, None)
            else:
                c[k] = v
        if not waiting and str(c.get("waiting_on") or "").strip().lower() == "you" and re.search(
                r"\byes\b", str(c.get("owed") or ""), re.I):
            c["owed"] = "what to do next"   # the yes or no it asked for was given (a "no" moves nothing on)
            if new:
                c["last_event"] = str(new[-1]["text"])
        c["last_run"] = run
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return sorted(put)
    finally:
        fcntl.flock(lk, fcntl.LOCK_UN)
        lk.close()


def cmd_move(a):
    import skill_kinds
    paths_of = {k["label"]: [st["label"] for st in k.get("steps") or []] for k in skill_kinds.kinds(a.skill)}
    path = os.path.abspath(a.file)
    if not os.path.exists(path):
        out({"moved": 0, "clashes": [], "note": f"no case file at {paths.rel(path)}"})
    now = dt.datetime.now().isoformat(timespec="minutes")
    lk = locked(path)
    try:
        d = load(path)
        moved, clashes = [], []
        for c in d.get("cases") or []:
            if not isinstance(c, dict) or c.get("status") == "closed":
                continue
            why = None
            if c.get("kind") and paths_of and c["kind"] not in paths_of:
                why = f"its kind {c['kind']!r} is no longer one of the kinds"
            elif c.get("step") and c.get("kind") in paths_of and c["step"] not in paths_of[c["kind"]]:
                why = f"its step {c['step']!r} is no longer on the {c['kind']} path"
            if why:
                clashes.append({"key": c.get("key"), "why": why})
            if a.check:
                moved.append(c.get("key"))
                continue
            was = c.get("version")
            c["version"] = a.version
            if why:
                c["clash"] = why
            else:
                c.pop("clash", None)
            line = {"at": now, "run": "publish", "text": f"Moved to {a.version}" + (f": {why}" if why else "")}
            c["history"] = ([line] + (c.get("history") or []))[:HISTORY_MAX] if was != a.version else c.get("history")
            moved.append(c.get("key"))
        if not a.check:
            tmp = f"{path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(d, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
    finally:
        fcntl.flock(lk, fcntl.LOCK_UN)
        lk.close()
    out({"file": paths.rel(path), "version": a.version, "moved": len(moved), "clashes": clashes,
         **({"check": True} if a.check else {})})


MODES = {"own": "goes on its own", "ask": "asks you first", "off": "doesn't do it", "mine": "you do it"}


def _file_for(a):
    if getattr(a, "file", None):
        return os.path.abspath(a.file)
    import skill_kinds
    f = skill_kinds.case_file(a.skill)
    if not f:
        out({"error": f"{a.skill} keeps no case file (its ## Kept data names none)"}, 1)
    return f


def _kinds(skill):
    import skill_kinds
    try:
        import skill_history
        folder = skill_history.published(skill).get("folder")
    except (Exception, SystemExit):
        folder = None
    return {k["label"]: k for k in skill_kinds.kinds(skill, folder)}


def cmd_set(a):
    path = _file_for(a)
    if not os.path.exists(path):
        out({"error": f"no case file at {paths.rel(path)}"}, 1)
    K = _kinds(a.skill)
    now = dt.datetime.now().isoformat(timespec="minutes")
    lk = locked(path)
    try:
        d = load(path)
        c = next((x for x in d.get("cases") or [] if isinstance(x, dict) and x.get("key") == a.key), None)
        if c is None:
            out({"error": f"no case {a.key!r} in {paths.rel(path)}"}, 1)
        kind = K.get(c.get("kind") or "")
        steps = {x["label"]: x for st in (kind or {}).get("steps") or [] for x in [st] + (st.get("kids") or [])}
        for w in (kind or {}).get("ways") or []:
            for st in w.get("steps") or []:
                steps.setdefault(st["label"], st)
        said = []
        if a.step and a.step not in steps and a.step != c.get("step"):
            out({"error": f"{a.step!r} is no step of {c.get('kind')!r}", "steps": list(steps)}, 1)
        if a.mode:
            if not a.step:
                out({"error": "--mode needs --step"}, 1)
            # a step its kind always asks at starts on "ask me first" and can still be switched for this case
            # (Core steps UI); the skill's own `## Always asks` actions still wait for a yes (skill_kinds.needs_yes)
            modes = c.setdefault("modes", {})
            if modes.get(a.step) != a.mode:
                modes[a.step] = a.mode
                said.append(f"at {a.step}, it {MODES[a.mode]}")
        if a.note:
            c.setdefault("notes", []).append({"at": now, "step": a.step or "", "text": a.note})
            said.append((f"at {a.step}: " if a.step else "noted: ") + a.note)
        if a.way:
            ways = [w["label"] for w in (kind or {}).get("ways") or []]
            if a.way == "path":   # also undoes its own call (Core steps UI's "Undo this call")
                had = c.pop("way", None)
                call = c.pop("call", None)
                if had or call:
                    said.append("back on the usual path" + (f" (its call undone: {call.get('title')})"
                                                             if isinstance(call, dict) and call.get("title") else ""))
            elif a.way not in ways:
                out({"error": f"{a.way!r} is no other way of {c.get('kind')!r}", "ways": ways}, 1)
            elif c.get("way") != a.way:
                c["way"] = a.way
                said.append(f"takes another way: {a.way}")
        if a.kind:
            if a.kind not in K:
                out({"error": f"{a.kind!r} is no kind", "kinds": list(K)}, 1)
            if c.get("kind") != a.kind:
                first = ((K[a.kind].get("steps") or [{}])[0]).get("label") or ""
                c["kind"], c["step"] = a.kind, first
                for f in ("modes", "way", "clash"):
                    c.pop(f, None)
                said.append(f"moved to the kind {a.kind}, at {first}")
        if a.close and c.get("status") != "closed":
            c["status"], c["closed"] = "closed", now[:10]
            said.append("closed: no longer tracked")
        if a.reopen and c.get("status") == "closed":
            c["status"] = "open"
            c.pop("closed", None)
            said.append("opened again")
        if not said:
            out({"key": a.key, "changed": [], "note": "nothing to change: it is already so"})
        line = {"at": now, "by": "you", "text": "You: " + "; ".join(said)}
        c["history"] = ([line] + (c.get("history") or []))[:HISTORY_MAX]
        c["updated"] = now
        if test_mode():
            out({"test_mode": True, "would_write": {"key": a.key, "changed": said}})
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    finally:
        fcntl.flock(lk, fcntl.LOCK_UN)
        lk.close()
    out({"key": a.key, "file": paths.rel(path), "changed": said,
         "modes": c.get("modes") or {}, "notes": len(c.get("notes") or [])})


def cmd_waiting(a):
    """The run that waits for a yes on this case, by the same rule the board uses (waiting.py)."""
    import run_item
    import waiting
    path = _file_for(a)
    c = next((x for x in load(path).get("cases") or [] if isinstance(x, dict) and x.get("key") == a.key), None)
    if c is None:
        out({"error": f"no case {a.key!r} in {paths.rel(path)}"}, 1)
    r = max(run_item.still_waiting(a.skill, a.key, ""), key=lambda x: x.get("started") or 0, default=None)
    if r is None:
        out({"key": a.key, "wf": None, "why": "no run waits on you for this case"})
    out({"key": a.key, "wf": r["wf"], "attempt": r.get("attempt") or 1, "run": r["id"],
         "waiting": (r.get("end") or {}).get("waiting") or ""})


def cmd_read(a):
    path = os.path.abspath(a.file)
    if not os.path.exists(path):
        out({"error": f"no case file at {paths.rel(path)}"}, 1)
    lk = locked(path)
    try:
        print(json.dumps(load(path), ensure_ascii=False, indent=1))
    finally:
        fcntl.flock(lk, fcntl.LOCK_UN)
        lk.close()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("read")
    r.add_argument("file")
    u = sub.add_parser("update")
    u.add_argument("file")
    u.add_argument("--run", required=True)
    u.add_argument("--cases")
    u.add_argument("--set")
    m = sub.add_parser("move")
    m.add_argument("file")
    m.add_argument("--skill", required=True)
    m.add_argument("--version", required=True)
    m.add_argument("--check", action="store_true")
    st = sub.add_parser("set")
    st.add_argument("--skill", required=True)
    st.add_argument("--key", required=True)
    st.add_argument("--file")
    st.add_argument("--step")
    st.add_argument("--mode", choices=sorted(MODES))
    st.add_argument("--note")
    st.add_argument("--way")
    st.add_argument("--kind")
    st.add_argument("--close", action="store_true")
    st.add_argument("--reopen", action="store_true")
    w = sub.add_parser("waiting")
    w.add_argument("--skill", required=True)
    w.add_argument("--key", required=True)
    w.add_argument("--file")
    a = p.parse_args()
    {"read": cmd_read, "update": cmd_update, "move": cmd_move, "set": cmd_set, "waiting": cmd_waiting}[a.cmd](a)


if __name__ == "__main__":
    main()
