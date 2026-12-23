#!/usr/bin/env python3
"""The starter workflow: the example a new folder begins with (the New York Times briefing the welcome runs).

It ships in the plugin's starter/ folder, which Claude never loads skills from, and is put into the user's folder
once, exactly as a workflow they created: its skill in .claude/skills/, its board definition in
.delegate-data/config/board/, and version 1 in the skill history. From then on it is theirs: they can change, share,
rename or delete it, and no update of the plugin touches it.

    starter.py add      put it in this folder, once (welcome.py runs it at the first session and after an install; a
                        folder from before 0.18, when it was part of the plugin, gets it at its next session)

system/starter.json says it was given, so a starter the user deleted or renamed never comes back. Prints JSON.
"""
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths  # noqa: E402

FROM = os.path.join(paths.ROOT, "starter")
SKILL = "workflow-news-nyt-briefing"
MARK = os.path.join(paths.SYSTEM, "starter.json")
NOTE = "First version: came with Delegate, as an example to run and change"


def add():
    if not paths.PLUGIN:
        return {"added": False, "why": "not a plugin install"}
    if os.path.exists(MARK):
        return {"added": False, "why": "already given"}
    import board_store
    import skill_history
    src, dest = os.path.join(FROM, SKILL), os.path.join(paths.USER_SKILLS, SKILL)
    board = os.path.join(paths.BOARD_DEFS, SKILL + ".json")
    new = not os.path.exists(dest) and not os.path.exists(board)     # their own under that name is left as it is
    if new:
        try:
            skill_history.start()      # skills that were here first keep their own v1
        except (Exception, SystemExit):
            pass
        os.makedirs(paths.USER_SKILLS, exist_ok=True)
        tmp = os.path.join(paths.SYSTEM, "starter.tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        with open(os.path.join(FROM, "board", SKILL + ".json"), encoding="utf-8") as fh:
            obj = json.load(fh)
        obj["data_version"] = board_store.plugin_version()
        for w in obj.get("workflows") or []:
            w["built_with"] = board_store.plugin_version()
        board_store._write(board, obj)
        os.replace(tmp, dest)
    os.makedirs(paths.SYSTEM, exist_ok=True)
    board_store._write(MARK, {"skill": SKILL, "t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                              "version": board_store.plugin_version()})
    out = {"added": new, "skill": SKILL}
    if new:
        try:
            out["saved"] = bool(skill_history.save(via="architect", message=NOTE, notes={SKILL: NOTE}, only=[SKILL]).get("saved"))
        except (Exception, SystemExit) as err:     # no git here: it still runs, as a draft without a version
            out["saved"], out["why"] = False, str(err)[:200]
    return out


if __name__ == "__main__":
    print(json.dumps(add()) if sys.argv[1:] == ["add"] else __doc__)
