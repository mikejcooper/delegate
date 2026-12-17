"""0.17.0 user skills: a case workflow's SKILL.md names its kind files and what always asks (## Files, ## Always
asks), once its board file has kinds. convert(name, text) returns the new text, or the same text when there is
nothing to do (safe to run twice). The kind files themselves are written by user.py, on the same yes."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "dashboard", "scripts"))


def _labels(name):
    import paths
    try:
        with open(os.path.join(paths.BOARD_DEFS, name + ".json"), encoding="utf-8") as fh:
            obj = json.load(fh)
    except (OSError, ValueError, TypeError):
        return []
    return [k["label"] for w in obj.get("workflows") or [] for k in w.get("case_kinds") or [] if k.get("label")]


def convert(name, text, labels=None):
    labels = _labels(name) if labels is None else labels
    if not labels or "\n## Files\n" in text or "\n## Steps\n" not in text:
        return text
    slug = lambda s: re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    files = ", ".join(f"`kinds/{slug(l)}.md`" for l in labels)
    add = ("## Files\nThis folder is the workflow's whole logic. Read them as the steps say; never edit them during a "
           f"run (suggest a change in the report instead).\n- {files}: one per kind of case: how to spot it, its "
           "default path (each step with who does it and whether it asks you), its decisions and rules.\n"
           "- `knowledge.md`: what the cases have taught it.\n\n## Always asks\nWhatever \"Approve automatically\" "
           "says, these wait for your yes on the Inbox:\n- any kind step marked `asks: always`\n\n")
    return text.replace("\n## Steps\n", "\n" + add + "## Steps\n", 1)
