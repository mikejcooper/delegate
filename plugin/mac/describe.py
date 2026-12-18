#!/usr/bin/env python3
"""Describe pending desktop screenshots with Claude, then delete them.

Only runs when "Describe screens with Claude" is switched on in the menu (the
file data/describe-on exists). Uses the `claude` CLI you are signed in to: no
API key. All screenshots of a batch go in one message, with a short system
prompt and no tools, which is the cheapest way we measured.

    python3 describe.py          # describe everything pending now
"""

import base64
import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DAY_RECORDER_DATA") or HERE / "data")
DB_PATH = DATA_DIR / "events.db"
PENDING_DIR = DATA_DIR / "pending"
CLAUDE_BIN = os.environ.get("CLAUDE_BIN") or shutil.which("claude") or "claude"

MODEL = "haiku"
BATCH = 20
TIMEOUT_S = 600

# Columns added after the first version; created on demand so old databases keep working.
EXTRA_COLUMNS = ("img", "description", "trigger", "target", "near_text", "visible", "screen", "layout", "screen_items",
                 "title_norm", "how", "track", "ts_end")

SYSTEM_PROMPT = """You describe what a person is doing on their computer, from a \
time-ordered series of desktop screenshots, to help find work worth automating. \
Each screenshot shows their whole desktop; a red circle marks where they clicked \
or are typing. With each you get what triggered it (click, typing, scroll, \
window switch, shortcut), the focused app and window, and the control they \
clicked when known.

Reply with ONLY a JSON array, one object per screenshot, in the same order:
{"id": <id>, "activity": "<what they are doing, specific, max 15 words>", \
"task": "<the larger piece of work, 2-6 words; reuse identical wording for the same task>", \
"action": "reading|writing|copying|pasting|data-entry|navigating|searching|reviewing|meeting|waiting|other", \
"data": "<kind of information involved; empty if none>", "repetitive": <true|false>}
If nothing meaningful changed since the previous screenshot, set activity to "same" and keep the task.
Describe kinds of information, never values: no names, email addresses, phone \
numbers, amounts or account numbers."""


def describe_enabled():
    return (DATA_DIR / "describe-on").exists()


def ensure_columns(con):
    cols = {r[1] for r in con.execute("pragma table_info(events)")}
    for col in EXTRA_COLUMNS:
        if col not in cols:
            con.execute(f"alter table events add column {col} text")
    con.execute(
        """create table if not exists usage (ts real, images int, input int,
           cache_write int, cache_read int, output int, cost_usd real, turns int)"""
    )
    # Captures whose screenshots show a workflow that was found: kept when old ones are cleaned up.
    con.execute("create table if not exists evidence (capture_id integer primary key, workflow text, added real)")
    con.commit()


def previous_context(con, before_id):
    row = con.execute(
        "select description from events where kind='capture' and description is not null"
        " and id < ? order by id desc limit 1", (before_id,)
    ).fetchone()
    if not row:
        return "(start of recording)"
    d = json.loads(row[0])
    return f"{d.get('activity', '')} (task: {d.get('task', '')})"


def parse_array(text):
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end < start:
        raise ValueError(f"no JSON array in reply: {text[:200]!r}")
    return json.loads(text[start:end + 1])


def describe_batch(con, rows, log):
    content = [{"type": "text", "text": f"Just before this batch they were: {previous_context(con, rows[0]['id'])}"}]
    for r in rows:
        when = datetime.fromtimestamp(r["ts"]).strftime("%H:%M:%S")
        title = (r["title"] or "")[:80].replace('"', "'")
        line = f'id {r["id"]} at {when} | trigger: {r["trigger"] or "?"} | focused: {r["app"]} "{title}"'
        if r["url"]:
            line += f" {r['url']}"
        if r["target"]:
            line += f" | clicked: {r['target']}"
        data = base64.b64encode((PENDING_DIR / r["img"]).read_bytes()).decode()
        content += [
            {"type": "text", "text": line},
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}},
        ]

    message = json.dumps({"type": "user", "message": {"role": "user", "content": content}})
    res = subprocess.run(
        [CLAUDE_BIN, "-p", "--model", MODEL, "--tools", "", "--strict-mcp-config",
         "--no-session-persistence", "--system-prompt", SYSTEM_PROMPT,
         "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"],
        input=message + "\n", capture_output=True, text=True, timeout=TIMEOUT_S, cwd=DATA_DIR,
    )
    results = []
    for line in res.stdout.splitlines():
        if line.startswith("{"):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("type") == "result":
                results.append(obj)
    if res.returncode != 0 or not results:
        raise RuntimeError((res.stderr or res.stdout).strip()[-500:])
    out = results[-1]
    if out.get("is_error"):
        raise RuntimeError(str(out.get("result"))[:500])

    by_id = {int(d["id"]): d for d in parse_array(out.get("result", "")) if "id" in d}
    u = out.get("usage") or {}
    con.execute(
        "insert into usage values (?,?,?,?,?,?,?,?)",
        (datetime.now().timestamp(), len(rows), u.get("input_tokens", 0),
         u.get("cache_creation_input_tokens", 0), u.get("cache_read_input_tokens", 0),
         u.get("output_tokens", 0), out.get("total_cost_usd", 0), out.get("num_turns", 0)),
    )
    try:
        import spend                              # every call's cost goes in the spend log (the Analytics tab reads it)
        spend.record(out.get("total_cost_usd"), "describe")
    except Exception:
        pass
    for r in rows:
        d = by_id.get(r["id"])
        if d is None:
            continue  # stays pending; retried next run
        con.execute("update events set description=?, img=null where id=?", (json.dumps(d), r["id"]))
        (PENDING_DIR / r["img"]).unlink(missing_ok=True)
    con.commit()
    log(f"described {len(by_id)}/{len(rows)} screens (${out.get('total_cost_usd', 0):.4f})")
    return len(by_id)


def discard_pending(con):
    """Describing was switched off: delete waiting screenshots, keep the text."""
    rows = con.execute("select id, img from events where img is not null").fetchall()  # the partial index: no table scan
    for r in rows:
        (PENDING_DIR / r[1]).unlink(missing_ok=True)
    if rows:
        con.execute("update events set img=null where img is not null")
        con.commit()


def describe_pending(log=print):
    """Describe every pending screenshot. Returns the number described."""
    if not DB_PATH.exists():
        return 0
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    if not describe_enabled():
        discard_pending(con)
        con.close()
        return 0
    rows = con.execute(
        "select * from events where kind='capture' and img is not null"
        " and description is null order by id"
    ).fetchall()
    present = []
    for r in rows:
        if (PENDING_DIR / r["img"]).exists():
            present.append(r)
        else:
            con.execute("update events set img=null where id=?", (r["id"],))
    con.commit()

    done = 0
    for i in range(0, len(present), BATCH):
        try:
            done += describe_batch(con, present[i:i + BATCH], log)
        except Exception as e:  # keep the images; try again next run
            log(f"describe failed, will retry: {e}")
            break
    con.close()
    return done


if __name__ == "__main__":
    if not describe_enabled():
        print('Describing is off. Turn on "Describe screens with Claude" in the menu first.')
    print(f"{describe_pending()} screens described")
