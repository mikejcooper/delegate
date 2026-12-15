"""Agent ideas: the agents worth building, from the last two weeks of work, in three calls.

  0 what exists    code: the known list, so a run builds on the last instead of starting again: earlier ideas
                   (memory/agent-ideas/<slug>/, and which have a deep dive), the workflows already built in each
                   folder with the plugin (data/known_workflows/*.json, from the board's known_workflows.py) and
                   automations outside Delegate seen on earlier runs (data/known_outside.json).
  1 week by week   one call per week of blocks (both weeks at once): Part 1 the goals the person was working towards,
                   each with the days it shows up; Part 2 the patterns no single day shows. Plain text.
  2 the set        one call over both weekly lists and the known list: the agents, each with its "I could" options,
                   the goals and patterns it covers, whether it is the same as an earlier idea (its name kept),
                   improves something already built or running, or is new, and its stakes and summary; every goal
                   and pattern accounted for once; and automations seen outside Delegate. JSON.
  2b the checks    code: an idea with a deep dive the set left out comes back as it was ("carried"); an
                   improvement to a workflow that has stopped running says since when; new outside automations
                   join the known list.
  3 the time       one call matching the work's topics to the agents, then one call per agent over its blocks as a
                   timeline (gaps and what filled them included): per day, the hands-on time, the time waiting at the
                   screen, and the time the agent would save (never time away or on other work).

Code adds what is counted, never asked: each agent's days (from the Days lines of the goals and patterns it covers),
its goals by name, and a check that every goal and pattern tag is accounted for.

Writes data/agent_ideas.json:
  {"found", "model", "days": [first, last], "n_days", "cost", "missing": [tags the set left out],
   "agents": [{name, kind, why_specific, topic, keywords, apps, options: [{do, when}], covers: [{tags, asked,
               evidence}], stops, goals: [names], days: [dates], n_days, topics: [ids], minutes, hands, wait, saved: {date: min},
               save_why, stakes: {kind, level, why}, summary,
               status: "same" | "improves" | "new", same_as, improves, missing, target: {kind, name, runs, last_run,
               schedule, stopped}, carried}],
   "no_agent": [{goal, tags, why, days}], "other_patterns": [{tag, pattern, doing, days, goal}],
   "left_out": [{what, when, why, real}] (work each week left out as a test; "real" once you marked it so: the weeks
               read real.json and count it from the next run),
   "outside": [{name, what, evidence}], "known": {ideas, workflows, outside}}

    python agent_ideas.py [opus] [--set|--time]   --set: the set step alone, over the weekly lists kept from the last run
                                          --time: the time step alone, on the last run's agents
"""
import datetime as dt
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import memory_build as M
import review
from workflows import claude, reply_json

MODEL = "sonnet"
OUT_JSON = M.DATA_DIR / "agent_ideas.json"
WEEKS_TXT = M.DATA_DIR / "agent_ideas_weeks.json"
REAL_JSON = M.MEMORY_DIR / "agent-ideas" / "real.json"   # [{"what", "when", "at"}]: left out as tests, marked real   # the weekly lists of the last run, for --set
KNOWN_WF = M.DATA_DIR / "known_workflows"           # <project>.json each: the workflows built there (board side)
KNOWN_OUT = M.DATA_DIR / "known_outside.json"       # automations outside Delegate seen on earlier runs
IDEAS_DIR = M.MEMORY_DIR / "agent-ideas"            # <slug>/agent.json (the idea), deep_dive.json once worked on
STOPPED_DAYS = 3          # a workflow with no run this many days before the last recorded day has stopped
DAYS = 14                 # the last two weeks of recorded days, one call per week
WEEK = 7
SYSTEM = "Follow the instructions in the message."

WEEK_PROMPT = """Review the attached activity log of one week's computer work. Write two
parts.

PART 1. GOALS
List the goals this person was working towards: what they were trying to
reach, and what they did about it.

A goal is either:
- something with an end: a decision, a purchase, a trip, a deal, a dispute
- or ongoing: work they keep doing for different items

Start each goal with a heading "## <number>. <goal>", then give:
- **Goal:** what they are trying to reach, in under 10 words.
- **Level:** goal, or recurring goal (the same kind of goal done for
  different items). Say "may recur" if it only looks likely.
- **Part of:** a bigger goal it belongs to, if any.
- **Days:** the days it shows up, as day and month (e.g. 3, 4 Dec).
- **Apps:** the apps or websites it happened in, from the log's "in:".
- **What they did:** in a few words, with 2–4 dated timestamps.
- **Stepped in:** each time they corrected, redid or took over what an
  agent or workflow did or drafted (it drafted something they deleted
  or changed, it asked them, they did its step by hand): one line each,
  never merged, as "<agent>: it <did>; you <did instead> (<day> <time>)".
  Leave the field out when there is none.
- **Open questions:** what they were trying to find out, worded as the
  question they were asking themselves, not as the decision it leads to.
  One line each, with what they found so far.
- **Where it stands:** done, or what is still undecided or waiting on
  someone, in one line, as of the last day it shows up.
- **Stakes:** a sum of money or someone else's deadline, if any; else none.

PART 2. PATTERNS ACROSS DAYS
Then list only the patterns no single day shows on its own:
- work that continues across days, even if it looks different each day
- the same small thing done on several days, however brief
- the same order of steps repeated across days or matters
- the same time of day or day of week

Start each with "**Pattern:**" and give:
- **Pattern:** what keeps happening, in one line.
- **Days:** the days it shows up, as day and month.
- **Evidence:** 3–5 block ids, from different days.
- **What they seem to be doing:** one line.

Rules:
- Only what the log shows; say what you assumed.
- Write the text to the person as "you" ("You built a cost tracker",
  "waiting for your approval"), never "they", "the user" or their name.
  Keep the field names (**What they did:** and the rest) exactly as above.
- Word open questions as they typed or searched them, where the log shows it.
- If what they were looking for changed over the week (wider, narrower,
  somewhere else), name the goal by where it ended up and say how it changed.
- One goal per matter: same other person and stakes is one goal, across
  all days.
- Personal goals count. Leave out idle browsing, leisure with nothing
  being worked towards, and test or sample data. Leave out a goal under
  about 15 minutes in total unless money or a deadline is at stake, or it
  comes back on two or more days. Several items of one kind handled one
  by one (claims, tickets, orders, applications) are a recurring goal,
  however short the sitting and even on one day.
- Test or sample data is only what the log itself marks as such: "test",
  "sample" or "demo" in a name, subject or account, or made-up records
  inside a tool the person is building or trying out. Work done in their
  own apps (their mail, their notes, their tables) is real, even when on
  the same day they also build or test a tool around it. When unsure,
  keep it as a goal and say what you assumed.
- Plain words, no introduction or summary.

PART 3. LEFT OUT
Last, under the heading "PART 3. LEFT OUT", list every piece of work you
left out as test or sample data, one line each, exactly:
- **Left out:** <what it was, under 12 words> | <day and times, e.g. 14 Dec 13:31–13:42> | <the sign in the log that it is a test>
Nothing left out that way: write "- **Left out:** none".
"""

REAL_NOTE = """
THE PERSON SAYS THIS IS REAL WORK, NOT A TEST (count it as such; never
leave it out as test or sample data):
"""

