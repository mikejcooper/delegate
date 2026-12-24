#!/usr/bin/env python3
"""Tell the Delegate Mac app when a run starts, finishes or needs the user, for its small pop-ups (mac/v2/macos/Notices.swift).

build_board.py calls check(runs) after every build (each second while it watches). One file per moment is written to
~/.delegate/notices/, which the app shows and deletes:

    {"kind": "started|finished|failed|needs", "key": "wf-…", "title": "Company brief", "text": "Briefed 2 of 2 saved links",
     "steps": ["done", "done", "now", "next"],
     "url": "http://127.0.0.1:8765/…", "chat": "local_…", "at": 1796282000.1}

- started: only a run that began by itself (its schedule, or a watcher woke it); you know about one you started.
- steps: the workflow's steps, done ones being those the run logged; left out when it has fewer than 2 or more than 8.
- chat: the Claude app conversation the run is in, which a click opens; "" when it ran elsewhere (then the page opens).
- One per workflow a request ran, once the request has ended, however many items it had ("2 of 5 need you"); only an
  item that stops at a question is told before that. A loop's run is one already: its items never have their own.
- Tests, shared-zip debug copies and anything older than FRESH seconds are left out.
Nothing is written unless the app is running and made the folder (an older app has none).
"""
import json
import os
import re
import time

import paths

APP = os.path.join(os.path.expanduser("~"), ".delegate")
SEEN = os.path.join(paths.LIVE, "noticed")   # an empty file per moment already told, so two builds never tell it twice
FRESH = 90


def app_folder():
    """The app's notices folder while the app is running, else None."""
    d = os.path.join(APP, "notices")
    if not os.path.isdir(d):
        return None
    try:
        with open(os.path.join(APP, "state.json"), encoding="utf-8") as fh:
            os.kill(int(json.load(fh)["pid"]), 0)
    except PermissionError:
        return d
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return d


