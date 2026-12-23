#!/usr/bin/env python3
"""Test of starter.py: the example workflow lands in a folder as one of the user's own. In throwaway folders; no board
is served and nothing outside them is touched.

  1  a new folder: the skill, its board definition and its v1, in the places a created workflow has them
  2  the plugin itself ships it in starter/, never as one of its skills or on its own board
  3  the board builds with no ERROR and draws it in the user's layer; the welcome can suggest it
  4  a plain request runs it from the user's folder
  5  added twice changes nothing; deleted, it doesn't come back and the welcome stops suggesting it
  6  a folder with its own skills: they keep their own v1; a workflow of theirs under the same name is left alone
  7  the folder still counts as new for the migrations
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
S = os.path.join(ROOT, "dashboard", "scripts")
SK = "workflow-news-nyt-briefing"
FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def folder(tmp, name):
    d = os.path.join(tmp, name)
    os.makedirs(os.path.join(d, ".claude"))
    return d


def run(d, script, *args):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=d, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-I", os.path.join(S, script), *args], cwd=d, env=env, capture_output=True, text=True)


def py(d, code):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=d, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([sys.executable, "-c", f"import sys;sys.path.insert(0,{S!r});sys.path.insert(0,{os.path.join(ROOT, 'migrations')!r})\n" + code],
                       cwd=d, env=env, capture_output=True, text=True)
    return r.stdout.strip() or r.stderr.strip()[-600:]


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="starter-"))
    try:
        a = folder(tmp, "new")
        r = json.loads(run(a, "starter.py", "add").stdout or "{}")
        skill, board = os.path.join(a, ".claude", "skills", SK), os.path.join(a, ".delegate-data", "config", "board", SK + ".json")
        ok(r.get("added") and os.path.isfile(os.path.join(skill, "SKILL.md")) and os.path.isfile(board), "1 the skill and its board definition are in the folder")
        b = json.load(open(board, encoding="utf-8"))
        ver = json.load(open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"))["version"]
        ok(b.get("format") == 2 and b.get("data_version") == ver and [w["id"] for w in b["workflows"]] == ["nyt-briefing"], "1 the same shape as a created one's")
        vs = json.loads(run(a, "skill_history.py", "versions", SK).stdout or "{}").get(SK) or []
        ok([v["v"] for v in vs] == ["v1"] and vs[0]["via"] == "architect", "1 saved as its v1")
        pub = json.loads(run(a, "skill_history.py", "published", SK).stdout or "{}")
        ok(pub.get("version") == "v1" and not pub.get("draft"), "1 published, not a draft")

        org = json.load(open(os.path.join(ROOT, "dashboard", "workflows.json"), encoding="utf-8"))
        ok(not os.path.exists(os.path.join(ROOT, "skills", SK)) and "nyt" not in org["entries"]
           and "nyt-briefing" not in [w["id"] for w in org["workflows"]], "2 it is no part of the plugin's own skills or board")

        out = run(a, "build_workflows.py")
        ok("ERROR" not in out.stdout + out.stderr and out.returncode == 0, "3 the board builds with no ERROR" + (out.stdout + out.stderr if out.returncode else ""))
        run(a, "build_board.py")
        js = open(os.path.join(a, ".delegate-data", "system", "board", "workflows-data.js"), encoding="utf-8").read()
        w = next((x for x in json.loads(js[js.index("{"):js.rindex("}") + 1])["workflows"] if x["id"] == "nyt-briefing"), {})
        ok(w.get("layer") == "user", "3 drawn as the user's own")
        demo = "import build_board;d=build_board.load_demo();print(bool(d))"
        ok(py(a, demo) == "True", "3 the welcome suggests it")
        got = py(a, "import run_brief;print(run_brief.brief('check the new york times','dispatch-1'))")
        ok(f".claude/skills/{SK}/SKILL.md" in got, "4 its phrase runs it from the user's folder")
        page = lambda: json.loads(subprocess.run([sys.executable, "-I", os.path.join(skill, "scripts", "page.py"), "build", "--stories",
            '[{"headline": "H", "link": "https://e.x/1", "sentence": "S."}]'], cwd=a, capture_output=True, text=True,
            env={k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}).stdout or "{}")
        g = page()
        ok(g.get("added") == 1 and os.path.isfile(os.path.join(a, ".delegate-data", "history", "pages", "nyt-briefing.html")), "4 its page step works from the user's folder")
        tm = os.path.join(a, ".delegate-data", "system", "board", "live", "test-mode.json")
        os.makedirs(os.path.dirname(tm), exist_ok=True)
        open(tm, "w").write("{}")
        ok(page().get("written") is False, "4 and writes nothing while a test runs")
        os.remove(tm)
        ok(py(a, "import migrate;print(migrate.data_version())") == "None", "7 still a new folder for the migrations")

        ok(not json.loads(run(a, "starter.py", "add").stdout).get("added"), "5 added once only")
        shutil.rmtree(skill)
        os.remove(board)
        ok(not json.loads(run(a, "starter.py", "add").stdout).get("added") and not os.path.exists(skill), "5 deleted, it stays deleted")
        ok(py(a, demo) == "False", "5 and the welcome stops suggesting it")

        c = folder(tmp, "own")
        mine = os.path.join(c, ".claude", "skills", "my-skill")
        os.makedirs(mine)
        open(os.path.join(mine, "SKILL.md"), "w").write("---\nname: my-skill\ndescription: mine\n---\n")
        run(c, "starter.py", "add")
        vs = json.loads(run(c, "skill_history.py", "versions").stdout or "{}")
        ok([v["via"] for v in vs.get("my-skill", [])] == ["start"] and len(vs.get(SK, [])) == 1, "6 skills that were here first keep their own v1")
        e = folder(tmp, "same")
        os.makedirs(os.path.join(e, ".claude", "skills", SK))
        open(os.path.join(e, ".claude", "skills", SK, "SKILL.md"), "w").write("theirs")
        r = json.loads(run(e, "starter.py", "add").stdout)
        ok(not r["added"] and open(os.path.join(e, ".claude", "skills", SK, "SKILL.md")).read() == "theirs", "6 their own of the same name is left alone")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
