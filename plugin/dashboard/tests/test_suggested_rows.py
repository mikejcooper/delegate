#!/usr/bin/env python3
"""A workflow's Suggested update is one strip whoever suggested it (workflow-viewer.html sugRows / sugLine), and a picked
run's steps follow Simple | Details (path.js o.brief). Made-up suggestions; needs node.

    python3 -I test_suggested_rows.py
"""
import json
import os
import shutil
import subprocess
import sys

DASH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


if not shutil.which("node"):
    print("skipped: no node here")
    sys.exit(0)
page = open(os.path.join(DASH, "workflow-viewer.html"), encoding="utf-8").read()
fns = page[page.index("function sugWords("):page.index("function sugBar(")]


def idea(name, *what, status=""):
    return {"from": "idea", "mk": {"status": status}, "line": f'Make the change from "{name}", folder ~/ideas/{name}/ (make the change).',
            "s": {"name": name}, "u": {"starts": [], "changes": [{"what": w, "start": -1, "n": 0, "i": i} for i, w in enumerate(what)]}}


def work(sid, title):
    return {"from": "work", "s": {"id": sid, "title": title, "detail": "Seen twice"}}


SAME = [idea("spotted", "Also brief companies named in a chat without a saved link", "Add competitors to each brief"),
        work("s1", "Brief companies you research without saving links"), work("s2", "Read the company page too"),
        work("s3", "Add main competitors to the brief")]
JS = """const fs=require("fs"),vm=require("vm"),mem={};
const c={console,window:{},localStorage:{getItem:k=>mem[k]||null,setItem:(k,v)=>{mem[k]=v}},document:{addEventListener(){}},
 esc:x=>String(x),cmdName:()=>"brief",readLine:()=>"",updHref:()=>""};vm.createContext(c);
const I=JSON.parse(fs.readFileSync(0,"utf8"));vm.runInContext(I.fns,c);
const rows=c.sugRows(I.same),o={rows,mixed:c.sugLine({},rows),idea:c.sugLine({},c.sugRows([I.same[0]])),busy:c.sugRows([I.busy]).length};
vm.runInContext(fs.readFileSync(I.path,"utf8")+";globalThis.P=Path",c);
const st=[{n:"1",key:"a",title:"Read it",line:"plan one"},{n:"2",key:"b",title:"File it",line:"plan two"}],
 say={a:"Read 3 pages",b:"Could not file it"},opt=()=>({id:"t",brief:true,said:s=>say[s.key],state:s=>s.key==="a"?"done":"fail"});
o.simple=c.P.list(st,opt());mem["dlg.stepsView"]="details";
vm.runInContext("globalThis.P2=(function(){"+fs.readFileSync(I.path,"utf8")+";return Path})()",c);o.details=c.P2.list(st,opt());
console.log(JSON.stringify(o))"""
p = subprocess.run(["node", "-e", JS], capture_output=True, text=True, input=json.dumps(
    {"fns": fns, "same": SAME, "busy": idea("b", "Something new", status="running"), "path": os.path.join(DASH, "path.js")}))
if p.returncode:
    print("FAIL the page's code ran\n" + p.stderr)
    sys.exit(1)
R = json.loads(p.stdout)
ok([r["what"] for r in R["rows"]] == ["Also brief companies named in a chat without a saved link", "Add competitors to each brief", "Read the company page too"],
   "1 one list; two asking for the same thing are one row")
ok(R["rows"][0]["also"]["id"] == "s1" and R["rows"][2]["id"] == "s2" and R["rows"][1]["also"]["id"] == "s3", "2 a joined row still knows the other one, so dismissing it dismisses both")
ok("as one draft, 1) " in R["mixed"]["base"] and "Changes 1, 2 from the agent idea in folder ~/ideas/spotted/" in R["mixed"]["base"], "3 a mix is one change request that names the idea's folder")
ok(R["idea"]["idea"] == "spotted" and R["idea"]["base"].startswith("Make the change"), "4 only an idea's own changes keep the idea's line")
ok(R["busy"] == 0, "5 an idea being drafted is left out")
row1, row2 = R["simple"].split("File it")[0], R["simple"].split("File it")[-1]
ok('data-tip="Read 3 pages"' in row1 and 'class="pa-s"' not in row1, "6 Simple: a done step's words sit behind its info button")
ok("Could not file it" in row2, "7 Simple: a failed step keeps its words")
ok("Read 3 pages</span>" in R["details"], "8 Details: they show under the title")
sys.exit(1 if FAILS else 0)
