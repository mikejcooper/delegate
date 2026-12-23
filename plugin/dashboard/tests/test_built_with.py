#!/usr/bin/env python3
"""Test that a workflow remembers which Delegate built it, in a throwaway folder with a copy of the plugin whose
version the test moves on: built by 1.0.0, then changed, undone, published and renamed by later ones.

  1  create stamps it; the stamp is on the board's data and isn't a draft by itself
  2  a change through the change file can't alter it, and Undo keeps it
  3  publishing (under its proper name) and a rename keep it; each version says the Delegate that made it
  4  "built --before" lists the older ones, those from before this was recorded included
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = os.path.realpath(tempfile.mkdtemp())
P, D = os.path.join(TMP, "plugin"), os.path.join(TMP, "folder")
shutil.copytree(ROOT, P, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store", "mac", "tests"))
os.makedirs(os.path.join(D, ".claude"))
DATA = os.path.join(D, ".delegate-data")
fails = 0


def ok(cond, what):
    global fails
    print(("ok   " if cond else "FAIL ") + what)
    fails += not cond


def version(v):
    f = os.path.join(P, ".claude-plugin", "plugin.json")
    d = json.load(open(f))
    json.dump(dict(d, version=v), open(f, "w"))


def run(script, *args):
    r = subprocess.run([sys.executable, "-I", os.path.join(P, "dashboard", "scripts", script), *args], cwd=D,
                       capture_output=True, text=True, env=dict(os.environ, CLAUDE_PROJECT_DIR=D))
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"error": (r.stdout + r.stderr)[-600:]}


def board(skill):
    return json.load(open(os.path.join(DATA, "config", "board", skill + ".json")))["workflows"][0]


DRAFT = {
    "short": "Note", "name": "Note: writes one down", "desc": "Writes one note down.", "summary": "Writes a note.",
    "steps": [{"key": "write", "type": "act", "tag": "Write", "title": "Write the note", "what": "Writes it",
               "tip": "Writes the note", "text": "Write the note.", "makes": "a note"}],
    "simulated": [{"label": "If: a note", "res": {"write": "Written"}, "taken": {}, "out": ["done", "A note"]}],
    "draft": {"kind": "new", "request": "write a note", "needs": {"text": {"required": True, "example": "hi"}},
              "examples": [{"title": t, "path": "If: a note", "gets": "A note", "does": ["Writes it"], "ok": "A note"}
                           for t in ("Short note", "Long note")],
              "results": {"If: a note": [{"k": "shown", "t": "A note"}]},
              "trigger": {"id": "note", "name": "Note", "summary": "A note to write.", "starts_on": ["write a note"],
                          "in_run_all": False, "reads": "web · now", "item_key": "the date", "takes": "one note",
                          "noun": "note", "when": "On request", "one_item": True, "get": "Take the note.",
                          "keep": "Keep it.", "steps": [
                              {"title": "Get the note", "type": "read", "tag": "Get", "what": "Takes it", "tip": "Takes the note", "makes": "a note"},
                              {"title": "Keep it", "type": "check", "tag": "Keep", "what": "Keeps it", "tip": "Keeps the note", "makes": "the note"}]},
              "uses": [], "skill": {"title": "Note", "plain": "I write notes.", "description": "Writes one note.",
                                    "report": "Say it is written."},
              "naming": {"category": "news", "category_name": "News", "short": "Note",
                         "skills": {"workflow": "workflow-news-note"}}}}
NEW, SK = "workflow-new-note", "workflow-news-note"
version("1.0.0")
drafts = subprocess.run([sys.executable, "-I", "-c", f"import sys;sys.path.insert(0,{os.path.join(P, 'dashboard', 'scripts')!r});"
                         "import paths;print(paths.DRAFTS)"], cwd=D, capture_output=True, text=True,
                        env=dict(os.environ, CLAUDE_PROJECT_DIR=D)).stdout.strip()
os.makedirs(drafts, exist_ok=True)
json.dump(DRAFT, open(os.path.join(drafts, "note.json"), "w"))
run("skill_history.py", "start")
r = run("new_workflow.py", "create", "note")
ok(r.get("created") == NEW and board(NEW).get("built_with") == "1.0.0", f"1 create stamps it {r.get('error', '')}")
js = open(os.path.join(DATA, "system", "board", "workflows-data.js"), encoding="utf-8").read()
w = next(x for x in json.loads(js[js.index("{"):js.rindex("}") + 1])["workflows"] if x["id"] == "note")
ok(w.get("built_with") == "1.0.0", "1 and the page has it")

version("1.1.0")
r = run("change_workflow.py", "open", NEW)
f = r.get("file") or r.get("change") or next((v for v in r.values() if isinstance(v, str) and v.endswith(".json")), "")
f = f if os.path.isabs(f) else os.path.join(D, f)
ch = json.load(open(f))
ch["board"].pop("built_with", None)
ch["steps"][0]["what"] = "Writes it neatly"
json.dump(ch, open(f, "w"))
r = run("change_workflow.py", "apply", NEW, "--note", "neater", "--summary", "neater")
ok(board(NEW)["steps"][0]["what"] == "Writes it neatly" and board(NEW).get("built_with") == "1.0.0", f"2 a change keeps it {r.get('error', '')}")
r = run("skill_history.py", "undo", NEW)
ok(r.get("undone") and board(NEW)["steps"][0]["what"] == "Writes it" and board(NEW).get("built_with") == "1.0.0", "2 Undo keeps it")

version("1.2.0")
r = run("new_workflow.py", "publish", "note")
# "news" is a category the plugin ships and only this workflow uses: saving it must not touch the plugin's own board
ok(r.get("published") == SK and board(SK).get("built_with") == "1.0.0", f"3 publishing keeps it {r.get('error', '')}")
vs = run("skill_history.py", "versions", SK).get(SK) or []
ok(bool(vs) and vs[-1].get("delegate") == "1.2.0", "3 its version says the Delegate that published it")
path = os.path.join(DATA, "config", "board", SK + ".json")
b = json.load(open(path))
b["workflows"][0]["built_with"] = "9.9.9"
json.dump(b, open(path, "w"))
ok(run("skill_history.py", "status").get("changed") == [], "1 the stamp alone never makes a draft")
b["workflows"][0]["built_with"] = "1.0.0"
json.dump(b, open(path, "w"))
version("1.3.0")
r = run("rename.py", "workflow", "news-note", "--name", "Memo", "--skill", "workflow-news-memo")
r2 = run("rename.py", "apply")
SK2 = "workflow-news-memo"
ok(os.path.exists(os.path.join(DATA, "config", "board", SK2 + ".json")) and board(SK2).get("built_with") == "1.0.0", f"3 a rename keeps it {r if 'error' in r else ''} {r2 if 'error' in r2 else ''}")
got = run("skill_history.py", "built")
ok([(x["skill"], x["built_with"], x["changed_with"]) for x in got if x["skill"] == SK2] == [(SK2, "1.0.0", "1.3.0")], "4 what built it, and what last changed it")
ok(run("skill_history.py", "built", "--before", "1.0.0") == [] and len(run("skill_history.py", "built", "--before", "1.0.1")) == 1, "4 --before lists only older ones")
path = os.path.join(DATA, "config", "board", SK2 + ".json")
b = json.load(open(path))
b["workflows"][0].pop("built_with")
json.dump(b, open(path, "w"))
got = run("skill_history.py", "built", "--before", "0.1.0")
ok(len(got) == 1 and got[0]["built_with"] is None, "4 one from before this was recorded counts as older")
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fails else 0)
