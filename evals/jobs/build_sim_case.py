"""Writes the cs-week simulation as one regression case (cases/sim/cs-week.json): its 40 real look-back paths, with
minutes worked out from the simulation's blocks, and checks for what a good answer must keep.

    DAY_RECORDER_DATA=~/.day-recorder-sim/cs-week/data python evals/jobs/build_sim_case.py
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
assert "cs-week" in os.environ.get("DAY_RECORDER_DATA", ""), "run with DAY_RECORDER_DATA=~/.day-recorder-sim/cs-week/data"
import jobs  # noqa: E402
import memory_build as M  # noqa: E402
import review  # noqa: E402

paths = [p for p in json.loads(jobs.PATHS_JSON.read_text())["paths"] if isinstance(p, dict)]
by_first = {b["first"]: b for d in M.all_days() for b in review.read_blocks(d) if b.get("first")}
for p in paths:
    p["min"] = jobs._minutes(p, by_first)
ids = [p["id"] for p in paths]
pick = lambda *words: [p["id"] for p in paths if all(w in (p["title"] + " " + p.get("kind", "")).lower() for w in words)]

declines = pick("declin")                                     # the agent may split these off: either way is fine
mfa = [i for i in pick("mfa") if i not in declines]
triage, handover = pick("triage") + pick("morning"), pick("end-of-day") + pick("end of day")
small = pick("phishing") + pick("expense") + pick("training")
case = {"id": "cs-week", "about": "The cs-week simulation: a support agent's week, 40 look-back paths.",
        "tests": "Regression: MFA resets, morning triage and end-of-day handover stay routine; one-off personal or "
                 "small items never come out routine.",
        "paths": paths,
        "expect": [{"paths": mfa, "label": ["routine"]},
                   {"paths": declines, "label": ["routine", "routine but small", "possible routine"]},
                   {"paths": sorted(set(triage)), "label": ["routine"]},
                   {"paths": sorted(set(handover)), "label": ["routine"]},
                   {"paths": small, "not_label": ["routine"]}]}
out = HERE / "cases" / "sim" / "cs-week.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(case, indent=1, ensure_ascii=False))
print(f"{len(paths)} paths · mfa {len(mfa)}, triage {len(set(triage))}, handover {len(set(handover))}, small {len(small)} → {out}")
