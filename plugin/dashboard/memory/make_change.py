"""An update's fast path: the bookkeeping of make-change.md in one call per stage, so the chat writes only the words.

For an update whose changes are wording in steps the workflow already has (the usual one: "it drafted X, you did Y").
Anything else (a new step, path or kind, a change across parts, taking unticked changes out) takes the full route in
make-change.md.

    python3 -I make_change.py draft <idea folder> --edits '<json>'
        edits: [{"what": "<the change, as make.json names it>", "step": "<a step's title, exactly>",
                 "add": "<sentences to add to its text>"} | {..., "replace": "<old words>", "with": "<new words>"}]
        Marks Read done, opens the workflow's change file, puts each edit into its step's text (an "add" goes before
        the step's closing "Never send." when it has one, else at the end), applies it as one draft with a note,
        summary and details made from make.json, and runs its checks. make.json's rows and status follow along; a
        failed check stops with "status": "stopped" and why. Prints {"ok", "version", "steps", "next"}.

    python3 -I make_change.py implement <idea folder>
        The Implement button's work, once make.json has "implement": checks the draft against earlier runs, publishes
        it with a note naming the changes, records each change as made in the folder, and finishes make.json. Stops
        (and says so) when changes were unticked, or when there are earlier real runs to review: those take the full
        route.

The try sits between them: try_case.py (next to paths.py), then make.json's "tried" on each change.
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
sys.path.insert(0, SCRIPTS)
import paths  # noqa: E402


class Stop(Exception):
    pass


def load(folder):
    p = os.path.join(os.path.expanduser(folder), "make.json")
    with open(p, encoding="utf-8") as f:
        return p, json.load(f)


def save(p, m):
    m["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(m, f, indent=1, ensure_ascii=False)
    os.replace(p + ".tmp", p)


def row(plan, i, st, d=None):
    if i < len(plan):
        plan[i]["st"] = st
        if d:
            plan[i]["d"] = d


def run(script, *args, folder=SCRIPTS):
    r = subprocess.run([sys.executable, "-I", os.path.join(folder, script), *args], capture_output=True, text=True)
    try:
        return r.returncode, json.loads(r.stdout) if r.stdout.strip().startswith("{") else {}, (r.stderr or r.stdout).strip()
    except ValueError:
        return r.returncode, {}, (r.stderr or r.stdout).strip()


def next_version(v):
    try:
        return f"v{int(str(v).lstrip('v')) + 1}"
    except ValueError:
        return ""


def latest(skill):
    """The skill's newest published version ("v3"), from its history; "" when it can't be read."""
    try:
        import skill_history
        v = (skill_history.versions() or {}).get(skill) or []
        return v[-1].get("v", "") if v else ""
    except (Exception, SystemExit):
        return ""


def who(c):
    s = (c.get("seen") or [{}])[0]
    return ", ".join(x for x in (s.get("case", ""), s.get("at", "")) if x)


def draft(folder, edits):
    p, m = load(folder)
    plan = m.setdefault("plan", [])
    try:
        if not isinstance(edits, list) or not edits:
            raise Stop("--edits needs a list of {what, step, add | replace+with}")
        m.update(status="running", now="Writing it into a draft")
        row(plan, 0, "done", "; ".join(who(c) for c in m.get("changes") or [] if who(c))[:120] or "Read the times you did it")
        row(plan, 1, "now")
        save(p, m)
        skill = m["skill"]
        code, o, err = run("change_workflow.py", "open", skill)
        if code or not o.get("opened"):
            raise Stop(f"couldn't open {skill}: {o.get('error') or err[-200:]}")
        ch_path = o["opened"]
        with open(ch_path, encoding="utf-8") as f:
            ch = json.load(f)
        by = {s.get("title"): s for s in ch.get("steps") or []}
        keys = {}
        for e in edits:
            s = by.get(e.get("step"))
            if not s:
                raise Stop(f"no step titled {e.get('step')!r}: use one of {list(by)}")
            t = s.get("text") or ""
            if e.get("add"):
                add = " " + " ".join(str(e["add"]).split())
                end = " Never send."
                s["text"] = t[:-len(end)] + add + end if t.endswith(end) else t.rstrip() + add
            elif e.get("replace") is not None:
                if t.count(e["replace"]) != 1:
                    raise Stop(f"{e['replace']!r} is not in {e['step']!r} exactly once")
                s["text"] = t.replace(e["replace"], str(e.get("with", "")))
            else:
                raise Stop("each edit needs \"add\", or \"replace\" and \"with\"")
            keys.setdefault(e.get("what", ""), []).append(s.get("key"))
        with open(ch_path, "w", encoding="utf-8") as f:
            json.dump(ch, f, indent=1, ensure_ascii=False)
        changes = [c for c in m.get("changes") or [] if c.get("what") not in (m.get("left_out") or [])]
        details = [{"kind": "changed", "s": c["what"][:60], "t": f"{c.get('step', '')}: {c['what']}",
                    "why": "You did it by hand: " + "; ".join(f"{x.get('case', '')} {x.get('at', '')}: {x.get('did', '')}".strip()
                                                              for x in c.get("seen") or []),
                    "keys": [k for k in keys.get(c["what"], []) if k] or [k for ks in keys.values() for k in ks if k][:1]}
                   for c in changes]
        dp = os.path.join(os.path.expanduser(folder), "make-details.json")
        with open(dp, "w", encoding="utf-8") as f:
            json.dump(details, f, indent=1, ensure_ascii=False)
        note = "; ".join(c["what"] for c in changes)[:200]
        code, o, err = run("change_workflow.py", "apply", skill, "--note", note, "--summary", note, "--details", dp)
        if code or o.get("error"):
            raise Stop(o.get("error") or err[-300:])
        ver = next_version(latest(skill) or m.get("base"))   # its history, not the page's base: that can lag a version
                                                              # published since (the finder's list was older)
        m["version"] = ver
        row(plan, 1, "done", "; ".join(f"{e['step']}" for e in edits))
        if o.get("errors") or o.get("checkpoint") not in ("ok", None):
            row(plan, 2, "stopped", "; ".join(o.get("errors") or [str(o.get("checkpoint"))])[:200])
            raise Stop("its checks: " + "; ".join(o.get("errors") or [str(o.get("checkpoint"))])[:300])
        row(plan, 2, "done", "Quick build clean")
        row(plan, 3, "now")
        m["now"] = "Trying it on its case"
        save(p, m)
        return {"ok": True, "version": ver, "steps": o.get("steps"), "page": o.get("page"),
                "next": "try it held back on each change's case: try_case.py (next to paths.py), then "
                        "make_change.py tried <folder> '<{what: tried}>'"}
    except (Stop, KeyError) as e:
        m.update(status="stopped", why=str(e), now="")
        save(p, m)
        return {"ok": False, "why": str(e)}


def tried(folder, said):
    """{what: "<what the draft did on its case, starting with the case's name>"} (or {what: {"already": "…"}}):
    sets each change's tried (or already), and finishes the deep dive."""
    p, m = load(folder)
    for c in m.get("changes") or []:
        v = said.get(c.get("what"))
        if isinstance(v, dict) and v.get("already"):
            c["already"] = v["already"]
        elif v:
            c["tried"] = str(v)
    plan = m.get("plan") or []
    row(plan, 3, "done", "; ".join(str(c.get("tried") or c.get("already") or "") for c in m.get("changes") or [])[:160])
    m.update(status="done", now="")
    save(p, m)
    return {"ok": True, "next": "Ready. Press See what I'd change on the page."}


