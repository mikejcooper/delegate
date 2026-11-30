"""Predict where an open case goes next: the most likely path from where it stands, other ways it could go, and the
steps that should check in with the person by default. Then (for testing) score the prediction against what
actually happened after the cut-off date.

Reads a process map (data/inferred_maps.json) and the case (a path) as it stood up to --asof. Writes
data/inferred_predictions.json ({path id: prediction, with its score when --score}).

    python predict_path.py <path id> --map "<map key>" --asof YYYY-MM-DD [--score]
"""
import datetime as dt
import json
import sys
import time

import lookback
import memory_build as M
from workflows import claude

MODEL = "sonnet"
PATHS_JSON = M.DATA_DIR / "inferred_paths.json"
MAPS_JSON = M.DATA_DIR / "inferred_maps.json"
PRED_JSON = M.DATA_DIR / "inferred_predictions.json"

PROMPT = """Below are a PROCESS MAP (how this kind of job usually goes, drawn from other cases) and one open CASE as \
it stands now: what has happened so far, with the recorded steps behind it.

Predict what happens next in this case, until it is finished. The person will read this plan once and approve it; \
Claude then carries it out.
- likely: the steps most likely to happen from here, in order. For each: "label" (2-4 words), "what" (one line, \
specific to this case: names, amounts, tickets), "who": "claude" or "other" (someone else, e.g. the customer or \
engineering, whose step Claude waits for), "when" (roughly: "Tue morning", "after engineering replies"), and \
"check_in": true only if Claude must stop and ask before doing it, with "why" in a few words.
  Approving the plan approves every step in it as written. So check in only where the decision can't be made now, \
because it depends on something not yet known, AND it is risky: money whose amount isn't agreed yet, promising a \
date or commitment nobody has confirmed, changes to the customer's account or access, closing the case. Routine \
replies, updates, chasing and notes never check in. Aim for as few check-ins as possible.
- other_ways: other ways it could go. For each: "label" (2-4 words), "after" (the label of the likely step it \
branches off from, or "now"), "if" (what would cause it), "steps": the 1-3 steps Claude would take instead (each \
{"label", "what", "who", "check_in"}, same rules), "rejoins": the label of the likely step it joins back into, or \
"ends" if the case ends or goes back to the person, and "likelihood" ("likely", "possible", "unlikely").
- confidence: "high", "medium" or "low", and "why" in one line
- promises: what has already been promised to whom, that the path must keep

Base it on this case and the map. Don't invent facts the case doesn't show.

Reply with ONLY JSON:
{"likely": [{"label": "", "what": "", "who": "claude | other", "when": "", "check_in": false, "why": ""}],
 "other_ways": [{"label": "", "after": "", "if": "", "likelihood": "",
                 "steps": [{"label": "", "what": "", "who": "claude | other", "check_in": false}], "rejoins": ""}],
 "confidence": "", "confidence_why": "", "promises": [""]}"""


SCORE_PROMPT = """Below are a PREDICTION of what would happen next in a case (made at a cut-off date) and what \
ACTUALLY HAPPENED after it.

Score it:
- for each predicted likely step: "happened" (yes / partly / no / not yet: the case ended or the record stops \
before it would happen), with a few words of evidence
- for each thing that actually happened: was it "in likely", "in other ways" or "missed"; and for anything missed, \
whether a "check_in" would have caught it (true/false: would Claude have stopped and asked before it?)
- check_ins: did the steps marked check_in match the moments the person actually had to decide something? List any \
decision the person made that had no check-in.
- verdict: two plain sentences: how good the prediction was, and what it got wrong.

Reply with ONLY JSON:
{"predicted": [{"label": "", "happened": "", "evidence": ""}],
 "actual": [{"what": "", "where_predicted": "in likely | in other ways | missed", "matched": "", "check_in_would_catch": false}],
 "uncaught_decisions": [""], "verdict": ""}"""


def case_so_far(p, asof):
    out, seen = [f"CASE {p['title']} (as of end of {asof})"], set()
    for l in p.get("links", []):
        if l.get("date", "") > asof:
            continue
        out.append(f"  {l.get('date', '')} {l.get('time', '')} · {l.get('what', '')}")
        first = (l.get("ids") or [None])[0]
        if first and first not in seen:
            seen.add(first)
            out.append("    " + lookback.read_block({"first": first}).replace("\n", "\n    "))
    return "\n".join(out)


def what_happened(p, asof):
    return "\n".join(f"  {l.get('date', '')} {l.get('time', '')} · {l.get('what', '')}"
                     for l in p.get("links", []) if l.get("date", "") > asof)


def _json(text):
    return json.loads(text[text.find("{"): text.rfind("}") + 1])


def run(pid, map_key, asof, score=False, model=MODEL, log=lambda *a: print(*a, flush=True)):
    p = next(x for x in json.loads(PATHS_JSON.read_text())["paths"] if x["id"] == pid)
    m = json.loads(MAPS_JSON.read_text())[map_key]
    mp = {k: m[k] for k in ("trigger", "steps", "ends", "gaps") if k in m}
    body = f"PROCESS MAP ({m.get('n_cases')} other cases):\n{json.dumps(mp, ensure_ascii=False)}\n\n{case_so_far(p, asof)}"
    t0 = time.time()
    text, _, _, cost = claude(model, PROMPT, body)
    pred = _json(text)
    pred.update(path=pid, title=p["title"], asof=asof, map=map_key, model=model, cost=round(cost, 4),
                found=dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
    log(f"predicted '{p['title']}' as of {asof} · {len(pred.get('likely', []))} likely step(s), "
        f"{len(pred.get('other_ways', []))} other way(s) · ${cost:.3f} · {time.time() - t0:.0f}s")
    if score:
        actual = what_happened(p, asof)
        text, _, _, c2 = claude(model, SCORE_PROMPT, f"PREDICTION:\n{json.dumps({k: pred[k] for k in ('likely', 'other_ways')}, ensure_ascii=False)}"
                                                     f"\n\nACTUALLY HAPPENED (after {asof}):\n{actual}")
        pred["score"] = _json(text)
        pred["score"]["cost"] = round(c2, 4)
        pred["actual"] = actual
        log(f"scored · ${c2:.3f}")
    preds = json.loads(PRED_JSON.read_text()) if PRED_JSON.exists() else {}
    preds[pid] = pred
    PRED_JSON.write_text(json.dumps(preds, indent=1, ensure_ascii=False))
    return pred


if __name__ == "__main__":
    a = sys.argv[1:]
    run(a[0], a[a.index("--map") + 1], a[a.index("--asof") + 1], score="--score" in a)
