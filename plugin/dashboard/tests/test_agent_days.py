#!/usr/bin/env python3
"""Test of Suggested agents' chart by day (memory/today.html agentDays).

  1  over the page's own period, a bar per day the finder looked at, as high as the time the agents would have saved, a block per agent
  2  the hover card names every agent seen that day, saved or not; a day with none seen has no bar
  3  a day not recorded, or not looked at by the finder, is striped; picked days are the page's own (S.sel)
  4  nothing saved yet, or no finder run: no chart

    python3 -I test_agent_days.py
"""
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(os.path.dirname(HERE), "memory", "today.html"), encoding="utf-8").read()
if not shutil.which("node"):
    print("skipped: no node")
    sys.exit(0)
code = SRC[SRC.index("const agSaved = "):SRC.index("function pageAgentIdeas()")]
JS = """
const add=(s,n)=>{const d=new Date(s+'T12:00:00Z');d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10)};
const dl=(s)=>'Day '+(+s.slice(8)),fm=(m)=>m+'m',esc=String,plural=(n,a,b)=>n+' '+(n===1?a:b),NONE='none',agArea=(a)=>a.area,colourOf=(g)=>g,impTitle=(a)=>a.name;
const S={},pd=(s)=>new Date(s+'T12:00:00Z'),weekData=()=>({W:[1,2,3,4,5,6].map((n)=>'2026-12-0'+n)}),A=(name,saved,days)=>({name,area:'c-'+name,saved,days});
const days={'2026-12-01':{},'2026-12-02':{},'2026-12-04':{},'2026-12-05':{},'2026-12-06':{}};
let D={days,agent_ideas:{days:['2026-12-01','2026-12-05'],agents:[A('One',{'2026-12-01':10,'2026-12-02':5},['2026-12-01','2026-12-04']),A('Two',{'2026-12-01':30},['2026-12-01'])]}};
""" + code + """
const out={all:agentDays()}; S.sel=['2026-12-01','2026-11-01']; out.sel=agentDays();
D={days,agent_ideas:{days:['2026-12-01','2026-12-05'],agents:[A('One',{},['2026-12-01'])]}}; out.none=agentDays().html;
D={days}; out.never=agentDays().html; console.log(JSON.stringify(out));
"""
r = subprocess.run(["node", "-e", JS], capture_output=True, text=True)
assert r.returncode == 0, r.stderr
x = json.loads(r.stdout)
fails = 0


def ok(c, what):
    global fails
    fails += not c
    print(("ok    " if c else "FAIL  ") + what)


h = x["all"]["html"]
bars = re.split(r'(?=<span class="colw)', h.split('<div class="xl"')[0])[1:]
ok(len(bars) == 3 and h.count("<b>") - 3 == 6, "a bar on each day with an agent seen")
ok("height:100%" in bars[0] and bars[0].index("c-Two") < bars[0].index("c-One"), "the day's height, biggest agent first")
ok(bars[0].split("</button>")[0].count("<i ") == 2, "a block per agent")
ok("2 agents" in bars[0] and "~30m" in bars[0], "the hover card names them with their time")
ok("height:0%" in bars[2] and "One" in bars[2] and "~" not in bars[2].split('class="hc"')[1], "seen but nothing saved: still named, no time")
ok(h.count('class="colb no"') == 2 and h.count("Not looked at") == 1, "a day not recorded, or not looked at, is striped")
ok(x["sel"]["sel"] == ["2026-12-01"] and x["sel"]["html"].count("colb sel") == 1 and x["sel"]["html"].count("colb dim") == 2, "picked days marked, others dimmed")
ok(x["none"] == "" and x["never"] == "", "nothing to draw: no chart")
sys.exit(1 if fails else 0)
