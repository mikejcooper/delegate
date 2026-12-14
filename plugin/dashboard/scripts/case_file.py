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
        one, else what changed ("Opened as <kind>", "Moved to <step>", "Closed"). A case's page on the board shows it. --set writes top-level fields the same way
        (e.g. a kind's "seen" count: '{"kinds": {"Plan changes": {"seen": 3}}}', merged one level down).
        In test mode (test_mode.py on) nothing is written: it prints what it would have written.

Prints one JSON object: what it did, or {"error": ...}.
"""
import argparse
import datetime as dt
import fcntl
import json
import os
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
        added, changed = [], []
        for c in cases:
            c = dict(c, last_run=a.run, updated=now)
            c.pop("history", None)  # history is only ever added to, here
            old = by.get(c["key"])
            line = {"at": now, "run": a.run, "text": history_text(old, c)}
            if c.get("step"):
                line["step"] = c["step"]
            if old is not None:
                old.update(c)
                old["history"] = ([line] + (old.get("history") or []))[:HISTORY_MAX]
                changed.append(c["key"])
            else:
                c["history"] = [line]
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
    out({"file": paths.rel(path), "changed": changed, "added": added, "cases": len(d["cases"])})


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
    a = p.parse_args()
    cmd_read(a) if a.cmd == "read" else cmd_update(a)


if __name__ == "__main__":
    main()
