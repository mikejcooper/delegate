"""What this folder's workflows are, for the agent finder (mac/agent_ideas.py), which only sees the recorded work.

Writes <DELEGATE_HOME or ~/.delegate>/data/known_workflows/<project slug>.json, one file per folder that has the
plugin, so the finder knows every folder's workflows:
  {"project": path, "updated": iso time,
   "workflows": [{"skill", "title", "board_id" (its page: workflow-viewer.html?w=<board_id>), "about", "runs", "last_run": date or "", "schedule": "" or "every day 21:00 (paused)",
                  "changed": date the skill was last edited}]}

Run by build_workflows.py after every board build (never fails it), or on its own: python3 -I known_workflows.py
"""
import datetime as dt
import json
import os
import re
import sys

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


def _runs():
    """{skill: [count, last start date]} from each run's header line; tries and tests left out."""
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
        if not sk or h.get("try") or h.get("test"):
            continue
        c = out.setdefault(sk, [0, ""])
        c[0] += 1
        c[1] = max(c[1], (h.get("started") or "")[:10])
    return out


def _titles(defs=None):
    """{skill: (the board's short name, its board id)}, from the board definitions given, else the last board build."""
    if defs is None:
        try:
            t = open(paths.WORKFLOWS_JS, encoding="utf-8").read()
            defs = json.loads(t[t.index("=") + 1:t.rstrip().rindex(";")])
        except (OSError, ValueError, AttributeError):
            return {}
    out = {}
    for w in defs.get("workflows") or []:
        sk = (w.get("match") or {}).get("skill")
        if sk and w.get("short"):
            n = w["short"].replace("-", " ").strip()
            out[sk] = (n[:1].upper() + n[1:], w.get("id", ""))
    return out


def export(defs=None):
    root = paths.USER_SKILLS if getattr(paths, "PLUGIN", False) else paths.SKILLS
    try:
        sched = json.load(open(paths.SCHEDULES, encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        sched = {}
    by_wf = {v.get("workflow"): v for v in sched.values() if isinstance(v, dict)}
    runs, titles = _runs(), _titles(defs)
    wfs = []
    for n in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        if not n.startswith("workflow-"):
            continue
        md = os.path.join(root, n, "SKILL.md")
        if not os.path.exists(md):
            continue
        s = by_wf.get(n) or {}
        r = runs.get(n, [0, ""])
        wfs.append({"skill": n, "title": (titles.get(n) or ("",))[0] or n.split("-", 2)[-1].replace("-", " ").capitalize(),
                    "board_id": (titles.get(n) or ("", ""))[1], "about": _about(md), "runs": r[0], "last_run": r[1],
                    "schedule": (s.get("schedule", "") + (" (paused)" if s.get("paused") else "")) if s else "",
                    "changed": dt.date.fromtimestamp(os.path.getmtime(md)).isoformat()})
    home = os.path.expanduser(os.environ.get("DELEGATE_HOME") or "~/.delegate")
    out = os.path.join(home, "data", "known_workflows")
    os.makedirs(out, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", paths.PROJECT.lower()).strip("-")[-60:]
    path = os.path.join(out, slug + ".json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"project": paths.PROJECT, "updated": dt.datetime.now().isoformat(timespec="seconds"),
                   "workflows": wfs}, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, path)
    return path, len(wfs)


if __name__ == "__main__":
    p, n = export()
    print(f"Wrote {p} ({n} workflows)")
