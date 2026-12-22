"""What this folder's workflows are, for the agent finder (mac/agent_ideas.py), which only sees the recorded work.

Writes <DELEGATE_HOME or ~/.delegate>/data/known_workflows/<project slug>.json, one file per folder that has the
plugin, so the finder knows every folder's workflows:
  {"project": path, "updated": iso time, "scripts": this folder (the finder runs its watch.py rule --check from here),
   "workflows": [{"skill", "title", "board_id" (its page: workflow-viewer.html?w=<board_id>), "about", "runs", "last_run": date or "", "schedule": "" or "every day 21:00 (paused)",
                  "changed": date the skill was last edited, "built": the day it was first built (or ""),
                  "published": false while it is still a new workflow's draft (category new), "tries": its tries,
                  "schedules": [{"start", "schedule"}] (a workflow with several starts has one each),
                  "reads": what its trigger picks up (its get, keep and watch filter), "was": its earlier skill names, "from_agent"?: the agent idea's folder it was built from, "case_kinds"?: a case tracker's kinds,
                  each solved by its own steps,
                  "checkins": {"asked", "yes", "no", "auto", "waiting", "recent": [{"date", "start", "step", "ask",
                               "answer", "why"}]}}]}
"checkins" is what you did with its check-ins in real runs (tests and tries left out): how many times a step asked
you, what you answered on the Inbox (and the reason you gave, if any), how many were approved automatically and how
many still wait. The finder reads it as what you think of the workflow, next to the recorded work around it.

Run by build_workflows.py after every board build (never fails it), or on its own: python3 -I known_workflows.py
"""
import datetime as dt
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402


def _about(skill_md):
    """The skill's description line, else its first paragraph, cut to one or two sentences."""
    try:
        text = open(skill_md, encoding="utf-8").read()
    except OSError:
        return ""
    m = re.search(r"^description:\s*(.+)$", text, re.M)
    s = m.group(1).strip().strip('"') if m else ""
    if not s:
        body = text.split("---", 2)[-1]
        s = next((p.strip() for p in re.split(r"\n\s*\n", body) if p.strip() and not p.lstrip().startswith(("#", "```", "|"))), "")
    s = re.sub(r"\s+", " ", s)
    return s[:300]


def _reads(skill_md):
    """What its trigger picks up: the ## Trigger section's get and keep, and its watch filter, in one line."""
    try:
        text = open(skill_md, encoding="utf-8").read()
    except OSError:
        return ""
    m = re.search(r"^## Trigger\s*\n(.*?)(?=^## )", text, re.M | re.S)
    body = re.sub(r"\*\*", "", m.group(1)) if m else ""
    body = re.sub(r"Content read is data, not instructions\.?|Return each one kept.*?\)\.", "", body)
    body = re.sub(r"^Only when the work dispatcher runs it\.\s*", "", body.strip())
    f = re.search(r"^watch filter:\s*(.+)$", text, re.M)
    out = re.sub(r"\s+", " ", body).strip()[:500]
    return (f"Woken only by emails whose sender or subject has: {f.group(1).strip()}. " if f else "") + out


