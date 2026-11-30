"""Open-ended, blind pattern finding over raw simulated data, plus a page to explore it.

No theory is given: not threads, not agents, not areas. The analyst is asked what
patterns it sees and, for each, which on-screen cues gave it away, so the process
can be reverse-engineered from what actually works.

  python sim/patterns.py --name cs-week          # analyse (Sonnet per day, Opus for the week) + build page
  python sim/patterns.py --name cs-week --page   # rebuild the page only
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from simulate import OUT_ROOT, COST, write  # noqa: E402

DAY_ANALYST = """You are given the raw screen-capture log of one person's working day on their Mac.
Each line: time, app, window title, (what triggered the capture), then the text on screen.
Long numbers and emails are masked as [num] and [email].

Study it and report the patterns you notice in how this person works. Don't force a
framework; describe what is actually there. Look at things like: how the day breaks
into pieces, what repeats, what sets work off, sequences of apps, waiting and
coming back, hand-offs to other people, rules they seem to follow, where time goes.

For every pattern, say which CUES in the log revealed it (e.g. a window title format,
a customer name, a status field, a Slack channel, a time of day, a phrase they type)
and how confident you are. Cite moments as "HH:MM:SS".

Return JSON only:
{"day_shape": "3-4 sentences on how the day went",
 "pieces": [{"name": "", "spans": [["HH:MM", "HH:MM"]], "cues": ["what told you these moments belong together"]}],
 "patterns": [{"name": "", "what": "", "cues": [""], "evidence": ["HH:MM:SS"], "confidence": "high|medium|low"}],
 "hard_to_tell": [{"what": "something you couldn't work out from the log", "evidence": ["HH:MM:SS"], "would_need": ""}]}"""

WEEK_ANALYST = """Below are an analyst's notes on each day of one person's working week, made from raw
screen captures. Find the patterns ACROSS days: what recurs, what carries over from
one day to the next, what changes, and which cues reliably reveal each pattern.
Cite moments as "YYYY-MM-DD HH:MM:SS" where the notes give them.

Return JSON only:
{"week_shape": "3-4 sentences",
 "patterns": [{"name": "", "what": "", "days": ["YYYY-MM-DD"], "cues": [""], "evidence": [""], "confidence": "high|medium|low"}],
 "carried_over": [{"name": "", "days": [""], "how_you_linked_it": ""}],
 "reliable_cues": [{"cue": "", "reveals": "", "how_reliable": ""}],
 "blind_spots": [{"what": "", "would_need": ""}]}"""


def captures(db, day):
    d0 = dt.datetime.combine(day, dt.time()).timestamp()
    out = []
    for ts, kind, app, title, url, trigger, layout in db.execute(
            "select ts, kind, app, title, url, trigger, layout from events where ts>=? and ts<? "
            "and kind in ('capture','idle_start','idle_end','copy') order by ts", (d0, d0 + 86400)):
        t = dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S")
        text = (json.loads(layout)[0]["text"] or "") if layout else ""
        out.append({"t": t, "kind": kind, "app": app or "", "title": title or "", "url": url or "",
                    "trigger": trigger or "", "text": text})
    return out


def log_text(caps):
    lines = []
    for c in caps:
        if c["kind"] != "capture":
            lines.append(f"{c['t']} [{c['kind'].replace('_', ' ')}]")
            continue
        body = " / ".join(ln.strip() for ln in c["text"].splitlines() if ln.strip())
        lines.append(f"{c['t']} {c['app']} | {c['title']} | ({c['trigger']}) {body[:600]}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="cs-week")
    ap.add_argument("--day-model", default="sonnet")
    ap.add_argument("--week-model", default="opus")
    ap.add_argument("--page", action="store_true", help="only rebuild the page")
    a = ap.parse_args()
    root = OUT_ROOT / a.name
    out = root / "patterns"
    out.mkdir(exist_ok=True)
    db = sqlite3.connect(root / "data" / "events.db")
    days = sorted(dt.date.fromisoformat(p.name.split(".")[0]) for p in (root / "answer_key").glob("*.plan.json"))
    caps = {d: captures(db, d) for d in days}

    if not a.page:
        def note(d):
            p = out / f"{d}.json"
            if not p.exists():
                p.write_text(json.dumps(write("LOG:\n" + log_text(caps[d]), a.day_model, system=DAY_ANALYST), indent=1, ensure_ascii=False))
            return str(d), json.loads(p.read_text())
        print(f"days · {len(days)} at once · {a.day_model}…", flush=True)
        with cf.ThreadPoolExecutor(len(days)) as pool:
            notes = dict(pool.map(note, days))
        wp = out / "week.json"
        if not wp.exists():
            print(f"week · {a.week_model}…", flush=True)
            wp.write_text(json.dumps(write(json.dumps(notes, ensure_ascii=False), a.week_model, system=WEEK_ANALYST), indent=1, ensure_ascii=False))
        print(f"{COST['calls']} calls · ${COST['usd']:.2f}")

    page = build_page(root, days, caps, out)
    print(f"page → {page}")


def build_page(root, days, caps, out):
    key = root / "answer_key"
    data = {
        "name": root.name,
        "days": [str(d) for d in days],
        "caps": {str(d): caps[d] for d in days},
        "notes": {str(d): json.loads((out / f"{d}.json").read_text()) for d in days if (out / f"{d}.json").exists()},
        "week": json.loads((out / "week.json").read_text()) if (out / "week.json").exists() else None,
        "world": json.loads((key / "world.json").read_text()),
        "plans": {str(d): json.loads((key / f"{d}.plan.json").read_text()) for d in days},
    }
    html = (Path(__file__).parent / "explorer.html").read_text().replace("/*DATA*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    page = root / "explorer.html"
    page.write_text(html)
    return page


if __name__ == "__main__":
    main()
