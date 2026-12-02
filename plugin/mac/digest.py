#!/usr/bin/env python3
"""Shrink a day of recorder events into a short digest Claude can read.

    digest                      # today -> data/digest-YYYY-MM-DD.md, for you to review
    digest --date 2026-11-26
    digest --analyze            # then ask Claude for automation ideas

Building the digest uses no AI: it is grouping, counting and trimming. If
describing is on, screens still waiting are described first. --analyze sends
only the digest file to Claude (never screenshots), so read it first.
"""

import argparse
import datetime as dt
import json
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from urllib.parse import urlparse

from describe import CLAUDE_BIN, DATA_DIR, DB_PATH, describe_enabled, describe_pending, ensure_columns

MIN_SESSION_S = 10        # shorter visits are alt-tab noise
TIMELINE_MIN_S = 30       # shorter blocks are left out of the timeline
TEXT_PER_BLOCK = 200      # chars of near-cursor text kept per block (when not described)
ACTIVITIES_PER_BLOCK = 5
TASK_GAP_CAP_S = 300      # a described screen counts for at most this long
COPY_PASTE_WINDOW_S = 300

PROMPT = """Below is a digest of one person's workday on their computer, recorded \
automatically: app and window switches, the controls they clicked, shortcuts \
(copy/paste), typing bursts and, where available, a description of each screen.

Suggest the best automation opportunities, at most 6. For each:
1. The repeated task, with evidence from the digest (sequences, counts, times, controls clicked).
2. Roughly how much time it costs per day.
3. A concrete automation: what it does and what to build it with (a Claude \
skill, a script, Zapier/Make, a Shortcut, an API integration...).
4. Effort to build: small / medium / large.

Rank by time saved relative to effort. Ignore one-offs and thin evidence; say \
so if the day has too little data. Be specific, no generic advice."""