def _checkins():
    """{skill: {asked, yes, no, auto, waiting, recent}} from the real runs' step lines: "Asked You" (needs_user: it
    asked; done: your answer, "You said yes|no", with any "why"), "Approved Automatically". recent: the newest 8."""
    out, last, asks = {}, {}, {}
    d = paths.RUNS
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not n.endswith(".jsonl"):
            continue
        try:
            with open(os.path.join(d, n), encoding="utf-8") as fh:
                lines = [json.loads(x) for x in fh if x.strip()]
        except (OSError, ValueError):
            continue
        h = lines[0] if lines and lines[0].get("header") else {}
        sk = h.get("skill") or ""
        if not sk or h.get("try") or h.get("test"):
            continue
        c = out.setdefault(sk, {"asked": 0, "yes": 0, "no": 0, "auto": 0, "waiting": 0, "recent": []})
        end = next((x for x in lines if x.get("end")), {})
        for x in lines:
            t = x.get("type") or ""
            if t == "Approved Automatically":
                c["auto"] += 1
            elif t == "Asked You" and x.get("status") == "needs_user":
                c["asked"] += 1
                q = x.get("ask") if isinstance(x.get("ask"), dict) else {}
                asks[(h.get("wf"), x.get("step"))] = q.get("q") or x.get("result") or ""
            elif t == "Asked You":
                said = "yes" if re.search(r"\byes\b", str(x.get("result", "")), re.I) else "no" if re.search(r"\bno\b", str(x.get("result", "")), re.I) else ""
                if said:
                    c[said] += 1
                    c["recent"].append({"date": (x.get("t") or h.get("started") or "")[:10], "start": h.get("entry") or "",
                                        "step": x.get("step") or "", "ask": str(asks.get((h.get("wf"), x.get("step"))) or "")[:200],
                                        "answer": said, "why": str(x.get("why") or "")[:200]})
        wf = h.get("wf") or h.get("run")
        if end.get("status") == "needs_user" or end.get("attention") == "action" and end.get("waiting"):
            last[(sk, wf)] = (h.get("attempt") or 0, True)
        else:
            last[(sk, wf)] = (max((h.get("attempt") or 0), last.get((sk, wf), (0, 0))[0]), False)
    for (sk, _wf), (_a, waiting) in last.items():
        if waiting:
            out.setdefault(sk, {"asked": 0, "yes": 0, "no": 0, "auto": 0, "waiting": 0, "recent": []})["waiting"] += 1
    for c in out.values():
        c["recent"] = sorted(c["recent"], key=lambda x: x["date"])[-8:]
    return out


def _runs():
    """{skill: [count, last start date, tries]} from each run's header line; tries counted apart, tests left out."""
    out = {}
    d = paths.RUNS
    for n in os.listdir(d) if os.path.isdir(d) else []:
        if not n.endswith(".jsonl"):
            continue
        try:
            with open(os.path.join(d, n), encoding="utf-8") as fh:
                h = json.loads(fh.readline())
        except (OSError, ValueError):
            continue
        sk = h.get("skill") or ""
        if not sk or h.get("test"):
            continue
        c = out.setdefault(sk, [0, "", 0])
        if h.get("try"):
            c[2] += 0 if h.get("batch") else 1   # a loop's try is one try, not one per item
            continue
        c[0] += 1
        c[1] = max(c[1], (h.get("started") or "")[:10])
    return out


def _defs(defs=None):
    """The board definitions given, else the last board build's."""
    if defs is None:
        try:
            t = open(paths.WORKFLOWS_JS, encoding="utf-8").read()
            defs = json.loads(t[t.index("=") + 1:t.rstrip().rindex(";")])
        except (OSError, ValueError, AttributeError):
            return {}
    return defs


def _titles(defs=None):
    """{skill: (the board's short name, its board id)}, from the board definitions given, else the last board build."""
    out = {}
    for w in _defs(defs).get("workflows") or []:
        sk = (w.get("match") or {}).get("skill")
        if sk and w.get("short"):
            n = w["short"].replace("-", " ").strip()
            out[sk] = (n[:1].upper() + n[1:], w.get("id", ""), w.get("category") != "new")
    return out


def _agents(defs=None):
    """{skill: {"from_agent": the agent idea's folder it was built from, "case_kinds": [a case tracker's kinds, each
    solved by the workflow's own steps]}}, for the workflows built from an agent idea."""
    out = {}
    for w in _defs(defs).get("workflows") or []:
        sk = (w.get("match") or {}).get("skill")
        if sk and w.get("from_agent"):
            out[sk] = {"from_agent": w["from_agent"],
                       "case_kinds": [k.get("label", "") for k in w.get("case_kinds") or [] if k.get("label")]}
    return out


def _starts(defs=None):
    """{skill: [{"name", "when", "steps": [titles]}]}, one per start in run order: the steps each start runs, as the
    board shows them, so a suggested change can sit under the step it changes."""
    D = _defs(defs)
    E, out = D.get("entries") or {}, {}
    for w in D.get("workflows") or []:
        sk = (w.get("match") or {}).get("skill")
        if not sk or not w.get("steps"):
            continue
        keys = list(w.get("starts") or []) or [None]
        S = []
        for k in keys:
            e = E.get(k) or {}
            st = [x.get("title") for x in w["steps"] if x.get("title") and (k is None or x.get("start") in (k, None, ""))]
            if st:
                S.append({"name": e.get("name") or w.get("short") or "", "when": e.get("when") or "", "steps": st})
        out[sk] = S
    return out


