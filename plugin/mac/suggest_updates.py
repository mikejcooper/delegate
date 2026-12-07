"""Suggested updates: for every agent idea that became a workflow, what you still did by hand next to it since it was
built, turned into at most three changes to that workflow. They show on the workflow's Memory tab in the Builder,
marked "from your work", with Let's fix (a change line for the chat) and Dismiss. A suggestion is shown the first
time it is noticed: nothing waits for it to come up again.

Reads, per agent folder (memory/agents/<name>/):
  built.json        which workflow it became and that workflow's steps now (written by the board, today.py)
  agent.json        the agent's id
  suggestions.json  what was suggested before, with each one's status (open / dismissed / fixed) and why
and the blocks of your time since the workflow was built that the agent finder (discover_agents.py) linked to this
agent: its evidence blocks and the blocks in its threads.

Writes suggestions.json: {"checked": "<when>", "seen": "<fingerprint of the blocks read>", "items": [{"id", "title",
"detail", "kind", "step", "blocks", "status", "at"}]}. A dismissed or fixed item is never raised again: the model is
shown them as "don't suggest".

One Sonnet call per built agent that has new blocks since its last check (about $0.03); none otherwise. Runs right
after the agent finder (auto.py), or by hand:

    python suggest_updates.py                every built agent with new blocks
    python suggest_updates.py "<agent id>"   one agent, even with nothing new (--force)
"""
import datetime as dt
import hashlib
import json
import sys

import memory_build as M
import review
from workflows import claude, reply_json

MODEL = "sonnet"
MAX_BLOCKS = 60
KINDS = ("add_step", "new_path", "trigger", "change_step")

PROMPT = """A person's routine work was turned into an automated WORKFLOW. Below: what the workflow does and its steps, \
then the BLOCKS of their recorded work since it was built that belong to the same kind of work (each: time | where | \
what they did).

Find where they still did part of this work BY HAND that the workflow should take over, or where they redid or \
corrected what it produced. Each is one SUGGESTION, one of four kinds:
- "add_step": they did a step by hand right after its run (e.g. read one more page, added a field)
- "new_path": a kind of item came in that the workflow doesn't handle, or should skip
- "trigger": they handled an item the workflow missed, so what starts it should change
- "change_step": they redid or corrected what one of its steps wrote

Rules:
- Only what the blocks show. Nothing the workflow's steps already do. Nothing that is the person's own judgement \
(what they decide, write in their own voice, or keep for themselves).
- Never repeat anything in DON'T SUGGEST (dismissed or already fixed), even reworded.
- At most 3, most useful first. None is a fine answer.
- "title": the change, 3-8 words, imperative, plain ("Read the LinkedIn people page too", "Skip property listings").
- "detail": what they did that shows it, one sentence, second person, with how often ("Twice after a brief you \
opened the company's LinkedIn People tab yourself").
- "step": the workflow step it is nearest to (its exact name), or "" for a trigger change.
- "blocks": the ids of the blocks that show it.

Answer with JSON only: {"items": [{"kind", "title", "detail", "step", "blocks": ["b123"]}]}"""


def _json(f, default):
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return default


def built_agents(root=None):
    """[(folder, built.json, agent id)] for every agent folder that became a workflow."""
    root = (root or M.MEMORY_DIR) / "agents"
    out = []
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        if d.is_symlink() or not (d / "built.json").exists():
            continue
        b, aid = _json(d / "built.json", {}), (_json(d / "agent.json", {}) or {}).get("id")
        if b.get("workflow") and aid:
            out.append((d, b, aid))
    return out


def _when(day, hm):
    try:
        return dt.datetime.combine(dt.date.fromisoformat(day), dt.time.fromisoformat(hm[:5]))
    except (TypeError, ValueError):
        return None


def new_blocks(aid, since):
    """The blocks linked to this agent (the finder's evidence blocks, and every block in its threads) that started
    after `since` (a datetime): [{"id", "day", "start", "end", "where", "what"}], oldest first."""
    agents = _json(M.DATA_DIR / "inferred_agents.json", {}).get("agents", [])
    a = next((x for x in agents if x.get("id") == aid), None)
    if not a:
        return []
    ev = {(day, int(first)) for day, first in a.get("evidence_blocks") or [] if day >= since.date().isoformat()}
    threads = set((a.get("evidence") or {}).get("threads") or [])
    days = sorted({day for day, _ in ev} | {(since.date() + dt.timedelta(days=i)).isoformat()
                                            for i in range((dt.date.today() - since.date()).days + 1)})
    out = []
    for day in days:
        try:
            bs = review.read_blocks(dt.date.fromisoformat(day))
        except Exception:   # noqa: BLE001
            continue
        for b in bs:
            t = _when(day, b.get("start") or "")
            if not t or t <= since:
                continue
            if (day, int(b.get("first") or 0)) in ev or (b.get("thread") and b.get("thread") in threads):
                out.append({"id": f"b{b.get('first')}", "day": day, "start": b.get("start"), "end": b.get("end"),
                            "where": b.get("where") or "", "what": b.get("action_description") or b.get("explainer") or b.get("title") or ""})
    return out[-MAX_BLOCKS:]


