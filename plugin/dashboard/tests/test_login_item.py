#!/usr/bin/env python3
"""Test of when the board gets a macOS login item (serve_board.py --ensure-agent): each new one makes macOS say
"python3 can run in the background", so only where it is needed. A throwaway home and a stand-in launchctl: the
real one is never called.

  1  a new folder gets none, and the app's launch.json entry starts the board itself
  2  turning woken runs on installs it; turning them off again keeps it (no second notice when they go back on)
  3  "board_always_on": true installs it, false removes it
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
S = os.path.join(ROOT, "dashboard", "scripts")
if sys.platform != "darwin":
    print("skipped: only on macOS")
    sys.exit(0)
TMP = os.path.realpath(tempfile.mkdtemp())
HOME, BIN = os.path.join(TMP, "home"), os.path.join(TMP, "bin")
os.makedirs(HOME)
os.makedirs(BIN)
CALLS = os.path.join(TMP, "calls")
with open(os.path.join(BIN, "launchctl"), "w") as fh:
    fh.write(f'#!/bin/sh\necho "$1" >> "{CALLS}"\n')
os.chmod(os.path.join(BIN, "launchctl"), 0o755)
fails = 0


def ok(cond, what):
    global fails
    print(("ok   " if cond else "FAIL ") + what)
    fails += not cond


def folder(name):
    d = os.path.join(TMP, name)
    os.makedirs(os.path.join(d, ".claude"))
    return d


def run(d, script, *args):
    r = subprocess.run([sys.executable, "-I", os.path.join(S, script), *args], cwd=d, capture_output=True, text=True,
                       env=dict(os.environ, HOME=HOME, CLAUDE_PROJECT_DIR=d, PATH=BIN + os.pathsep + os.environ["PATH"]))
    return r.stdout + r.stderr


def items():
    return glob.glob(os.path.join(HOME, "Library", "LaunchAgents", "*.plist"))


def setting(d, v):
    p = os.path.join(d, ".delegate-data", "config", "settings.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump({"board_always_on": v}, open(p, "w"))


try:
    a = folder("a")
    out = run(a, "serve_board.py", "--ensure-agent")
    run(a, "serve_board.py", "--register")
    ok("skipped" in out and not items() and not os.path.exists(CALLS), "1 a new folder adds no login item")
    c = json.load(open(os.path.join(a, ".claude", "launch.json")))["configurations"][0]
    ok(c.get("runtimeExecutable") == "python3", "1 and the app starts the board itself")
    run(a, "watch.py", "runs", "on")
    out = run(a, "serve_board.py", "--ensure-agent")
    ok(len(items()) == 1 and '"installed": true' in out, "2 woken runs on: installed " + ("" if items() else out[-300:]))
    run(a, "watch.py", "runs", "off")
    out = run(a, "serve_board.py", "--ensure-agent")
    ok(len(items()) == 1 and '"ok": true' in out, "2 one already there is kept")
    setting(a, False)
    run(a, "serve_board.py", "--ensure-agent")
    ok(not items(), "3 board_always_on false removes it")
    b = folder("b")
    setting(b, True)
    run(b, "serve_board.py", "--ensure-agent")
    ok(len(items()) == 1, "3 board_always_on true installs it")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fails else 0)
