"""Find the workflows in a day, as structured data the Surface page reads.

  1. memory_build.refresh: step notes (Haiku) and episodes are written into memory/ (shared by every feature)
  2. The day's episodes + step log from memory → one call to a stronger model → JSON: workflows with their
     steps, apps, runs (times and capture numbers), idea, effort, confidence, time saved
  3. Stored in the `workflows` table (one row per workflow per day); the captures that show
     each one are kept as evidence (they survive the 21-day screenshot clean-up)

    sh dev.sh workflows [YYYY-MM-DD]      (default: today)
"""

import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import time

from bundle import compress_bundle
from cleanup import mark_evidence
from describe import CLAUDE_BIN, DATA_DIR, DB_PATH, ensure_columns
from steps import SYSTEM_PROMPT as STEP_PROMPT

BUNDLE_SIZE = 80
STEP_FORMAT = "#steps v3"   # first line of a step log: time | where | action_description | content_description | objects
                            # (v2: time | where | what | objects; older: time | app | what | why | area | activity)
STEP_MODEL = "haiku"
DAY_MODEL = "sonnet"

DAY_PROMPT = """Below is one person's working day on their computer, from their memory of automatic screen \
captures: first the day's episodes (stretches of work toward one goal, with measured active time), then the \
step log (time | where | what they did | what was on screen | objects | capture numbers).

Find their WORKFLOWS: sequences of steps across apps that serve one goal. Include workflows \
they repeated (most valuable) and one-off workflows that took real time or look like something \
they do regularly. Ignore time spent building or testing the screen recorder itself ("Day \
Recorder" in iTerm2 / Claude Code) unless it is clearly their real work.

Workflow names already used on other days (reuse one exactly when it is the same workflow):
{known}

Reply with ONLY a JSON object, no prose:
{{"summary": "2-3 sentences on what the day was mostly about",
  "workflows": [
    {{"name": "short name, e.g. Invoice → bill in Xero",
      "apps": ["Gmail", "Xero", "Gmail"],
      "steps": [{{"app": "Gmail", "action": "1-2 word verb, e.g. Download", "label": "max 5 words"}}],
      "runs": [{{"start": "HH:MM", "end": "HH:MM", "first": <first capture number>, "last": <last capture number>}}],
      "idea": "one or two sentences: what could be automated or assisted, and with what",
      "effort": "Small|Medium|Large",
      "confidence": "High|Medium|Low",
      "saves_minutes_per_run": <minutes an automation would save on one run>,
      "evidence": [<2-4 capture numbers that best show it>]}}
  ]}}
Steps: 2-7, in order. Be specific (apps, records, fields) but describe people and companies by \
role. Don't invent steps or runs that aren't in the log."""


def reply_json(text):
    """The answer in a model's reply. Models sometimes write a draft object, a note or a second object around their
    answer, so this reads every JSON object in the reply and returns the biggest (the complete answer). Raises
    ValueError when there is none, like json.loads."""
    dec, objs, i = json.JSONDecoder(), [], text.find("{")
    while i != -1:
        try:
            o, end = dec.raw_decode(text, i)
            objs.append(o)
            i = text.find("{", end)
        except ValueError:
            i = text.find("{", i + 1)
    objs = [o for o in objs if isinstance(o, dict)]
    if not objs:
        raise ValueError("no JSON object in the reply")
    return max(objs, key=lambda o: len(json.dumps(o)))


_SESSION_COST = {}          # a resumed call reports its whole conversation's cost: what each session cost so far


def claude(model, system, text, session=None, resume=False, effort=None):
    """One model call through the claude CLI. -> (reply, input tokens, output tokens, cost of this call).
    session: a conversation id (a uuid) to start, or with resume=True to continue, so a second turn reads the first
    turn's input from cache. A one-off call caches nothing (the CLI otherwise writes a 1-hour cache at twice the
    input price that a one-off call never reads); a conversation keeps a 5-minute cache for its next turn.
    effort: "low" etc., how much the model thinks (thinking is billed as output)."""
    args = [CLAUDE_BIN, "-p", "--model", model, "--output-format", "json", "--tools", "", "--strict-mcp-config",
            "--system-prompt", system]
    args += (["--resume", session] if resume else ["--session-id", session]) if session else ["--no-session-persistence"]
    if effort:
        args += ["--effort", effort]
    env = dict(os.environ, **({"FORCE_PROMPT_CACHING_5M": "1"} if session else {"DISABLE_PROMPT_CACHING": "1"}))
    res = subprocess.run(args, input=text, capture_output=True, text=True, timeout=900, cwd=DATA_DIR, env=env)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip()[-400:])
    out = json.loads(res.stdout)
    u = out.get("usage") or {}
    tokens_in = u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
    cost = out.get("total_cost_usd", 0) or 0
    if session:                                   # the conversation's total so far: count only this turn
        cost, _SESSION_COST[session] = max(0.0, cost - _SESSION_COST.get(session, 0.0)), cost
    try:
        import spend                              # every call's cost goes in the day's spend log (for the daily cap)
        spend.record(cost)
    except Exception:
        pass
    return out.get("result", ""), tokens_in, u.get("output_tokens", 0), cost


