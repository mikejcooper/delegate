#!/usr/bin/env python3
"""Test of a workflow page's Analytics tab (workflow-viewer.html analTab).

  1  real use only: tries, tests and other workflows' runs are in no figure and not in the list
  2  days picked on the chart are added up, in the figures and the list: one, several apart, or a run of days
  3  the scale starts at $1, so a cent is never a full-height bar; no recorded cost is said, not shown as $0
  4  the same request again on one day is one row; words from a run are escaped
  5  a loop's run opens to its items; nothing yet says so

    python3 -I test_agent_analytics.py
"""
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(os.path.dirname(HERE), "workflow-viewer.html")
S = "workflow-news-a"


def run(day, label, usd, mode="real", skill=S, **x):
    return dict({"day": day, "at": "09:00", "wf": "wf-1", "skill": skill, "label": label, "ended": "done", "mode": mode, "secs": 90, "usd": usd}, **x)


DATA = {"today": "2026-12-26", "first_day": "2026-11-01", "days": [], "runs": [
    run("2026-12-01", "Old <b>run</b>", 4.0), run("2026-12-20", "Tried", 9.0, "try"), run("2026-12-20", "Other", 9.0, skill="workflow-news-b"),
    run("2026-12-24", "Loop", None, ended="needs_you", run="run-1", items=[run("2026-12-24", "Item one", None)])],
    "edits": [{"day": "2026-12-25", "usd": 0.01, "workflows": [S, "workflow-news-b"], "what": "Card text"}] * 2}
FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def main():
    if not shutil.which("node"):
        print("skip: no node")
        return
    with open(PAGE, encoding="utf-8") as fh:
        src = fh.read()
    code = re.search(r"^var AN=null.*?(?=^/\* Core steps UI 16)", src, re.S | re.M).group(0)
    esc = re.search(r"^function esc\(.*$", src, re.M).group(0)
    js = "var document={addEventListener:function(){}},UI={},localStorage={getItem:function(){return null}};function render(){}\n" + esc + "\n" + code + f"""
AN={json.dumps(DATA)};var v={{id:"a",skill:"{S}"}},o={{}};
o.all=analTab(v);ANs.days={{"2026-12-01":1}};o.day=analTab(v);ANs.days["2026-12-25"]=1;o.two=analTab(v);
ANs.days={{"2026-12-24":1,"2026-12-25":1}};o.span=analTab(v);ANs.days={{}};
ANs.period=7;o.week=analTab(v);ANs.list="changes";o.changes=analTab(v);ANs.list="runs";
ANopen["run-1"]=true;o.open=analTab(v);o.none=analTab({{id:"z",skill:"workflow-x-z"}});
console.log(JSON.stringify(o))"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    if r.returncode:
        sys.exit("FAIL " + r.stderr[:800])
    got = json.loads(r.stdout)
    figs = lambda h: re.findall(r"</span><b>(.*?)</b>", h)
    names = lambda h: re.findall(r'<th scope="row">(?:<a [^>]*>)?(.*?)<', h)
    ok(figs(got["all"]) == ["$4.01", "$4.00", "$0.01"], f"1 spent, running, building: {figs(got['all'])}")
    ok(names(got["all"]) == ["Loop", "Old &lt;b&gt;run&lt;/b&gt;"], f"1, 4 its real runs, newest first, escaped: {names(got['all'])}")
    ok(names(got["day"]) == ["Old &lt;b&gt;run&lt;/b&gt;"] and figs(got["day"]) == ["$4.00", "$4.00", "$0.00"], "2 one day: its runs and its figures")
    ok(figs(got["two"]) == ["$4.01", "$4.00", "$0.01"] and "Runs 1<" in got["two"] and "Changes 2<" in got["two"]
       and "Spent \u00b7 2 days" in got["two"] and "1 Dec + Fri" in got["two"], "2 two days apart are added up")
    ok(names(got["span"]) == ["Loop"] and "Thu 24 Dec \u2013 Fri 25 Dec" in got["span"], "2 days next to each other read as a span")
    bars = [float(x) for x in re.findall(r"calc\(([\d.]+)%", got["week"])]
    ok(bars and max(bars) <= 1.01, f"3 a cent is a sliver: {bars}")
    ok("1 of 1 run has no recorded cost." in got["week"], "3 a run with no recorded cost is said")
    ok(names(got["changes"]) == ["Card text"] and "2 times" in got["changes"], "4 a repeated request is one row")
    ok(names(got["open"]) == ["Loop", "Item one"] and "Needed you" in got["open"], "5 a loop's run opens to its items")
    ok("No runs in this period." in got["none"], "5 nothing yet says so")
    print("all passed" if not FAILS else f"{len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
