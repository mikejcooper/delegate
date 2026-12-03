#!/usr/bin/env python3
"""The Memory tab's status: is Delegate for Mac (the menu-bar app that records how you work and builds your memory)
installed, set up and recording, and where its dashboard is. Served by the board as /memory.json, read fresh on every
request; it only reads, like the rest of the board.

It reads what the Mac app keeps in ~/.delegate (one per user, not per project; DELEGATE_HOME overrides it for tests):

    state.json        what its menu-bar icon shows: {version, state, setup_done, audio, paused_until, updated}
    dashboard.json    where its dashboard server listens: {port, pid, started}; gone when the server stops
    permissions.json  each macOS permission now ({"now": {...}}) and a log of changes

and returns, for memory.html:

    {"view": "unsupported" | "not installed" | "not running" | "setting up" | "paused" | "recording",
     "version", "setup_done", "audio", "paused_until", "permissions": [{key, label, need, state}],
     "dashboard": "http://127.0.0.1:<port>/today?embed=1" or null, "home": "~/.delegate",
     "live": {moments, apps, last_app, last_at, topics_ready, topics_at, now} or null}

"live" is what the strip at the top of the Memory tab shows while it learns, from the app's own dashboard
(/live.json): counts and app names only. Fetched here, server side, so the page never calls the app itself.

Only status, never what was recorded: the memory itself stays behind the app's own dashboard, which the tab embeds.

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
    port = dash.get("port")
    running = isinstance(port, int) and 0 < port < 65536 and _alive(dash.get("pid"))
    # the app writes dashboard.json only while it runs (its server removes it on exit); without it, state.json is
    # whatever the app last saw before it stopped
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
        out["dashboard"] = f"http://127.0.0.1:{port}/today?embed=1"
        if out["view"] in ("recording", "paused"):
            out["live"] = _live(port)
    return out


LIVE_KEYS = {"moments": int, "apps": int, "last_app": str, "last_at": float, "topics_ready": bool, "topics_at": float,
             "now": float}


def _live(port):
    """The app's /live.json, only the known keys with the right types, or None (an older app has no such route)."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/live.json", timeout=1) as r:
            got = json.loads(r.read(20000))
    except Exception:   # noqa: BLE001
        return None
    if not isinstance(got, dict):
        return None
    out = {}
    for k, typ in LIVE_KEYS.items():
        v = got.get(k)
        if typ is float and isinstance(v, int) and not isinstance(v, bool):
            v = float(v)
        out[k] = v if isinstance(v, typ) and not (typ is int and isinstance(v, bool)) else None
    out["last_app"] = (out["last_app"] or "")[:60]
    return out


if __name__ == "__main__":
    print(json.dumps(status(), indent=1))
