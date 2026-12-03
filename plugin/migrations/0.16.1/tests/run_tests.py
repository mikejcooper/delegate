"""0.16.1: a skill history whose versions kept board files under .workflow-manager-data/ gets one commit that moves
them to .delegate-data/ with the same contents; a draft in the working folder is not committed; twice = no change."""
import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("data", os.path.join(HERE, "..", "data.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

with tempfile.TemporaryDirectory() as t:
    proj = os.path.realpath(t)
    home = os.path.join(proj, ".delegate-data")
    gd = os.path.join(home, "history", "skill-history")
    env = dict(os.environ, GIT_DIR=gd, GIT_WORK_TREE=proj)
    g = lambda *a: subprocess.run(["git", *a], cwd=proj, env=env, capture_output=True, text=True)
    subprocess.run(["git", "init", "-q", "--bare", gd], check=True)
    g("config", "core.bare", "false"); g("config", "user.name", "t"); g("config", "user.email", "t@t")
    os.makedirs(os.path.join(proj, ".workflow-manager-data", "config", "board"))
    os.makedirs(os.path.join(proj, ".claude", "skills", "workflow-x"))
    open(os.path.join(proj, ".workflow-manager-data", "config", "board", "workflow-x.json"), "w").write('{"a":1}')
    open(os.path.join(proj, ".claude", "skills", "workflow-x", "SKILL.md"), "w").write("v1")
    g("add", "-A", "--", ".workflow-manager-data/config/board", ".claude/skills"); g("commit", "-q", "-m", "v1")
    open(os.path.join(proj, ".claude", "skills", "workflow-x", "SKILL.md"), "w").write("draft")   # an unpublished edit
    g("add", "-A", "--", ".claude/skills")
    before = g("rev-parse", "HEAD").stdout.strip()
    out = mod.migrate({"home": home, "history": os.path.join(home, "history")})
    files = g("ls-tree", "-r", "--name-only", "HEAD").stdout.split()
    ok = (".delegate-data/config/board/workflow-x.json" in files
          and not any(f.startswith(".workflow-manager-data/") for f in files)
          and g("show", "HEAD:.delegate-data/config/board/workflow-x.json").stdout == '{"a":1}'
          and g("show", "HEAD:.claude/skills/workflow-x/SKILL.md").stdout == "v1"
          and g("rev-parse", "HEAD~1").stdout.strip() == before
          and g("show", f"{before}:.workflow-manager-data/config/board/workflow-x.json").stdout == '{"a":1}')
    head = g("rev-parse", "HEAD").stdout.strip()
    again = mod.migrate({"home": home, "history": os.path.join(home, "history")})
    ok = ok and g("rev-parse", "HEAD").stdout.strip() == head and again == ["nothing to move"]
print("PASS" if ok else "FAIL " + repr(out) + " " + repr(files))
sys.exit(0 if ok else 1)
