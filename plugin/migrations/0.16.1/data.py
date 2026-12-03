"""0.16.1 machine data: the skill history (history/skill-history, a git store of your skills, board files and fake
sources) saved its board files and fakes under the data folder's old name, .workflow-manager-data/. After 0.16.0's
rename every skill looked changed, because the saved files sat at the old path and today's at the new one. This adds
one commit on top of the history that moves those saved files to .delegate-data/, contents unchanged, so nothing
becomes a new version and nothing you haven't published is saved. Older versions keep the old path (skill_history.py
reads either). Safe to run twice."""
import os
import subprocess
import tempfile

OLD, NEW = ".workflow-manager-data", ".delegate-data"


def migrate(ctx):
    home = ctx["home"]
    project = os.path.dirname(home)
    gd = os.path.join(ctx["history"], "skill-history")
    if not os.path.isfile(os.path.join(gd, "HEAD")):
        return ["no skill history"]
    env = dict(os.environ, GIT_DIR=gd, GIT_WORK_TREE=project, GIT_TERMINAL_PROMPT="0")

    def g(*a, index=None):
        e = dict(env, GIT_INDEX_FILE=index) if index else env
        return subprocess.run(["git", *a], cwd=project, env=e, capture_output=True, text=True)

    if g("rev-parse", "-q", "--verify", "HEAD").returncode:
        return ["no versions yet"]
    old = [ln for ln in g("ls-tree", "-r", "HEAD", "--", OLD).stdout.splitlines() if "\t" in ln]
    if not old:
        return ["nothing to move"]
    # a scratch index from HEAD, so only the move is committed (never a draft sitting in the real index)
    fd, idx = tempfile.mkstemp(prefix="delegate-index-")
    os.close(fd)
    os.remove(idx)
    try:
        g("read-tree", "HEAD", index=idx)
        for ln in old:
            meta, path = ln.split("\t", 1)
            mode, _, sha = meta.split()
            g("update-index", "--add", "--cacheinfo", f"{mode},{sha},{NEW}{path[len(OLD):]}", index=idx)
            g("update-index", "--force-remove", "--", path, index=idx)
        tree = g("write-tree", index=idx).stdout.strip()
    finally:
        if os.path.exists(idx):
            os.remove(idx)
    if not tree:
        return ["couldn't move the skill history's files"]
    msg = "Data folder renamed to .delegate-data (no skill changed)\n\nVia: start"
    commit = g("commit-tree", tree, "-p", "HEAD", "-m", msg).stdout.strip()
    if not commit or g("update-ref", "HEAD", commit).returncode:
        return ["couldn't move the skill history's files"]
    # the real index: drop the old paths, so they don't show as edits (the new ones are staged by skill_history)
    paths_old = [ln.split("\t", 1)[1] for ln in old]
    g("update-index", "--force-remove", "--", *paths_old)
    return [f"skill history: {len(old)} saved files moved to {NEW}/"]
