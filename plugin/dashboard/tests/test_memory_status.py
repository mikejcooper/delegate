#!/usr/bin/env python3
"""Test of memory_status.py (the Memory tab's /memory.json) on a throwaway ~/.delegate. Nothing real is touched.

Writes, in a temp folder pointed to by DELEGATE_HOME, the files Delegate for Mac keeps, and checks the view:
  1  nothing there: not installed
  2  state.json says recording, but names no running app: not running
  3  state.json's pid has gone (the app has quit): not running
  4  recording, the app running: recording, and the Memory pages' address (the board's own); an app from before
     0.16.1 (its server's pid in dashboard.json) still counts
  5  paused until a time: paused, with that time
  6  needs setup: setting up, with each permission in the app's setup order, required ones first
  7  setup not finished but recording already (the three required permissions are on): recording
  8  a pid that isn't a number, or a bad port in an old dashboard.json, never counts as running
  9  the server answers /memory.json with it
 10  memory_app.py finds the installer: the plugin's own code (mac/) with nothing set; DELEGATE_MAC_SOURCE first
 11  pause, pause for a time and resume write the pause file as the app's menu does; not running: nothing written
 12  the board opens on the Memory tab for core-memory
 13  the strip's live numbers come from the app's data: today's moments and apps, the last app, nothing else
 14  and how far memory is behind: steps not reviewed yet, and since when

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
    ok(s["view"] == "not running" and s["dashboard"] is None, "2 recording in state.json but no running app named: not running")

    write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": True, "pid": gone_pid()})
    ok(ms.status()["view"] == "not running", "3 state.json's pid has gone: not running")

    write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": True, "pid": me})
    s = ms.status()
    ok(s["view"] == "recording" and s["dashboard"] == "/today?embed=1" and s["version"] == "2.0.1",
       "4 recording, the app running: the Memory pages' address and version")
    write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": True})
    write(tmp, "dashboard.json", {"port": 8971, "pid": me, "started": 1})
    ok(ms.status()["view"] == "recording", "4 an older app (its server's pid in dashboard.json): running")
    os.remove(os.path.join(tmp, "dashboard.json"))

    write(tmp, "state.json", {"version": "2.0.1", "state": "paused", "setup_done": True, "paused_until": 1796247000, "pid": me})
    s = ms.status()
    ok(s["view"] == "paused" and s["paused_until"] == 1796247000, "5 paused: until that time")

    write(tmp, "state.json", {"version": "2.0.1", "state": "needs setup", "setup_done": False, "pid": me})
    write(tmp, "permissions.json", {"now": perms, "changes": []})
    s = ms.status()
    keys = [p["key"] for p in s["permissions"]]
    ok(s["view"] == "setting up", "6 needs setup: setting up")
    ok(keys == ["accessibility", "input_monitoring", "screen_recording", "microphone", "opens_at_login"]
       and [p["need"] for p in s["permissions"]] == [True, True, True, False, False]
       and s["permissions"][1]["state"] == "off", "6 permissions in the app's order, required ones marked, states as stored")

    write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": False, "pid": me})
    ok(ms.status()["view"] == "recording", "7 setup not finished but recording: recording")

    write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": True, "pid": str(me)})
    ok(ms.status()["view"] == "not running", "8 a pid that isn't a number: not running")
    write(tmp, "dashboard.json", {"port": "8971/../evil", "pid": me})
    s = ms.status()
    ok(s["dashboard"] is None and s["view"] == "not running", "8 an old dashboard.json with a bad port: not running")
    os.remove(os.path.join(tmp, "dashboard.json"))

    # 9: the board server answers /memory.json (read fresh each time), without changing anything; it serves the Memory
    # pages itself, so the frame's address is its own
    write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": True, "pid": me})
    import http.server
    import serve_board
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve_board.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/memory.json?ts=1", timeout=5) as r:
            got = json.loads(r.read())
        ok(got["view"] == "recording" and got["dashboard"] == f"http://127.0.0.1:{srv.server_address[1]}/today?embed=1",
           "9 the server answers /memory.json, the Memory pages at its own address")
    finally:
        srv.shutdown()

    # 10: where the installer is
    import memory_app
    src = tempfile.mkdtemp()
    os.makedirs(os.path.join(src, "v2"))
    open(os.path.join(src, "v2", "install.sh"), "w").close()
    os.environ["DELEGATE_MAC_SOURCE"] = src
    got = memory_app.source()
    ok(got["found"] and got["install"] == os.path.join(src, "v2", "install.sh") and got["from"] == "DELEGATE_MAC_SOURCE",
       "10 the installer is found from DELEGATE_MAC_SOURCE")
    os.environ["DELEGATE_MAC_SOURCE"] = tmp   # no v2/install.sh there: passed over
    real = memory_app._settings
    memory_app._settings = lambda: {}
    try:
        got = memory_app.source()
        ok(got["found"] and got["from"] == "the plugin" and got["install"] == os.path.join(memory_app.SHIPPED, "v2", "install.sh"),
           "10 nothing set: the plugin's own copy, as a new user has it")
        ok(os.path.isfile(os.path.join(memory_app.SHIPPED, "recorder.py")), "10 the plugin holds the app's code itself")
    finally:
        memory_app._settings = real

    # 11: pause and resume: the pause file the app watches
    pf = os.path.join(tmp, "data", "paused")
    os.makedirs(os.path.dirname(pf), exist_ok=True)
    import time
    r = memory_app.pause(None)
    got1 = open(pf).read()
    r2 = memory_app.pause(60)
    got2 = int(open(pf).read())
    r3 = memory_app.pause(False)
    ok(all(x["ok"] for x in (r, r2, r3)) and got1 == "" and abs(got2 - (time.time() + 3600)) < 5 and not os.path.exists(pf),
       "11 pause until resumed, pause for an hour, resume: the file as the app's menu writes it")
    write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": True, "pid": gone_pid()})
    r = memory_app.pause(None)
    ok(not r["ok"] and not os.path.exists(pf), "11 not running: nothing written, and it says so")

    # 13: the live numbers, from the app's data
    import sqlite3
    write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": True, "pid": me})
    ok(ms.status()["live"] is not None and ms.status()["live"]["moments"] == 0, "13 no data yet: zero moments")
    con = sqlite3.connect(os.path.join(tmp, "data", "events.db"))
    con.execute("create table events (id integer primary key, ts real, app text, title text)")
    now = time.time()
    con.executemany("insert into events (ts, app, title) values (?, ?, ?)",
                    [(now - 60, "Mail", "secret"), (now - 30, "Google Chrome", "secret window title"), (now - 2 * 86400, "Old", "")])
    con.commit()
    con.close()
    lv = ms.status()["live"]
    ok(lv["moments"] == 2 and lv["apps"] == 2 and lv["last_app"] == "Google Chrome" and "title" not in lv
       and set(lv) == set(ms.LIVE_KEYS), "13 today's moments and apps, the last app, and nothing else (no title)")

    # 14: memory behind (memory_build.write_status every tick): the waiting steps and how late, its quiet time added
    write(tmp, "data/memory_status.json", {"updated": now - 600, "waiting": 17, "oldest_min": 33, "flush_after_min": 15})
    lv = ms.status()["live"]
    ok(lv["waiting"] == 17 and lv["behind_min"] == 43 and lv["tick_quiet_min"] == 10,
       "14 memory behind: 17 steps waiting, 43 min (33 old when written, 10 since)")

    # 12
    import board_section
    ok(board_section.section("delegate:core-memory", "set up memory").endswith("/memory.html"),
       "12 core-memory opens the board's Memory tab")

    print()
    print("all passed" if not FAILS else f"{len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
