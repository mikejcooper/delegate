#!/usr/bin/env python3
"""Test of models.py: the model a workflow runs on, from the Build page's button to the run it starts. In a throwaway
folder, with its own server on a free port; no model is called.

  1  each model has its runner: the same instructions, the exact model id models.py names
  2  no choice is Sonnet, medium; a choice, with how much it thinks, is kept, cleared with "default", and refused for an unknown model or workflow
  3  a plain request starts the chosen model's runner; a woken run gets the chosen model's id
  4  the server saves a choice from the board's own page only
  5  a plain run done by the runner is metered once, with its model; the picker shows what it cost
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
S = os.path.join(ROOT, "dashboard", "scripts")
TMP = os.path.realpath(tempfile.mkdtemp())
os.makedirs(os.path.join(TMP, ".claude"))
os.environ["CLAUDE_PROJECT_DIR"] = TMP
os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(TMP, "cc")
sys.dont_write_bytecode = True
for c in (["starter.py", "add"], ["build_workflows.py"], ["build_board.py"]):
    subprocess.run([sys.executable, "-I", os.path.join(S, c[0])] + c[1:], capture_output=True)
sys.path.insert(0, S)
import live  # noqa: E402
import meter  # noqa: E402
import models  # noqa: E402
import paths  # noqa: E402
import serve_board  # noqa: E402
import watch  # noqa: E402

FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def refused(f, *a):
    try:
        f(*a)
    except ValueError:
        return True
    return False


# 1
parts = {}
for m in models.MODELS:
    _, head, body = open(os.path.join(ROOT, "agents", m["agent"] + ".md"), encoding="utf-8").read().split("---\n", 2)
    parts[m["key"]] = (dict(l.split(": ", 1) for l in head.splitlines()), body)
ok(all(h["name"] == models.BY_KEY[k]["agent"] and h["model"] == models.BY_KEY[k]["id"] for k, (h, _) in parts.items()),
   "each runner has its name and exact model id")
ok(len({b for _, b in parts.values()}) == 1 and len({h["disallowedTools"] for h, _ in parts.values()}) == 1,
   "every runner has the same instructions and limits")

# 2
ok((models.chosen("nyt")["key"], models.chosen("nyt")["effort"]) == ("sonnet", "medium"), "no choice: Sonnet, medium")
models.save("nyt", "opus")
ok(models.chosen("nyt")["id"] == "claude-opus-5-6" and json.load(open(models.FILE)) == {"nyt": "opus medium"}, "a choice is kept")
models.save("nyt", "opus", "high")
ok(models.chosen("nyt")["effort"] == "high" and refused(models.save, "nyt", "opus", "huge"), "so is how much it thinks; an unknown level is refused")
ok(models.chosen("a", {"a": "fable"}, {"a": "w"})["effort"] == "high" and models.chosen("a", {"a": "opus high"}, {"a": "w"})["effort"] == "high"
   and models.chosen("a", {"a": ["x"]}, {"a": "w"})["key"] == "sonnet", "a choice from before levels reads as that model's usual one")
ok(refused(models.save, "nyt", "gpt") and refused(models.save, "nope", "opus"), "an unknown model or workflow is refused")
ok(models.chosen("nyt")["key"] == "opus", "a refused choice changes nothing")
two = {"a": "workflow-x-y", "b": "workflow-x-y", "c": "workflow-x-z"}
ok(models.chosen("b", {"a": "haiku"}, two)["key"] == "haiku" and models.chosen("c", {"a": "haiku"}, two)["key"] == "sonnet",
   "a choice counts for every start of that workflow, and no other")


# 3
def ask(run):
    open(live.trace_path(run), "w").write(json.dumps({"header": True, "run": run, "request": "check the new york times",
                                                      "started": live.now_iso(), "kind": "trigger"}) + "\n")
    return live.context(run, True, "check the new york times")


os.makedirs(paths.REQUESTS, exist_ok=True)
t = ask("dispatch-0001")
ok('subagent_type "delegate:workflow-runner-opus"' in t and 'with model "opus"' in t, "set to Opus: the Opus runner, with a way back")
ok('effort "high"' in t and json.loads(open(live.trace_path("dispatch-0001")).readline()).get("ran_on") == "Opus 5.6, high",
   "it is told how much to think, and the run keeps its exact model")
models.save("nyt", "default")
t = ask("dispatch-0002")
ok('subagent_type "delegate:workflow-runner", effort "medium"' in t, "cleared: the plain (Sonnet) runner")
cmds = []


class P:
    pid = 1

    def __init__(self, cmd, **kw):
        cmds.append(cmd)


real, watch.subprocess.Popen = watch.subprocess.Popen, P
watch.claude_bin, watch.signed_out_twins = (lambda: "/x/claude"), (lambda: [])
models.save("nyt", "haiku", "max")
watch.wake("nyt", {"n": 1, "since": "x", "source": "nyt"}, {})
watch.subprocess.Popen = real
ok(cmds and cmds[0][cmds[0].index("--model") + 1] == "claude-haiku-5-5", "a woken run gets the chosen model")
ok(cmds and cmds[0][cmds[0].index("--effort") + 1] == "max" and "Haiku 5.5, max" in " ".join(cmds[0]), "and how much it thinks")

# 3b  a schedule: its task is told the model, and a later change is caught by the run itself
def sched(*a):
    r = subprocess.run([sys.executable, "-I", os.path.join(S, "schedules.py"), *a], capture_output=True, text=True, cwd=TMP)
    return json.loads(r.stdout)


p = sched("set", "nyt", "every day 08:00")
ok((p["model"], p["effort"]) == ("claude-haiku-5-5", "max"), "a new schedule's task gets the model and level")
sched("synced", "nyt")
w = sched("window", "nyt")
ok("update_task" not in w and w["line"]["ran_on"] == "Haiku 5.5, max", "its runs keep the exact model")
models.save("nyt", "opus")
w = sched("window", "nyt")
ok(w["update_task"]["model"] == "claude-opus-5-6" and w["update_task"]["tasks"] and w["line"]["ran_on"] == "Haiku 5.5, max",
   "changed since: the run is told to update its own task")
models.save("nyt", "default")
ok("update_task" not in sched("window", "nyt") and not models.picked("nyt") and models.page("nyt")["schedule_off"],
   "never picked: its task is left alone, and the menu can say so")
sched("remove", "nyt")

# 4
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve_board.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
U = f"http://127.0.0.1:{srv.server_port}"


def post(body, **h):
    r = urllib.request.Request(U + "/model", json.dumps(body).encode(), dict({"Content-Type": "application/json", "Origin": U}, **h))
    try:
        with urllib.request.urlopen(r) as x:
            return x.status, json.load(x)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


ok(post({"trigger": "nyt", "model": "fable", "effort": "low"}) == (200, {"ok": True, "chosen": "fable", "effort": "low"}) and models.chosen("nyt")["key"] == "fable",
   "the board's page saves a choice")
ok(post({"trigger": "nyt", "model": "opus"}, Origin="http://evil.example")[0] == 403
   and post({"trigger": "nyt", "model": "opus"}, Host="evil.example")[0] == 403
   and post({"trigger": "nyt", "model": "opus"}, **{"Content-Type": "text/plain"})[0] == 403
   and models.chosen("nyt")["key"] == "fable", "another site can't")
ok(post({"trigger": "nyt", "model": "x"})[0] == 400 and post(["x"])[0] == 400, "a wrong choice is refused")

# 5
D = os.path.join(meter.transcripts_dir(), "s1", "subagents")
os.makedirs(D)
os.makedirs(paths.RUNS, exist_ok=True)
for n, g in (("wf-aaaaaaaa-a1", "dispatch-0002"), ("wf-bbbbbbbb-a1", "dispatch-0009")):
    open(os.path.join(paths.RUNS, n + ".jsonl"), "w").write(json.dumps(
        {"header": True, "run": n, "kind": "run", "group": g, "skill": "workflow-news-nyt-briefing" if g[-1] == "2" else "workflow-x-other",
         "started": "2026-12-01T10:00:10Z"}) + "\n")
use = {"input_tokens": 1000000, "output_tokens": 0}
open(os.path.join(D, "agent-1.jsonl"), "w").write("\n".join(json.dumps(x) for x in (
    {"type": "user", "timestamp": "2026-12-01T10:00:00Z", "message": {"content": "Folder: x. Brief: live/briefs/dispatch-0002.md."}},
    {"type": "assistant", "timestamp": "2026-12-01T10:01:00Z", "message": {"id": "m1", "model": "claude-sonnet-5-6", "usage": use}},
    {"type": "assistant", "timestamp": "2026-12-01T10:01:17Z", "message": {"id": "m1", "model": "claude-sonnet-5-6", "usage": use}})) + "\n")
meta = os.path.join(D, "agent-1.meta.json")
json.dump({"agentType": "delegate:workflow-runner", "description": "NY Times"}, open(meta, "w"))
main = os.path.join(meter.transcripts_dir(), "s1.jsonl")
open(main, "w").write("")
now, meter.time.time = meter.time.time, lambda: 1796119300.0   # moments after its last line
ok(meter.meter_session(main, meter.metered(), meter.prices()) == [], "a runner still going isn't metered yet")
meter.time.time = now
json.dump({"agentType": "delegate:workflow-runner", "description": "NY Times", "finished": True}, open(meta, "w"))
got = meter.meter_session(main, meter.metered(), meter.prices())
ok(len(got) == 1 and got[0]["usd"] == 2.0 and got[0]["runs"] == ["wf-aaaaaaaa-a1"] and got[0]["secs"] == 77,
   "finished: one line, its own run, each model call once")
ok(meter.meter_session(main, meter.metered(), meter.prices()) == [], "metered only once")
shutil.copy(os.path.join(D, "agent-1.jsonl"), os.path.join(D, "agent-2.jsonl"))
first = open(os.path.join(D, "agent-2.jsonl")).read().replace("live/briefs", ".delegate-data/system/board/live/briefs")
open(os.path.join(D, "agent-2.jsonl"), "w").write(first)
m2 = os.path.join(D, "agent-2.meta.json")
json.dump({"agentType": "general-purpose", "finished": True}, open(m2, "w"))
ok(meter._runner(os.path.join(D, "agent-2.jsonl")) is not None, "an agent standing in for the runner is metered too")
old = json.dumps({"type": "attachment", "timestamp": "2020-01-01T00:00:00Z", "attachment": {"prompt": "earlier"}}) + "\n"
open(os.path.join(D, "agent-2.jsonl"), "w").write(old + first)
x = meter.meter_runner("s", os.path.join(D, "agent-2.jsonl"), meter.prices())
ok(bool(x) and x["secs"] < 86400 and not x["day"].startswith("2020"), "copies of earlier messages before its prompt don't count")
open(os.path.join(D, "agent-2.jsonl"), "w").write(first.replace("Brief: ", "See "))
ok(meter._runner(os.path.join(D, "agent-2.jsonl")) is None, "any other agent isn't")
import analytics  # noqa: E402
for n, k in (("run-1", "batch"), ("wf-cccccccc-a1", "run"), ("wf-dddddddd-a1", "run")):
    open(os.path.join(paths.RUNS, n + ".jsonl"), "w").write(json.dumps(
        {"header": True, "run": n, "kind": k, "wf": n[:11], "group": "g", "skill": "workflow-x-loop", "started": "2026-12-02T10:00:00Z",
         **({"batch": "run-1"} if k == "run" else {"flow": "x-loop"})}) + "\n")
keep = open(meter.LEDGER).read()
open(meter.LEDGER, "a").write(json.dumps({"day": "2026-12-02", "kind": "run", "usd": 1.0, "runs": ["run-1", "wf-cccccccc-a1", "wf-dddddddd-a1"]}) + "\n")
got = [r for r in analytics.data()["runs"] if r["skill"] == "workflow-x-loop"]
ok(len(got) == 1 and got[0]["usd"] == 1.0 and got[0]["flow"] == "x-loop", "a loop is one run, with its whole cost")
ok([x["usd"] for x in got[0]["items"]] == [0.5, 0.5], "its items share it")
open(meter.LEDGER, "w").write(keep)
with urllib.request.urlopen(U + "/models.json?trigger=nyt") as r:
    j = json.load(r)
by = {m["key"]: m["ran"] for m in j["models"]}
ok((j["chosen"], j["effort"], j["suggested"]["model"], len(j["efforts"])) == ("fable", "low", "sonnet", 5) and by["sonnet"] == {"runs": 1, "usd": 2.0, "secs": 77} and by["opus"] is None, "the picker shows its cost on that model")
with urllib.request.urlopen(U + "/models.json?trigger=nope") as r:
    ok(json.load(r) is None, "no such workflow: nothing to show")
srv.shutdown()

shutil.rmtree(TMP, ignore_errors=True)
print("FAILED: " + "; ".join(FAILS) if FAILS else "all passed")
sys.exit(1 if FAILS else 0)
