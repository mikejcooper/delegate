#!/usr/bin/env python3
"""What the memory manager (core-memory) does to Delegate for Mac, the menu-bar app behind the Memory tab. Each
command either only reads or changes one thing; the installer itself is run by the skill, after the user's yes.

    memory_app.py status             the Memory tab's status (memory_status.py), as JSON
    memory_app.py source             where the app's installer is: {"found", "folder", "install", "uninstall", "from"}
    memory_app.py source <folder>    remembers that folder as the installer's (settings.json "memory_source")
    memory_app.py pause [<minutes>]  pauses recording, for that long or until resumed (the pause file the app watches)
    memory_app.py resume             recording again
    memory_app.py open               opens the app, which shows its setup window (what's missing, or the checklist)

The installer is v2/install.sh in the app's source folder: the copy that ships inside the plugin (mac/, next to
dashboard/, where its code lives), unless a developer points elsewhere with $DELEGATE_MAC_SOURCE or
settings.json's "memory_source" (their own checkout of the app). "found" false means the plugin is missing its copy.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import memory_status  # noqa: E402
import paths  # noqa: E402

KEY = "memory_source"
SHIPPED = os.path.join(os.path.dirname(os.path.dirname(HERE)), "mac")   # <plugin>/mac


def _settings():
    try:
        with open(paths.as_dict()["settings"], encoding="utf-8") as fh:
            v = json.load(fh)
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError, KeyError):
        return {}


def _installer(folder):
    folder = os.path.abspath(os.path.expanduser(folder or ""))
    inst = os.path.join(folder, "v2", "install.sh")
    return folder, inst, os.path.join(folder, "v2", "uninstall.sh"), os.path.isfile(inst)


def source():
    tries = [(os.environ.get("DELEGATE_MAC_SOURCE"), "DELEGATE_MAC_SOURCE"), (_settings().get(KEY), "settings.json"),
             (SHIPPED, "the plugin")]
    for folder, where in tries:
        if folder:
            f, inst, uninst, found = _installer(folder)
            if found:
                return {"found": True, "folder": f, "install": inst, "uninstall": uninst, "from": where}
    return {"found": False, "folder": None, "install": None, "uninstall": None, "from": None}


def remember(folder):
    f, inst, uninst, found = _installer(folder)
    if not found:
        return {"found": False, "error": f"no v2/install.sh in {f}"}
    s = _settings()
    s[KEY] = f
    path = paths.as_dict()["settings"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(s, fh)
    return {"found": True, "folder": f, "install": inst, "uninstall": uninst, "from": "settings.json"}


def pause(minutes):
    """Pause for `minutes`, until resumed (None), or resume (False): the pause file the app watches, as its menu's
    Pause… writes it (the time the pause ends, in epoch seconds, or nothing)."""
    import time
    st = memory_status.status()
    if st["view"] not in ("recording", "paused", "setting up"):
        return {"ok": False, "view": st["view"], "error": "Delegate for Mac isn't running"}
    f = os.path.join(memory_status.home(), "data", "paused")
    try:
        if minutes is False:
            if os.path.exists(f):
                os.remove(f)
        else:
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(str(int(time.time() + minutes * 60)) if minutes else "")
    except OSError as ex:
        return {"ok": False, "view": st["view"], "error": str(ex)}
    return {"ok": True}


def open_app():
    for p in memory_status.APP_PATHS:
        p = os.path.expanduser(p)
        if os.path.isdir(p):
            subprocess.run(["open", p], check=False)
            return {"ok": True, "app": p}
    return {"ok": False, "error": "Delegate.app isn't installed"}


def main():
    a = sys.argv[1:]
    cmd = a[0] if a else ""
    if cmd == "status":
        out = memory_status.status()
    elif cmd == "source":
        out = remember(a[1]) if len(a) > 1 else source()
    elif cmd == "pause":
        m = None
        if len(a) > 1:
            try:
                m = int(a[1])
                assert 0 < m <= 7 * 24 * 60
            except (ValueError, AssertionError):
                sys.exit("minutes: a whole number from 1 to 10080")
        out = pause(m)
    elif cmd == "resume":
        out = pause(False)
    elif cmd == "open":
        out = open_app()
    else:
        sys.exit(__doc__)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
