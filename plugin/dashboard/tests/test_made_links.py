#!/usr/bin/env python3
"""COMES OUT lists everything a run made with a button that copies its link (steps.js madeOf / parts). Made-up runs; needs node.

    python3 -I test_made_links.py
"""
import json
import os
import shutil
import subprocess
import sys

DASH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = "http://127.0.0.1:8931/pages/briefing.html"
FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def step(**k):
    return dict({"status": "done", "type": "File Changed", "step": "Make the page", "result": "Made it"}, **k)


def run(steps, **k):
    return dict({"id": "run-x", "kind": "run", "state": "done", "steps": steps, "end": {"summary": "Done"}}, **k)


MSG = {"name": "Acme brief", "kind": "Message", "href": "https://example.slack.com/archives/D1/p1"}
CASES = {
    "step": [run([step(made={"name": "Today's briefing", "kind": "page", "href": PAGE})]), []],
    "file": [run([step(made={"name": "Report", "kind": "file", "href": "/tmp/report.pdf"})]), []],
    "older": [run([step(type="Notion Page Created", io={"out": {"link": "https://app.notion.com/p/1"}})]), []],
    "both": [run([step(made=MSG)], end={"done": [{"k": "mail", "t": "Brief sent", "href": MSG["href"]}]}), []],
    "extra": [run([step(made=MSG)], end={"done": [{"k": "file", "t": "Status picture", "href": "shots/a.png"}]}), []],
    "kids": [run([step(type="Combined")], kind="batch"), [run([step(made=MSG)], id="wf-1")]],
    "lead": [run([], kind="batch", end={"done": [{"k": "mail", "t": "2 briefs"}]}),
             [run([step(made=MSG)]), run([step(made=dict(MSG, name="Beta brief", href=MSG["href"] + "2"))])]],
    "mock": [run([step(type="Mocked", **{"as": "Email Sent"}, made=MSG)], test=True), []],
    "would": [run([step(result="Would save the page")], **{"try": True}), []],
    "bad": [run([step(made={"name": "Odd", "kind": "page", "href": "javascript:alert(1)"})]), []],
    "none": [run([step(type="Online Search/Check")]), []],
}
JS = """const fs=require("fs"),vm=require("vm");const c={console,window:{},setTimeout,document:{addEventListener(){}}};vm.createContext(c);
vm.runInContext(fs.readFileSync(process.argv[1],"utf8")+";globalThis.S=Steps",c);
const C=JSON.parse(fs.readFileSync(0,"utf8")),o={};
for(const k in C)o[k]={made:c.S.madeOf(C[k][0],C[k][1]),out:c.S.parts(C[k][0],{kids:C[k][1]}).out};
console.log(JSON.stringify(o))"""

if not shutil.which("node"):
    print("skipped: no node here")
    sys.exit(0)
p = subprocess.run(["node", "-e", JS, os.path.join(DASH, "steps.js")], input=json.dumps(CASES), capture_output=True, text=True)
if p.returncode:
    print("FAIL steps.js ran\n" + p.stderr)
    sys.exit(1)
R = json.loads(p.stdout)
ok(f'data-copy-path="{PAGE}" data-copy-msg="Link copied"' in R["step"]["out"] and "Copy link" in R["step"]["out"], "1 a page a step made has a button that copies its link")
ok('data-copy-path="/tmp/report.pdf"' in R["file"]["out"], "2 a file on this computer gives its path")
ok("https://app.notion.com/p/1" in R["older"]["out"], "3 an older run's link in its data still shows")
ok(len(R["both"]["made"]) == 1, "4 the same link on the end line and the step shows once")
ok(len(R["extra"]["made"]) == 2 and MSG["href"] in R["extra"]["out"], "5 a step's link the end line left out is added")
ok(MSG["href"] in R["kids"]["out"], "6 a loop run lists what its items made")
ok(not R["mock"]["made"] and not R["would"]["made"], "7 a pretend send or save made nothing")
ok("javascript:" not in R["bad"]["out"], "8 an unsafe link is never drawn")
ok(not R["none"]["made"] and "Nothing made or sent" in R["none"]["out"], "9 a run that only read says so")
ok(R["lead"]["out"].count("2 briefs") == 1 and R["lead"]["out"].count("Copy link") == 2, "10 a summary line heads its items' links, said once")
skill = open(os.path.join(DASH, "..", "starter", "workflow-news-nyt-briefing", "SKILL.md"), encoding="utf-8").read()
ok("Never open the page" in skill and "Open the page for the user" not in skill, "11 the starter briefing never opens its page")
sys.exit(1 if FAILS else 0)
