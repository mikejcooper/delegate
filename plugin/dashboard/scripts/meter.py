#!/usr/bin/env python3
"""What Delegate's own chat work costs: one line per chat turn in which a Delegate skill ran, in costs.jsonl.

Only use of Delegate is counted, never work on Delegate itself: a turn counts when a core skill ran in it (the Skill
tool, or its slash command), and a turn that edited the plugin's own files is left out as development. Each turn
gets one kind, from the first of these skills that ran in it (an "add a workflow" that ends in a try is editing):
    run     core-dispatcher                            running workflows: runs, tries, tests
    edit    core-architect, core-connections           creating, changing, publishing and connecting workflows
    manage  core-sharer, core-renamer, core-memory     sharing, renaming, setting up memory

Tokens come from Claude Code's own transcript of the session (~/.claude/projects/<project>/<session>.jsonl) and its
helper agents' transcripts (<session>/subagents/), each model call once. Dollars are API list prices (prices.json):
what the work would cost on the API. The Mac app's memory jobs keep their own ledger (~/.delegate/data/spend.jsonl)
and Lean reads keep theirs (lean-reads.jsonl, written by read_with_haiku.py): neither is in the transcript.

    meter.py stop          the Stop hook (its JSON on stdin): meters this session's turns not metered yet
    meter.py backfill      every past transcript of this project, once (lines marked "backfill": true)
    meter.py retag         work out again which workflows each line was for
    meter.py show [--days N]    totals per kind, for a look

A line: {"t", "day", "session", "turn", "kind", "skills", "workflows", "runs", "what", "tokens": {model: {...}},
"usd", "backfill"?}. Never blocks the turn and never raises: the hook runs it in the background.
"""
import datetime as dt
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(paths.HISTORY or os.path.join(paths.CODE, "dispatcher-data"), "costs.jsonl")
KINDS = (("run", ("core-dispatcher", "core-run-reviewer", "manager-work-dispatcher")),   # the last two: names from before
         ("edit", ("core-architect", "core-connections")),
         ("manage", ("core-sharer", "core-renamer", "core-memory")))
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
WF_DIR = re.compile(r"/skills/(workflow-[^/]+)/")
WF_NAME = re.compile(r"(?<![\w-])(workflow-[a-z0-9]+(?:-[a-z0-9]+)*)")   # a workflow's name, wherever a turn wrote it


def _plugin_source():
    """The plugin's own files: its root, or the checkout around it (a source repo with a marketplace.json)."""
    root = os.path.realpath(paths.ROOT)
    up = os.path.dirname(root)
    return up if os.path.isfile(os.path.join(up, ".claude-plugin", "marketplace.json")) else root


SOURCE = _plugin_source()
ENGINE = re.compile(r"/(dashboard/(scripts/|[^/]+\.(html|js|css|md)$)|skills/core-[^/]+/|mac/|hooks/)")


def _engine(p):
    """A file of Delegate itself: inside the plugin's source, or the engine's own folders wherever they lived."""
    return os.path.realpath(p).startswith(SOURCE + os.sep) or bool(ENGINE.search(p))


def prices():
    with open(os.path.join(HERE, "prices.json")) as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}


def price_of(model, P):
    if model in P:
        return P[model]
    for fam in ("opus", "sonnet", "haiku", "fable"):
        if fam in (model or ""):
            return P[fam]
    return None


def cost(t, pr):
    """One model's tokens in dollars at its prices."""
    return (t["in"] * pr["input"] + t["cw5"] * pr["cache_5m"] + t["cw1"] * pr["cache_1h"]
            + t["cr"] * pr["cache_read"] + t["out"] * pr["output"]) / 1e6 if pr else 0.0


def transcripts_dir():
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    return os.path.join(base, "projects", re.sub(r"[^A-Za-z0-9]", "-", paths.PROJECT))


def _ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _read(path):
    out = []
    try:
        with open(path, errors="replace") as f:
            for ln in f:
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def _skill(name):
    return str(name or "").split(":")[-1]


def _is_prompt(x):
    """A line that starts a turn: the user's own message (or a slash command), not a tool result or meta line."""
    if x.get("type") != "user" or x.get("isMeta") or x.get("isSidechain"):
        return False
    c = (x.get("message") or {}).get("content")
    if isinstance(c, str):
        return True
    return isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "text" for b in c) \
        and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c)