SET_PROMPT = """Below are lists of goals and patterns, one list per week, each made from
that week's log alone. The weeks are in order. Each goal has a tag like
[W1 #3] and each pattern a tag like [W1 P2]. Use the patterns as evidence
like any goal; they may show work no goal has. The same matter may appear
in both weeks: join it.
Work out the set of agents worth building for this person, and show
that every goal is accounted for.

An agent runs again and again without being asked (on an event, a time,
or a step the person always takes) and hands something back for them to
check or approve. One-off research or tasks are not agents. But a goal
done once can set up something that repeats after the log ends (an item
to open or do each day, sessions each week, payments each month, a run
of dates): suggest the agent for what repeats next, not for what was
done.

AGENTS
One agent per job. Merge suggestions that start from the same kind of
thing (a company spotted, a bill arriving) and read the same sources:
one agent can hand back more than one thing, as its options. Keep them
apart when they start from different things (a prompt changed, the
recording stopping, a bill due), even in the same area; never merge
just because the topic is the same.

Name each agent by its job, not by one matter, so it would take a similar
matter next month unchanged. The goals it serves now are its current
matters. Give a single matter its own agent only when it needs history
no general agent would have (a long dispute, a big deal), and say why.

For each agent:
- name: its job, in under 6 words (a case tracker: the case type, see
  CASES).
- kind: "general" (any matter) or "specific" (one matter); for specific,
  why_specific: the history it needs, in one line.
- topic: the area of life or work it belongs to, in 1–3 words (e.g.
  Money & bills). Reuse the same topic for agents in the same area.
- keywords: 2–4 short words or names a person would scan for.
- apps: 1–4 apps or websites it would work in, from the goals' Apps
  lines, as their plain names (Outlook, Slack, Chrome, LinkedIn).
- options: 2–4 things it could do, in the order it would take them on:
  first what everything else needs, then each that does more (a wider
  scope, more steps, or acting for them after their yes).
  "do": a verb first, under 8 words; no "I could", no "also", no
  examples or figures. "when": when it runs, in 1–3 lower-case words
  except names (e.g. "on new invoice", "after your yes"). Base every
  option on what they did.
- covers: the goals and patterns it serves, each with the open
  questions it answers as worded ("asked"), or the evidence if there is
  no question.
- stops: for a specific agent, what ends its matter, without "when"
  (e.g. "the agreement is signed"); else "".

CASES
Some work is a case: one item (a customer problem, a dispute, a
property purchase, a candidate, a claim) that stays open across days,
gets touched many times, and waits on other people, with things owed
by someone by a date. Cases of one type differ (a refund is not a bug
report), so no agent can claim to handle them all. Split case work in
two:
- One tracker per case type (shape "case"): it only keeps cases
  moving, never solves one. It tracks who owes what by when, chases
  others, reminds you of what you promised, closes stale cases, and
  does the routines across all cases (a morning list, end-of-day notes,
  a weekly review). Its options are only that bookkeeping. Name it by
  what it holds, not by its job: the case type, as the person would
  title a page of them ("Customer cases", "Disputes"), never "Keep ...
  moving" or "Check in on ...". Its summary says the job.
- Work that solves one kind of case (a refund, a reset, a plan change,
  replying to a demand) is its own agent (shape "job"), as usual, with
  "case_type" set to the tracker's case type and "case_kind" to the
  kind it handles, in 1-4 words ("Refunds and credits"). This holds for
  any work that comes in and closes the way the type's cases do (a
  ticket, a thread, a file), even when it is done in one sitting and
  waits on no one: a quick kind is still a kind of that case.
A case belongs to the type it started as. When handling it starts a
second thread with someone else (a claim to the courier for a
customer's damaged parcel, a supplier asked to replace a part under a
customer's claim), that thread is a step of the same case, not a case
of another type, unless the person keeps it on a list of its own
apart from the case it came from.
Kinds share their type's list and end: a kind is a different way of
handling the same cases. Cases that start apart (not from a case of
this type), are kept in a list or table of their own and end
differently (a supplier's credit note, not a reply to a customer) are
another case type with a tracker of their own, never a kind of this
one, even on the same desk and with the same products.
A single case counts when it runs over several days and waits on others
(a long dispute, a sale in progress): it gets a tracker, kind
"specific", rather than being called a one-off.
How cases arrive decides what the tracker is ("case.flow"):
- "stream": new cases keep arriving, about one a week or more (a
  support queue, a pipeline of candidates). The tracker files each new
  case as it comes in and keeps them all moving. Every other thing it
  does reads that list, so its first
  option is always keeping it: "Keep a list of every open case", when
  "as news comes in" (who owes what by when, what you promised, filed
  from every source the cases arrive in). The options after it are
  what it does with that list (the morning list, the chases, the
  end-of-day notes, closing stale cases).
- "handful": a few long cases and new ones are rare (a dispute or two, a
  sale). There is little to file; the work is getting these to the end
  without a date slipping. The tracker is a check-in: once a week it
  rereads each open case where it lives, says what moved, what is due
  and who to chase, and drafts the chases. Its options are that weekly
  check-in
  first, then each that does more, never filing each message.
For the tracker give "case":
- type: the kind of case, plural, in 1-3 words ("Customer cases",
  "Disputes", "Property sales").
- key: what tells one case from another ("the ticket number").
- items: 2-5 kinds of open item a case collects, each "<who owes it>:
  <what>" ("engineering: a fix date").
- stages: the stages in order, only if these cases go through the same
  ones in a line; else [].
- ends: what closes a case, without "when".
- cases: how many cases of this type the lists show in all, a number.
- new_per_week: how many new cases of this type started in a week, on
  average over the weeks shown, a number (0.5 is one every two weeks).
  A case is new only when the lists show it starting (a first demand, a
  ticket opened, an offer made). One already under way when the lists
  begin is not new, however late it first appears.
- flow: "stream" or "handful", as above.
- open: how many are still open at the end, a number (0 if unknown).
- kinds: the kinds of case seen, by how each is handled, most first,
  each {"name": "<1-4 words>", "cases": <how many>}; the kinds with
  their own agent use that agent's case_kind as name. Cases the person
  handles with different steps, rules or people are different kinds,
  even when they arrive in the same inbox and go in the same table: a
  fault checked against a warranty, damage in delivery replaced at once
  and claimed from the courier, and a missing part posted from stock
  are three kinds, not one "claims" kind. Cases handled the same way
  with a different outcome (repaired, replaced, declined) are one kind.
  A state any case can be in (stale, pending, escalated, reopened) is
  not a kind: the tracker handles it. Each case counts in one kind.
- list: the cases seen, open first, at most 12, each {"key": "<the
  key's value, e.g. a customer and ticket>", "what": "<under 8 words>",
  "kind": "<one of kinds>", "status": "open | closed", "waiting_on":
  "<who the case waits on at the end, e.g. engineering, you>", "owed":
  "<what they owe, under 6 words>", "since": "<the day it came up, as
  YYYY-MM-DD, or empty>"}. Only cases the lists show; never invent one.
List in "absorbs" every earlier idea the tracker takes in, exactly as
named; they get no agent of their own. Keep earlier ideas that solve
one kind of case as they are, with case_type and case_kind added.

WHAT ALREADY EXISTS
After the weekly lists comes what already exists: earlier agent ideas,
workflows already built (with how often and when they last ran), and
automations seen running outside them. For each agent give a status:
- "same": it does the job of an earlier idea. Use that idea's name,
  exactly as listed, as "name" and as "same_as", even if you would word
  it differently. Two earlier ideas doing the same job: keep one.
- "improves": the work is around something already built or running:
  steps done by hand before or after it, fixing or redoing what it made,
  rerunning or changing it, or doing its work by hand while it has
  stopped running. A workflow's listing also says how you answered its
  check-ins: a "no", or a reason given with an answer, is the strongest
  sign of what it gets wrong; many check-ins of one kind all answered
  yes mean it could ask less. Either is an improvement to it. So is
  each "Stepped in" line of a goal (the person corrected or took over
  what it did), unless what it already says or has had changed covers it. Set "improves" to its name exactly as listed,
  "already" to what it already does, in one line, from its listing, and
  "missing" to what it should do that it doesn't, in one line. Its
  options are only the changes to it, the simplest first: never something
  it already does. Its summary says the change itself, the biggest first,
  in words the person would use ("Adds wrong-item claims; replaces
  anything under £50"), never a vague "catches mistakes" and never the
  whole job. Give "changes": each change, the biggest first, at most 6,
  each {"touches": "<what it changes: 'the tracker' for a tracker's own
  work (filing, chasing, the morning list), or the kind of case's name
  exactly as the workflow lists it, or the new kind's name>", "adds":
  <true only for a kind of case it doesn't handle yet>, "what": "<the
  change, under 12 words>", "seen": "<what the person did by hand that
  shows it, with the day and time, under 18 words: 'Said no to a repair
  of a £39 torch and replaced it, 15 Dec 09:21'>"}. Only changes the
  lists show the person making by hand; each "seen" from the lists.
- "new": nothing listed covers the job.
Whatever the status, when the agent is also an earlier idea, set
"same_as" and "name" to that idea's name exactly.
A workflow that already does the whole job, with nothing missing, gets
no agent: in coverage give why "already built: <its name>". Never when
the lists show the person doing part of its job by hand after it was
built (after its "Built" time) in a way its rules and changes made don't
already say: a step it got wrong, redid or took over. That is "improves".

STAKES
For each agent, its value beyond the time it saves, from the Stakes
lines of the goals it covers:
- kind: "money", "risk" (a dispute, a deadline, a penalty), "follow-
  through" (dropped or forgotten otherwise), "decisions" (catches a weak
  plan before it costs) or "time" (nothing more at stake).
- level: high, medium or low. why: under 10 words; a sum or a date only
  if the lists give one.
- summary: one plain sentence, under 16 words, saying what it does for
  the person.

OUTSIDE AUTOMATIONS
List any automation the weekly lists show running or being worked on
that is not in what already exists: a scheduled task, a script, a saved
Claude project or prompt reused, a Zap, an email rule, or a Delegate
workflow that is no longer among those built (say it was removed).
Name, what it does, and the evidence (tags). Delegate's own parts (the
finder, the board, the recorder, the deep dive) are not automations.
An agent doing the job of one listed here improves it: give its name
as "improves" exactly as you list it. None: an empty list.

Order by how much time or money it would save, most first.

COVERAGE
Every goal from both weeks, merged where it is the same matter, one entry
each: the goal, its tags, and either the agent that covers it or why
none does: own judgement, one-off, done, or nothing being worked towards.
Every tag, goal and pattern, must appear in coverage exactly once.

Rules:
- A question whose answer changes over time stays open, even if it was
  answered once.
- Health, and family members' money or legal matters: no agent. In
  coverage give each as goal "Left out: personal", why "personal", with
  its tags, without saying what it is.
- Partners, friends and gifts: an agent is fine, named by its job; never
  name the person in the agent or the goal ("a gift for your partner").
  With no agent, give it as "Left out: personal" too.
- Plain words.

Reply with ONLY JSON:
{"agents": [{"name": "", "status": "same | improves | new", "same_as": "", "improves": "", "already": "", "missing": "",
  "changes": [{"touches": "", "adds": false, "what": "", "seen": ""}],
  "kind": "general | specific", "why_specific": "", "topic": "", "keywords": [], "apps": [],
  "options": [{"do": "", "when": ""}], "covers": [{"tags": ["W1 #3"], "asked": [""], "evidence": ""}], "stops": "",
  "stakes": {"kind": "", "level": "", "why": ""}, "summary": "",
  "shape": "case | job", "absorbs": [""], "case_type": "", "case_kind": "",
  "case": {"type": "", "key": "", "items": [""], "stages": [""], "ends": "", "cases": 0, "new_per_week": 0, "flow": "stream | handful", "open": 0, "kinds": [{"name": "", "cases": 0}],
    "list": [{"key": "", "what": "", "kind": "", "status": "open | closed", "waiting_on": "", "owed": "", "since": ""}]}}],
 "coverage": [{"goal": "", "tags": ["W1 #3", "W2 P1"], "agent": "the agent's name, or empty", "why": "why no agent, or empty"}],
 "outside": [{"name": "", "what": "", "evidence": ["W1 #3"]}]}
"""

MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
TAG = re.compile(r"W\d+ (?:#\d+|P\d+)")


def _line(b, threads):
    # Both of the block's descriptions go in whole: what the person did, and what it was about (what the pages, emails
    # and videos said, and what was heard). About 300k tokens a week, about $1 a run.
    when = f"{b.get('start', '')}–{b['end']}" if b.get("end") else b.get("start", "")
    about = (b.get("content_description") or "").strip()
    s = (f"[b{b['first']}] {b['_day']} {when} · {(b.get('explainer') or '').strip()}"
         + (f" · about: {about}" if about else "") + f" · in: {(b.get('where') or '-')[:80]}")
    if b.get("thread") in threads:
        s += f" · thread: {b['thread']}" + (f" · now: {b['thread_now'][:160]}" if b.get("thread_now") else "")
    return s


def weeks():
    """-> [(days, blocks oldest first)] for the last DAYS recorded days, cut into weeks of WEEK days."""
    by_day = {str(d): [dict(b, _day=str(d)) for b in review.read_blocks(d) if b.get("first")] for d in M.all_days()}
    days = sorted(d for d, bs in by_day.items() if bs)[-DAYS:]
    cut = [days[i:i + WEEK] for i in range(0, len(days), WEEK)]
    if len(cut) > 1 and len(cut[-1]) < 3:                  # a stub of a week joins the one before
        cut[-2] += cut.pop()
    return [(ds, sorted((b for d in ds for b in by_day[d]), key=lambda b: (b["_day"], b.get("start", "")))) for ds in cut]


def parse_days(txt, known):
    """"26, 27 Nov, 1–3 Dec" -> the recorded days (ISO) it names. Day-and-month only: the year comes from known days."""
    by_dm = {(int(d[8:10]), int(d[5:7])): d for d in known}
    out = set(re.findall(r"\d{4}-\d{2}-\d{2}", txt)) & set(known)
    mon = "|".join(MONTHS)
    for seq, m in re.findall(r"((?:\d{1,2}(?:\s*[–-]\s*\d{1,2})?\s*(?:,|and|&)\s*)*\d{1,2}(?:\s*[–-]\s*\d{1,2})?)\s+(" + mon + r")[a-z]*\b",
                             txt, flags=re.I):
        for part in re.split(r"\s*(?:,|and|&)\s*", seq):
            r = re.match(r"(\d{1,2})(?:\s*[–-]\s*(\d{1,2}))?", part.strip())
            if r:
                for d in range(int(r.group(1)), int(r.group(2) or r.group(1)) + 1):
                    if (d, MONTHS[m.lower()[:3]]) in by_dm:
                        out.add(by_dm[(d, MONTHS[m.lower()[:3]])])
    return out


def tag_week(i, text, known):
    """Numbers the week's goals [Wi #n] and patterns [Wi Pn] in its text. -> (tagged text, {tag: days})."""
    tag_days, n = {}, [0]

    def goal(m):
        return f"## [W{i} #{m.group(1)}] "
    text = re.sub(r"^#{2,3} (\d+)\.? ?", goal, text, flags=re.M)

    def pat(m):
        n[0] += 1
        return f"{m.group(1)}[W{i} P{n[0]}] **Pattern:**"
    text = re.sub(r"^(\s*(?:[-*]|\d+\.|#+)?\s*)\*\*Pattern:\*\*", pat, text, flags=re.M)
    pieces = re.split(r"\[(W\d+ (?:#\d+|P\d+))\]", text)
    for k in range(1, len(pieces), 2):
        line = re.search(r"\*\*Days:\*\*\s*(.*)", pieces[k + 1][:1500])
        tag_days[pieces[k]] = parse_days(line.group(1), known) if line else set()
    return text, tag_days


def other_patterns(parts, tag_days, agents, no_agent):
    """The patterns no agent uses, with their text, days and the no-agent goal they sit with:
    [{tag, pattern, doing, days, goal}]."""
    used = {t for a in agents for c in a.get("covers") or [] for t in _tags(c.get("tags"))}
    goal_of = {t: r["goal"] for r in no_agent for t in r["tags"]}
    out = []
    for m in re.finditer(r"\[(W\d+ P\d+)\] \*\*Pattern:\*\*\s*(.*?)(?=\n\s*\[W\d+ P\d+\]|\n#|\Z)", "\n".join(parts), re.S):
        if m.group(1) in used:
            continue
        body = m.group(2)
        doing = re.search(r"\*\*What they seem to be doing:\*\*\s*(.*)", body)
        out.append({"tag": m.group(1), "pattern": body.split("\n")[0].strip(),
                    "doing": doing.group(1).strip() if doing else "", "days": sorted(tag_days.get(m.group(1), set())),
                    "goal": goal_of.get(m.group(1), "")})
    return out


