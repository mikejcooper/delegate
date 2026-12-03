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
 10  memory_app.py finds the installer: the plugin's own code (mac/) with nothing set; DELEGATE_MAC_SOURCE first
 11  pause, pause for a time and resume reach the app's dashboard as it expects; not running: nothing sent
 12  the board opens on the Memory tab for core-memory
 13  the strip's live numbers come from the app's /live.json, known keys only, right types; none from an older app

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

    # 9: the board server answers /memory.json (read fresh each time), without changing anything; it serves the Memory
    # pages itself, so the frame's address is its own
    write(tmp, "dashboard.json", {"port": 8971, "pid": me, "started": 1})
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

    # 11: pause and resume, against a stand-in for the app's dashboard
    sent = []

    class Dash(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            sent.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a):
            pass

    dash = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Dash)
    threading.Thread(target=dash.serve_forever, daemon=True).start()
    try:
        write(tmp, "dashboard.json", {"port": dash.server_address[1], "pid": me, "started": 1})
        r = [memory_app.pause(None), memory_app.pause(60), memory_app.pause(False)]
        ok(all(x["ok"] for x in r) and sent == [("/memory/pause", {"paused": True, "minutes": None}),
                                                ("/memory/pause", {"paused": True, "minutes": 60}),
                                                ("/memory/pause", {"paused": False, "minutes": None})],
           "11 pause until resumed, pause for an hour, resume: as the dashboard expects")
        os.remove(os.path.join(tmp, "dashboard.json"))
        r = memory_app.pause(None)
        ok(not r["ok"] and len(sent) == 3, "11 not running: nothing sent, and it says so")
    finally:
        dash.shutdown()

    # 13: the live numbers, passed through from the app's dashboard
    class LiveDash(http.server.BaseHTTPRequestHandler):
        body = b""

        def do_GET(self):
            if self.path != "/live.json":
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(LiveDash.body)

        def log_message(self, *a):
            pass

    ld = http.server.ThreadingHTTPServer(("127.0.0.1", 0), LiveDash)
    threading.Thread(target=ld.serve_forever, daemon=True).start()
    try:
        write(tmp, "state.json", {"version": "2.0.1", "state": "recording", "setup_done": True})
        write(tmp, "dashboard.json", {"port": ld.server_address[1], "pid": me, "started": 1})
        LiveDash.body = json.dumps({"moments": 485, "apps": 5, "last_app": "Google Chrome", "last_at": 10, "topics_ready": False,
                                    "topics_at": 1800.5, "now": 20.0, "title": "secret window title"}).encode()
        lv = ms.status()["live"]
        ok(lv == {"moments": 485, "apps": 5, "last_app": "Google Chrome", "last_at": 10.0, "topics_ready": False,
                  "topics_at": 1800.5, "now": 20.0}, "13 live numbers passed through, and nothing it doesn't know (no title)")
        LiveDash.body = json.dumps({"moments": "485", "apps": True, "last_app": 7}).encode()
        lv = ms.status()["live"]
        ok(lv["moments"] is None and lv["apps"] is None and lv["last_app"] == "", "13 a wrong type is dropped")
        LiveDash.body = b"<html>not json"
        ok(ms.status()["live"] is None, "13 an older app without /live.json: no live numbers")
    finally:
        ld.shutdown()

    # 12
    import board_section
    ok(board_section.section("delegate:core-memory", "set up memory").endswith("/memory.html"),
       "12 core-memory opens the board's Memory tab")

    print()
    print("all passed" if not FAILS else f"{len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
