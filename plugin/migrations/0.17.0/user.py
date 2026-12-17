"""0.17.0 user board files: a case workflow's kinds move into its skill folder (kinds/*.md, knowledge.md); the board
file keeps only each kind's label and evidence (found). Runs only on the user's yes (--apply-user); safe to run twice:
a kind with no steps in the board file is already in the skill."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "dashboard", "scripts"))


def upgrade(obj):
    import paths
    import skill_kinds
    for w in obj.get("workflows") or []:
        ks = [k for k in w.get("case_kinds") or [] if k.get("label")]
        sk = (w.get("match") or {}).get("skill")
        if not sk or not any(k.get("steps") for k in ks):
            continue
        folder = os.path.join(paths.USER_SKILLS, sk)
        if not os.path.isfile(os.path.join(folder, "SKILL.md")):
            continue
        os.makedirs(os.path.join(folder, "kinds"), exist_ok=True)
        for k in ks:
            p = os.path.join(folder, "kinds", skill_kinds.slug(k["label"]) + ".md")
            if not os.path.exists(p):
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(skill_kinds.render_kind({x: v for x, v in k.items() if x != "found"}))
        kp = os.path.join(folder, "knowledge.md")
        if not os.path.exists(kp):
            with open(kp, "w", encoding="utf-8") as fh:
                fh.write("# Knowledge\nWhat this workflow has learned from its cases: each entry is a conclusion, "
                         "where it applies (Applies to: <kind> · <step>), and the cases it came from (Evidence:). A "
                         "run reads this file and never edits it; what a case teaches comes back as a suggestion.\n")
        w["case_kinds"] = [{"label": k["label"], "found": k.get("found") or []} for k in ks]
    return obj
