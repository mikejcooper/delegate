#!/usr/bin/env python3
"""Test of notices.py: what the Mac app's pop-ups are told, from made-up traces in throwaway folders.

    python3 -I test_notices.py
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import build_board  # noqa: E402
import live  # noqa: E402
import notices  # noqa: E402
import run_item  # noqa: E402

FAILS = []
NOW = datetime.now(timezone.utc)


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def t(ago):
    return (NOW - timedelta(seconds=ago)).isoformat()


def run(tmp, rid, *lines, ago=5, **head):
    p = os.path.join(tmp, rid + ".jsonl")
    head = {"header": True, "run": rid, "started": t(ago), "group": "dispatch-1", "kind": "run", "skill": "workflow-x-brief", **head}
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps({"t": t(ago), **x}) for x in (head, *lines)) + "\n")
    return build_board.load_run(p, NOW.timestamp())


def main():
    tmp = tempfile.mkdtemp(prefix="notices-")
    notices.APP, notices.SEEN = os.path.join(tmp, "app"), os.path.join(tmp, "seen")
    out = os.path.join(notices.APP, "notices")
    live.board_workflows = lambda: [{"id": "brief", "skill": "workflow-x-brief", "name": "company-brief: Each evening", "category": "research",
                                     "path": [{"title": "Read it"}, {"title": "Sort"}, {"title": "Ask you", "kids": [{"title": "You say yes"}]}, {"title": "Send it"}]}]
    ended = lambda i, **h: run(tmp, i, {"end": True, "verdict": "All **5** done"}, kind="trigger", group=i, **h)
    over = ended("dispatch-1")

    def over_of(r):   # a request of its own, ended, for a check about one item
        r["group"] = "g-" + r["id"]
        return ended(r["group"])
    tell = lambda *r: [(n["kind"], n["text"]) for n in notices.check(list(r), NOW.timestamp())]
    step = {"type": "Sorted", "step": "Sort", "status": "done"}
    asked = run(tmp, "dispatch-1", {"type": "Scheduled", "schedule": "every day 21:00"}, kind="trigger")
    mine = run(tmp, "dispatch-2", kind="trigger", group="dispatch-2")
    end = {"end": True, "verdict": "Briefed **2 of 2** links", "attention": "none"}
    try:
        done = run(tmp, "run-a", step, end, kind="batch", flow="brief")
        ok(tell(asked, done) == [], "1 no Mac app: nothing is written")
        os.makedirs(out)
        with open(os.path.join(notices.APP, "state.json"), "w") as fh:
            json.dump({"pid": os.getpid()}, fh)
        ok(tell(asked, done) == [("finished", "Briefed 2 of 2 links")], "2 a finished run says how it went, in plain words")
        ok(tell(asked, done) == [], "3 told once, however often the board is built")
        with open(os.path.join(out, "run-a.finished.json"), encoding="utf-8") as fh:
            n = json.load(fh)
        ok(n["title"] == "Company brief" and n["url"].startswith("http://127.0.0.1:") and "run=run-a" in n["url"], "4 its name, and a link to the run")
        ok(tell(asked, run(tmp, "wf-1-a1", step, wf="wf-1")) == [("started", "Ask you")], "5 a scheduled run says it started, and the step it is on")
        ok(tell(mine, run(tmp, "wf-2-a1", step, wf="wf-2", group="dispatch-2")) == [], "6 one the user started doesn't")
        w = run(tmp, "wf-3-a1", step, {**end, "waiting": "You: yes or no to sending the email"}, wf="wf-3")
        ok(tell(over_of(w), w) == [("needs", "Yes or no to sending the email")], "7 one waiting on the user says for what")
        ok("workflows.html?item=wf-3" in json.load(open(os.path.join(out, "wf-3-a1.needs.json"), encoding="utf-8"))["url"], "7b and opens it on the Inbox")
        w = run(tmp, "wf-11-a1", step, {**end, "waiting": "You: yes or no"}, wf="wf-11", **{"try": True})
        tell(over_of(w), w)
        ok("workflow-viewer.html?w=brief" in json.load(open(os.path.join(out, "wf-11-a1.needs.json"), encoding="utf-8"))["url"], "7c a try opens on the Build page")
        with open(os.path.join(out, "wf-1-a1.started.json"), encoding="utf-8") as fh:
            n = json.load(fh)
        ok(n["steps"] == ["next", "done", "now", "next"], "7d its dots are the steps it really logged")
        w = run(tmp, "wf-4-a1", {"type": "Asked You", "result": "Send this?", "status": "needs_user"}, wf="wf-4")
        ok(tell(over_of(w), w) == [("needs", "Send this?")], "8 so does one that stopped at a question")
        w = run(tmp, "wf-5-a1", step, {**end, "waiting": "ParcelRun: the payout"}, wf="wf-5")
        ok(tell(over_of(w), w)[0][0] == "finished", "9 waiting on someone else isn't the user's")
        ok(tell(asked, run(tmp, "wf-6-a1", step, end, wf="wf-6", batch="run-a")) == [], "10 a loop's items have none of their own")
        ok(tell(over, run(tmp, "wf-7-a1", step, end, wf="wf-7", test=True)) == [], "11 nor do tests")
        ok(tell(ended("d-old", ago=600), run(tmp, "wf-8-a1", step, end, wf="wf-8", group="d-old", ago=600)) == [], "12 nor old runs")
        w = run(tmp, "wf-9-a1", step, {**end, "verdict": "Couldn't read the page", "attention": "action"}, wf="wf-9")
        ok(tell(over_of(w), w) == [("failed", "Couldn't read the page")], "13 one that went wrong says so")
        one_chat = lambda r: notices.check([over_of(r), r], NOW.timestamp())[0]["chat"]
        ok(one_chat(run(tmp, "wf-12-a1", step, end, wf="wf-12", chat="local_a")) == "local_a", "15 it knows the conversation it ran in")
        ok(one_chat(run(tmp, "wf-13-a1", step, {**end, "chat": "local_b"}, wf="wf-13", chat="local_a")) == "local_b", "16 the last one, when it was picked up in another")
        ok(one_chat(run(tmp, "wf-14-a1", step, end, wf="wf-14")) == "", "17 none for a run outside the Claude app")
        os.environ["CLAUDE_CODE_HOST_SESSION_ID"] = "local_c"
        run_item.trace = lambda r: os.path.join(tmp, r + ".jsonl")
        run_item.append("wf-15-a1", {"header": True, "run": "wf-15-a1"}, rebuild=False)
        run_item.append("wf-15-a1", {"entry_match": None}, rebuild=False)
        run_item.append("wf-15-a1", {"end": True}, rebuild=False)
        with open(os.path.join(tmp, "wf-15-a1.jsonl"), encoding="utf-8") as fh:
            ok([json.loads(x).get("chat") for x in fh] == ["local_c", None, "local_c"], "18 the header and the end line say it")
        def five(g, *bad):
            return [run(tmp, f"wf-{g}{i}-a1", step, {**end, **(bad[i] if i < len(bad) else {})}, wf=f"wf-{g}{i}", group=g, chat="local_a") for i in range(5)]
        ok(tell(run(tmp, "d5", kind="trigger", group="d5"), *five("d5")[:3]) == [], "19 items done, the request still going: nothing yet")
        got = notices.check([ended("d5"), *five("d5")], NOW.timestamp())
        ok([(n["kind"], n["text"]) for n in got] == [("finished", "All 5 done")], "20 five items: one pop-up, when the request ends")
        ok("w=brief&run=d5" in got[0]["url"] and got[0]["chat"] == "local_a", "21 it opens the run of all five")
        ok(got[0]["steps"] == ["next", "done", "next", "next"], "21b its dots count what every item logged")
        ask, bad = {"waiting": "You: yes or no"}, {"attention": "action", "verdict": "Page down"}
        ok(tell(ended("d6"), *five("d6", ask, bad, ask)) == [("needs", "2 of 5 need you")], "22 what needs you comes first")
        ok(tell(ended("d7"), *five("d7", bad)) == [("failed", "1 of 5 went wrong: Page down")], "23 then what went wrong")
        q = run(tmp, "wf-d8q-a1", {"type": "Asked You", "result": "Send this?", "status": "needs_user"}, wf="wf-d8q", group="d8")
        ok(tell(run(tmp, "d8", kind="trigger", group="d8"), q, *five("d8")) == [("needs", "Send this?")], "24 one that stops to ask doesn't wait for the rest")
        two = [run(tmp, f"wf-d9{i}-a1", step, end, wf=f"wf-d9{i}", group="d9", skill=f"workflow-x-{i}") for i in "ab"]
        ok(len(tell(ended("d9"), *two)) == 2, "25 two workflows in one request: one each")
        s = [run(tmp, f"wf-s{i}-a1", step, wf=f"wf-s{i}", group="ds") for i in range(2)]
        sched = run(tmp, "ds", {"type": "Scheduled", "schedule": "every day 21:00"}, kind="trigger", group="ds")
        ok(tell(sched, *s) == [("started", "Ask you")] and tell(sched, *s) == [], "26 one started, not one per item")
        with open(os.path.join(notices.APP, "state.json"), "w") as fh:
            json.dump({"pid": 99999999}, fh)
        ok(tell(over, run(tmp, "wf-10-a1", step, end, wf="wf-10")) == [], "14 the app closed: nothing piles up")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(1 if FAILS else 0)


main()
