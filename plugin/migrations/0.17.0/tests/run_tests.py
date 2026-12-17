"""0.17.0: a case workflow's SKILL.md gains ## Files and ## Always asks naming its kind files; twice = no change; a
skill with no kinds is untouched. And a kind renders to markdown and reads back the same."""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("skills", os.path.join(HERE, "..", "skills.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "dashboard", "scripts"))
import skill_kinds  # noqa: E402

before = "---\nname: workflow-support-x\n---\n# X\n\n## Steps\n**Step 1: Find it.** Read.\n"
after = mod.convert("workflow-support-x", before, labels=["Warranty faults", "Order changes"])
kind = {"label": "Order changes", "what": "A customer asks to change the address", "where": "Outlook",
        "takes": "same day", "handled_by": "you", "ends": "changed",
        "spot": {"arrives": "Outlook", "signs": ["a new address before it ships"], "not": "A dispute is a Chargeback"},
        "from_cases": ["KO-1", "KO-2"],
        "steps": [{"label": "Check it", "what": "The state", "where": "Shop", "by": "the tracker",
                   "tracker": "reads it", "done_when": "known", "who": "claude"},
                  {"label": "Make the change", "where": "Shop", "by": "the tracker", "done_when": "shown",
                   "asks": "always", "who": "claude"}],
        "ways": [], "decisions": [{"at": "Check it", "question": "Shipped?"}],
        "assumed": [{"tag": "Kinds", "text": "One kind", "kind": "spots", "basis": "mine"},
                    {"step": "Check it", "tag": "Limits", "text": "Same day: yes", "kind": "judges", "basis": "yours",
                     "from": "Ann, 2 Dec"}], "found": []}
back = skill_kinds.parse_kind(skill_kinds.render_kind(kind))
ok = ("`kinds/warranty-faults.md`, `kinds/order-changes.md`" in after and "## Always asks" in after
      and mod.convert("workflow-support-x", after, labels=["Warranty faults"]) == after
      and mod.convert("workflow-support-y", before, labels=[]) == before
      and back == kind)
print("PASS" if ok else "FAIL\n" + after + "\n" + repr(back))
sys.exit(0 if ok else 1)
