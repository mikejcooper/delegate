"""Test bench for the pattern agent (identify_agent_ideas.py): runs its judgement on test cases and scores the answers in code.

A case (cases/<set>/<id>.json) is a set of THREADS plus checks. A check is one of:
  {"threads": [...], "together": true}            all these threads in one idea
  {"threads": [...], "label": ["routine", ...]}   the idea(s) holding these threads have one of these labels
  {"threads": [...], "not_label": ["routine"]}    ... and none of these
  {"apart": [["a", "b"], ...]}                    each pair in different ideas
  {"threads": [...], "mentions": [words], "min_mentions": 2[, "field": "routine_part"]}
                                                  the idea(s) holding these threads say at least N of the words
                                                  (in name, why, pitch, variations or any extra field; or only in "field")
  {"stage": {"threads": [...], "min_threads": 3, "label": [...], "mentions": [...], "min_mentions": 2}}
                                                  a stage idea (one with "part_of") citing at least min_threads of
                                                  these threads, with one of these labels and saying N of the words
Stage ideas share threads with the idea they come from, so the other checks look only at main ideas; "mentions"
also reads stage ideas that cite the same threads.
A case passes when every check passes. Each case runs several times, since the model's grouping varies.

    python evals/ideas/run_eval.py --set dev [--set hidden] [--runs 3] [--variant base] [--only id,id]
    python evals/ideas/run_eval.py --set dev --estimate          the cost, without running anything

Variants: "base" is the prompt in identify_agent_ideas.py; any other name reads evals/ideas/variants/<name>.txt.
Results: evals/ideas/results/<time>-<variant>.json (every answer, for reading why a case failed).
"""
import datetime as dt
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
import identify_agent_ideas as ideas  # noqa: E402

PRICE_IN, PRICE_OUT = 3 / 1e6, 15 / 1e6        # Sonnet, $ per token


def load(sets, only=None):
    out = []
    for s in sets:
        for f in sorted((HERE / "cases" / s).glob("*.json")):
            c = json.loads(f.read_text())
            c["set"] = s
            if not only or c["id"] in only:
                out.append(c)
    return out


def prompt_for(variant):
    return ideas.PROMPT if variant == "base" else (HERE / "variants" / f"{variant}.txt").read_text()


def text_of(j):
    skip = {"threads", "kinds", "days", "count", "n_days", "minutes_each", "minutes_total", "rhythm", "bucket", "tracks_over_days"}
    return " ".join(json.dumps(v) if not isinstance(v, str) else v for k, v in j.items() if k not in skip).lower()


def score(case, js):
    main = [j for j in js if not j.get("stage")]
    stages = [j for j in js if j.get("stage")]
    where = {p: j for j in main for p in j["threads"]}
    fails = []
    for c in case["expect"]:
        ps = c.get("threads", [])
        held = [where.get(p) for p in ps]
        ideas_ = list({id(j): j for j in held if j}.values())
        if c.get("together") and len(ideas_) != 1:
            fails.append(f"not together: {[j['name'] for j in ideas_]}")
        if "label" in c and any(j["label"] not in c["label"] for j in ideas_):
            fails.append(f"label {sorted({j['label'] for j in ideas_})}, wanted {c['label']}")
        if "not_label" in c and any(j["label"] in c["not_label"] for j in ideas_):
            fails.append(f"label {sorted({j['label'] for j in ideas_})}, must not be {c['not_label']}")
        for a, b in c.get("apart", []):
            if where.get(a) is where.get(b):
                fails.append(f"{a} and {b} merged in '{where[a]['name']}'")
        if "mentions" in c:
            near = ideas_ + ([s for s in stages if set(s["threads"]) & set(ps)] if not c.get("field") else [])
            txt = " ".join(str(j.get(c["field"]) or "").lower() if c.get("field") else text_of(j) for j in near)
            hit = [w for w in c["mentions"] if w.lower() in txt]
            if len(hit) < c.get("min_mentions", 1):
                fails.append(f"{c.get('field', 'text')} says {hit or 'none'} of {c['mentions']}")
        if "stage" in c:
            s = c["stage"]
            ok = [x for x in stages if len(set(x["threads"]) & set(s["threads"])) >= s.get("min_threads", 2)
                  and ("label" not in s or x["label"] in s["label"])
                  and sum(w.lower() in text_of(x) for w in s.get("mentions", [])) >= s.get("min_mentions", 0)]
            if not ok:
                fails.append(f"no matching stage idea (stage ideas: {[x['name'] for x in stages] or 'none'})")
    return fails


def estimate(cases, runs, variant):
    p = prompt_for(variant)
    tot = 0.0
    for c in cases:
        body = ideas.describe(c["threads"], {})
        tin = (len(p) + len(body)) / 3.6
        tout = 250 + 180 * len(c["threads"]) ** 0.6
        tot += (tin * PRICE_IN + tout * PRICE_OUT) * runs
    return tot


def run_one(c, variant, k):
    try:
        js, cost = ideas.decide(c["threads"], {}, prompt=prompt_for(variant))
        fails = score(c, js)
        return {"case": c["id"], "set": c["set"], "run": k, "fails": fails, "cost": cost,
                "ideas": [{x: j.get(x) for x in j if x not in ("kinds", "days")} for j in js],
                **({"reply": getattr(ideas.LAST_REPLY, "text", "")} if fails else {})}
    except Exception as e:                                                       # a bad reply counts as a fail
        return {"case": c["id"], "set": c["set"], "run": k, "fails": [f"error: {e}"], "cost": 0.0, "ideas": [],
                "reply": getattr(ideas.LAST_REPLY, "text", "")}


def main(a):
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    sets = [a[i + 1] for i, x in enumerate(a) if x == "--set"] or ["dev"]
    runs, variant = int(opt("--runs", 3)), opt("--variant", "base")
    only = set(opt("--only").split(",")) if opt("--only") else None
    cases = load(sets, only)
    est = estimate(cases, runs, variant)
    print(f"{len(cases)} case(s) × {runs} run(s) · variant {variant} · about ${est:.2f}")
    if "--estimate" in a:
        return
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(lambda ck: run_one(*ck), [(c, variant, k) for c in cases for k in range(runs)]))
    hidden = {c["id"] for c in cases if c["set"] == "hidden"}
    print(f"\n{'case':28} {'set':7} passed   first failure")
    total = 0
    for c in cases:
        rs = [r for r in res if r["case"] == c["id"]]
        ok = sum(not r["fails"] for r in rs)
        total += ok == len(rs)
        first = next((r["fails"][0] for r in rs if r["fails"]), "")
        print(f"{c['id']:28} {c['set']:7} {ok}/{len(rs)}      {'(hidden)' if c['id'] in hidden and first else first[:90]}")
    cost = sum(r["cost"] for r in res)
    print(f"\n{total}/{len(cases)} cases passed every run · ${cost:.2f}")
    out = HERE / "results" / f"{dt.datetime.now():%Y%m%d-%H%M}-{variant}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"variant": variant, "sets": sets, "runs": runs, "cost": cost, "results": res}, indent=1, ensure_ascii=False))
    print(f"answers → {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
