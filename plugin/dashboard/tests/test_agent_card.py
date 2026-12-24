#!/usr/bin/env python3
"""Test of the suggested agent on Your activity (memory/today.html agentCard), and of a new install's first day.

  1  agents: one at a time, biggest saving first, with See all and the arrows; one alone has neither
  2  closed: one row with the number and the saving, and it stays closed when more are found
  3  before the first look: the first three days and when the agents come; a look that found none; one that failed; one under way
  4  Not now: set aside (not counted), kept in not-now.json, and brought back
  5  the first day: Update now with no block yet makes no model call, is no failure, and doesn't count as an update

Needs the Mac app's Python for 4 and 5:    ~/.delegate/.venv/bin/python dashboard/tests/test_agent_card.py
"""
import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = (HERE.parent / "memory" / "today.html").read_text()
if not shutil.which("node"):
    print("skipped: no node")
    sys.exit(0)
fails = 0


def ok(c, what):
    global fails
    fails += not c
    print(("ok   " if c else "FAIL ") + what)


js = SRC[SRC.rindex("<script>") + 8:SRC.rindex("</script>")]
STUB = """
const el=()=>({style:{},dataset:{},classList:{add(){},toggle(){},contains(){return false}},setAttribute(){},appendChild(){},addEventListener(){},querySelector(){return null},querySelectorAll(){return []}});
globalThis.document={getElementById:el,querySelector:()=>null,querySelectorAll:()=>[],createElement:el,addEventListener(){},body:el(),documentElement:el(),title:''};
globalThis.window=globalThis;window.addEventListener=()=>{};window.parent=window;globalThis.location={search:'',pathname:'/today',href:'http://x/today'};
globalThis.history={pushState(){},replaceState(){}};globalThis.matchMedia=()=>({matches:false,addEventListener(){}});
const kept={};globalThis.localStorage={getItem:(k)=>kept[k]??null,setItem:(k,v)=>{kept[k]=v}};
globalThis.fetch=()=>new Promise(()=>{});globalThis.caches={open:()=>new Promise(()=>{})};globalThis.setInterval=()=>0;
"""
TEST = """
;const A=(name,m,x)=>({name,summary:'About '+name,options:[1,2,3,4].map((n)=>({do:'Step '+n})),saved:{'2026-12-22':m},days:['2026-12-22'],topics:['t1'],n_days:1,...x});
const base=(agents,find,found)=>({today:'2026-12-24',days:{'2026-12-22':{active:300,tper:{t1:200},span:[540,900],blocks:[],calls:[],apps:{}}},topics:{t1:{name:'T',area:'invoicing'}},threads:[],
  agent_ideas:{agents,n_days:7,days:['2026-12-18','2026-12-24'],found},auto:{notes:{},at:{},by:{},spent:0,find}});
const F=(o)=>({state:'',next:new Date('2026-12-26T08:00').getTime()/1000,...o}),out={};
D=base([A('Small',20),A('Big',40),A('Mid',30,{status:'improves',target:{kind:'workflow',name:'workflow-inbox-summary',title:'Inbox summary'}})],F({}),'2026-12-23 08:00');
out.big=agentCard(); S.agcAt='Mid'; out.mid=agentCard(); S.agcAt='Gone'; out.gone=agentCard();
agcFlip(); out.shut=agentCard(); S.agShut=undefined; D.agent_ideas.agents.push(A('New',5)); out.still=agentCard(); agcFlip();
D.agent_ideas.agents[1].not_now=true; out.aside=agentCard(); out.tab=ideaCards('').top.length; out.later=ideaCards('later').xs.map((a)=>a.name);
D=base([A('Guess',40),A('Dived',5,{deep:{status:'done',map:{},suggest:{saves:'~1h a week'}}})],F({}),'2026-12-23 08:00'); out.dived=agentCard();
D=base([A('Only',40)],F({}),'2026-12-23 08:00'); out.one=agentCard();
D=base([],F({plan:['2026-12-23','2026-12-24','2026-12-25']})); out.wait=agentCard(); agcFlip(); out.waitShut=agentCard(); agcFlip();
D=base([],F({}),'2026-12-23 08:00'); out.none=agentCard();
D=base([],F({state:'failed'})); out.failed=agentCard(); D=base([],F({state:'running'})); out.busy=agentCard();
D=base([],null); out.sim=agentCard();
D=base([],F({plan:['2026-12-24','2026-12-25','2026-12-26']})); D.days={}; D.first_topics=Date.now()/1000+1800; readUrl(); out.day1=pageOverview(); out.tab1=pageAgentIdeas();
D=base([A('Only',40)],F({}),'2026-12-23 08:00'); out.tabStill=pageAgentIdeas(); S.mem={view:'paused',paused_until:0}; out.tabPaused=pageAgentIdeas(); S.mem=null;
D=base([],F({}),'2026-12-23 08:00'); out.tabNone=pageAgentIdeas(); D=base([],F({state:'running'}),'2026-12-23 08:00'); out.tabBusy=pageAgentIdeas(); D=base([A('Only',40)],null); out.tabSim=pageAgentIdeas();
console.log(JSON.stringify(out)); process.exit(0);
"""
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
    fh.write(STUB + js + TEST)
