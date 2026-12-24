"""An agent idea's change, made: once Change mode has applied the change an improvement suggested (the agent page's
"delegate change workflow …" line names the idea's folder), this records it in that folder's made.json. The agent
page and the Build page then stop offering it (an idea found before it was made), and the agent finder lists it as
already done, so the same change isn't suggested again.

    python3 -I made.py <idea folder> <workflow skill> --summary "<what the change did, in one line>"
    python3 -I made.py <idea folder> --list
"""
import argparse
import datetime as dt
import json
import os
import sys


def read(folder):
    try:
        with open(os.path.join(folder, "made.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("items"), list) else {"items": []}
    except (OSError, ValueError):
        return {"items": []}


def mark(folder, skill, summary=""):
    folder = os.path.expanduser(folder)
    if not os.path.isdir(folder):
        raise SystemExit(f"no idea folder {folder}")
    d = read(folder)
    d["items"].append({"skill": skill, "at": dt.datetime.now().isoformat(timespec="minutes"), "summary": summary.strip()})
    tmp = os.path.join(folder, "made.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
    os.replace(tmp, os.path.join(folder, "made.json"))
    return {"ok": True, "made": d["items"][-1], "count": len(d["items"])}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("skill", nargs="?")
    ap.add_argument("--summary", default="")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list or not a.skill:
        print(json.dumps(read(os.path.expanduser(a.folder)), indent=1, ensure_ascii=False))
        sys.exit(0)
    print(json.dumps(mark(a.folder, a.skill, a.summary), ensure_ascii=False))
