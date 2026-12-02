#!/usr/bin/env python3
"""Test of memory_status.py (the Memory tab's /memory.json) on a throwaway ~/.delegate. Nothing real is touched.

Writes, in a temp folder pointed to by DELEGATE_HOME, the files Delegate for Mac keeps, and checks the view:
  1  nothing there: not installed
  2  state.json says recording, but no dashboard.json (the app has quit): not running
  3  dashboard.json names a process that has gone: not running
  4  recording, with a live dashboard: recording, and the dashboard's embed address
  5  paused until a time: paused, with that time
  6  needs setup: setting up, with each permission in the app's setup order, required ones first
  7  setup not finished but recording already (the three required permissions are on): recording
  8  a bad port in dashboard.json is never handed to the page
  9  the server answers /memory.json with it

    python3 -I test_memory_status.py
"""
import json
import os
import sys
import tempfile
import threading
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS)
import memory_status as ms  # noqa: E402

FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def write(base, name, obj):
    with open(os.path.join(base, name), "w") as fh:
        json.dump(obj, fh)


def gone_pid():
    """A process id that isn't running."""
    pid = 999999
    while True:
        try:
            os.kill(pid, 0)
            pid -= 1
        except ProcessLookupError:
            return pid
        except PermissionError:
            pid -= 1


def main():
    tmp = tempfile.mkdtemp()
    os.environ["DELEGATE_HOME"] = tmp
    me = os.getpid()
    perms = {"accessibility": "allowed", "input_monitoring": "off", "screen_recording": "off", "microphone": "not asked",
             "opens_at_login": "on"}

    ok(ms.status()["view"] == "not installed", "1 nothing in ~/.delegate: not installed")

    write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": True, "audio": "on", "paused_until": None})
    s = ms.status()
    ok(s["view"] == "not running" and s["dashboard"] is None, "2 recording in state.json but no dashboard.json: not running")

    write(tmp, "dashboard.json", {"port": 8971, "pid": gone_pid(), "started": 1})
    ok(ms.status()["view"] == "not running", "3 dashboard.json's process has gone: not running")

    write(tmp, "dashboard.json", {"port": 8971, "pid": me, "started": 1})
    s = ms.status()
    ok(s["view"] == "recording" and s["dashboard"] == "http://127.0.0.1:8971/today?embed=1" and s["version"] == "2.0.1",
       "4 recording with a live dashboard: its embed address and version")

    write(tmp, "state.json", {"version": "2.0.1", "state": "paused", "setup_done": True, "paused_until": 1796247000})
    s = ms.status()
    ok(s["view"] == "paused" and s["paused_until"] == 1796247000, "5 paused: until that time")

    write(tmp, "state.json", {"version": "2.0.1", "state": "needs setup", "setup_done": False})
    write(tmp, "permissions.json", {"now": perms, "changes": []})
    s = ms.status()
    keys = [p["key"] for p in s["permissions"]]
    ok(s["view"] == "setting up", "6 needs setup: setting up")
    ok(keys == ["accessibility", "input_monitoring", "screen_recording", "microphone", "opens_at_login"]
       and [p["need"] for p in s["permissions"]] == [True, True, True, False, False]
       and s["permissions"][1]["state"] == "off", "6 permissions in the app's order, required ones marked, states as stored")

    write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": False})
    ok(ms.status()["view"] == "recording", "7 setup not finished but recording: recording")

    write(tmp, "dashboard.json", {"port": "8971/../evil", "pid": me})
    s = ms.status()
    ok(s["dashboard"] is None and s["view"] == "not running", "8 a port that isn't a number is never handed to the page")

    # 9: the board server answers /memory.json (read fresh each time), without changing anything
    write(tmp, "dashboard.json", {"port": 8971, "pid": me, "started": 1})
    import http.server
    import serve_board
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve_board.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/memory.json?ts=1", timeout=5) as r:
            got = json.loads(r.read())
        ok(got["view"] == "recording" and got["dashboard"].endswith(":8971/today?embed=1"), "9 the server answers /memory.json")
    finally:
        srv.shutdown()

    print()
    print("all passed" if not FAILS else f"{len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
