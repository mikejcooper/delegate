#!/usr/bin/env python3
"""What a real day of watched runs got wrong, kept fixed: a woken run opened twice, a request's only item timed from its
own late start, a changed row called "Sent", a case with no date to chase it by, an account that is signed in but can't
do what the agent needs. Nothing real is touched.

    python3 -I test_real_run_fixes.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
FAILS = []


def ok(cond, what, extra=""):
    print(("ok   " if cond else "FAIL ") + what + ("" if cond else f"   [{str(extra)[:400]}]"))
    if not cond:
        FAILS.append(what)


def main():
    proj = os.path.realpath(tempfile.mkdtemp(prefix="dl-real-"))
    os.makedirs(os.path.join(proj, ".delegate-data", "history", "requests"))
    os.environ["CLAUDE_PROJECT_DIR"] = proj
    sys.path.insert(0, SCRIPTS)
    try:
        import build_board
        import case_file
        import connections
        import entries
        import live
        # the same woken request, worded by the watcher and then by the dispatcher
        entries.load = lambda *a, **k: [{"id": "case-news"}, {"id": "job-news"}]
        ok(live.triggers_in("delegate run triggers case-news: (woken: since 10:00, by the watcher, x)") == {"case-news"},
           "a woken line names its trigger")
        ok(live.triggers_in("run workflow manager with these triggers, no question: case-news") == {"case-news"},
           "so does the dispatcher's own wording")
        ok(live.triggers_in("run triggers case-news, job-news:") == {"case-news", "job-news"}, "two triggers are two")
        ok(not live.triggers_in("change case-news to run daily"), "a request that only mentions one runs none")
        with open(os.path.join(SCRIPTS, "on_skill_start.sh"), encoding="utf-8") as fh:
            ok("[:60]" not in fh.read(), "the skill hook hands on all the words it was called with")
        cf = os.path.join(proj, "cases-ev.json")
        for ev in ({"key": "J", "step": "Invite", "last_event": "Drafted, waiting for your yes"}, {"key": "J", "step": "Host"}):
            subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "case_file.py"), "update", cf, "--run", "wf-1", "--cases",
                            json.dumps([ev])], cwd=proj, env=dict(os.environ), capture_output=True, text=True)
        with open(cf, encoding="utf-8") as fh:
            got = json.load(fh)["cases"][0].get("last_event")
        ok(got == "Moved to Host", "a case that moved on doesn't keep the last run's question", got)
        import waiting as _w
        ok(_w.asks({"end": {"status": "action", "attention": "action"}}), "a run that ended with status action still asks")
        A = {"kind": "run", "skill": "s", "group": "d", "batch": "b"}
        rows = [{"id": "d", "kind": "trigger", "started": 1, "end": {"attention": "action", "next": "answer it"}},
                {"id": "b", "kind": "batch", "group": "d", "started": 2, "end": {"status": "action", "attention": "action"}},
                dict(A, id="x1", wf="x", attempt=1, started=3, end={"status": "needs_user"}),
                dict(A, id="x2", wf="x", attempt=2, started=4, end={"attention": "none"})]
        ok(set(_w.settle(rows)) == {"d", "b", "x1"}, "one yes settles the run, its batch and its request", _w.settle(rows))
        ok("d" not in _w.settle(rows[:3]), "nothing is settled before the answer")
        import case_file as _cf
        with open(cf, "w", encoding="utf-8") as fh:
            json.dump({"cases": [{"key": "J", "step": "Confirm", "waiting_on": "you", "owed": "yes or no to the booking"}]}, fh)
        said = {"key": "J", "step": "Confirm", "trail": [{"step": "Confirm", "text": "You said no: nothing sent"}]}
        for waits, want in ((True, "yes or no to the booking"), (False, "what to do next")):
            _cf.carry(cf, "J", said, "wf-2-a2", waits)
            with open(cf, encoding="utf-8") as fh:
                got = json.load(fh)["cases"][0]
            ok(got["owed"] == want, "after a no the case stops asking for the yes" if not waits else "a waiting case keeps asking", got)
        ok(got.get("last_event") == "You said no: nothing sent", "and says what you answered", got)
        for rep, want in ((None, 1), ("Maya fixed it", 0)):
            with open(cf, "w", encoding="utf-8") as fh:
                json.dump({"cases": [{"key": "P", "step": "Asked", "drafts": [{"to": "FlowRight", "text": "Please visit"}]}]}, fh)
            _cf.carry(cf, "P", dict({"key": "P", "step": "Fixed"}, **({"replaces": rep} if rep else {})), "wf-3-a1", True)
            with open(cf, encoding="utf-8") as fh:
                got = json.load(fh)["cases"][0]
            ok(len(got.get("drafts") or []) == want, "a waiting run that replaces a draft clears it, any other keeps it", got)
        import build_board as _bb
        for was, now in (("**3 replies** wait for your yes", "**3 replies**: answered"),
                         ("Decline for **Amara** waits for your yes.", "Decline for **Amara**: answered."),
                         ("Dishwasher: your yes needed to ask FlowRight", "Dishwasher: answered"),
                         ("Dishwasher: **your yes** needed to ask FlowRight", "Dishwasher: answered"),
                         ("Request to FlowRight is **waiting for your yes**", "Request to FlowRight: answered"),
                         ("Asked Jo to check **BW-1**; your reply to Ella waits.", "Asked Jo to check **BW-1**; your reply to Ella: answered."),
                         ("1 new candidate; **waiting for your yes**.", "1 new candidate: answered."),
                         ("Nothing new", "Nothing new"), ("You need a new filter", "You need a new filter")):
            ok(_bb.said_after(was, "answered") == now, "an answered run doesn't still ask: " + was, _bb.said_after(was, "answered"))
        import connections as _cn
        dm_only = {"thread_reply": "a reply in the thread of one self-DM message", "dm": "a direct message to the user"}
        ok(_cn.gaps("read and post in #ops, and send you the list in your own DM", dm_only) == ["post"],
           "a connection that only sends DMs can't post in a channel", _cn.gaps("read and post in #ops", dm_only))
        ok(_cn.gaps("read and post in #ops", dict(dm_only, post="a post in #ops")) == [], "one that lists the channel can")
        # end to end, as the hooks call it: one request, not two (the trigger is named past the 60th letter)
        bd = os.path.join(proj, ".delegate-data", "config", "board")
        os.makedirs(bd)
        with open(os.path.join(bd, "workflow-x-cases.json"), "w") as fh:
            json.dump({"workflows": [], "entries": {"case-news": {"name": "Case news", "skill": "workflow-x-cases"}}}, fh)
        sk = os.path.join(proj, ".claude", "skills", "workflow-x-cases")
        os.makedirs(sk)
        with open(os.path.join(sk, "SKILL.md"), "w") as fh:
            fh.write("---\nname: workflow-x-cases\ndescription: Cases\n---\n## Definition\n```yaml\ntrigger: case-news\n"
                     "starts on:\n  - check case news\nreads: Gmail · new\nitem key: id\ntakes: emails\n```\n")
        lv = [sys.executable, "-I", os.path.join(SCRIPTS, "live.py")]
        subprocess.run(lv + ["prompt"], cwd=proj, env=dict(os.environ), text=True, capture_output=True,
                       input=json.dumps({"prompt": "delegate run triggers case-news: (woken: since 10:00, by the watcher)"}))
        r = subprocess.run(lv + ["skill", "run workflow manager with these triggers, no question: case-news (woken: x)"],
                           cwd=proj, env=dict(os.environ), text=True, capture_output=True, input="{}")
        made = os.listdir(os.path.join(proj, ".delegate-data", "history", "requests"))
        ok(len(made) == 1 and "existing" in r.stdout, "a woken run and the dispatcher's own call are one request",
           (made, r.stdout, r.stderr))
        # time: from the request, only when it ran one item
        rs = [{"id": "d1", "kind": "trigger", "group": "d1", "started": 100.0},
              {"id": "w1", "kind": "run", "wf": "wf-1", "group": "d1", "started": 194.0, "took": 6,
               "end": {"t": "1970-01-01T00:03:20Z"}}]
        build_board.time_alone(rs)
        ok(rs[1]["took"] == 100, "a request's only item took the request's time", rs[1])
        two = [dict(rs[0]), dict(rs[1], took=6), dict(rs[1], id="w2", wf="wf-2", took=7)]
        build_board.time_alone(two)
        ok([x.get("took") for x in two[1:]] == [6, 7], "several items keep their own", two)
        # a case someone owes something on always has a date
        cf = os.path.join(proj, "cases.json")

        def upd(cases):
            r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "case_file.py"), "update", cf, "--run", "r1",
                                "--cases", json.dumps(cases)], cwd=proj, env=dict(os.environ), capture_output=True, text=True)
            return {c["key"]: c for c in json.load(open(cf))["cases"]} if r.returncode == 0 else r.stdout + r.stderr
        c = upd([{"key": "A", "waiting_on": "Jo"}, {"key": "B", "waiting_on": "Jo", "due": "2027-01-04"},
                 {"key": "C", "waiting_on": "Jo", "status": "closed"}, {"key": "D"}])
        ok(c["A"].get("due") and c["B"]["due"] == "2027-01-04" and not c["C"].get("due") and not c["D"].get("due"),
           "a date is given only where one is owed and missing", c)
        import datetime as dt
        ok(case_file.after_days(3, dt.date(2026, 12, 24)) == "2026-12-29", "working days skip the weekend")
        # signed in, but not allowed to
        ok(connections.gaps("Reply to the customer", "nothing: read only"), "a reply through a read-only account is a gap")
        ok(not connections.gaps("Send you the summary, then the Instagram post, as two emails", "an email, after a yes"),
           "a post that is a thing, not an act, isn't")
    finally:
        shutil.rmtree(proj, ignore_errors=True)
    print(f"\n{'FAIL: ' + str(len(FAILS)) if FAILS else 'all passed'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
