#!/usr/bin/env python3
"""Test of the jump: a click on the Mac app's pop-up reaches only the board page beside that run's chat.

    python3 -I test_jump.py      (a server of its own on a spare port; Node for the page's half)
"""
import http.client
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading

DASH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(DASH, "scripts"))
import live  # noqa: E402
import serve_board  # noqa: E402

FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve_board.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
HOST = f"127.0.0.1:{srv.server_port}"


def call(method, path, body=None, **head):
    c = http.client.HTTPConnection(HOST, timeout=5)
    c.request(method, path, json.dumps(body) if body is not None else None, head)
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"null")


GOOD = {"Origin": "http://" + HOST, "Content-Type": "application/json"}
TO = "/workflow-viewer.html?w=bills-due&run=wf-1-a1"
ok(call("GET", "/jump.json") == (200, None), "1 nothing clicked: nothing to do")
ok(call("POST", "/jump", {"chat": "local_a", "to": TO}, **{**GOOD, "Origin": "http://evil.test"})[0] == 403, "2 another site can't move the board")
ok(call("POST", "/jump", {"chat": "local_a", "to": TO}, **{"Origin": "http://" + HOST})[0] == 403, "3 nor a plain form")
for i, bad in enumerate(("http://evil.test/", "//evil.test/workflows.html?a=1", "/workflows.html?a=<script>", "/memory.html?x=1")):
    ok(call("POST", "/jump", {"chat": "local_a", "to": bad}, **GOOD)[0] == 400, f"4{'abcd'[i]} only a run's page on the board")
ok(call("POST", "/jump", {"chat": "../a", "to": TO}, **GOOD)[0] == 400, "5 only a real conversation ID")
ok(call("POST", "/jump", {"chat": "local_a", "to": TO}, **GOOD)[0] == 200, "6 a click is taken")
j = call("GET", "/jump.json")[1]
ok(j and j["chat"] == "local_a" and j["to"] == TO, "7 and passed on")
serve_board.JUMP["t"] -= 61
ok(call("GET", "/jump.json") == (200, None), "8 for a minute only")

opened, real = [], subprocess.run
serve_board.subprocess.run = lambda a, **k: opened.append(a) or subprocess.CompletedProcess(a, 0)   # no browser opens in a test
ok(call("POST", "/open", {"to": "/memory.html?at=%2Ftoday"}, **{**GOOD, "Origin": "http://evil.test"})[0] == 403, "8a another site can't open a browser")
for bad in ("http://evil.test/", "//evil.test/a.html", "/../a.html", "/memory.html?x=<b>", "/memory.html\n", None):
    ok(call("POST", "/open", {"to": bad}, **GOOD)[0] == 400, f"8b not a page of the board: {bad!r}")
ok(not opened, "8c and nothing opened")
ok(call("POST", "/open", {"to": "/memory.html?at=%2Ftoday%3Fp%3Dideas"}, **GOOD)[0] == 200
   and opened == [["open", f"http://{HOST}/memory.html?at=%2Ftoday%3Fp%3Dideas"]], "8d the board's own page opens")
serve_board.subprocess.run = real
srv.shutdown()

os.environ["CLAUDE_CODE_HOST_SESSION_ID"] = "local_a"
ok(live.builder_url("wf-1-a1", wf="bills-due").endswith("?w=bills-due&run=wf-1-a1&chat=local_a"), "9 a run's address names its chat")
ok(live.with_chat("http://x/workflows.html") == "http://x/workflows.html?chat=local_a", "10 the Inbox's too")
os.environ["CLAUDE_CODE_HOST_SESSION_ID"] = ""
ok(live.builder_url("wf-1-a1", wf="bills-due").endswith("&run=wf-1-a1"), "11 outside the Claude app it doesn't")

if shutil.which("node"):
    src = open(os.path.join(DASH, "topbar.js"), encoding="utf-8").read()
    code = re.search(r"var JOFF=0;.*?(?=function pollLive)", src, re.S).group(0)
    js = """
const run=async(ua,search,stored,j)=>{const S={...stored},sessionStorage={getItem:k=>k in S?S[k]:null,setItem:(k,v)=>{S[k]=v}};
 const location={search,href:""},navigator={userAgent:ua},fetch=()=>Promise.resolve({ok:true,json:()=>Promise.resolve(j)});
 const f=new Function("sessionStorage","location","navigator","fetch",CODE+";return pollJump");
 const p=f(sessionStorage,location,navigator,fetch);location.search="";p();await new Promise(r=>setTimeout(r,5));const a=location.href;location.href="";p();await new Promise(r=>setTimeout(r,5));return [a,location.href]};
(async()=>{const C="X Claude/19.1 Y",J={id:"1",chat:"local_a",to:"/workflows.html?item=wf-1"};
console.log(JSON.stringify([await run(C,"?chat=local_a",{},J),await run(C,"?chat=local_b",{},J),await run(C,"",{},J),await run("Chrome/1","?chat=local_a",{},J),
 await run(C,"",{"dlg.chat":"local_a"},J),await run(C,"?chat=local_a",{},{...J,to:"https://evil.test/"})]))})()
""".replace("CODE", json.dumps(code))
    got = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True).stdout or "[]")
    ok(got[:1] == [["/workflows.html?item=wf-1", ""]], "12 the page beside that chat goes there, once")
    ok(got[1:4] == [["", ""]] * 3, "13 another chat's page, one no run opened and another browser stay put")
    ok(got[4:5] == [["/workflows.html?item=wf-1", ""]], "14 the tab still knows its chat on a later page")
    ok(got[5:] == [["", ""]], "15 never to another site")
sys.exit(1 if FAILS else 0)
