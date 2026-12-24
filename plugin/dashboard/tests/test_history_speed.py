#!/usr/bin/env python3
"""Test that saving a version reads only what is new in the skill history, in a throwaway folder with a copy of the plugin.

  1  versions read on from the cache are the same as read from the start, for a change, a removal and a new skill
  2  a save doesn't walk the whole history again: it asks git the same few times however long the history is
  3  a cache whose newest commit isn't in the history any more is thrown away
  4  a read during a board build's pass gives what git itself gives, a missing file and a folder included
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = os.path.realpath(tempfile.mkdtemp())
P, D = os.path.join(TMP, "plugin"), os.path.join(TMP, "folder")
shutil.copytree(ROOT, P, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store", "mac", "tests"))
SK, BD = os.path.join(D, ".claude", "skills"), os.path.join(D, ".delegate-data", "config", "board")
os.makedirs(SK)
os.makedirs(BD)
os.environ["CLAUDE_PROJECT_DIR"] = D
os.chdir(D)
sys.path.insert(0, os.path.join(P, "dashboard", "scripts"))
import skill_history as H  # noqa: E402

fails = 0


def ok(cond, what):
    global fails
    print(("ok   " if cond else "FAIL ") + what)
    fails += not cond


def skill(name, text):
    os.makedirs(os.path.join(SK, name), exist_ok=True)
    with open(os.path.join(SK, name, "SKILL.md"), "w", encoding="utf-8") as fh:
        fh.write(f"---\nname: {name}\ndescription: x\n---\n{text}\n")
    with open(os.path.join(BD, name + ".json"), "w", encoding="utf-8") as fh:
        json.dump({"workflows": [{"id": name, "match": {"skill": name}, "steps": [{"key": "a", "title": text}]}]}, fh)


calls = []
real = H._git
H._git = lambda *a, **k: (calls.append(a[0]), real(*a, **k))[1]

A, B, C = "workflow-news-a", "workflow-news-b", "workflow-news-c"
skill(A, "one")
skill(B, "one")
H.save("architect", "first")
costs = []
for n in range(6):
    skill(A, f"change {n} café")
    calls.clear()
    H.save("architect", f"change {n}", only=[A])
    H.versions()
    costs.append(len(calls))
shutil.rmtree(os.path.join(SK, B))
os.remove(os.path.join(BD, B + ".json"))
H.save("architect", "gone")
on = H.versions()
skill(C, "new")
H.save("architect", "a new one")
on = json.dumps(H.versions(), sort_keys=True)
ok(on == json.dumps({k: H._since_deleted(v) for k, v in H._versions().items()}, sort_keys=True),
   "read on from the cache is the same as read from the start")
ok(len(H.versions()[A]) == 7 and H.versions()[B][-1].get("gone") and len(H.versions()[C]) == 1, "with every version, and the removal")
ok(costs[-1] == costs[1], f"a save asks git as often after 7 versions as after 3 ({costs})")
ok(H.MEMO is None, "and nothing is remembered after the walk")

with open(H.VERSIONS_CACHE, encoding="utf-8") as fh:
    c = json.load(fh)
with open(H.VERSIONS_CACHE, "w", encoding="utf-8") as fh:
    json.dump(dict(c, head="0" * 40, out={"workflow-news-ghost": []}), fh)
ok(json.dumps(H.versions(), sort_keys=True) == on, "a cache from another history is thrown away")

at = f"HEAD:{H.SKILLS_REL}/{A}/SKILL.md"
plain = [real("show", at), real("show", f"HEAD:{H.SKILLS_REL}"), real("show", "HEAD:nope", check=False), real("show", at, text=False)]
H.memo_on()
ok([H.git("show", at), H.git("show", f"HEAD:{H.SKILLS_REL}"), H.git("show", "HEAD:nope", check=False), H.git("show", at, text=False)] == plain,
   "a build's reads give what git gives")
try:
    H.git("show", "HEAD:nope")
    ok(False, "a missing file is still an error where the caller wants one")
except SystemExit:
    ok(True, "a missing file is still an error where the caller wants one")

shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fails else 0)
