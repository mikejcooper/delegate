"""Which runs still wait for the user's yes: the one place that says so, for the board (build_board.py), the runner
(run_item.py) and the case page (case_file.py).

A run that ended needs_user stops waiting when
- its item was answered or run again since (a later attempt of the same workflow ID),
- the user marked the item done, skipped it or deleted it by hand, or
- a later run moved the same case on (same skill, same case key): what it had drafted is out of date, so it can no
  longer be answered yes. That run says so itself ("replaces", RUN-TRACE-lines.md, A case workflow's report-back).
"""
import re

MANUAL = {"marked_done": "marked done", "skipped": "skipped", "deleted": "deleted"}


def real(r):
    """A run that counts: not a test, and not a try with its sends held back."""
    return not r.get("test") and (not r.get("try") or bool(r.get("try_real")))


def asks(r):
    """It ended waiting for a yes: its end line says needs_user, or one of its steps is still a question."""
    e = r.get("end") or {}
    st = e.get("status")
    return st in ("needs_user", "action") or (st is None and e.get("attention") == "action" and bool(e.get("waiting")))


def case_of(r):
    c = (r.get("end") or {}).get("case")
    return c.get("key") if isinstance(c, dict) else None


def _order(r):
    return (r.get("started") or 0, r.get("attempt") or 0)


def settle(runs, ledger=()):
    """{run id: {"why": "answered"|"replaced"|"by hand", "by": <run id or "">}} for every run that asked and no longer
    waits, a loop workflow's run as a whole included (once every item in it that asked is settled)."""
    out = {}
    items = [r for r in runs if r.get("kind") == "run" and r.get("wf") and real(r)]
    by_wf, by_case = {}, {}
    for r in items:
        by_wf.setdefault(r["wf"], []).append(r)
        if case_of(r) and r.get("skill"):
            by_case.setdefault((r["skill"], case_of(r)), []).append(r)
    hand = {}
    for row in ledger or ():
        if row.get("manual") and row.get("status") in MANUAL:
            hand[row.get("wf")] = row
    for r in items:
        if not asks(r):
            continue
        later = [x for x in by_wf[r["wf"]] if _order(x) > _order(r) and (x.get("attempt") or 0) > (r.get("attempt") or 0)]
        if later:
            out[r["id"]] = {"why": "answered", "by": max(later, key=_order)["id"]}
            continue
        if r["wf"] in hand and (hand[r["wf"]].get("_t") or 0) >= (r.get("last") or 0):
            out[r["id"]] = {"why": "by hand", "by": ""}
            continue
        moved = [x for x in by_case.get((r.get("skill"), case_of(r)), []) if case_of(r) and x["wf"] != r["wf"]
                 and x.get("end") and _order(x) > _order(r) and not answer_of(x, by_wf)]
        if moved:
            out[r["id"]] = {"why": "replaced", "by": max(moved, key=_order)["id"]}
    for b in runs:
        if b.get("kind") != "batch" or not asks(b) or any(s.get("status") == "needs_user" for s in own_open(b)):
            continue
        kids = [x for x in items if x.get("batch") == b["id"] and asks(x)]
        if kids and all(x["id"] in out for x in kids):
            last = max((out[x["id"]] for x in kids), key=lambda v: v["by"])
            out[b["id"]] = {"why": "answered" if any(out[x["id"]]["why"] == "answered" for x in kids) else last["why"],
                            "by": last["by"]}
    for q in runs:   # the request that started them asks nothing once all it ran is settled
        if q.get("kind") in ("run", "batch") or not (asks(q) or (q.get("end") or {}).get("attention") == "action"):
            continue
        its = [x for x in runs if x.get("group") == q["id"] and x is not q and x.get("kind") in ("run", "batch") and asks(x)]
        if its and all(x["id"] in out for x in its):
            out[q["id"]] = out[its[-1]["id"]]
    return out


def answer_of(r, by_wf):
    """An answer to an older question about the case (it only finished that one off) moves nothing on."""
    first = next((s for s in r.get("steps") or [] if isinstance(s, dict)), {})
    return bool(r.get("rerun_of")) and str(first.get("type") or "") == "Asked You" and \
        re.match(r"you said no", str(first.get("result") or ""), re.I) is not None


def own_open(b):
    """A loop workflow's run's own steps that still ask: each question is closed by a later line for the same step."""
    open_ = {}
    for s in b.get("steps") or []:
        k = s.get("wstep") or s.get("step")
        if s.get("status") == "needs_user":
            open_[k] = s
        elif k in open_:
            del open_[k]
    return list(open_.values())