def _usage(x):
    m = x.get("message") or {}
    u = m.get("usage")
    if not u or m.get("model") in (None, "<synthetic>"):
        return None
    cc = u.get("cache_creation") or {}
    w1 = cc.get("ephemeral_1h_input_tokens") or 0
    w5 = cc.get("ephemeral_5m_input_tokens")
    w5 = (u.get("cache_creation_input_tokens") or 0) - w1 if w5 is None else w5
    return m.get("id") or x.get("requestId"), m.get("model"), {
        "in": u.get("input_tokens") or 0, "cw5": max(0, w5), "cw1": w1,
        "cr": u.get("cache_read_input_tokens") or 0, "out": u.get("output_tokens") or 0}


def turns(lines):
    """Split one session's main transcript into turns: [{start line, lines}]."""
    out, cur = [], None
    for x in lines:
        if x.get("isSidechain"):
            continue
        if _is_prompt(x):
            cur = {"first": x, "lines": [x]}
            out.append(cur)
        elif cur is not None:
            cur["lines"].append(x)
    return out


def _sub_usage(session_dir):
    """Helper agents' model calls: [(ts, id, model, tokens)]."""
    out = []
    for f in glob.glob(os.path.join(session_dir, "subagents", "*.jsonl")):
        if _runner(f):
            continue   # a workflow's own run: a line of its own (meter_runner)
        for x in _read(f):
            u = _usage(x) if x.get("type") == "assistant" else None
            if u:
                out.append((_ts(x.get("timestamp")), *u))
    return out


def _prompt(lines):
    """The message a helper agent was handed: its first user line. The app can put copies of the chat's earlier
    messages before it (attachments, with their own older times)."""
    return next((x for x in lines if x.get("type") == "user"), lines[0] if lines else {})