def real_marks():
    """What the person marked real after the finder left it out as a test (the Agents page's It's real)."""
    try:
        return [x for x in json.loads(REAL_JSON.read_text()) if x.get("what")]
    except (OSError, ValueError, AttributeError):
        return []


def real_note():
    xs = real_marks()
    return REAL_NOTE + "\n".join(f"- {x['what']}" + (f" ({x['when']})" if x.get("when") else "") for x in xs) + "\n" if xs else ""


def left_out(parts):
    """Each week's PART 3: what it left out as test or sample data -> [{"what", "when", "why", "real"}], "real" once the
    person marked it so (it is counted from the next run)."""
    real = {x["what"].strip().lower() for x in real_marks()}
    out = []
    for m in re.finditer(r"\*\*Left out:\*\*\s*(.+)", "\n".join(parts)):
        f = [x.strip() for x in m.group(1).split("|")]
        if not f[0] or f[0].lower().rstrip(".") == "none":
            continue
        out.append({"what": f[0], "when": f[1] if len(f) > 1 else "", "why": f[2] if len(f) > 2 else "",
                    "real": f[0].lower() in real})
    return out


def _tags(xs):
    return [m.group(0) for x in xs or [] for m in [TAG.search(str(x))] if m]


def run(model=MODEL, log=lambda *a: print(*a, flush=True)):
    ws = weeks()
    if not ws or not ws[0][1]:
        raise SystemExit("no blocks yet")
    known = [d for ds, _ in ws for d in ds]
    log(f"agent ideas from {sum(len(b) for _, b in ws)} blocks over {len(known)} day(s) ({known[0]} to {known[-1]}),"
        f" {len(ws)} week(s) · model {model}")
    t0, cost = time.time(), 0.0

    def one(w):
        ds, bl = w
        body = f"DAYS COVERED: {len(ds)} ({ds[0]} to {ds[-1]})\n\nBLOCKS:\n" + "\n".join(_line(b, {}) for b in bl)
        text, _, _, c = claude(model, SYSTEM, WEEK_PROMPT + real_note() + "\nACTIVITY LOG (attached):\n\n" + body, effort="high")
        return text, c
    with ThreadPoolExecutor(len(ws)) as ex:
        res = list(ex.map(one, ws))
    parts, tag_days = [], {}
    for i, ((ds, _), (text, c)) in enumerate(zip(ws, res), 1):
        cost += c
        txt, td = tag_week(i, text, known)
        tag_days.update(td)
        parts.append(f"=== WEEK {i}: {ds[0]} to {ds[-1]} ===\n\n{txt}")
        log(f"  week {i}: {sum('#' in t for t in td)} goals, {sum('P' in t for t in td)} patterns · ${c:.2f}")
    WEEKS_TXT.write_text(json.dumps({"known": known, "parts": parts, "tag_days": {t: sorted(d) for t, d in tag_days.items()},
                                     "cost": cost}, ensure_ascii=False))
    return build(model, known, parts, tag_days, cost, t0, log)


def build(model, known, parts, tag_days, cost, t0, log):
    """The set step over the weekly lists, then what code counts. Run on its own: --set (the weekly lists kept from the last run)."""
    kn = known_list()
    log(f"  known: {len(kn['ideas'])} earlier ideas ({sum(i['deep'] for i in kn['ideas'])} with a deep dive),"
        f" {len(kn['workflows'])} workflows, {len(kn['outside'])} outside automations")
    text, _, _, c = claude(model, SYSTEM, SET_PROMPT + "\n\nWEEKLY GOALS AND PATTERNS:\n\n" + "\n\n".join(parts)
                           + "\n\nWHAT ALREADY EXISTS:\n\n" + known_text(kn), effort="high")
    cost += c
    out = reply_json(text)
    log(f"  the set: ${c:.2f}")

    days_of = lambda ts: sorted(set().union(*[tag_days.get(t, set()) for t in ts])) if ts else []
    cov = out.get("coverage") or []
    seen = [t for r in cov for t in _tags(r.get("tags"))]
    missing = [t for t in tag_days if t not in seen]
    agents = []
    for a in out.get("agents") or []:
        if not a.get("name"):
            continue
        ts = [t for c in a.get("covers") or [] for t in _tags(c.get("tags"))]
        goals = [r.get("goal") for r in cov if (r.get("agent") or "").strip().lower() == a["name"].strip().lower()]
        a["goals"] = [g for g in dict.fromkeys(goals) if g]
        a["days"] = days_of(ts + [t for r in cov if r.get("goal") in a["goals"] for t in _tags(r.get("tags"))])
        a["n_days"] = len(a["days"])
        a["kind"] = "specific" if str(a.get("kind", "")).lower().startswith("spec") else "general"
        agents.append(a)
    for r_ in cov:   # coverage names an agent as the set wrote it; same_as may have changed its name below
        r_["_agent"] = (r_.get("agent") or "").strip().lower()
    kn_now = dict(kn, outside=kn["outside"] + [{"name": o.get("name", ""), "what": o.get("what", "")}
                                             for o in out.get("outside") or [] if o.get("name")])
    renamed = settle(agents, kn_now)
    for r_ in cov:
        r_["agent"] = renamed.get(r_.pop("_agent"), r_.get("agent"))
    cost += assign(agents, model, log)
    ct, c_ = case_topics(agents, model, log)
    cost += c_
    carry(agents, kn, log)
    outside(out.get("outside") or [], known[-1])
    names = {a["name"].strip().lower() for a in agents}
    no_agent = [{"goal": r.get("goal", ""), "tags": _tags(r.get("tags")), "why": r.get("why", ""),
                 "days": days_of(_tags(r.get("tags")))}
                for r in cov if (r.get("agent") or "").strip().lower() not in names]
    OUT_JSON.write_text(json.dumps({"found": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "model": model,
                                    "days": [known[0], known[-1]], "n_days": len(known), "cost": round(cost, 4),
                                    "missing": missing, "agents": agents, "no_agent": no_agent,
                                    "other_patterns": other_patterns(parts, tag_days, agents, no_agent),
                                    "left_out": left_out(parts),
                                    "outside": out.get("outside") or [], "case_topics": ct,
                                    "known": {k: len(v) for k, v in kn.items()}},
                                   indent=1, ensure_ascii=False))
    counts = ", ".join(f"{sum(x.get('status') == k for x in agents)} {k}" for k in ("new", "same", "improves"))
    log(f"done · {len(agents)} agents ({counts},"
        f" {sum(bool(a.get('carried')) for a in agents)} carried) · {len(no_agent)} goals with no agent · {len(missing)} tags left out"
        f" · ${cost:.2f} · {time.time() - t0:.0f}s")
    return agents


def load():
    try:
        return json.loads(OUT_JSON.read_text())
    except (OSError, ValueError):
        return {}


ASSIGN_PROMPT = """Below are agents worth building, and the topics a person's work was sorted into over
two weeks (each with a few things they did in it and the time it took).

For each topic, say which one agent would do or take over that work, if any. Most topics
belong to no agent: leave them out. Pick an agent only when the topic's work is the very
thing that agent does, not just near it.

Reply with JSON only: {"<topic id>": "<agent name, exactly as written>", ...}
"""

SAVE_PROMPT = """Below is one agent worth building, and a timeline of the work it would help with, day by
day: each block of recorded work with its time, app and what the person did, and between
blocks, the gap and what happened in it.

Estimate, for each day, the person's time this agent would save if it did the whole job.
When it changes something that already runs, the job is only the change: leave out work
that thing already does for them.

- Leave out blocks that aren't this agent's job, even if they look near it.
- Hands-on time counts: typing, searching, reading, copying, checking, going back and forth.
- Waiting on an AI or a tool counts only while the person stays on it between turns (short
  gaps with nothing else recorded). A prompt typed and then a long gap, or a gap spent in
  other apps, is not their time: leave it out.
- Leave out what they would still do with the agent: deciding, talking to people,
  approving, reading what it made. Be cautious.

Reply with JSON only:
{"days": {"<YYYY-MM-DD>": {"hands": <min hands-on on this job>, "wait": <min waiting at the
screen>, "saved": <min the agent would save>}, ...},
 "why": "<what it would take over, under 12 words>"}
Leave out days with none of this job.
"""