def ensure_tables(con):
    con.execute("""create table if not exists steps (id integer primary key, ts real, first_id int,
                   last_id int, bundle text, log text, input_tokens int, output_tokens int, cost_usd real)""")
    con.execute("""create table if not exists workflows (id integer primary key, day text, name text,
                   data text, created real)""")
    con.execute("""create table if not exists day_summary (day text primary key, summary text,
                   cost_usd real, created real)""")
    con.commit()


def step_log(con, chunk, log):
    """Haiku's step log for these captures: reused if this exact bundle was sent before."""
    row = con.execute("select log from steps where first_id=? and last_id=? order by id desc limit 1",
                      (chunk[0]["id"], chunk[-1]["id"])).fetchone()
    if row:
        return row[0], 0.0, True
    bundle, _ = compress_bundle(chunk, batch_speech(con, chunk))
    text, a, b, c = claude(STEP_MODEL, STEP_PROMPT, bundle)
    text = STEP_FORMAT + "\n" + text
    con.execute("insert into steps (ts, first_id, last_id, bundle, log, input_tokens, output_tokens, cost_usd)"
                " values (?,?,?,?,?,?,?,?)", (time.time(), chunk[0]["id"], chunk[-1]["id"], bundle, text, a, b, c))
    con.commit()
    log(f"  bundle #{chunk[0]['id']}–#{chunk[-1]['id']}: {len(chunk)} captures → ${c:.4f}")
    return text, c, False


def batch_speech(con, chunk):
    """Spoken lines (audio.py) from just after the capture before this batch up to its last capture:
    consecutive batches share them out with no gaps."""
    prev = con.execute("select max(ts) from events where kind='capture' and layout is not null and id < ?",
                       (chunk[0]["id"],)).fetchone()[0]
    start = max(prev or 0, chunk[0]["ts"] - 3600)
    import audio_pairing
    rows = con.execute("select id, ts, trigger, target, app, title, detail from heard where 1 "
                       "and ts > ? and ts <= ? order by ts", (start, chunk[-1]["ts"])).fetchall()
    rows = [dict(zip(("id", "ts", "trigger", "target", "app", "title", "detail"), r)) for r in rows]
    pairs = audio_pairing.pair_lines(con, rows)
    return [{"ts": r["ts"], "who": r["target"] or "", "app": r["app"] or "", "title": r["title"] or "", "text": r["detail"] or "",
             "pair": pr, "why": why} for r, (pr, why) in zip(rows, pairs)]


def parse_json(text):
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def analyse_day(day, log=print):
    start = dt.datetime.combine(day, dt.time()).timestamp()
    con = sqlite3.connect(DB_PATH, timeout=60)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    ensure_tables(con)
    rows = con.execute("select * from events where kind='capture' and layout is not null and ts >= ? and ts < ?"
                       " order by id", (start, start + 86400)).fetchall()
    if not rows:
        log(f"{day}: no captures")
        return None

    import memory_build
    memory_build.refresh([day], log)                 # step notes + episodes live in memory/
    ddir = memory_build.day_dir(day)
    if not (ddir / "steps.tsv").exists():
        log(f"{day}: nothing in memory")
        return None
    day_text = ("BLOCKS:\n" + memory_build.day_blocks_text(ddir)
                + "\n\nSTEP LOG (time ⇥ where ⇥ action_description ⇥ content_description ⇥ objects ⇥ capture numbers):\n" + (ddir / "steps.tsv").read_text())
    cost = 0.0

    known = [r[0] for r in con.execute("select distinct name from workflows where day != ?", (day.isoformat(),))]
    log(f"  day's episodes + step log from memory → {DAY_MODEL}…")
    text, _, _, c = claude(DAY_MODEL, DAY_PROMPT.format(known=", ".join(known) or "(none yet)"), day_text)
    cost += c
    result = parse_json(text)

    con.execute("delete from workflows where day=?", (day.isoformat(),))
    for w in result.get("workflows", []):
        con.execute("insert into workflows (day, name, data, created) values (?,?,?,?)",
                    (day.isoformat(), w.get("name", "Unnamed"), json.dumps(w), time.time()))
    con.execute("insert or replace into day_summary values (?,?,?,?)",
                (day.isoformat(), result.get("summary", ""), cost, time.time()))
    con.commit()
    for w in result.get("workflows", []):
        ids = [int(i) for i in w.get("evidence", []) if str(i).isdigit()]
        if ids:
            mark_evidence(ids, w.get("name", ""))
    log(f"  {len(result.get('workflows', []))} workflows · ${cost:.3f}")
    return result


if __name__ == "__main__":
    day = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today()
    r = analyse_day(day)
    if r:
        print(json.dumps(r, indent=2, ensure_ascii=False))