def _runner(f):
    """The helper agent's note when it did a plain run, else None: Delegate's workflow runner, or another agent handed
    the runner's prompt ("Folder: … Brief: …/briefs/<request>.md", live.py) where the runner isn't installed."""
    try:
        with open(f[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as fh:
            m = json.load(fh)
    except (OSError, ValueError):
        return None
    if _skill(m.get("agentType")).startswith("workflow-runner"):
        return m
    said = json.dumps(_prompt(_read(f)), ensure_ascii=False)
    return m if re.search(r"Folder: .{1,400}? Brief: \S*live/briefs/[\w-]+\.md", said) else None


def meter_runner(session, f, P):
    """The cost line of one plain run, done by the workflow runner while the chat's turn had already ended; None while
    it is still going (a later turn meters it) or when it opened no run."""
    meta = _runner(f)
    if not meta:
        return None
    lines, tok, seen = _read(f), {}, set()
    handed = _prompt(lines)
    t0 = _ts(handed.get("timestamp")) or 0
    ts = [t for t in (_ts(x.get("timestamp")) for x in lines) if t and t >= t0]
    if not ts or not (meta.get("finished") or time.time() - max(ts) > 1800):
        return None
    for x in lines:
        u = _usage(x) if x.get("type") == "assistant" else None
        if u and u[0] not in seen:
            seen.add(u[0])
            _add(tok, u[1], u[2])
    asked = re.search(r"briefs/([\w-]+)\.md", json.dumps(handed))   # the request it was handed, so two runners at once don't mix
    runs = [r for r in _runs_between(min(ts), max(ts)) if not asked or r["group"] in (None, asked.group(1))]
    if not tok or not runs:
        return None
    return {"t": dt.datetime.fromtimestamp(max(ts), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "day": dt.date.fromtimestamp(min(ts)).isoformat(), "secs": round(max(ts) - min(ts)), "session": session,
            "turn": os.path.basename(f)[:-len(".jsonl")], "kind": "run", "skills": ["workflow-runner"],
            "workflows": sorted({r["skill"] for r in runs if r.get("skill")}), "runs": [r["run"] for r in runs],
            "what": str(meta.get("description") or "")[:120], "tokens": tok,
            "usd": round(sum(cost(t, price_of(m, P)) for m, t in tok.items()), 4)}


def _runs_between(t0, t1):
    out = []
    for f in glob.glob(os.path.join(paths.RUNS, "*.jsonl")):
        try:
            with open(f) as fh:
                h = json.loads(fh.readline() or "{}")
        except (OSError, ValueError):
            continue
        s = _ts(h.get("started"))
        if h.get("header") and s and t0 - 5 <= s <= t1 + 5:
            out.append({"run": h.get("run"), "skill": h.get("skill"), "kind": h.get("kind"), "group": h.get("group"),
                        "try": bool(h.get("try")), "test": bool(h.get("test"))})
    return out


def _ran(turn, said, nxt_ts):
    """Whether this turn started a run itself: a run that began while it went on, whose id is in its own commands
    (a run another chat started at the same time isn't)."""
    said = " ".join(said)
    if not re.search(r"\b(wf|run|batch)-\w", said):
        return False
    t0 = _ts(turn["first"].get("timestamp")) or 0
    last = max((_ts(x.get("timestamp")) or t0 for x in turn["lines"]), default=t0)
    return any(r["run"] and r["run"] in said for r in _runs_between(t0, min(nxt_ts or time.time(), last + 1)))


def meter_turn(session, turn, nxt_ts, subs, P):
    """The cost line for one turn, or None when no Delegate skill ran in it (or it was work on the plugin itself)."""
    skills, what, edited, said = [], "", [], []
    first = turn["first"]
    c = (first.get("message") or {}).get("content")
    text = c if isinstance(c, str) else " ".join(b.get("text", "") for b in c if isinstance(b, dict))
    for m in re.finditer(r"<command-name>/?([\w:-]+)</command-name>", text or ""):
        skills.append(_skill(m.group(1)))
    seen, tok = set(), {}
    for x in turn["lines"]:
        if x.get("type") != "assistant":
            continue
        for b in (x.get("message") or {}).get("content") or []:
            if not isinstance(b, dict) or b.get("type") != "tool_use":
                continue
            inp = b.get("input") or {}
            if b.get("name") == "Skill":
                skills.append(_skill(inp.get("skill")))
                what = what or " ".join(str(inp.get("args") or "").split())[:120]
                said.append(str(inp.get("args") or ""))
            elif b.get("name") in EDIT_TOOLS:
                edited.append(str(inp.get("file_path") or inp.get("notebook_path") or ""))
            elif b.get("name") == "Bash":
                said.append(str(inp.get("command") or ""))
        u = _usage(x)
        if u and u[0] not in seen:
            seen.add(u[0])
            _add(tok, u[1], u[2])
    kind = next((k for s in skills for k, names in KINDS if s in names), None)
    if not kind and _ran(turn, said, nxt_ts):
        kind = "run"   # the dispatcher was loaded earlier in this chat, so no Skill call names it again
    if not kind:
        return None
    if any(_engine(p) for p in edited if p):
        return None   # work on Delegate itself, not use of it
    t0 = _ts(first.get("timestamp")) or 0
    last = max((_ts(x.get("timestamp")) or t0 for x in turn["lines"]), default=t0)
    t1 = min(nxt_ts or time.time(), last + 1)
    for ts, mid, model, t in subs:
        if ts and t0 <= ts <= t1 and mid not in seen:
            seen.add(mid)
            _add(tok, model, t)
    runs = _runs_between(t0, t1) if kind == "run" else []
    wfs = {r["skill"] for r in runs if r.get("skill")}
    wfs |= {s for s in skills if s.startswith("workflow-")}
    wfs |= {m.group(1) for p in edited for m in [WF_DIR.search(p)] if m}
    if kind != "run":   # which workflow an edit was for: its name in the request or in what the turn ran, if it is one
        known = _workflows()
        wfs |= {m for x in said + [text or ""] for m in WF_NAME.findall(x) if m in known}
    usd = sum(cost(t, price_of(model, P)) for model, t in tok.items())
    return {"t": dt.datetime.fromtimestamp(t1, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "day": dt.date.fromtimestamp(t0).isoformat(), "secs": round(t1 - t0), "session": session,
            "turn": first.get("uuid"), "kind": kind, "skills": sorted(set(s for s in skills if s.startswith("core-"))),
            "workflows": sorted(wfs), "runs": [r["run"] for r in runs], "what": what, "tokens": tok,
            "usd": round(usd, 4)}


def _add(tok, model, t):
    d = tok.setdefault(model, {"in": 0, "cw5": 0, "cw1": 0, "cr": 0, "out": 0})
    for k, v in t.items():
        d[k] += v


_KNOWN = None
def _workflows():
    """Every workflow's name this folder has had: its skill folder, its board page, or a run of it."""
    global _KNOWN
    if _KNOWN is None:
        k = {os.path.basename(p) for d in (paths.USER_SKILLS, paths.SKILLS) for p in glob.glob(os.path.join(d, "workflow-*"))}
        k |= {os.path.basename(p)[:-5] for p in glob.glob(os.path.join(paths.CONFIG, "board", "workflow-*.json"))}
        k |= {x.get("skill") for x in _read(getattr(paths, "DONE_LIST", "")) if str(x.get("skill") or "").startswith("workflow-")}
        _KNOWN = k
    return _KNOWN


def metered():
    return {(x.get("session"), x.get("turn")) for x in _read(LEDGER)}


def meter_session(path, done, P, backfill=False):
    """Meter every turn of one transcript not metered yet. -> lines written."""
    session = os.path.basename(path)[:-6]
    lines = _read(path)
    ts = turns(lines)
    subs = _sub_usage(os.path.join(os.path.dirname(path), session))
    out = []
    counted = {r for x in _read(LEDGER) if x.get("session") == session for r in x.get("runs") or []}
    for f in sorted(glob.glob(os.path.join(os.path.dirname(path), session, "subagents", "*.jsonl"))):
        line = None if (session, os.path.basename(f)[:-6]) in done else meter_runner(session, f, P)
        if line and not counted & set(line["runs"]):   # a run an older version counted with its turn
            out.append(line)
    for i, t in enumerate(ts):
        if (session, t["first"].get("uuid")) in done:
            continue
        nxt = _ts(ts[i + 1]["first"].get("timestamp")) if i + 1 < len(ts) else None
        line = meter_turn(session, t, nxt, subs, P)
        if line:
            if backfill:
                line["backfill"] = True
            out.append(line)
    if out:
        os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
        with open(LEDGER, "a") as f:
            for x in out:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
    return out


def main(argv):
    cmd = argv[0] if argv else "show"
    P = prices()
    if cmd == "stop":
        try:
            hook = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            hook = {}
        path = hook.get("transcript_path") or ""
        if not path and hook.get("session_id"):
            path = os.path.join(transcripts_dir(), hook["session_id"] + ".jsonl")
        if not os.path.isfile(path):
            return 0
        time.sleep(1.5)   # let the transcript's last lines land
        got = meter_session(path, metered(), P)
        print(json.dumps({"metered": len(got), "usd": round(sum(x["usd"] for x in got), 4)}))
    elif cmd == "backfill":
        done, n, usd = metered(), 0, 0.0
        for f in sorted(glob.glob(os.path.join(transcripts_dir(), "*.jsonl")), key=os.path.getmtime):
            got = meter_session(f, done, P, backfill=True)
            n += len(got)
            usd += sum(x["usd"] for x in got)
        print(json.dumps({"metered": n, "usd": round(usd, 2), "ledger": paths.rel(LEDGER)}))
    elif cmd == "retag":   # work out again which workflows each line's turn was for (after the meter learns a new way)
        by = {}
        for f in glob.glob(os.path.join(transcripts_dir(), "*.jsonl")):
            session = os.path.basename(f)[:-6]
            ls = _read(f)
            ts = turns(ls)
            subs = _sub_usage(os.path.join(os.path.dirname(f), session))
            for i, t in enumerate(ts):
                nxt = _ts(ts[i + 1]["first"].get("timestamp")) if i + 1 < len(ts) else None
                got = meter_turn(session, t, nxt, subs, P)
                if got:
                    by[(session, t["first"].get("uuid"))] = got["workflows"]
        old, n = _read(LEDGER), 0
        for x in old:
            w = by.get((x.get("session"), x.get("turn")))
            if w is not None and w != x.get("workflows"):
                x["workflows"], n = w, n + 1
        tmp = LEDGER + ".tmp"
        with open(tmp, "w") as fh:
            fh.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in old)
        os.replace(tmp, LEDGER)
        print(json.dumps({"retagged": n, "lines": len(old)}))
    elif cmd == "show":
        days = int(argv[argv.index("--days") + 1]) if "--days" in argv else 0
        since = (dt.date.today() - dt.timedelta(days=days - 1)).isoformat() if days else ""
        by = {}
        for x in _read(LEDGER):
            if x.get("day", "") >= since:
                by[x["kind"]] = by.get(x["kind"], 0) + x.get("usd", 0)
        print(json.dumps({k: round(v, 2) for k, v in by.items()}))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as e:   # never fail a hook
        print(json.dumps({"error": str(e)[:300]}))
        sys.exit(0)