CHANGES_PROMPT = """
This agent changes something already built (IT CHANGES, above). Also list every fix the person
made by hand around it in the timeline: each time they said no to what it drafted, redid or
corrected what it made, did by hand something it missed or never picked up, or added a step to
its work. One entry per fix, never several fixes in one, the biggest first. The changes the
weekly lists already found are under SO FAR: keep each one that the timeline shows, with its own
moment, and add the ones they missed. Add to the JSON:
"changes": [{"touches": "<'the tracker' for its own work (finding and filing, chasing, the
morning list), or the kind of case's name exactly as under ITS KINDS, or a new kind's name>",
"adds": <true only for a kind of case not under ITS KINDS>, "what": "<the change to make,
under 12 words>", "step": "<the step it changes, its name exactly as under ITS STEPS; a new
step: 'new after <that step's name>'>", "for": "<which of its items it applies to, under 6
words, in the person's words: 'all claims', 'claims waiting on a photo', 'warranty faults'>",
"seen": [{"case": "<the case or item it happened on, as the timeline names it: 'Hannah Lowe
KO-11455'>", "did": "<what the person did, under 14 words>", "at": "<the block's day and start
time: '15 Dec 09:21'>"}]}]
Each "did" starts with the verb and names no one doing it: the page puts "You did:" before it.
A search or check made before saying yes to what it drafted (looking up the customer's earlier
claims) is a fix: what the agent should check itself. A yes followed by a fix by hand is a fix to the
step that made what was fixed, never one to the step that asked for the yes. Leave out a fix that a change under ALREADY MADE covers: it is done. Leave out work done before BUILT: that is the work it was built
from, not a fix around it. Several fixes that make one change (two wrong items, each handled by hand) are one entry whose
"seen" lists each moment; fixes that make different changes (looking up a customer's earlier
claims before saying yes, and catching a duplicate draft) are separate entries. Only fixes the
timeline shows; never invent one. Then "summary": one plain sentence, under 18 words, naming
the changes in your list, the biggest first, in the person's words ("Adds wrong-item claims,
replaces under £50, forwards pole faults to Fellpole, and picks up any claim email").
"""


CASE_TOPICS_PROMPT = """Below are the kinds of case work a person does (each a case type, with
the kinds of case seen, the cases themselves, and the agents for some
kinds), and the topics their work time was sorted into.
For each topic that is case work of one of these types, say which:
- type: the case type, as listed.
- kind: the kind of case it is, as listed; or "across" when it is work
  over many cases at once (going through the queue, notes, reviews,
  handover, planning).
- case: the case's key, as listed, when the topic is one case; else "".
Leave out topics that are not case work of these types.

Reply with JSON only: {"<topic id>": {"type": "", "kind": "", "case": ""}}
"""


def case_topics(agents, model=MODEL, log=lambda *a: print(*a, flush=True)):
    """Each topic that is case work: its case type, kind (or "across") and case, so the page can split a case area's
    time by kind of case. -> ({topic id: {type, kind, case}}, cost)."""
    tr = [a for a in agents if a.get("shape") == "case" and (a.get("case") or {}).get("type")]
    tp = M.DATA_DIR / "topics.json"
    if not tr or not tp.exists():
        return {}, 0.0
    topics = (json.loads(tp.read_text()).get("topics") or {})
    ts = "\n".join(f"- {k}: {v.get('name', '')} ({v.get('area', '')}): {v.get('about', '')}" for k, v in topics.items())
    cs = []
    for a in tr:
        c = a["case"]
        spec = {x.get("case_kind", ""): x["name"] for x in agents if x.get("case_type") == c["type"] and x.get("case_kind")}
        cs.append(f"## {c['type']}\nkinds: " + "; ".join(f"{k.get('name', '')}" + (f" (agent: {spec[k.get('name')]})" if k.get("name") in spec else "")
                                                       for k in c.get("kinds") or [])
                  + "\ncases: " + "; ".join(f"{x.get('key', '')} ({x.get('kind', '')}): {x.get('what', '')}" for x in c.get("list") or []))
    text, _, _, cost = claude(model, SYSTEM, CASE_TOPICS_PROMPT + "\nCASE TYPES:\n" + "\n\n".join(cs) + "\n\nTOPICS:\n" + ts, effort="low")
    got = reply_json(text) or {}
    out = {k: {"type": str(v.get("type", "")), "kind": str(v.get("kind", "")), "case": str(v.get("case", ""))}
           for k, v in (got.items() if isinstance(got, dict) else []) if k in topics and isinstance(v, dict) and v.get("type")}
    log(f"  the cases' time: {len(out)} of {len(topics)} topics are case work · ${cost:.2f}")
    tracker_topics(agents, out)
    return out, cost


def tracker_topics(agents, ct):
    """A case tracker's own topics: the time step matches topics to the agents that solve each kind, so a tracker is
    often left with none, and its deep dive then has no blocks to draw its examples from. Give it the topics the
    cases' time put under its case type, and those of the agents that solve its kinds (case_type: its type)."""
    low = lambda x: str(x or "").strip().lower()
    for a in agents:
        typ = low((a.get("case") or {}).get("type"))
        if a.get("shape") == "case" and typ:
            mine = [t for t, v in ct.items() if low(v.get("type")) == typ]
            mine += [t for x in agents if x is not a and low(x.get("case_type")) == typ for t in x.get("topics") or []]
            a["topics"] = list(dict.fromkeys((a.get("topics") or []) + mine))


def recases(model=MODEL):
    """The cases' time alone, over the last run's agents."""
    d = json.loads(OUT_JSON.read_text())
    d["case_topics"], c = case_topics(d["agents"], model)
    d["cost"] = round(d.get("cost", 0) + c, 4)
    OUT_JSON.write_text(json.dumps(d, indent=1, ensure_ascii=False))


def _hm(t):
    try:
        h, m = str(t).split(":")[:2]
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def _mins(b):
    s, e = _hm(b.get("start")), _hm(b.get("end"))
    return max(1, e - s) if s is not None and e is not None else 1


def _timeline(mine, by_day):
    """The agent's blocks day by day, each gap between them with what filled it."""
    out = []
    for d in sorted({b["_day"] for b in mine}):
        ids = {id(b) for b in mine}
        day = by_day[d]
        out.append(f"\n## {d}")
        prev, between = None, []
        for b in day:
            if id(b) not in ids:
                if prev is not None:
                    between.append(b)
                continue
            if prev is not None:
                gap = (_hm(b.get("start")) or 0) - (_hm(prev.get("end")) or 0)
                if between:
                    apps = list(dict.fromkeys((x.get("where") or "?").split(" (")[0] for x in between))[:3]
                    out.append(f"   … {max(0, gap)} min: {len(between)} other block(s) in {', '.join(apps)}")
                elif gap > 1:
                    out.append(f"   … {gap} min: nothing recorded")
            out.append(f"{b.get('start')}–{b.get('end')} ({_mins(b)}m) · {(b.get('where') or '-')[:40]} · "
                       f"{(b.get('explainer') or b.get('title') or '')[:180]}")
            prev, between = b, []
    return "\n".join(out)


