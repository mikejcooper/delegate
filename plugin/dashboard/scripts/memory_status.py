#!/usr/bin/env python3
"""The Memory tab's status: is Delegate for Mac (the menu-bar app that records how you work and builds your memory)
installed, set up and recording. Served by the board as /memory.json, read fresh on every request; it only reads,
like the rest of the board. The Memory pages themselves are the board's own (dashboard/memory/).

It reads what the Mac app keeps in ~/.delegate (one per user, not per project; DELEGATE_HOME overrides it for tests):

    state.json        what its menu-bar icon shows: {version, state, setup_done, audio, paused_until, pid, updated};
                      the app is running while that pid is (an app from before 0.16.1 named its server's pid in
                      dashboard.json instead, still read)
    permissions.json  each macOS permission now ({"now": {...}}) and a log of changes
    data/             its memory, for the live numbers only

and returns, for memory.html:

    {"view": "unsupported" | "not installed" | "not running" | "setting up" | "paused" | "recording",
     "version", "setup_done", "audio", "paused_until", "permissions": [{key, label, need, state}],
     "dashboard": "/today?embed=1" (the board makes it its own full address) or null, "home": "~/.delegate",
     "live": {moments, apps, last_app, last_at, topics_ready, topics_at, updated_at, next_at, update, now} or null}

"live" is what the strip at the top of the Memory tab shows while it learns (dashboard/memory/live_status.py,
read here from the app's data): counts and app names only.

    python3 -I memory_status.py        print it
"""
import json
import os
import sys

APP_PATHS = ("/Applications/Delegate.app", "~/Applications/Delegate.app")
# the permissions the Memory tab lists while setting up, in the app's own setup order: need = needed to record
PERMS = [("accessibility", "Accessibility", True), ("input_monitoring", "Input Monitoring", True),
         ("screen_recording", "Screen & System Audio Recording", True), ("microphone", "Microphone, for calls", False),
         ("opens_at_login", "Opens at login", False)]


def home():
    return os.path.expanduser(os.environ.get("DELEGATE_HOME") or "~/.delegate")


def _json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            v = json.load(fh)
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True            # it exists, owned by someone else
    except (OSError, ValueError, TypeError):
        return False


def app_installed():
    return any(os.path.isdir(os.path.expanduser(p)) for p in APP_PATHS)


def status():
    base = home()
    shown = "~" + base[len(os.path.expanduser("~")):] if base.startswith(os.path.expanduser("~")) else base
    out = {"view": "", "version": "", "setup_done": False, "audio": "", "paused_until": None, "permissions": [],
           "dashboard": None, "home": shown, "live": None}
    if sys.platform != "darwin" and not os.environ.get("DELEGATE_HOME"):
        out["view"] = "unsupported"
        return out
    st = _json(os.path.join(base, "state.json"))
    dash = _json(os.path.join(base, "dashboard.json"))
    now = _json(os.path.join(base, "permissions.json")).get("now") or {}
    # the app itself decides, on a real Mac: removed without --all, its status files stay behind (tests set
    # DELEGATE_HOME and have no app, so there the files decide)
    real = not os.environ.get("DELEGATE_HOME")
    if (real and not app_installed()) or (not real and not st and not now):
        out["view"] = "not installed"
        return out
    out.update(version=str(st.get("version") or ""), setup_done=bool(st.get("setup_done")), audio=str(st.get("audio") or ""))
    out["permissions"] = [{"key": k, "label": label, "need": need, "state": str(now.get(k) or "unknown")}
                          for k, label, need in PERMS]
    # running while the app's own pid is (an older app: its server's, in dashboard.json); otherwise state.json is
    # whatever the app last saw before it stopped
    pid = st.get("pid")
    if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
        running = _alive(pid)
    else:
        port = dash.get("port")
        running = isinstance(port, int) and 0 < port < 65536 and _alive(dash.get("pid"))
    state = str(st.get("state") or "")
    if not running:
        out["view"] = "not running"
    elif state == "needs setup" or (not st.get("setup_done") and state != "recording"):
        out["view"] = "setting up"
    elif state == "paused":
        out["view"] = "paused"
        out["paused_until"] = st.get("paused_until")
    elif state == "recording":
        out["view"] = "recording"
    else:
        out["view"] = "not running"
    if running:
        out["dashboard"] = "/today?embed=1"
        if out["view"] in ("recording", "paused"):
            out["live"] = _live(os.path.join(base, "data"))
    return out


LIVE_KEYS = {"moments": int, "apps": int, "last_app": str, "last_at": float, "topics_ready": bool, "topics_at": float,
             "now": float, "waiting": int, "behind_min": int, "tick_quiet_min": int, "updated_at": float, "next_at": float,
             "update": str}


def _live(data_dir):
    """Today's live numbers from the app's data (live_status.py), only the known keys with the right types, or None."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "memory"))
    try:
        import live_status
        got = live_status.live(data_dir=data_dir)
    except Exception:   # noqa: BLE001
        return None
    finally:
        sys.path.pop(0)
    if not isinstance(got, dict):
        return None
    out = {}
    for k, typ in LIVE_KEYS.items():
        v = got.get(k)
        if typ is float and isinstance(v, int) and not isinstance(v, bool):
            v = float(v)
        out[k] = v if isinstance(v, typ) and not (typ is int and isinstance(v, bool)) else None
    out["last_app"] = (out["last_app"] or "")[:60]
    out["update"] = out["update"] if out["update"] in ("asked", "running", "failed") else ""
    return out


if __name__ == "__main__":
    print(json.dumps(status(), indent=1))
