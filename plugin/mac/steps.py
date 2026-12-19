"""Send a compact bundle of recent captures to Claude Haiku and store the step log it writes.

    sh dev.sh steps [n]     the last n captures (default 40)

The step log is the per-bundle output; finding workflows across the day happens
later, from all the step logs together.
"""

import json
import sqlite3
import subprocess
import sys
import time

from bundle import compress_bundle
from describe import CLAUDE_BIN, DATA_DIR, DB_PATH, ensure_columns

MODEL = "haiku"
SYSTEM_PROMPT = """You turn a compressed log of one person's computer activity into a step log, \
to later find their repeated workflows.

Each entry is: time, action (click on a control, typing, Enter, paste, scroll, switch), and the \
app/window/URL. "+" lines are text that newly appeared in that window; "-" lines disappeared; \
"│" separates columns of the screen layout; "also visible" lists other windows.

Write one line per meaningful step, merging steps that belong together:
HH:MM–HH:MM | where | action_description | content_description | objects | [#first-#last capture numbers it covers]

where: the app, then the specific place, from general to specific, joined by " · ": a site and page, a \
document (file, sheet), an email (subject), a chat (channel or person), a terminal (program and folder). \
e.g. "Chrome · linkedin.com/feed · Mantic post", "Excel · cashflow_1.xlsx · Sheet1", "Outlook · Invoice 4471 overdue".
action_description: what they did, specifically, including how it ended (sent, posted, saved, deleted, \
abandoned) when that is clear: records, fields, values, statuses, exact text typed. \
e.g. 'posted the comment "Very interesting 👀"', 'entered =SUM(C6:C18) in C19'.
content_description: what was on screen, in a few words: what the page, document, email or chat is about, from \
its text (headings, labels, names). e.g. "Jesse Tinsley's LinkedIn profile (CEO of Mainstreet)", "Schedule B: \
monthly payments by month, with a total row". Not what they did (that is action_description).
objects: the specific things the step acted on or with, "; "-separated, each "type: label [id]", id only when one is \
shown (a URL, a case or invoice number, a file name, an email subject). Types: email, case, ticket, invoice, \
order, doc, post, article, person, org, chat, url (or another one word type). Don't list the page or app the \
step happened in (that is in where); a url item is a link they opened, copied or shared. Numbers a tool shows about \
itself (capture, step or batch numbers in a viewer or log) are not objects. Use "-" when there are none. \
Whenever they are visible, always include: every file by its exact name ("file: inv_2211.pdf", downloaded, \
opened, attached or shared); the people in a message with their role ("person: John (from)", "person: Sara \
(to)", "person: Priya (cc)"); the conversation it belongs to ("email: <subject>", "chat: #finance thread on \
'XYZ invoice'"); and organisations named ("org: XYZ Ltd"). These link work across apps and days. \
e.g. "post: Training a Scalable Forecasting Agent by Toby Shevlane; person: Toby Shevlane".
Only what they did during this log. Text on screen that describes earlier activity (a recording or viewer \
showing past screens, a log, a chat about what they did) is something they read: write it as reading it, never \
as doing it again.
Capture numbers: every step ends with [#first-#last], taken ONLY from the "#" numbers that start each entry of \
this log (e.g. "#12432 09:02:12 click …"). Numbers inside on-screen text are not capture numbers. Every step \
must have them.
"🎙" lines are speech recorded at that time, with its source in [ ]: "you said" is the person's own \
microphone, "they said (call)" the other people on a call, "played" a video or other audio (the tab or window it \
came from), "heard" a source that isn't certain. Use them: what a call or video was about, decisions, names and \
numbers mentioned go in content_description and objects (people, orgs, topics). Watching a video or being on a \
call is a step of its own when that is all that happened (e.g. "watched the video", "discussed X on the call").
"♪ also playing" lines are audio that was NOT part of what they were doing (a video or a call in the background, \
recorded separately): don't describe it or let it shape any step; don't write steps for it.
An entry marked "[Claude driving]" was done by Claude, the AI assistant, using the person's computer while \
they watched or were away: begin its action_description with "Claude " ("Claude opened the email …"), never as \
the person's own work, and never merge it into a step of theirs.
"sent", "posted" or "replied": only when the log shows it: a click on Send, Post or Reply, Enter in a message box, \
or a sent confirmation. Opening a thread, reading an earlier reply or starting to type is not sending: write \
what was done ("opened the thread", "drafted a reply, not sent").
Skip steps with no real activity. Be specific and short. No preamble."""


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    con.execute("""create table if not exists steps (id integer primary key, ts real, first_id int,
                   last_id int, bundle text, log text, input_tokens int, output_tokens int, cost_usd real)""")
    rows = con.execute(
        "select * from (select * from events where kind='capture' and layout is not null order by id desc limit ?)"
        " order by id", (n,)).fetchall()
    if not rows:
        sys.exit("No captures yet.")
    bundle, _ = compress_bundle(rows)
    print(f"Bundle: {len(rows)} captures → {len(bundle):,} chars (~{len(bundle) // 4:,} tokens). Asking {MODEL}…")

    res = subprocess.run(
        [CLAUDE_BIN, "-p", "--model", MODEL, "--output-format", "json", "--tools", "", "--strict-mcp-config",
         "--no-session-persistence", "--system-prompt", SYSTEM_PROMPT],
        input=bundle, capture_output=True, text=True, timeout=600, cwd=DATA_DIR)
    if res.returncode != 0:
        sys.exit(f"claude failed: {(res.stderr or res.stdout).strip()[-400:]}")
    out = json.loads(res.stdout)
    u = out.get("usage") or {}
    tokens_in = u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
    con.execute(
        "insert into steps (ts, first_id, last_id, bundle, log, input_tokens, output_tokens, cost_usd) values (?,?,?,?,?,?,?,?)",
        (time.time(), rows[0]["id"], rows[-1]["id"], bundle, out.get("result", ""), tokens_in,
         u.get("output_tokens", 0), out.get("total_cost_usd", 0)))
    con.commit()
    try:
        import spend                              # every call's cost goes in the spend log (the Analytics tab reads it)
        spend.record(out.get("total_cost_usd"), "step notes")
    except Exception:
        pass
    print(out.get("result", ""))
    print(f"\n{tokens_in:,} tokens in, {u.get('output_tokens', 0):,} out, ${out.get('total_cost_usd', 0):.4f}"
          f"  → for a day of ~2,500 captures: ~${out.get('total_cost_usd', 0) * 2500 / len(rows):.2f}")


if __name__ == "__main__":
    main()