def assign(agents, model=MODEL, log=lambda *a: print(*a, flush=True)):
    """Each agent's time saved per day, in two steps. One call matches the work's topics to the agents; then one call
    per agent (in parallel) reads its blocks as a timeline, gaps included, and estimates per day the hands-on time,
    the time waiting at the screen, and what the agent would save. Sets a["minutes"] (the matched blocks' time),
    a["hands"], a["wait"], a["saved"] (each {date: min}) and a["save_why"]. -> the calls' cost."""
    bl = [b for _, x in weeks() for b in x]
    by, by_day = {}, {}
    for b in bl:
        by_day.setdefault(b["_day"], []).append(b)
        if b.get("topic"):
            by.setdefault(b["topic"], []).append(b)
    lines = []
    for t, bs in sorted(by.items(), key=lambda kv: -sum(map(_mins, kv[1]))):
        seen = list(dict.fromkeys((b.get("title") or b.get("explainer") or "")[:70] for b in bs))[:4]
        lines.append(f"- {t} ({sum(map(_mins, bs))} min): " + "; ".join(seen))
    ags = "\n".join(f"- {a['name']}: {a.get('topic', '')}; {', '.join(a.get('keywords') or [])}; "
                    + "; ".join(o.get("do", "") for o in a.get("options") or []) for a in agents)
    text, _, _, cost = claude(model, SYSTEM, ASSIGN_PROMPT + "\nAGENTS:\n" + ags + "\n\nTOPICS:\n" + "\n".join(lines), effort="low")
    pick = reply_json(text) or {}
    pick = pick.get("topics", pick) if isinstance(pick, dict) else {}
    log(f"  the time: {len(pick)} of {len(by)} topics matched to an agent · ${cost:.2f}")
    names = {a["name"].strip().lower(): a for a in agents}
    mine = {id(a): [] for a in agents}
    for a in agents:
        a["topics"], a["minutes"], a["hands"], a["wait"], a["saved"], a["save_why"] = [], {}, {}, {}, {}, ""
        a.pop("save_pct", None)
    for t, n in pick.items():
        a = names.get(str(n).strip().lower())
        if a:
            a["topics"].append(t)
            for b in by.get(t, []):
                mine[id(a)].append(b)
                a["minutes"][b["_day"]] = a["minutes"].get(b["_day"], 0) + _mins(b)

    kinds_of, made_of, built_of, steps_of = {}, {}, {}, {}
    if any(a.get("status") == "improves" for a in agents):
        kw = [w for w in known_list().get("workflows") or [] if w.get("skill")]
        kinds_of, made_of = {w["skill"]: w.get("case_kinds") or [] for w in kw}, {w["skill"]: w.get("made") or [] for w in kw}
        built_of = {w["skill"]: w.get("built") or "" for w in kw}
        steps_of = {w["skill"]: w.get("starts") or [] for w in kw}

    def one(a):
        if not mine[id(a)]:
            return 0.0
        brief = (f"AGENT: {a['name']}\nWHAT IT WOULD DO: " + "; ".join(o.get("do", "") for o in a.get("options") or [])
                 + f"\nABOUT: {a.get('topic', '')}; {', '.join(a.get('keywords') or [])}"
                 + (f"\nIT CHANGES: {a['target']['name']}, which already does: {a.get('already', '')}" if a.get("status") == "improves" and a.get("target") else "")
                 + "\n\nTIMELINE:" + _timeline(mine[id(a)], by_day))
        imp = a.get("status") == "improves" and (a.get("target") or {}).get("kind") == "workflow"
        if imp:
            w = kinds_of.get(a["target"]["name"]) or []
            st = steps_of.get(a["target"]["name"]) or []
            brief += ("\n\nITS STEPS:" + "".join(f"\n- {x.get('name') or 'Each item'} ({x.get('when', '')}): " + "; ".join(x.get("steps") or []) for x in st) if st else "")
            brief += (f"\n\nITS KINDS: {', '.join(w) or 'none'}" + (f"\nBUILT: {built_of[a['target']['name']]}" if built_of.get(a["target"]["name"]) else "") + (f"\nALREADY MADE:{made_text(made_of.get(a['target']['name']))}" if made_of.get(a["target"]["name"]) else "") + "\nSO FAR:\n"
                      + "\n".join(f"- {c.get('touches', '')}: {c.get('what', '')} ({'; '.join(x.get('did', '') + ', ' + x.get('at', '') for x in c.get('seen') or [])})" for c in a.get("changes") or []))
        text, _, _, c = claude(model, SYSTEM, SAVE_PROMPT + (CHANGES_PROMPT if imp else "") + "\n" + brief, effort="medium" if imp else "low")
        out = reply_json(text) or {}
        if imp and _changes(out.get("changes")):
            a["changes"] = after_built(_changes(out.get("changes")), built_of.get(a["target"]["name"]) or "")
            if str(out.get("summary", "")).strip():
                a["summary"] = str(out["summary"]).strip()
        for d, v in (out.get("days") or {}).items():
            if d in a["minutes"] and isinstance(v, dict):
                h, w = max(0, int(v.get("hands") or 0)), max(0, int(v.get("wait") or 0))
                a["hands"][d], a["wait"][d] = h, w
                a["saved"][d] = max(0, min(int(v.get("saved") or 0), h + w))
        a["save_why"] = out.get("why", "")
        return c
    with ThreadPoolExecutor(8) as ex:
        costs = list(ex.map(one, agents))
    cost += sum(costs)
    log(f"  the time saved: {sum(1 for a in agents if a['saved'])} agents · ${sum(costs):.2f}")
    return cost


STAKE_KINDS = ("money", "risk", "follow-through", "decisions", "time")


def _stakes(v):
    v = v if isinstance(v, dict) else {}
    kind, level = str(v.get("kind", "time")).lower(), str(v.get("level", "low")).lower()
    return {"kind": kind if kind in STAKE_KINDS else "time", "level": level if level in ("high", "medium", "low") else "low",
            "why": v.get("why", "")}


def known_list():
    """Step 0, the known list: {"ideas": [{name, summary, deep, built, idea}], "workflows": [{skill, about, runs,
    last_run, schedule, changed, project}], "outside": [{name, what, first, last}]}."""
    ideas = {}
    for f in sorted(IDEAS_DIR.glob("*/agent.json")) if IDEAS_DIR.is_dir() else []:
        try:
            a = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        idea = a.get("idea") if isinstance(a.get("idea"), dict) else {}
        n = a.get("name") or idea.get("name")
        if n:
            ideas[n.lower()] = {"name": n, "summary": idea.get("summary", ""), "deep": (f.parent / "deep_dive.json").exists(),
                                "built": (f.parent / "build.json").exists(), "idea": idea, "slug": f.parent.name}
    for x in (load().get("agents") or []) if OUT_JSON.exists() else []:   # the ideas on the page now
        old = ideas.get((x.get("name") or "").lower())
        if old and x.get("improves") and not old["idea"].get("improves"):   # its folder predates the link: keep it
            old["idea"] = dict(old["idea"], **{k: x.get(k, "") for k in ("improves", "already", "missing")})
        if x.get("name") and x["name"].lower() not in ideas:
            ideas[x["name"].lower()] = {"name": x["name"], "summary": x.get("summary", ""), "deep": False, "built": False, "idea": x}
    wfs = []
    for f in sorted(KNOWN_WF.glob("*.json")) if KNOWN_WF.is_dir() else []:
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        wfs += [dict(w, project=d.get("project", "")) for w in d.get("workflows") or []]
    made = {}   # changes made from an earlier idea's update (dashboard/memory/made.py): never suggested again
    for f in sorted(IDEAS_DIR.glob("*/made.json")) if IDEAS_DIR.is_dir() else []:
        try:
            xs = json.loads(f.read_text()).get("items") or []
        except (OSError, ValueError, AttributeError):
            continue
        for x in xs:
            if isinstance(x, dict) and x.get("skill") and x.get("summary"):
                made.setdefault(x["skill"], []).append(x)
    for w in wfs:
        w["made"] = sorted((x for k in [w.get("skill")] + list(w.get("was") or []) for x in made.get(k, [])),
                           key=lambda x: str(x.get("at", "")))   # made under an earlier name (renamed on publish) is its own
    try:
        outs = json.loads(KNOWN_OUT.read_text()).get("outside") or []
    except (OSError, ValueError):
        outs = []
    looked = []   # goals and patterns the user had looked into, found not to be an agent (Look into it's result.json)
    for f in sorted(IDEAS_DIR.glob("look-*/result.json")) if IDEAS_DIR.is_dir() else []:
        try:
            r, lk = json.loads(f.read_text()), json.loads((f.parent / "look.json").read_text())
        except (OSError, ValueError):
            continue
        if r.get("verdict") in ("no", "preference"):
            looked.append({"text": lk.get("text", ""), "why": r.get("why", "")})
    built_into(list(ideas.values()), wfs)
    return {"ideas": list(ideas.values()), "workflows": wfs, "outside": outs, "looked": looked}