def _text(b, blocks, S):
    dont = [f"- {x['title']} ({x.get('status')}{': ' + x['why'] if x.get('why') else ''})"
            for x in S.get("items", []) if x.get("status") in ("dismissed", "fixed")]
    openl = [f"- {x['title']}" for x in S.get("items", []) if x.get("status", "open") == "open"]
    return "\n".join([
        f"WORKFLOW: {b.get('name') or b.get('workflow')}",
        f"Does: {b.get('desc') or ''}",
        "Steps: " + " → ".join(b.get("steps") or []),
        "", "DON'T SUGGEST:", *(dont or ["(nothing)"]),
        "", "ALREADY SUGGESTED, still open (don't repeat):", *(openl or ["(nothing)"]),
        "", "BLOCKS since it was built:",
        *[f"{x['id']} | {x['day']} {x['start']}-{x['end']} | {x['where']} | {x['what']}" for x in blocks]])


def _cut(t, n):
    """At most n characters, cut at a word with an ellipsis."""
    t = " ".join(str(t or "").split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _norm(t):
    return " ".join(str(t or "").lower().split())


def run(d, b, aid, force=False, log=print):
    """Check one built agent. -> the number of new suggestions (0 when there was nothing new to read)."""
    f = d / "suggestions.json"
    S = _json(f, {}) or {}
    since = dt.datetime.fromisoformat(b.get("since") or "2000-01-01T00:00")
    blocks = new_blocks(aid, since)
    seen = hashlib.sha1(json.dumps([x["id"] for x in blocks]).encode()).hexdigest()[:12]
    now = dt.datetime.now().isoformat(timespec="minutes")
    if not blocks or (seen == S.get("seen") and not force):
        S.update(checked=now, seen=seen)
        f.write_text(json.dumps(S, indent=1, ensure_ascii=False))
        log(f"suggest {aid}: {'no blocks since it was built' if not blocks else 'nothing new'}")
        return 0
    reply, _, _, cost = claude(MODEL, PROMPT, _text(b, blocks, S))
    items = (reply_json(reply) or {}).get("items") or []
    known = {_norm(x.get("title")) for x in S.get("items", [])}
    ids = {x["id"] for x in blocks}
    added = 0
    for it in items[:3]:
        t = str(it.get("title") or "").strip()
        if not t or _norm(t) in known or it.get("kind") not in KINDS:
            continue
        sid = "ms-" + hashlib.sha1((aid + _norm(t)).encode()).hexdigest()[:8]
        S.setdefault("items", []).append({"id": sid, "title": t[:80], "detail": _cut(it.get("detail"), 300),
                                          "kind": it["kind"], "step": str(it.get("step") or ""),
                                          "blocks": [x for x in it.get("blocks") or [] if x in ids],
                                          "status": "open", "at": now})
        known.add(_norm(t))
        added += 1
    S.update(checked=now, seen=seen, workflow=b.get("workflow"))
    f.write_text(json.dumps(S, indent=1, ensure_ascii=False))
    log(f"suggest {aid}: {len(blocks)} blocks read, {added} new suggestion{'' if added == 1 else 's'} (${cost:.3f})")
    return added


def run_all(log=print):
    """Every built agent; one failing doesn't stop the rest. -> new suggestions in all."""
    n = 0
    for d, b, aid in built_agents():
        try:
            n += run(d, b, aid, log=log)
        except Exception as e:   # noqa: BLE001
            log(f"suggest {aid} failed: {e}")
    return n


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if args:
        hit = [x for x in built_agents() if x[2] == args[0]]
        if not hit:
            sys.exit(f"no built agent {args[0]} (its built.json is written when the Builder opens its Memory tab)")
        run(*hit[0], force="--force" in sys.argv)
    else:
        print("new suggestions:", run_all())
