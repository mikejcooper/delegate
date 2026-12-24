#!/usr/bin/env python3
"""Which Claude model runs a workflow and how much it thinks: the choice made on the Build page, beside "Workflow steps".

A run setting, like a schedule: kept in the data folder (config/models.json, {trigger id: "<model> <effort>"}; a model
alone, from before thinking levels, is on its own usual level), never in the skill, so changing it makes no draft and
no version. A workflow with no choice runs on DEFAULT, EFFORT. The choice is used by
  live.py       a plain run ("check the new york times"): it names that model's runner (agents/workflow-runner*.md)
                and its effort
  watch.py      a run its watcher woke: `claude -p --model <id> --effort <level>`
  schedules.py  a scheduled run: its task in the Claude app is set to it; picked since, the next scheduled run
                updates its own task when it ends (live.py), so the one after uses it
Runs the chat does itself (tests, tries, reruns, several workflows at once) use the chat's model. Each run's trace
header keeps the exact model and effort it was started with; the page names only the family.

MODELS holds each family's latest version by its exact id, because the short names (sonnet, opus) can mean an older
version in an older Claude Code. A new version: change it here and in that runner's `model:` line (test_models.py
checks they agree).

    models.py show [<workflow>]           what each workflow (or one) runs on
    models.py set <workflow> <model> [<effort>]    sonnet | opus | haiku | fable, low | medium | high | xhigh | max;
                                          "default" clears the choice
"""
import json
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402

FILE = os.path.join(os.path.dirname(paths.SETTINGS), "models.json")
DEFAULT, EFFORT = "sonnet", "medium"
EFFORTS = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "Extra high", "max": "Max"}
MODELS = [   # as the menu lists them; "effort" is the level a model starts on when it is picked
    {"key": "haiku", "name": "Haiku", "version": "5.5", "id": "claude-haiku-5-5", "agent": "workflow-runner-haiku",
     "effort": "low", "note": "Quickest and cheapest, for simple jobs"},
    {"key": "sonnet", "name": "Sonnet", "version": "5.6", "id": "claude-sonnet-5-6", "agent": "workflow-runner",
     "effort": EFFORT, "note": "Good for most workflows"},
    {"key": "opus", "name": "Opus", "version": "5.6", "id": "claude-opus-5-6", "agent": "workflow-runner-opus",
     "effort": "medium", "note": "For harder judgement"},
    {"key": "fable", "name": "Fable", "version": "5.2", "id": "claude-fable-5-2", "agent": "workflow-runner-fable",
     "effort": "high", "note": "Most capable, costs the most"},
]
BY_KEY = {m["key"]: m for m in MODELS}