def _kind_words(t):
    """A kind's name as its telling words, singular: "Product fault claims" -> {"product", "fault", "claim"}."""
    return {w.rstrip("s") for w in re.findall(r"[a-z]+", str(t or "").lower()) if len(w) > 2}


def built_into(ideas, wfs):
    """A case tracker built from its idea does its kinds' work in its own steps (agent_build.case_kinds): the ideas that
    solve those kinds (shape job, case_type the tracker's) are built into that workflow, not ideas of their own. Marks
    each such idea "built_into" its workflow's skill and the workflow "kind_agents" with their names, in place."""
    by_slug = {i.get("slug"): i for i in ideas if i.get("slug")}
    for w in wfs:
        kinds = w.get("case_kinds") or []
        if not w.get("from_agent") or not kinds:
            continue
        tr = by_slug.get(w["from_agent"])
        types = {str(w.get("title", "")).strip().lower()}
        if tr:
            types |= {tr["name"].strip().lower(), str(((tr["idea"] or {}).get("case") or {}).get("type", "")).strip().lower()}
        for i in ideas:
            x = i["idea"] or {}
            if i is tr or x.get("shape") == "case" or str(x.get("case_type", "")).strip().lower() not in types - {""}:
                continue
            ck = _kind_words(x.get("case_kind"))
            if len(kinds) == 1 or any(ck & _kind_words(k) for k in kinds):   # one kind: it is that one
                i["built_into"] = w["skill"]
                w.setdefault("kind_agents", []).append(i["name"])


def checkin_text(c):
    """A workflow's check-ins in its real runs, as one more sentence of its listing: how often it asked, what the
    person answered (with their reasons), approved automatically and still waiting."""
    if not c or not (c.get("asked") or c.get("yes") or c.get("no") or c.get("auto")):
        return ""
    t = f" Asked you {c.get('asked', 0)} times: you said yes {c.get('yes', 0)}, no {c.get('no', 0)}"
    t += (f"; {c['auto']} approved automatically" if c.get("auto") else "") + (f"; {c['waiting']} still waiting" if c.get("waiting") else "") + "."
    why = [f"{x['answer']} to \"{x['step']}\" ({x['date']}): {x['why']}" for x in c.get("recent") or [] if x.get("why")]
    return t + (" Your reasons: " + "; ".join(why[-4:]) + "." if why else "")


def made_text(xs):
    """A workflow's changes already made from the person's hand work, for the known list and the time pass."""
    if not xs:
        return ""
    return (" Already changed from your hand work: " + "; ".join(f"{str(x.get('at', ''))[:10]}: {x['summary'].rstrip('.')}" for x in xs)
            + ". These are done: never suggest them again, even though the hand work that led to them is still in the lists;"
            " only what the person still does by hand after that day, and these don't cover, is an improvement.")


def known_text(kn):
    lines = ["EARLIER AGENT IDEAS"]
    lines += [f"- {i['name']}: {i['summary'] or '; '.join(o.get('do', '') for o in i['idea'].get('options') or [])}"
              + (" (worked on: has a deep dive)" if i["deep"] else "") for i in kn["ideas"] if not i.get("built_into")] or ["- none"]
    lines += ["", "WORKFLOWS ALREADY BUILT (Delegate)"]
    lines += [f"- {w['skill']}" + (f" ({w['title']})" if w.get("title") else "") + f": {w['about']} Ran {w['runs']} times" + (f", last {w['last_run']}" if w["last_run"] else "")
              + (f"; scheduled {w['schedule']}" if w["schedule"] else "") + f"; last changed {w['changed']}." + checkin_text(w.get("checkins"))
              + (f" A case tracker; its own steps solve its kinds of case: {', '.join(w['case_kinds'])}"
                 + (f" (built from the ideas {', '.join(w['kind_agents'])}: work on these kinds improves this workflow,"
                    " never a separate agent)" if w.get("kind_agents") else "") + "." if w.get("case_kinds") else "")
              + (f" Built {w['built']} from the person's work up to then: hand work before {w['built']} is what it was built to"
                 " do, never an improvement; only work by hand after it, around it, is." if w.get("built") else "")
              + made_text(w.get("made"))
              for w in kn["workflows"]] or ["- none"]
    lines += ["", "AUTOMATIONS SEEN OUTSIDE DELEGATE"]
    lines += [f"- {o['name']}: {o.get('what', '')} (seen {o.get('first', '')} to {o.get('last', '')})" for o in kn["outside"]] or ["- none"]
    if kn.get("looked"):
        lines += ["", "LOOKED INTO WITH THE USER, NOT AN AGENT (don't suggest these as agents again)"]
        lines += [f"- {x['text']}: {x['why']}" for x in kn["looked"]]
    return "\n".join(lines)


def settle(agents, kn):
    """After the set: each agent's status, an earlier idea's name kept exactly, what it improves, and whether that has
    stopped running. -> {name as the set wrote it, lower case: the name kept}."""
    ideas = {i["name"].lower(): i["name"] for i in kn["ideas"]}
    was_imp = {i["name"].lower(): (i["idea"] or {}).get("improves") for i in kn["ideas"] if (i["idea"] or {}).get("improves")}
    targets = {w["skill"].lower(): ("workflow", w) for w in kn["workflows"]}
    targets.update({o["name"].lower(): ("outside", o) for o in kn["outside"]})
    targets.update({n: ("idea", {"name": v}) for n, v in ideas.items()})
    # a built idea's workflow carries the idea's name as its title: that name means the workflow, not the idea
    targets.update({w["title"].lower(): ("workflow", w) for w in kn["workflows"] if w.get("title")})
    by_skill = {w["skill"]: w for w in kn["workflows"]}
    inside = {i["name"].lower(): by_skill[i["built_into"]] for i in kn["ideas"] if i.get("built_into") in by_skill}
    targets.update({n: ("workflow", w) for n, w in inside.items()})   # a kind's idea built into a tracker is that workflow
    last_day = max((d for a in agents for d in a.get("days") or []), default="")
    renamed = {}
    for a in agents:
        was = a["name"].strip().lower()
        st = str(a.get("status", "new")).lower()
        same = ideas.get(str(a.get("same_as", "")).strip().lower()) or ideas.get(was)
        if a.get("shape") == "case" and a.get("absorbs") and str(a.get("same_as", "")).strip().lower() in {x.strip().lower() for x in a["absorbs"]}:
            same = ideas.get(was)   # a case agent named for its case type keeps that name; the ideas it took in go
        if a.get("shape") == "case" and not same:   # it took in an earlier tracker of the same case type: that is this
            ctype = str((a.get("case") or {}).get("type", "")).strip().lower()   # tracker renamed; it keeps the earlier
            for x in a.get("absorbs") or []:                                       # name, and its deep dive stays linked
                old = next((i for i in kn["ideas"] if i["name"].lower() == x.strip().lower()), None)
                if old and (old["idea"] or {}).get("shape") == "case" and str(((old["idea"] or {}).get("case") or {}).get("type", "")).strip().lower() == ctype:
                    same = old["name"]
                    a["absorbs"] = [y for y in a["absorbs"] if y.strip().lower() != x.strip().lower()]
                    break
        t = targets.get(str(a.get("improves", "")).strip().lower())
        if same and same.lower() in inside and not t:   # a kind built into a tracker: its changes are the tracker's
            t = ("workflow", inside[same.lower()])
            a["improves"] = inside[same.lower()]["skill"]
        if same:   # an earlier idea keeps its name; it may still improve something built
            a["name"], a["same_as"] = same, same
            if not t and was_imp.get(same.lower()):   # the set left out what it changes: it still changes the same thing
                t = targets.get(str(was_imp[same.lower()]).strip().lower())
                if t:
                    a["improves"] = was_imp[same.lower()]
                    for k in ("already", "missing"):
                        a[k] = a.get(k) or next((i["idea"].get(k, "") for i in kn["ideas"] if i["name"] == same), "")
            st = "improves" if t and t[0] != "idea" else "same"
        elif st == "same":
            st = "new"   # names an idea that isn't on the list
        if st == "improves":
            if not t:
                st = "new"
            else:
                kind, x = t
                a["target"] = {"kind": kind, "name": x.get("skill") or x.get("name")}
                if kind == "outside":
                    a["target"]["what"] = x.get("what", "")
                if kind == "workflow":
                    a["target"].update(title=x.get("title", ""), board_id=x.get("board_id", ""), runs=x["runs"], last_run=x["last_run"], schedule=x["schedule"])
                    if x.get("published") is False:   # still a new workflow's draft: not stopped, not started
                        a["target"].update(published=False, tries=x.get("tries", 0))
                    elif last_day and (not x["last_run"] or (dt.date.fromisoformat(last_day) - dt.date.fromisoformat(x["last_run"])).days > STOPPED_DAYS):
                        a["target"]["stopped"] = x["last_run"] or "never ran"
        a["status"] = st
        a["stakes"], a["summary"] = _stakes(a.get("stakes")), a.get("summary", "")
        a["changes"] = _changes(a.get("changes")) if st == "improves" else []
        if st == "improves" and kind == "workflow":
            a["changes"] = after_built(a["changes"], x.get("built") or "")
        renamed[was] = a["name"]
    fold_built_into(agents, inside, renamed)
    return renamed


