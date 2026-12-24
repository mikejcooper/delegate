#!/usr/bin/env python3
"""Test of where the board opens and where the first run is watched, on throwaway folders. Nothing real is touched.

  1  nothing has run: the bare address opens Build, where the welcome is (no done list, or an empty one)
  2  something has run: it opens the Inbox
  3  the demo's line copied on the welcome: its run is watched on that workflow's Build page
  4  a line copied on the Inbox is still watched on the Inbox

    python3 -I test_welcome.py
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import live  # noqa: E402
import paths  # noqa: E402

FAILS = []
PHRASE = "check the new york times"


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def launched(page):
    """The header of a run whose line was copied on this page, and what the chat is told about where to show it."""
    for d in (live.TRACES, live.LIVE):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    live.write_json(live.LAUNCH, {"cmd": PHRASE, "page": page, "w": "home", "t": time.time()})
    run, _ = live.start(PHRASE)
    with open(live.trace_path(run), encoding="utf-8") as fh:
        return json.loads(fh.readline()), live.try_note(run, PHRASE)


def main():
    tmp = tempfile.mkdtemp(prefix="welcome-")
    paths.DONE_LIST = os.path.join(tmp, "done-list.jsonl")
    live.TRACES, live.LIVE = os.path.join(tmp, "requests"), os.path.join(tmp, "live")
    live.CURRENT, live.LAUNCH = os.path.join(live.LIVE, "current"), os.path.join(live.LIVE, "launch.json")
    live.rebuild = lambda: None
    live.trigger_of = lambda request: {"id": "nyt"}
    live.workflow_of = lambda request: None
    live.is_try = lambda e: False
    live.board_workflows = lambda: [{"id": "nyt-briefing", "entries": ["nyt"]}]
    try:
        ok(paths.home_page() == "/workflow-viewer.html", "1 no done list: Build")
        open(paths.DONE_LIST, "w").close()
        ok(paths.home_page() == "/workflow-viewer.html", "1 an empty one: Build")
        with open(paths.DONE_LIST, "w", encoding="utf-8") as fh:
            fh.write("{}\n")
        ok(paths.home_page() == "/workflows.html", "2 something has run: the Inbox")
        h, note = launched("welcome")
        ok(h.get("watch") and h.get("workflow") == "nyt-briefing" and h.get("from") == "welcome", "3 watched on its workflow")
        ok("workflow-viewer.html?w=nyt-briefing&run=" in note, "3 and the chat shows that page")
        h, note = launched("inbox")
        ok(not h.get("watch") and h.get("from") == "inbox" and not note, "4 copied on the Inbox: the Inbox")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("FAILED: " + "; ".join(FAILS) if FAILS else "all ok")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