def plain(s, n=90):
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", str(s or "")).replace("**", "").replace("`", "")
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def moment(r, group):
    """(kind, when, text) for what this run last did, or None."""
    end = r.get("end") or {}
    waiting = str(end.get("waiting") or "")
    on_you = re.match(r"(on )?you\b", waiting, re.I)
    if r["state"] == "waiting" or r["state"] == "done" and on_you:
        last = (r.get("steps") or [{}])[-1]
        what = re.sub(r"^(on )?you\s*[:,]?\s*", "", waiting, flags=re.I) or last.get("result") or last.get("title")
        what = plain(what) or "Waiting for your answer"
        return "needs", r["last"], what[:1].upper() + what[1:]
    if r["state"] == "done":
        bad = end.get("attention") == "action" and not waiting
        return "failed" if bad else "finished", r["last"], plain(end.get("verdict")) or ("Stopped" if bad else "Done")
    if r["state"] == "running" and (group.get("schedule") or group.get("woken")):
        return "started", r["started"], "Running"
    return None


def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", str(s or "").lower()).split())


def progress(w, r, runs):
    """([each step's state], the title of the step it is on): done | now | next, from the steps the run logged. A loop's
    run counts what its items logged too."""
    flat = []
    for st in w.get("path") or []:
        flat += st["kids"] if st.get("kids") and len(w["path"]) <= 2 else [st]
    if not 2 <= len(flat) <= 8:
        return [], ""
    lines = (r.get("steps") or []) + [x for q in runs if q.get("batch") == r["id"] for x in q.get("steps") or []]
    names = [{norm(st.get("title"))} | {norm(k.get("title")) for k in st.get("kids") or []} for st in flat]
    hit = [next((i for i, n in enumerate(names) if norm(x.get("step")) in n), None) for x in lines]
    done = {i for i in hit if i is not None}
    if r.get("end") and not re.match(r"(on )?you\b", str(r["end"].get("waiting") or ""), re.I):
        at = None
    else:   # waiting: the step that asked; running: the one after the last it logged
        asked = [i for i, x in zip(hit, lines) if i is not None and x.get("status") == "needs_user"]
        at = asked[-1] if asked else min(max(done, default=-1) + 1, len(flat) - 1)
    return ["now" if i == at else "done" if i in done else "next" for i in range(len(flat))], flat[at]["title"] if at is not None else ""


def first_time(run, kind, now):
    os.makedirs(SEEN, exist_ok=True)
    try:
        os.close(os.open(os.path.join(SEEN, f"{run}.{kind}"), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        return False
    for n in os.listdir(SEEN):   # only the last day's matter
        p = os.path.join(SEEN, n)
        try:
            if now - os.path.getmtime(p) > 86400:
                os.remove(p)
        except OSError:
            pass
    return True


def workflow(r):
    """The board's definition of the run's workflow, and its name."""
    import live
    skill = r.get("skill") or r.get("via") or ""
    w = next((w for w in live.board_workflows() if skill and w.get("skill") == skill or r.get("flow") and w.get("id") == r["flow"]), {})
    name = str(w.get("name") or re.sub(r"^workflow-[a-z]+-", "", skill) or "Workflow").split(": ")[0].replace("-", " ")
    return w, name[:1].upper() + name[1:]


def together(runs):
    """[(key, the run to tell about, its items, its request)]: a loop's run is told by itself; the items one request
    sent through the same workflow are told as one."""
    groups, out = {r["id"]: r for r in runs}, {}
    for r in runs:
        if r.get("kind") not in ("run", "batch") or r.get("batch") or r.get("test") or r.get("debug"):
            continue
        one = r["kind"] == "batch" or r["group"] not in groups
        k = r["id"] if one else f"{r['group']}-{r.get('skill') or r.get('via') or r.get('flow') or ''}"
        out.setdefault(k, []).append(r)
    return [(k, max(rs, key=lambda r: r.get("last") or 0), rs, groups.get(rs[0]["group"]) if rs[0]["kind"] != "batch" else None)
            for k, rs in out.items()]


def outcome(r, rs, req):
    """(kind, when, text, the run it is about) for a workflow's items as a whole, or None while they are going: they
    have finished once their request has. One that stops at a question is told straight away."""
    if req is None or req is r:
        m = moment(r, req or {})
        return m and (*m, r)
    asked = [x for x in rs if x["state"] == "waiting"]
    if asked:
        return (*moment(asked[0], req), asked[0])
    if not req.get("end"):
        x = min(rs, key=lambda x: x.get("started") or 0)
        m = moment({**x, "state": "running", "end": None}, req)
        return m and (*m, r)
    ms = [(*m, x) for x in rs for m in [moment(x, {})] if m]
    if not ms:
        return None
    when = req["last"]
    for kind, many in (("needs", "need you"), ("failed", "went wrong"), ("finished", "")):
        hit = [m for m in ms if m[0] == kind]
        if hit and len(rs) == 1:
            return kind, when, hit[0][2], hit[0][3]
        if hit and kind != "finished":
            one = len(hit) == 1
            return kind, when, plain(f"{len(hit)} of {len(rs)} {'needs you' if one and kind == 'needs' else many}" + (f": {hit[0][2]}" if one else "")), hit[0][3]
        if hit:
            alone = len({x.get("skill") for x in rs}) == 1 and req["flows"] == 1
            return kind, when, alone and plain(req["end"].get("verdict")) or f"{len(hit)} of {len(rs)} done", hit[-1][3]
    return None


def check(runs, now=None):
    now = now or time.time()
    fresh = [x for x in together(runs) if now - max(x[1].get("last") or 0, x[1].get("started") or 0, (x[3] or {}).get("last") or 0) < FRESH]
    out = fresh and app_folder()
    if not out:
        return []
    told, root = [], paths.URL.rsplit("/", 1)[0]
    flows = {}
    for _, r, _, req in together(runs):
        flows[r["group"]] = flows.get(r["group"], 0) + 1
    for key, r, rs, req in fresh:
        m = outcome(r, rs, req and {**req, "flows": flows[r["group"]]})
        if not m or now - (m[1] or 0) > FRESH or not first_time(key, m[0], now):
            continue
        kind, _, text, about = m
        w, name = workflow(about)
        wid, many = w.get("id"), len(rs) > 1
        steps, on = progress(w, {**about, "steps": [s for x in rs for s in x.get("steps") or []]} if many else about, runs)
        # answered on the Inbox; a new workflow's try isn't listed there, so it opens in the Build page
        if kind == "needs" and about.get("wf") and not about.get("try"):
            url = f"{root}/workflows.html?" + (f"pullin={about['group']}" if many else f"item={about['wf']}")
        else:
            url = f"{root}/workflow-viewer.html?w={wid}&run={about['group'] if many else about['id']}" if wid else paths.URL
        n = {"kind": kind, "key": key if many else about.get("wf") or about["id"], "title": name, "text": on or text if kind == "started" else text,
             "steps": steps, "url": url, "chat": about.get("chat") or "", "at": now}
        f = os.path.join(out, f"{key if many else about['id']}.{kind}.json")
        with open(f + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(n, fh, ensure_ascii=False)
        os.replace(f + ".tmp", f)
        told.append(n)
    return told