def fmt_dur(seconds):
    m = int(seconds // 60)
    if m >= 60:
        return f"{m // 60}h{m % 60:02d}m"
    return f"{m}m" if m else f"{int(seconds)}s"


def hhmm(ts):
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M")


def site(url):
    host = urlparse(url).netloc if url else ""
    return host[4:] if host.startswith("www.") else host


def page_key(url):
    return site(url) + re.sub(r"\d+", "#", urlparse(url).path.rstrip("/")) if url else ""


def described(e):
    if not e["description"]:
        return None
    try:
        return json.loads(e["description"])
    except ValueError:
        return None


def load_events(day):
    start = dt.datetime.combine(day, dt.time()).timestamp()
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    rows = con.execute(
        "select * from events where ts >= ? and ts < ? order by ts", (start, start + 86400)
    ).fetchall()
    usage = con.execute(
        "select count(*), coalesce(sum(images),0), coalesce(sum(cost_usd),0) from usage where ts >= ? and ts < ?",
        (start, start + 86400),
    ).fetchone()
    return rows, usage


def build_sessions(events):
    """A session = time in one app/window/page, ended by a switch, idle or pause."""
    sessions, cur = [], None

    def close(end_ts):
        if cur and end_ts - cur["start"] >= MIN_SESSION_S:
            cur["end"] = end_ts
            sessions.append(cur)

    for e in events:
        kind = e["kind"]
        if kind == "switch":
            close(e["ts"])
            cur = dict(start=e["ts"], app=e["app"], title=e["title"] or "", url=e["url"] or "",
                       captures=[], clicks=0, keys=0, shortcuts=Counter())
        elif kind in ("idle_start", "pause", "start", "stop"):
            close(e["ts"])
            cur = None
        elif kind == "capture" and cur:
            cur["captures"].append(e)
            trig = e["trigger"] or ""
            cur["clicks"] += trig.count("click")
            cur["keys"] += sum(int(n) for n in re.findall(r"typed (\d+) keys", trig))
        elif kind == "shortcut" and cur:
            cur["shortcuts"][e["detail"]] += 1
    if events:
        close(events[-1]["ts"])
    return sessions


def merge_blocks(sessions):
    """Back-to-back sessions in the same app + site become one timeline block."""
    blocks = []
    for s in sessions:
        key = (s["app"], site(s["url"]))
        if blocks and blocks[-1]["key"] == key and s["start"] - blocks[-1]["end"] < 60:
            b = blocks[-1]
            b["end"] = s["end"]
            b["captures"] += s["captures"]
            b["clicks"] += s["clicks"]
            b["keys"] += s["keys"]
            b["shortcuts"].update(s["shortcuts"])
            if s["title"] and s["title"] not in b["titles"]:
                b["titles"].append(s["title"])
        else:
            blocks.append(dict(key=key, app=s["app"], site=key[1], start=s["start"], end=s["end"],
                               captures=list(s["captures"]), clicks=s["clicks"], keys=s["keys"],
                               shortcuts=Counter(s["shortcuts"]), titles=[s["title"]] if s["title"] else []))
    return blocks


def top(counter, n, min_count=1):
    return [(k, v) for k, v in counter.most_common(n) if v >= min_count]


def block_lines(b):
    where = b["app"] + (f" · {b['site']}" if b["site"] else "")
    titles = "; ".join(f'"{t[:60]}"' for t in b["titles"][:3])
    stats = []
    if b["clicks"]:
        stats.append(f"{b['clicks']} clicks")
    if b["keys"]:
        stats.append(f"{b['keys']} keys typed")
    stats += [f"{k} ×{v}" for k, v in b["shortcuts"].most_common(3)]
    out = [f"- {hhmm(b['start'])}–{hhmm(b['end'])} ({fmt_dur(b['end'] - b['start'])}) **{where}** {titles}"
           + (f" ⟨{', '.join(stats)}⟩" if stats else "")]

    activities = []
    for c in b["captures"]:
        d = described(c)
        act = (d or {}).get("activity", "")
        if act and act.lower() != "same" and act not in activities:
            activities.append(act)
    if activities:
        out += [f"  - {a}" for a in activities[:ACTIVITIES_PER_BLOCK]]
        if len(activities) > ACTIVITIES_PER_BLOCK:
            out.append(f"  - …and {len(activities) - ACTIVITIES_PER_BLOCK} more")
    else:
        clicked = [c["target"] for c in b["captures"] if c["target"]]
        if clicked:
            out.append("  - clicked: " + ", ".join(dict.fromkeys(clicked[:8])))
        near = " · ".join(c["near_text"] for c in b["captures"] if c["near_text"])
        near = re.sub(r"\s+", " ", near).strip()
        if near:
            out.append(f"  > {near[:TEXT_PER_BLOCK]}{'…' if len(near) > TEXT_PER_BLOCK else ''}")
    return out


def build_digest(day, events, usage):
    sessions = build_sessions(events)
    if not sessions:
        return None
    captures = [e for e in events if e["kind"] == "capture"]
    active = sum(s["end"] - s["start"] for s in sessions)

    by_app, by_site, pages = Counter(), Counter(), Counter()
    for s in sessions:
        by_app[s["app"]] += s["end"] - s["start"]
        if s["url"]:
            by_site[site(s["url"])] += s["end"] - s["start"]
            pages[(s["app"], page_key(s["url"]))] += 1

    # Time per task and repeated steps, from Claude's descriptions
    by_task, repetitive = Counter(), Counter()
    for s in sessions:
        caps = [c for c in s["captures"] if described(c)]
        for i, c in enumerate(caps):
            d = described(c)
            end = caps[i + 1]["ts"] if i + 1 < len(caps) else s["end"]
            task = d.get("task") or "unknown"
            by_task[task] += min(end - c["ts"], TASK_GAP_CAP_S)
            if d.get("repetitive"):
                repetitive[task] += 1

    # Controls clicked most
    clicked = Counter((c["app"], c["target"]) for c in captures if c["target"] and "click" in (c["trigger"] or ""))

    # App sequences, consecutive duplicates collapsed
    seq = [s["app"] for s in sessions]
    seq = [a for i, a in enumerate(seq) if i == 0 or a != seq[i - 1]]
    pairs = Counter(zip(seq, seq[1:]))
    triples = Counter(t for t in zip(seq, seq[1:], seq[2:]) if len(set(t)) == 3)

    # Copy -> paste between apps, from shortcuts
    flows = Counter()
    shortcuts = [e for e in events if e["kind"] == "shortcut"]
    for i, e in enumerate(shortcuts):
        if e["detail"] in ("cmd+c", "cmd+x", "ctrl+c", "ctrl+x"):
            for nxt in shortcuts[i + 1:]:
                if nxt["ts"] - e["ts"] > COPY_PASTE_WINDOW_S:
                    break
                if nxt["detail"] in ("cmd+v", "ctrl+v"):
                    if nxt["app"] != e["app"]:
                        flows[(e["app"], nxt["app"])] += 1
                    break

    out = ["## Time by app"]
    out += [f"- {app}: {fmt_dur(t)}" for app, t in top(by_app, 12)]
    if by_site:
        out += ["", "## Time by website"] + [f"- {s}: {fmt_dur(t)}" for s, t in top(by_site, 12)]
    if by_task:
        out += ["", "## Time by task (from screen descriptions)"]
        out += [f"- {t}: {fmt_dur(v)}" + (f" ({repetitive[t]} steps look routine)" if repetitive[t] else "")
                for t, v in top(by_task, 15)]
    out += ["", "## Controls clicked most"]
    out += [f"- {target} in {app}: {n}×" for (app, target), n in top(clicked, 15, 3)] or ["- none repeated yet"]
    out += ["", "## Copy → paste between apps"]
    out += [f"- {a} → {b}: {n}×" for (a, b), n in top(flows, 10, 2)] or ["- none repeated yet"]
    out += ["", "## Repeated app sequences"]
    rep = [f"- {' → '.join(t)}: {n}×" for t, n in top(triples, 8, 2)]
    rep += [f"- {a} → {b}: {n}×" for (a, b), n in top(pairs, 10, 3)]
    out += rep or ["- none repeated yet"]
    out += ["", "## Pages visited repeatedly"]
    out += [f"- {p} ({a}): {n} visits" for (a, p), n in top(pages, 12, 3)] or ["- none"]
    out += ["", "## Timeline (blocks of 30s or more)"]
    for b in merge_blocks(sessions):
        if b["end"] - b["start"] >= TIMELINE_MIN_S:
            out += block_lines(b)
    body = "\n".join(out)

    n_desc = sum(1 for c in captures if described(c))
    raw_chars = sum(c["raw_chars"] or 0 for c in captures)
    batches, images, cost = usage
    head = [
        f"# Workday digest: {day.isoformat()}",
        "",
        f"Active {fmt_dur(active)} · {len(sessions)} window/page visits · {len(captures)} captures"
        f" · {sum(s['clicks'] for s in sessions)} clicks · {sum(s['keys'] for s in sessions)} keys typed",
        "",
        f"Size: {len(captures)} desktop screenshots → on-screen text {raw_chars:,} chars"
        f" (~{raw_chars // 4:,} tokens) → this digest {len(body):,} chars (~{len(body) // 4:,} tokens)."
        + (f" {n_desc} screens described by Claude in {batches} batches (${cost:.2f})." if n_desc else ""),
        "",
    ]
    return "\n".join(head) + "\n" + body + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--analyze", action="store_true", help="send the digest to Claude for automation ideas")
    ap.add_argument("--model", default="opus", help="model for --analyze (default: opus)")
    args = ap.parse_args()

    day = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    if not DB_PATH.exists():
        sys.exit(f"No recording yet: {DB_PATH} not found.")
    if describe_enabled():
        n = describe_pending(log=lambda m: print(m, file=sys.stderr))
        if n:
            print(f"Described {n} waiting screens first.", file=sys.stderr)

    events, usage = load_events(day)
    digest = build_digest(day, events, usage)
    if not digest:
        sys.exit(f"Nothing recorded for {day}.")
    out_path = DATA_DIR / f"digest-{day}.md"
    out_path.write_text(digest)
    print(digest.split("\n")[2])
    print(f"Digest (read this before --analyze): {out_path}")

    if args.analyze:
        print(f"Asking Claude ({args.model}) for automation ideas…")
        res = subprocess.run(
            [CLAUDE_BIN, "-p", "--model", args.model, "--tools", "", "--strict-mcp-config",
             "--no-session-persistence", PROMPT],
            input=digest, capture_output=True, text=True, cwd=DATA_DIR,
        )
        if res.returncode != 0:
            sys.exit(f"claude failed: {(res.stderr or res.stdout).strip()}")
        report = DATA_DIR / f"automations-{day}.md"
        report.write_text(res.stdout)
        print(f"Automation ideas: {report}")


if __name__ == "__main__":
    main()