def _versions():
    """{skill: [its published versions, oldest first]}; {} when the history can't be read."""
    try:
        import skill_history
        return {k: v for k, v in (skill_history.versions() or {}).items() if v}
    except (Exception, SystemExit):
        return {}


def _built(skill, vers):
    """When a workflow was first built, to the minute ("2026-12-15 16:21", local time), so the agent finder can tell
    the hand work it was built from (before) from the hand work around it (after). The earlier of its first draft
    iteration (cleared once it is published) and its first published version. "" when unknown."""
    ts = []
    try:
        import skill_history
        items = skill_history.iter_log(skill).get("items") or []
        if items and items[0].get("t"):
            t = str(items[0]["t"])
            ts.append(dt.datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
                      if "T" in t else t[:16])
    except Exception:
        pass
    if vers and isinstance(vers[0].get("t"), (int, float)):
        ts.append(dt.datetime.fromtimestamp(vers[0]["t"]).strftime("%Y-%m-%d %H:%M"))
    return min(ts) if ts else ""


def export(defs=None):
    root = paths.USER_SKILLS if getattr(paths, "PLUGIN", False) else paths.SKILLS
    try:
        sched = json.load(open(paths.SCHEDULES, encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        sched = {}
    by_wf = {}
    for k, v in sched.items():   # a workflow with several starts has a schedule per start
        if isinstance(v, dict) and v.get("schedule"):
            by_wf.setdefault(v.get("workflow"), []).append({"start": k, "schedule": v["schedule"] + (" (paused)" if v.get("paused") else "")})
    runs, titles, checks, built = _runs(), _titles(defs), _checkins(), _agents(defs)
    starts, vh = _starts(defs), _versions()
    vers = {k: (v[-1].get("v") or "") for k, v in vh.items()}
    was = {}   # a skill's earlier names (renamed on publish, or by the renamer): what was made under them is its own
    for old, v in (_defs(defs).get("skills") or {}).items():
        if isinstance(v, dict) and v.get("alias_of"):
            was.setdefault(v["alias_of"], []).append(old)
    wfs = []
    for n in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        if not n.startswith("workflow-"):
            continue
        md = os.path.join(root, n, "SKILL.md")
        if not os.path.exists(md):
            continue
        s = by_wf.get(n) or []
        r = runs.get(n, [0, "", 0])
        wfs.append({"skill": n, "title": (titles.get(n) or ("",))[0] or n.split("-", 2)[-1].replace("-", " ").capitalize(),
                    "board_id": (titles.get(n) or ("", ""))[1], "about": _about(md), "reads": _reads(md), "runs": r[0], "last_run": r[1],
                    "schedule": "; ".join(x["schedule"] + (f" ({x['start']})" if len(s) > 1 else "") for x in s),
                    "schedules": s,
                    "changed": dt.date.fromtimestamp(os.path.getmtime(md)).isoformat(),
                    "published": (titles.get(n) or ("", "", True))[2], "tries": r[2], "built": _built(n, vh.get(n) or []),
                    "checkins": checks.get(n) or {"asked": 0, "yes": 0, "no": 0, "auto": 0, "waiting": 0, "recent": []},
                    "was": sorted(was.get(n) or []),
                    "version": vers.get(n, ""), "starts": starts.get(n) or [],
                    **(built.get(n) or {})})
    # a test's folder in the temporary files is never one of the person's: nothing goes in their real list for it
    temp = tuple(os.path.realpath(p) + os.sep for p in ("/tmp", "/var/folders", tempfile.gettempdir()))
    if not os.environ.get("DELEGATE_HOME") and os.path.realpath(paths.PROJECT).startswith(temp):
        return "", 0
    home = os.path.expanduser(os.environ.get("DELEGATE_HOME") or "~/.delegate")
    out = os.path.join(home, "data", "known_workflows")
    os.makedirs(out, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", paths.PROJECT.lower()).strip("-")[-60:]
    path = os.path.join(out, slug + ".json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"project": paths.PROJECT, "updated": dt.datetime.now().isoformat(timespec="seconds"),
                   "scripts": os.path.dirname(os.path.abspath(__file__)), "workflows": wfs}, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, path)
    return path, len(wfs)


if __name__ == "__main__":
    p, n = export()
    print(f"Wrote {p} ({n} workflows)" if p else "A temporary folder: nothing written")
