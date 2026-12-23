"""Which runs needed the user, and which chat turns a run's cost comes from (scripts/analytics.py, scripts/meter.py).
Made-up traces and transcript in a folder of its own.   ~/.delegate/.venv/bin/python test_run_counts.py"""
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import analytics as A  # noqa: E402
import meter as M  # noqa: E402
import paths  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="dl-counts-"))
paths.RUNS, paths.REQUESTS = str(TMP / "runs"), str(TMP / "requests")
paths.DONE_LIST = A.HIST = str(TMP / "none")
os.environ["DELEGATE_HOME"] = str(TMP)
os.makedirs(paths.RUNS)
os.makedirs(paths.REQUESTS)
A.entries.load = lambda: [{"id": "bills", "skill": "workflow-finance-bills"}]
fails = 0


def ok(c, what):
    global fails
    fails += not c
    print(("ok   " if c else "FAIL ") + what)


def put(folder, name, *rows):
    Path(folder, name + ".jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def end(verdict, attention="none", status="done"):
    return {"end": True, "t": "2026-12-01T10:02:00Z", "status": status, "attention": attention, "verdict": verdict}


print("a run that needed the user")
for verdict, want in (("**5 bills need you**: 2 late", "needs_you"), ("1 invoice needs you", "needs_you"),
                      ("Nothing needs you", "done"), ("No bills need you", "done"), ("All paid", "done")):
    ok(A._ended(end(verdict), 0, 0) == want, f"{verdict!r} -> {want}")
ok(A._ended(end("All paid", "action"), 0, 0) == "needs_you", "attention action, whatever the headline")

print("a request that stopped before its first step")
head = {"header": True, "started": "2026-12-01T10:00:00Z", "kind": "trigger"}
put(paths.REQUESTS, "dispatch-1", dict(head, run="dispatch-1"), {"entry_match": "bills"}, end("Slack needs signing in", "action"))
put(paths.REQUESTS, "dispatch-2", dict(head, run="dispatch-2"), {"entry_match": "bills"}, end("1 waits", "action"))
put(paths.REQUESTS, "dispatch-3", dict(head, run="dispatch-3"), {"entry_match": "bills"}, end("Nothing new"))
put(paths.RUNS, "wf-aa-a1", dict(head, run="wf-aa-a1", wf="wf-aa", group="dispatch-2", kind="run", skill="workflow-finance-bills"), end("Yes?", "action"))
runs = A.data()["runs"]
ok(sorted(r["run"] for r in runs if r.get("stopped")) == ["dispatch-1"], "counted once; not one whose run counts already, nor one with nothing new")
ok(sum(r["ended"] == "needs_you" for r in runs) == 2, "both show as needing you")

print("a run's cost, when the dispatcher was loaded earlier in the chat")


def turn(cmd):
    msg = {"id": "m1", "model": "claude-sonnet-5-6", "usage": {"input_tokens": 1000, "output_tokens": 1000},
           "content": [{"type": "tool_use", "name": "Bash", "input": {"command": cmd}}]}
    rows = [{"type": "user", "uuid": "u1", "timestamp": "2026-12-01T09:59:58Z", "message": {"content": "run bills"}},
            {"type": "assistant", "timestamp": "2026-12-01T10:02:00Z", "message": msg}]
    return M.meter_turn("s", {"first": rows[0], "lines": rows}, None, [], M.prices())


x = turn("trace.py start wf-aa-a1")
ok(bool(x) and x["kind"] == "run" and x["runs"] == ["wf-aa-a1"], "a turn that started a run is metered as a run")
ok(turn("ls") is None, "a turn beside another chat's run is not")
ok(turn("cat wf-bb-a1.jsonl") is None, "nor one that only reads an older run")
print("all passed" if not fails else f"{fails} failed")
sys.exit(bool(fails))