def _changes(v):
    """An improvement's changes, each {touches, adds, what, step, for, seen: [{case, did, at}]}: one per change, so the
    update card and its page list each once, under the step it changes, with the times the person did it by hand.
    An older "seen" (one line) becomes one moment."""
    out = []
    for c in v if isinstance(v, list) else []:
        if not (isinstance(c, dict) and str(c.get("what", "")).strip()):
            continue
        sn = c.get("seen")
        sn = [{"did": sn.strip()}] if isinstance(sn, str) and sn.strip() else [
            {k: str(x.get(k, "")).strip() for k in ("case", "did", "at") if str(x.get(k, "")).strip()}
            for x in (sn if isinstance(sn, list) else []) if isinstance(x, dict) and str(x.get("did", "")).strip()]
        out.append({"touches": str(c.get("touches", "")).strip(), "adds": c.get("adds") is True,
                    "what": str(c["what"]).strip(), "step": str(c.get("step", "")).strip(),
                    "for": str(c.get("for", "")).strip(), "seen": sn})
    return out[:8]


def _when(text, year):
    """A moment's time from "15 Dec 16:30" (or a "did" ending ", 10 Dec 14:51"): (datetime, has a time), or None."""
    m = re.search(r"(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*(?: (\d{1,2}):(\d{2}))?", text or "")
    if not m:
        return None
    try:
        d = dt.datetime.strptime(f"{m[1]} {m[2]} {year}", "%d %b %Y")
    except ValueError:
        return None
    return (d.replace(hour=int(m[3]), minute=int(m[4])), True) if m[3] else (d, False)


def after_built(changes, built):
    """Only the hand work done after the workflow was built improves it: what came before is what it was built from.
    Drops each moment before `built` ("2026-12-15 16:21"), then each change with no moment left. A moment with no
    readable time stays; one with a day but no time stays unless its day is before the build's."""
    try:
        b = dt.datetime.strptime(built[:16], "%Y-%m-%d %H:%M") if len(built) > 10 else dt.datetime.strptime(built[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return changes
    out = []
    for c in changes:
        keep = []
        for x in c.get("seen") or []:
            w = _when(x.get("at") or x.get("did", ""), b.year)
            if w and w[0].month > b.month + 1:   # "28 Dec" read in a January build: last year
                w = (w[0].replace(year=b.year - 1), w[1])
            if not w or (w[0] >= b if w[1] else w[0].date() >= b.date()):
                keep.append(x)
        if keep or not c.get("seen"):
            out.append({**c, "seen": keep})
    return out


def fold_built_into(agents, inside, renamed):
    """One workflow, one update: an idea built into a tracker (built_into) goes into the agent that changes that tracker,
    its options, what's missing, evidence and days joined, rather than offered as a second change to the same workflow.
    With no such agent this run, it stays as it is (an improvement of that workflow)."""
    for h in [a for a in agents if a["name"].lower() in inside]:
        sk = inside[h["name"].lower()]["skill"]
        keep = next((a for a in agents if a is not h and a["name"].lower() not in inside
                     and (a.get("target") or {}).get("name") == sk), None)
        if not keep:
            continue
        have = {str(o.get("do", "")).strip().lower() for o in keep.get("options") or []}
        keep["options"] = (keep.get("options") or []) + [o for o in h.get("options") or [] if str(o.get("do", "")).strip().lower() not in have]
        keep["missing"] = "; ".join(x for x in dict.fromkeys(str(m).strip().rstrip(".") for m in (keep.get("missing"), h.get("missing")) if m) if x) + "."
        keep["missing"] = "" if keep["missing"] == "." else keep["missing"]
        keep["covers"] = (keep.get("covers") or []) + (h.get("covers") or [])
        have = {c["what"].lower() for c in keep.get("changes") or []}
        keep["changes"] = (keep.get("changes") or []) + [c for c in _changes(h.get("changes")) if c["what"].lower() not in have]
        for k in ("days", "goals"):
            keep[k] = sorted(set(keep.get(k) or []) | set(h.get(k) or [])) if k == "days" else list(dict.fromkeys((keep.get(k) or []) + (h.get(k) or [])))
        keep["n_days"] = len(keep.get("days") or [])
        keep["absorbs"] = list(dict.fromkeys((keep.get("absorbs") or []) + [h["name"]]))
        for w, n in list(renamed.items()):
            if n == h["name"]:
                renamed[w] = keep["name"]
        agents.remove(h)


def carry(agents, kn, log):
    """Step 2b: an idea someone has worked on (a deep dive) that this run left out comes back as it was, marked."""
    have = {a["name"].lower() for a in agents} | {x.strip().lower() for a in agents for x in a.get("absorbs") or []}
    back = [i for i in kn["ideas"] if i["deep"] and i["name"].lower() not in have and i["idea"]]
    for i in back:
        a = dict(i["idea"], name=i["name"], status="same", same_as=i["name"], carried=True, covers=[], changes=[])   # "same": no update to offer
        a.setdefault("stakes", _stakes(None))
        agents.append(a)
    if back:
        log(f"  carried: {', '.join(i['name'] for i in back)}")


def outside(found, last_day):
    """New outside automations join the known list; ones seen again get their last day moved on."""
    try:
        have = json.loads(KNOWN_OUT.read_text()).get("outside") or []
    except (OSError, ValueError):
        have = []
    by = {o["name"].lower(): o for o in have}
    for o in found:
        n = str(o.get("name", "")).strip()
        if not n:
            continue
        x = by.setdefault(n.lower(), {"name": n, "what": o.get("what", ""), "first": last_day})
        x["last"] = last_day
    KNOWN_OUT.write_text(json.dumps({"outside": list(by.values())}, indent=1, ensure_ascii=False))


def reassign(model=MODEL):
    """The time step alone, on the last run's agents."""
    d = load()
    d["cost"] = round(d.get("cost", 0) + assign(d["agents"], model), 4)
    OUT_JSON.write_text(json.dumps(d, indent=1, ensure_ascii=False))


def rebuild(model=MODEL, log=lambda *a: print(*a, flush=True)):
    """The set step alone, over the weekly lists the last run kept: for trying a change to SET_PROMPT for cents."""
    w = json.loads(WEEKS_TXT.read_text())
    log(f"the set again, from the weekly lists of {w['known'][0]} to {w['known'][-1]} · model {model}")
    return build(model, w["known"], w["parts"], {t: set(d) for t, d in w["tag_days"].items()}, 0.0, time.time(), log)


if __name__ == "__main__":
    (reassign if "--time" in sys.argv else recases if "--cases" in sys.argv else rebuild if "--set" in sys.argv else run)("opus" if "opus" in sys.argv else MODEL)