r = subprocess.run(["node", fh.name], capture_output=True, text=True)
os.unlink(fh.name)
assert r.returncode == 0, r.stderr[-1500:]
raw = json.loads(r.stdout)
x = {k: re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", v)).strip() if isinstance(v, str) else v for k, v in raw.items()}
ok(x["big"].startswith("Suggested agent 1 of 3 , still looking See all 3 Big About Big Step 1 Step 2 Step 3 Saves ~40m a week of 3h 20m on Invoicing"), "1a the biggest saving first, three steps, its area's time")
ok("2 of 3" in x["mid"] and "Improves Inbox summary" in x["mid"] and "1 of 3" in x["gone"], "1b the one stepped to; one no longer there: the first")
ok(" Dived " in x["dived"] and "Saves ~1h a week" in x["dived"], "1d ordered by the figure shown: the deep dive's when it has one")
ok("See all" not in x["one"] and x["one"].startswith("Suggested agent , still looking Only"), "1c one agent: no See all, no arrows")
ok(x["shut"] == "3 suggested agents save ~1h 30m a week" and x["still"] == "4 suggested agents save ~1h 35m a week", "2 closed to a row, and closed still when another is found")
ok("Finding your first agents Ready around Sat 26 Dec Noticed T , 3h 20m on Tue 22 Dec" in x["wait"] and 'aria-label="Day 2 of 3"' in raw["wait"]
   and x["waitShut"] == "First agents around Sat 26 Dec", "3a before the first look")
ok("No agents to suggest yet Looked Wed 23 Dec. Next look Sat 26 Dec. Look now" in x["none"] and "didn’t finish" in x["failed"] and "Look now" not in x["busy"]
   and x["sim"] == "", "3b none found, failed, under way; test data says nothing")
ok(x["aside"].startswith("Suggested agent 1 of 3") and "Big" not in x["aside"] and x["tab"] == 3 and x["later"] == ["Big"], "4a Not now: left out and not counted")
ok("Your first topics appear around" in x["day1"] and "Nothing recorded" not in x["day1"] and 'aria-label="Day 1 of 3"' in raw["day1"] and "Noticed" not in x["day1"], "5a the first day")
ok("Finding your first agents Ready around Sat 26 Dec" in x["tab1"] and "All 0" not in x["tab1"] and "Look now" not in x["tab1"], "6a the tab before the first look: the ring, no empty filters")
ok("Still looking , next ideas Sat 26 Dec Look now" in x["tabStill"] and "Paused until you resume, next look Sat 26 Dec" in x["tabPaused"] and 'rg-s off' in raw["tabPaused"], "6b with agents: still looking, or paused")
ok("No agents to suggest yet Next look Sat 26 Dec Look now" in x["tabNone"] and "Looking for agents About 15 minutes" in x["tabBusy"] and "Look now" not in x["tabBusy"]
   and "looking" not in x["tabSim"].lower(), "6c none found, looking now; test data says nothing")

TMP = os.path.join(tempfile.mkdtemp(), "data")   # memory goes beside it
os.mkdir(TMP)
os.environ["DAY_RECORDER_DATA"] = TMP
sys.path[:0] = [str(HERE.parents[1] / "mac"), str(HERE.parent / "memory")]
try:
    import memory_build as M
    import review
    import today
except ImportError as e:
    print(f"skipped 4b and 5b: {e}")
    sys.exit(bool(fails))
assert str(M.DATA_DIR).startswith(TMP), "test data only"
mem = Path(TMP) / "mem"
today._roots = lambda src="": (Path(TMP), mem)
(Path(TMP) / "agent_ideas.json").write_text(json.dumps({"agents": [{"name": "Big"}, {"name": "Small"}]}))
flags = lambda: [a["not_now"] for a in today.ideas_now(Path(TMP), mem)["agents"]]   # noqa: E731
today.set_not_now("", "Big")
aside = flags()
today.set_not_now("", "Big", False)
ok(aside == [True, False] and flags() == [False, False], "4b Not now is kept, and brought back")

calls = []
review.claude = lambda *a, **k: calls.append(a) or ("{}", 0, 0, 0.0)
import live_status  # noqa: E402
import recorder  # noqa: E402

recorder.open_db().close()
quiet = lambda *a: None   # noqa: E731
(Path(TMP) / "catchup").write_text("1")
log = []
M.live_tick(log=log.append)
st = live_status.live(data_dir=TMP)
ok(not calls and not [m for m in log if "failed" in m], f"5b the first minute, Update now pressed: no error and no model call {log}")
ok(st["update"] == "" and st["updated_at"] is None and not st["topics_ready"], "5c it is no failure, and no update yet")
day = dt.date.today()
review.blocks_path(day).parent.mkdir(parents=True, exist_ok=True)
review.blocks_path(day).write_text("")
M.TYPES.write_text(json.dumps({"areas": [], "activities": []}))
review.update_day(day, quiet)
ok(live_status.live(data_dir=TMP)["updated_at"], "5d once there are blocks, an update counts")
print("all passed" if not fails else f"{fails} failed")
sys.exit(bool(fails))
