#!/usr/bin/env python3
"""Test of the workflow page's tabs (workflow-viewer.html pageTabs): the same ones for every workflow, old or new.

  1  a full workflow, and a brand-new one with nothing yet (no steps, playbook, versions or share data): the same tabs
  2  only Connections depends on the workflow: shown when it uses an account
  3  a case workflow built from an agent has the same tabs
  4  a debugging copy shows only what it has: no Share, its runs under More

  5  the Playbook lists every step: a loop's and a stage's own under its title, the ones around a loop under First and Then
  8  the open model menu moves left as far as it needs to stay on the page
  7  a case workflow's How it works: a line a row, what is true now on the right, "once published" said once
  6  a choice says what happens for each answer, inside a loop too

    python3 -I test_page_tabs.py
"""
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(os.path.dirname(HERE), "workflow-viewer.html")
ROW = ["overview", "knowledge", "analytics", "share"]
MORE = ["versions", "helper"]
STUBS = """
function dEntry(v){return String(v).indexOf("disp:")===0?String(v).slice(5):null}
function isD(v){return v==="disp"||String(v).indexOf("disp:")===0}
function isSec(v){return !!v.sec} function casesOf(v){return v.sec?{cases:[]}:null}
function usesOf(v){return v.uses||[]}
"""
CASES = {
    "full": {"id": "a", "steps": [1], "playbook": [1], "history": [1], "share": {}},
    "new": {"id": "b"},
    "account": {"id": "c", "steps": [1], "uses": [{"name": "gmail"}]},
    "builtin": {"id": "d", "steps": [1], "uses": [{"name": "web", "builtin": True}]},
    "case": {"id": "e", "sec": True, "steps": [1], "case_kinds": [1], "kinds_from": "skill"},
    "debug": {"id": "f", "debug": True, "steps": [1], "share": {}},
}
FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def func(src, name):
    m = re.search(r"^function " + name + r"\(.*?(?=^(?:function |/\*|var ))", src, re.S | re.M)
    if not m:
        sys.exit(f"FAIL no function {name} in workflow-viewer.html")
    return m.group(0)


def main():
    if not shutil.which("node"):
        print("skip: no node")
        return
    with open(PAGE, encoding="utf-8") as fh:
        src = fh.read()
    js = STUBS + "".join(func(src, n) for n in ("hasHist", "hasActivity", "pageTabs"))
    js += f"var C={json.dumps(CASES)},o={{}};for(var k in C)o[k]=pageTabs(C[k]);console.log(JSON.stringify(o))"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    if r.returncode:
        sys.exit("FAIL " + r.stderr[:800])
    got = json.loads(r.stdout)
    ok(got["full"] == {"row": ROW, "more": MORE}, f"1 a full workflow: {got['full']}")
    ok(got["new"]["row"] == ROW, f"1 a brand-new workflow has the same row: {got['new']['row']}")
    ok(got["new"]["more"] == MORE, f"1 and the same More: {got['new']['more']}")
    ok(got["account"]["row"] == ["overview", "knowledge", "connections", "analytics", "share"],
       "2 one that uses an account adds Connections, after Playbook")
    ok(got["builtin"]["row"] == ROW, "2 the public web alone adds none")
    ok(got["case"] == {"row": ROW, "more": MORE}, "3 a case workflow has the same tabs")
    r = subprocess.run(["node", "-e", func(src, "mdShift") + "console.log(JSON.stringify([mdShift(100,540,900),mdShift(700,1140,900),mdShift(100,540,380)]))"],
                       capture_output=True, text=True, timeout=30)
    ok(json.loads(r.stdout or "0") == [0, -240, -84], f"8 the model menu stays on the page: {r.stdout.strip()}")
    row = {"name": "Case <news>", "grey": "each case update", "tip": "Starts on each email.", "att": 'data-x="1"'}
    r = subprocess.run(["node", "-e", """function esc(s){return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;")}
function agTip(t){return t?'<span class="c-ii" data-tip="'+esc(t)+'">i</span>':""}
""" + "".join(func(src, n) for n in ("mpRow", "mpTip", "mpDot")) +
                        f"var r={json.dumps(row)};console.log(JSON.stringify([mpRow(r),mpRow({{name:'Returns'}}),mpTip(['starts daily','','7 steps.']),mpDot('2 need you','y')]))"],
                       capture_output=True, text=True, timeout=30)
    if r.returncode:
        sys.exit("FAIL " + r.stderr[:800])
    m = json.loads(r.stdout)
    ok("Case &lt;news>" in m[0] and 'data-tipc="1"' in m[0] and 'role="button" tabindex="0" data-x="1"' in m[0], "7 a row opens, its words behind the ⓘ")
    ok("<i>" not in m[1] and "c-ii" not in m[1], "7 a row with nothing to open or say has no arrow and no ⓘ")
    ok(m[2] == "Starts daily. 7 steps." and "2 need you" in m[3], "7 the ⓘ's text is whole sentences")
    ok("share" not in got["debug"]["row"] and "runs" in got["debug"]["more"], "4 a debugging copy: no Share, its runs under More")
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
    import build_workflows
    st = lambda k, kids=None, **x: dict({"key": k, "title": k, "short": "x"}, **({"kids": kids} if kids else {}), **x)
    ws = [{"path": [st("a"), st("loop:e", [st("b"), st("c", [st("way")])], loop=True), st("d")]},
          {"path": [st("stage:s", [st("e")]), st("f")]}]
    build_workflows.step_playbook({"workflows": ws})
    lines = [[(x["sec"], x["key"]) for x in w["playbook"]] for w in ws]
    ok(lines[0] == [("First", "a"), ("loop:e", "b"), ("loop:e", "c"), ("Then", "d")], f"5 a loop's own steps are listed: {lines[0]}")
    ok(lines[1] == [("stage:s", "e"), ("Steps", "f")], f"5 a stage's too: {lines[1]}")
    w = {"path": [st("loop:e", [st("q")], loop=True)], "steps": [
        {"key": "q", "alts": [{"when": "yes", "then": "Sends it"}, {"when": "No", "then": "stops", "ends": True}]},
        {"key": "b", "title": "Look it up", "on": {"step": "q", "alt": 0}},
        {"key": "c", "title": "sends it", "on": {"step": "q", "alt": [0]}}]}
    build_workflows.step_playbook({"workflows": [w]})
    got = w["playbook"][0].get("ways")
    ok(got == [{"when": "Yes", "then": "Sends it", "via": ["Look it up"]}, {"when": "No", "then": "Stops", "ends": True}],
       f"6 each answer, with the steps only it runs: {got}")
    print("all passed" if not FAILS else f"{len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