def load():
    try:
        with open(FILE, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _triggers():
    """{trigger id: its workflow's skill} for every workflow with its own trigger, in the order they are listed."""
    import entries
    return {e["id"]: e.get("workflow") or e.get("skill") for e in entries.load() if e.get("inside")}


def _read(value):
    """"opus high" -> that model with its effort; a model alone is on its usual level; anything else is the default."""
    key, _, effort = str(value or "").partition(" ")
    if key not in BY_KEY:
        key, effort = DEFAULT, EFFORT
    return dict(BY_KEY[key], effort=effort if effort in EFFORTS else BY_KEY[key]["effort"])


def words(m):
    """A run's exact model, as the page says it: "Sonnet 5.6, medium"."""
    return f"{m['name']} {m['version']}, {EFFORTS[m['effort']].lower()}"


def chosen(trigger, data=None, trigs=None):
    """The model a trigger's workflow runs on, with its effort. A choice made on any of its starts counts for all of them."""
    data = load() if data is None else data
    if not data:
        return _read("")
    if trigger not in data:
        try:
            trigs = _triggers() if trigs is None else trigs
        except Exception:
            trigs = {}
        wf = trigs.get(trigger)
        trigger = next((t for t, w in trigs.items() if wf and w == wf and t in data), trigger)
    return _read(data.get(trigger))


def picked(trigger):
    """Whether the user picked this workflow's model themselves, on any of its starts: with no pick it shows the
    default, and nothing outside Delegate (a scheduled task's own model) is changed to match."""
    data, trigs = load(), _triggers()
    return any(t in data for t, w in trigs.items() if t == trigger or w == trigs.get(trigger))


def _schedule_off(trigger, now):
    """Its schedule's task isn't on the model shown."""
    try:
        with open(paths.SCHEDULES, encoding="utf-8") as fh:
            s = json.load(fh).get(trigger)
    except (OSError, ValueError):
        return False
    return bool(s) and s.get("runs_on") != words(now)


def save(trigger, key, effort=None):
    """Keep a workflow's choice. -> the model it runs on now; ValueError when either isn't known."""
    trigs = _triggers()
    if trigger not in trigs:
        raise ValueError(f"no workflow has the trigger {trigger!r}")
    if key != "default" and key not in BY_KEY:
        raise ValueError(f"no model called {key!r}: {', '.join(BY_KEY)}")
    if effort and effort not in EFFORTS:
        raise ValueError(f"no thinking level called {effort!r}: {', '.join(EFFORTS)}")
    data = load()
    for t, w in trigs.items():
        if w == trigs[trigger]:
            data.pop(t, None)
    if key != "default":
        data[trigger] = f"{key} {effort or BY_KEY[key]['effort']}"
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    with open(FILE + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
        fh.write("\n")
    os.replace(FILE + ".tmp", FILE)
    return chosen(trigger, data, trigs)


def _bare(skill):
    """A workflow's name without its category, which a rename or publishing it can change."""
    return re.sub(r"^workflow-[a-z0-9]+-", "", str(skill or ""))


def _family(model):
    return next((k for k in BY_KEY if k in str(model)), None)


def ran(skill):
    """What this workflow's own real runs cost and took on each model: {key: {"runs", "usd", "secs"}}, the middle of
    them, from the cost ledger. A turn that ran several workflows, a try or a test isn't counted."""
    import meter
    P, got = meter.prices(), {}
    for x in meter._read(meter.LEDGER):
        wfs = x.get("workflows") or []
        if x.get("kind") != "run" or not x.get("runs") or len(wfs) != 1 or _bare(wfs[0]) != _bare(skill) \
                or re.search(r"\b(test|try|for real)\b", x.get("what") or "", re.I):
            continue
        if any(_unreal(r) for r in x["runs"]):
            continue
        spent = {m: meter.cost(t, meter.price_of(m, P)) for m, t in (x.get("tokens") or {}).items()}
        fam = _family(max(spent, key=spent.get)) if spent else None
        if fam:
            got.setdefault(fam, []).append((x.get("usd") or 0, x.get("secs")))
    return {k: {"runs": len(v), "usd": round(statistics.median(u for u, _ in v), 4),
                "secs": round(statistics.median([s for _, s in v if s] or [0])) or None} for k, v in got.items()}


def _unreal(run):
    try:
        with open(os.path.join(paths.RUNS, f"{run}.jsonl"), encoding="utf-8") as fh:
            h = json.loads(fh.readline() or "{}")
    except (OSError, ValueError):
        return False
    return bool(h.get("test") or h.get("try"))


def page(trigger):
    """What the Build page's picker shows for one workflow (GET /models.json?trigger=…), or None: not a workflow."""
    trigs = _triggers()
    if trigger not in trigs:
        return None
    r, now = ran(trigs[trigger]), chosen(trigger, None, trigs)
    return {"trigger": trigger, "chosen": now["key"], "effort": now["effort"], "default": DEFAULT,
            "picked": picked(trigger), "schedule_off": _schedule_off(trigger, now),
            "suggested": {"model": DEFAULT, "effort": EFFORT, "why": "The default for every workflow."},
            "efforts": [{"key": k, "name": n} for k, n in EFFORTS.items()],
            "models": [dict({k: m[k] for k in ("key", "name", "version", "note", "effort")}, ran=r.get(m["key"]))
                       for m in MODELS]}


def main(argv):
    trigs = _triggers()

    def find(name):
        hit = [t for t, w in trigs.items() if name in (t, w, str(w).replace("workflow-", "", 1), _bare(w))]
        return hit[0] if hit else name
    try:
        if argv[:1] == ["set"] and len(argv) in (3, 4):
            m = save(find(argv[1]), argv[2].lower(), argv[3].lower() if argv[3:] else None)
            print(json.dumps({"workflow": trigs[find(argv[1])], "model": m["key"], "id": m["id"], "effort": m["effort"]}))
        elif argv[:1] == ["show"]:
            want = find(argv[1]) if len(argv) > 1 else None
            if want and want not in trigs:
                raise ValueError(f"no workflow called {argv[1]!r}")
            print(json.dumps({w: words(chosen(t, None, trigs)) for t, w in trigs.items() if want in (None, t)}, indent=1))
        else:
            print(__doc__)
            return 2
    except ValueError as err:
        print(json.dumps({"error": str(err)}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