def implement(folder):
    p, m = load(folder)
    im = m.get("implement") or {}
    plan = im.get("plan") or []

    def put(**k):
        im.update(k)
        im["updated"] = dt.datetime.now().isoformat(timespec="seconds")
        m["implement"] = im
        save(p, m)
    try:
        if not im:
            raise Stop("no Implement yet: the page's Implement button starts it")
        if im.get("off"):
            raise Stop("changes were unticked: take them out through the full route (make-change.md, Implement 1)")
        skill = m["skill"]
        put(status="running", now="Checking it against earlier runs")
        code, o, err = run("skill_history.py", "prepare", skill)
        if code:
            raise Stop("prepare: " + err[-200:])
        real = [r for r in ((o.get("runs") or {}).get("runs") or []) if not r.get("test") and not r.get("try")]
        if real:
            raise Stop(f"{len(real)} earlier real runs to review: take the full route (the architect's Validate)")
        rv = {skill: {"against": 0, "same": 0, "might": 0, "will": 0, "summary": "no earlier real runs to check against",
                      "note": "no earlier real runs to check against; tried on " + ", ".join(
                          (c.get("seen") or [{}])[0].get("case", "") for c in m.get("changes") or []), "runs": []}}
        rp = os.path.join(os.path.expanduser(folder), "make-review.json")
        with open(rp, "w", encoding="utf-8") as f:
            json.dump(rv, f, ensure_ascii=False)
        for args in (["--review", rp], ["--review", rp, "--confirm"]):
            code, _, err = run("skill_history.py", "pending", skill, *args)
            if code:
                raise Stop("review: " + err[-200:])
        steps = [t for t in plan if t.get("t", "").startswith("Checked")]
        if steps:
            steps[0].update(st="done", d="No earlier real runs to check against; nothing stops happening")
        put(now=f"Publishing {m.get('version') or 'it'}")
        what = [c["what"] for c in m.get("changes") or [] if not c.get("already")]
        ver = m.get("version") or ""
        note = (ver + ": " if ver else "") + "; ".join(what)
        code, _, err = run("skill_history.py", "save", "--via", "architect", "--message", note[:200], "--only", skill,
                           "--note", f"{skill}={'; '.join(what)}.")
        if code:
            raise Stop("save: " + err[-200:])
        for w in what:
            run("made.py", os.path.expanduser(folder), skill, "--summary", w, folder=HERE)
        run("build_workflows.py")
        for t in plan:
            if t.get("t", "").startswith("Published"):
                t.update(st="done", d=note[:120])
            if t.get("t", "").startswith("Opened"):
                t.update(st="done", d="Opened on the Builder")
        m["published"] = ver
        put(status="done", now="")
        try:
            with open(os.path.join(os.path.expanduser(folder), "agent.json"), encoding="utf-8") as f:
                bid = (json.load(f).get("improves") or {}).get("board_id") or ""
        except (OSError, ValueError):
            bid = ""
        return {"ok": True, "published": ver, "page": f"workflow-viewer.html?w={bid}",
                "next": f"{m.get('title', '')} {ver} is live."}
    except (Stop, KeyError) as e:
        put(status="stopped", why=str(e), now="")
        return {"ok": False, "why": str(e)}


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("draft")
    d.add_argument("folder")
    d.add_argument("--edits", required=True)
    t = sub.add_parser("tried")
    t.add_argument("folder")
    t.add_argument("said")
    i = sub.add_parser("implement")
    i.add_argument("folder")
    a = ap.parse_args(argv)
    out = (draft(a.folder, json.loads(a.edits)) if a.cmd == "draft" else tried(a.folder, json.loads(a.said))
           if a.cmd == "tried" else implement(a.folder))
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
