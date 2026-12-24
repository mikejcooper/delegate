"""Agent ideas: the agents worth building, from the last week of work and what earlier runs found.

  0 what exists    code: the known list, so a run builds on the last instead of starting again: earlier ideas
                   (memory/agent-ideas/<slug>/, and which have a deep dive), the workflows already built in each
                   folder with the plugin (data/known_workflows/*.json, from the board's known_workflows.py) and
                   automations outside Delegate seen on earlier runs (data/known_outside.json).
  1 the set        one call over the blocks of the last LOG_DAYS (7) recorded days and the known list, each earlier idea
                   with its details as last known (idea_details). It first writes its own list of goals and patterns
                   (kept as agent_ideas_weeks.json, in the shape of a weekly list), then the agents, each with its
                   "I could" options, the goals and patterns it covers, whether it is the same as an earlier idea (its
                   name kept), improves something already built or running, or is new, and its stakes and summary; every
                   goal and pattern accounted for once; the earlier ideas it drops, with why; and automations seen
                   outside Delegate. JSON. Until 22 Dec 2026 a call per week wrote the goals first and this one only
                   saw those lists: GOALS_STEP = True puts that back (in tests the blocks themselves gave fuller cases).
  2b the checks    code: an earlier idea the set left out without saying why comes back as it was ("carried"), unless it
                   has gone quiet (no work for QUIET_DAYS and no open case); an agent with no work in these days keeps
                   its notes, days and open cases from before (keep_details); an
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
   "left_out": [{what, when, why, real}] (work left out as a test; "real" once you marked it so: the next run reads
               real.json and counts it),
   "read": [first, last] of the days of blocks it was picked from ("days" is what the time is counted over),
   "dropped": [{name, why}],
   "outside": [{name, what, evidence}], "known": {ideas, workflows, outside}}

    python agent_ideas.py [opus] [--set|--time]   --set: the set step alone, over the weekly lists kept from the last run
                                          (with GOALS_STEP; otherwise the whole run)
                                          --time: the time step alone, on the last run's agents
"""
import datetime as dt
import hashlib
import json
import os
import re
import sys
import threading
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

import memory_build as M
import review
from workflows import claude, reply_json

MODEL = "sonnet"            # the small steps after the set (time, cases, rechecks)
FIND_MODEL = "claude-sonnet-5-6"   # the set (and the weekly lists): found 88% of the real goals to Sonnet 5.5's 78% (21 Dec 2026)
OUT_JSON = M.DATA_DIR / "agent_ideas.json"
WEEKS_TXT = M.DATA_DIR / "agent_ideas_weeks.json"
REAL_JSON = M.MEMORY_DIR / "agent-ideas" / "real.json"   # [{"what", "when", "at"}]: left out as tests, marked real   # the weekly lists of the last run, for --set
KNOWN_WF = M.DATA_DIR / "known_workflows"           # <project>.json each: the workflows built there (board side)
KNOWN_OUT = M.DATA_DIR / "known_outside.json"       # automations outside Delegate seen on earlier runs
IDEAS_DIR = M.MEMORY_DIR / "agent-ideas"            # <slug>/agent.json (the idea), deep_dive.json once worked on
STOPPED_DAYS = 3          # a workflow with no run this many days before the last recorded day has stopped
DAYS = 14                 # at least this many recorded days, in whole weeks (Monday to Sunday), one call per week
FEW = 30                  # a week that has only today, with fewer blocks than this, waits for the next run
KEPT_JSON = M.DATA_DIR / "agent_ideas_kept.json"   # finished weeks' lists, read once: {monday: {key, days, text, at}}
KEEP_WEEKS = 8            # how many finished weeks stay in it
GOALS_STEP = False        # True: write each week's goals first and pick from those lists (how it worked to 22 Dec 2026)
LOG_DAYS = 7              # without it: pick straight from the blocks of this many recorded days
QUIET_DAYS = 28           # an earlier idea with no work for this long and no open case is not kept any more ...
QUIET_RECORDED = 14       # ... once this many days were recorded since (a holiday is not a sign of anything)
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
  keep it as a goal and say what you assumed. Work is judged by its own
  steps only: reading or talking about it afterwards (a report, a page
  or a chat about what was done, even one calling it a test) never makes
  the work itself test data.
- Work Claude, the AI assistant, did on their computer for them (steps
  that begin "Claude ", done while Claude had the screen) is not their
  hand work: leave it out, and list it in PART 3 with the sign "done by
  Claude". What they did around it themselves still counts.
- Plain words, no introduction or summary.

PART 3. LEFT OUT
Last, under the heading "PART 3. LEFT OUT", list every piece of work you
left out as test or sample data, or as done by Claude, one line each, exactly:
- **Left out:** <what it was, under 12 words> | <day and times, e.g. 14 Dec 13:31–13:42> | <the sign in the log that it is a test>
Nothing left out that way: write "- **Left out:** none".
"""

REAL_NOTE = """
THE PERSON SAYS THIS IS REAL WORK, NOT A TEST (count it as such, as their
own work, even where Claude did it for them; never leave it out):
"""

SET_INTRO = """Below are lists of goals and patterns, one list per week, each made from
that week's log alone. The weeks are in order. Each goal has a tag like
[W1 #3] and each pattern a tag like [W1 P2]. Use the patterns as evidence
like any goal; they may show work no goal has. The same matter may appear
in both weeks: join it.
"""

SET_BODY = """Work out the set of agents worth building for this person, and show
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
  examples or figures. Base every option on what they did.
  Say what it would take on, never when or how often it runs, on what
  schedule, or whether it waits for their yes: the deep dive works
  those out later from the evidence, and a guess here biases it.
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
  does the routines across all cases (a list of what's due, notes on
  what moved). Its options are only that bookkeeping. Name it by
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
How cases arrive ("case.flow") is a fact about the work, counted from
the lists; it shapes the tracker's options, never when it runs:
- "stream": new cases keep arriving, about one a week or more (a
  support queue, a pipeline of candidates). Every other thing the
  tracker does reads its list of cases, so its first option is always
  keeping it: "Keep a list of every open case" (who owes what by when,
  what you promised, from every source the cases arrive in). The
  options after it are what it does with that list (what's due, the
  chases, closing stale cases).
- "handful": a few long cases and new ones are rare (a dispute or two, a
  sale). There is little to file; the work is getting these to the end
  without a date slipping. Its first option is keeping up with each
  open case where it lives (what moved, what is due, who to chase, the
  chases drafted), then each that does more.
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
  "missing" to what it should do that it doesn't, in one line. Only for
  the same business: a workflow built for one business or account (its
  mailbox, Slack workspace, order numbers, customers) is never improved
  by another business's work, even when the kind of case is the same:
  that work is "new". Its
  options are only the changes to it, the simplest first: never something
  it already does. Its summary says the change itself, the biggest first,
  in words the person would use ("Adds wrong-item claims; replaces
  anything under £50"), never a vague "catches mistakes" and never the
  whole job. Give "changes": each change, the biggest first, at most 6,
  each {"touches": "<what it changes: 'the tracker' for a tracker's own
  work (filing, chasing, the list of what's due), or the kind of case's name
  exactly as the workflow lists it, or the new kind's name>", "adds":
  <true only for a kind of case it doesn't handle yet>, "what": "<the
  change, under 12 words>", "seen": "<what the person did by hand that
  shows it, with the day and time, under 18 words: 'Said no to a repair
  of a £39 torch and replaced it, 15 Dec 09:21'>"}. Only changes the
  lists show the person making by hand; each "seen" from the lists.
  A workflow's listing says what it picks up. Hand work on an item of
  its kind that it would never pick up (another mailbox or channel, a
  subject or sender its filter or watch filter misses) is "improves",
  with a change {"touches": "what it reads", "what": "<what else to pick
  up, e.g. 'Also pick up orders sent to the shop's own address'>",
  "read": "<the sender or subject words that would catch it, joined by
  +, e.g. 'order+refund'>", "seen": ...}. Each thing the
  person said it missed is a change too, unless what it already does
  covers it.
- "new": nothing listed covers the job.
For every agent, "business": the business, shop or account the work is
for, from the names, mailboxes, workspaces and order numbers in the lists
("Hollow Oak Bakery", "Northgate Lettings"); empty when it is the person's
own.
Whatever the status, when the agent is also an earlier idea, set
"same_as" and "name" to that idea's name exactly.
A workflow that already does the whole job, with nothing missing, gets
no agent: in coverage give why "already built: <its name>". Never when
the lists show the person doing part of its job by hand after it was
built (after its "Built" time) in a way its rules and changes made don't
already say: a step it got wrong, redid or took over. That is "improves".
A goal whose work several built workflows share: judge each workflow on
its own, by its own "Built" time and what it picks up. The goal's work
done by hand after one was built, in its job, is an "improves" agent for
that workflow (one per workflow), even when the goal as a whole is
covered; only a workflow with no such hand work is "already built".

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
{"agents": [{"name": "", "business": "", "status": "same | improves | new", "same_as": "", "improves": "", "already": "", "missing": "",
  "changes": [{"touches": "", "adds": false, "what": "", "read": "", "seen": ""}],
  "kind": "general | specific", "why_specific": "", "topic": "", "keywords": [], "apps": [],
  "options": [{"do": ""}], "covers": [{"tags": ["W1 #3"], "asked": [""], "evidence": ""}], "stops": "",
  "stakes": {"kind": "", "level": "", "why": ""}, "summary": "",
  "shape": "case | job", "absorbs": [""], "case_type": "", "case_kind": "",
  "case": {"type": "", "key": "", "items": [""], "stages": [""], "ends": "", "cases": 0, "new_per_week": 0, "flow": "stream | handful", "open": 0, "kinds": [{"name": "", "cases": 0}],
    "list": [{"key": "", "what": "", "kind": "", "status": "open | closed", "waiting_on": "", "owed": "", "since": ""}]}}],
 "coverage": [{"goal": "", "tags": ["W1 #3", "W2 P1"], "agent": "the agent's name, or empty", "why": "why no agent, or empty"}],
 "outside": [{"name": "", "what": "", "evidence": ["W1 #3"]}]}
"""

SET_PROMPT = SET_INTRO + SET_BODY

LOG_INTRO = """Below are what already exists, then the activity log of this person's last {n} recorded days ({a} to {z}), one
line per block of work: its id in brackets, the day and time, what they did, what it was about, and the app.
Work in two steps, in one reply.

STEP 1. THE LIST
First write down what the person was working towards in the log, as "list" in the JSON: every goal (something with an
end, or ongoing work done for different items) and every pattern no single day shows (the same small thing on several
days, the same order of steps, the same time of day). Number goals W1 #1, W1 #2, ... and patterns W1 P1, W1 P2, ...
- One goal per matter: same other person and stakes is one goal, across all days. Several items of one kind handled one
  by one (claims, orders, applications) are one recurring goal, however short the sitting and even on one day.
- "days": every day it shows up, as YYYY-MM-DD. "blocks": the ids of 2-6 blocks that show it, exactly as in the log.
- "did": what they did, in a few words, with 2-4 dated times ("19 Dec 11:55"), written to them as "you". Include each
  time they corrected, redid or took over what an agent or workflow did.
- "stands": done, or what is undecided or waited on, as of the last day. "stakes": a sum or someone's deadline, else "".
- Personal goals count. Leave out idle browsing, and a goal under about 15 minutes in total unless money or a deadline is
  at stake or it comes back on two or more days.
- Leave out test or sample data, and work Claude did on the computer for them (steps that begin "Claude "), and give each
  such piece in "left_out": "what" (under 12 words), "when" (day and times, "14 Dec 13:31-13:42"), "why" (the sign in the
  log). Test data is only what the log itself marks as such: "test", "sample" or "demo" in a name, subject or account, or
  made-up records inside a tool they are building. Work in their own apps (their mail, notes, tables) is real, even when
  they also build or test a tool around it, and talking about work afterwards never makes it a test. Unsure: it is real.

STEP 2. THE AGENTS
Then do the rest of these instructions. "The lists" there means your list and the log it came from: use the log for every
detail (cases, who owes what by when, changes, stakes), and refer to goals and patterns by the tags you gave them.

EARLIER IDEAS, FROM DAYS YOU CAN'T SEE
What already exists gives each earlier idea with its details as last known: when it was last worked on, what is at stake,
its open cases, the hand work seen. They come from days before this log, so they are all there is about that work.
- Keep every earlier idea in "agents" under its name, even when this log has no work on it: then give it no covers, and
  its options, stakes, case and changes as they were given. Old work is not finished or unwanted because it isn't here.
- Where the log has news, the log wins: bring the details up to date and keep the ones it doesn't touch, with their dates.
- Every open case given stays in its "list", open, unless the log shows it closed. Give each case "last_news": the day it
  last moved, from the log, or as it was given.
- Only leave an earlier idea out when it is finished, already built, no longer wanted, or now part of another agent. Then
  name it in "dropped" with why, in a few words.
- An idea under GONE QUIET is left out without saying so, unless the log shows new work on it.

"""

LOG_BODY = (SET_BODY.replace("Every goal from both weeks, merged where it is the same matter, one entry\neach",
                             "Every goal and pattern in your list, merged where it is the same matter, one entry\neach")
            .replace('Reply with ONLY JSON:\n{"agents": [', """Reply with ONLY JSON, "list" first:
{"list": [{"tag": "W1 #1", "goal": "", "days": ["2026-12-14"], "blocks": ["b202490"], "did": "", "stands": "", "stakes": ""},
  {"tag": "W1 P1", "goal": "what keeps happening", "days": [], "blocks": [], "did": "what they seem to be doing", "stands": "", "stakes": ""}],
 "left_out": [{"what": "", "when": "", "why": ""}],
 "dropped": [{"name": "an earlier idea left out", "why": ""}],
 "agents": [""")
            .replace('"owed": "", "since": ""}', '"owed": "", "since": "", "last_news": ""}'))

LOG_END = """

That is the end of the log. Now do both steps: your list first, then the agents, every earlier idea kept or named in
"dropped", and every tag in coverage exactly once. Reply with ONLY the JSON."""

MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
TAG = re.compile(r"W\d+ (?:#\d+|P\d+)")


def _line(b, threads):
    # Both of the block's descriptions go in whole: what the person did, and what it was about (what the pages, emails
    # and videos said, and what was heard). About 340k tokens a week.
    when = f"{b.get('start', '')}–{b['end']}" if b.get("end") else b.get("start", "")
    about = (b.get("content_description") or "").strip()
    s = (f"[b{b['first']}] {b['_day']} {when} · {(b.get('explainer') or '').strip()}"
         + (f" · about: {about}" if about else "") + f" · in: {(b.get('where') or '-')[:80]}")
    if b.get("thread") in threads:
        s += f" · thread: {b['thread']}" + (f" · now: {b['thread_now'][:160]}" if b.get("thread_now") else "")
    return s


def _monday(day):
    d = dt.date.fromisoformat(day)
    return str(d - dt.timedelta(days=d.weekday()))


def recent(today=None, n=None):
    """-> (days, blocks oldest first): the last LOG_DAYS recorded days, today only once it has some work in it."""
    today = str(today or dt.date.today())
    by_day = {}
    for d in sorted((str(x) for x in M.all_days() if str(x) <= today), reverse=True):
        bs = [dict(b, _day=d) for b in review.read_blocks(dt.date.fromisoformat(d)) if b.get("first")]
        if bs:
            by_day[d] = bs
        if len(by_day) > (n or LOG_DAYS):
            break
    if len(by_day) > 1 and len(by_day.get(today) or []) < FEW:
        by_day.pop(today, None)
    days = sorted(by_day)[-(n or LOG_DAYS):]
    return days, sorted((b for d in days for b in by_day[d]), key=lambda b: (b["_day"], b.get("start", "")))


def weeks(today=None):
    """-> [(days, blocks oldest first)], oldest week first: this week so far, and as many whole weeks (Monday to
    Sunday) before it as make DAYS recorded days. The weeks don't move from run to run, so a finished one is read once."""
    today = str(today or dt.date.today())
    by_day = {str(d): [dict(b, _day=str(d)) for b in review.read_blocks(d) if b.get("first")] for d in M.all_days()}
    by_week = {}
    for d in sorted(d for d, bs in by_day.items() if bs and d <= today):
        by_week.setdefault(_monday(d), []).append(d)
    if len(by_week) > 1 and by_week.get(_monday(today)) == [today] and len(by_day[today]) < FEW:
        del by_week[_monday(today)]
    cut = []
    for ds in reversed(list(by_week.values())):
        if sum(map(len, cut)) >= DAYS:
            break
        cut.insert(0, ds)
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


def real_hands():
    """The same marks for the steps after the set, which read the log again: an app or assistant doing the typing doesn't
    make that work a test, or not theirs."""
    xs = real_marks()
    return ("\n\nTHEIR OWN WORK, THEY SAID SO (count it as done by the person, by hand, even where the log says Claude or another "
            "app typed it for them):\n" + "\n".join(f"- {x['what']}" + (f" ({x['when']})" if x.get("when") else "") for x in xs)) if xs else ""


def _week_key(model, days, body):
    """What a week's list was read from: the model, the instructions, its blocks, and what was marked real in it (a mark
    with no day in it counts for every week). Any of them changing means the week is read again."""
    marks = []
    for x in real_marks():
        when = str(x.get("when") or "")
        if not parse_days(when, _all_days(days)) or parse_days(when, days):
            marks.append([x["what"], when])
    return hashlib.sha256(json.dumps([model, WEEK_PROMPT, body, marks], ensure_ascii=False).encode()).hexdigest()


def _all_days(days):
    """Every date for half a year up to a month after these days: to tell a mark of another week from one with no day."""
    z = dt.date.fromisoformat(days[-1]) + dt.timedelta(days=31)
    return [str(z - dt.timedelta(days=i)) for i in range(180)]


def _kept():
    try:
        x = json.loads(KEPT_JSON.read_text())
        return x if isinstance(x, dict) else {}
    except (OSError, ValueError):
        return {}


_KEEP = threading.Lock()


def read_week(ds, bl, model, today=None):
    """One week's goals and patterns, as text -> (text, cost, whether it was kept from an earlier run). A finished week
    is kept as soon as it is read, so a run that fails later doesn't pay for it twice."""
    body = f"DAYS COVERED: {len(ds)} ({ds[0]} to {ds[-1]})\n\nBLOCKS:\n" + "\n".join(_line(b, {}) for b in bl)
    mon, key = _monday(ds[0]), _week_key(model, ds, body)
    done = mon < _monday(str(today or dt.date.today()))
    old = _kept().get(mon) or {}
    if done and old.get("key") == key and old.get("text"):
        return old["text"], 0.0, True
    text, _, _, c = claude(model, SYSTEM, WEEK_PROMPT + real_note() + "\nACTIVITY LOG (attached):\n\n" + body, effort="high", call="goals")
    if done and any("#" in t for t in tag_week(1, text, ds)[1]):   # a reply with no goals in it is not worth keeping
        with _KEEP:
            k = _kept()
            k[mon] = {"key": key, "days": ds, "text": text, "at": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
            tmp = KEPT_JSON.with_suffix(".tmp")
            tmp.write_text(json.dumps({m: k[m] for m in sorted(k)[-KEEP_WEEKS:]}, ensure_ascii=False))
            tmp.replace(KEPT_JSON)
    return text, c, False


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


def _find(model):
    """The model for the two main steps: FIND_MODEL, unless a run asked for another (opus)."""
    return FIND_MODEL if model == MODEL else model


def run(model=MODEL, log=lambda *a: print(*a, flush=True)):
    review.finish_days(log)                                 # the time step matches topics to agents: sort what isn't yet
    review.tag_day(dt.date.today(), log)
    ws = weeks()
    if not ws or not ws[0][1]:
        raise SystemExit("no blocks yet")
    known = [d for ds, _ in ws for d in ds]
    if not GOALS_STEP:
        return pick_from_log(model, known, log)
    log(f"agent ideas from {sum(len(b) for _, b in ws)} blocks over {len(known)} day(s) ({known[0]} to {known[-1]}),"
        f" {len(ws)} week(s) · model {_find(model)}")
    t0, cost = time.time(), 0.0

    with ThreadPoolExecutor(len(ws)) as ex:
        res = list(ex.map(lambda w: read_week(*w, _find(model)), ws))
    parts, tag_days = [], {}
    for i, ((ds, _), (text, c, was_kept)) in enumerate(zip(ws, res), 1):
        cost += c
        txt, td = tag_week(i, text, known)
        tag_days.update(td)
        parts.append(f"=== WEEK {i}: {ds[0]} to {ds[-1]} ===\n\n{txt}")
        log(f"  week {i}: {sum('#' in t for t in td)} goals, {sum('P' in t for t in td)} patterns · " + ("kept from an earlier run" if was_kept else f"${c:.2f}"))
    WEEKS_TXT.write_text(json.dumps({"known": known, "parts": parts, "tag_days": {t: sorted(d) for t, d in tag_days.items()},
                                     "cost": cost}, ensure_ascii=False))
    return build(model, known, parts, tag_days, cost, t0, log)


def pick_from_log(model, known, log):
    """The set straight from the last LOG_DAYS days of blocks, one call: its own list of goals and patterns, then the
    agents, over what already exists with each earlier idea's details. `known`: the two to three weeks the time step
    counts over."""
    t0, (days, bl), kn = time.time(), recent(), known_list()
    log(f"agent ideas from {len(bl)} blocks over {len(days)} day(s) ({days[0]} to {days[-1]}) · model {_find(model)}")
    _log_known(kn, log)
    text, _, _, c = claude(_find(model), SYSTEM, log_prompt(days, bl, kn), effort="high", call="pick")
    log(f"  the set: ${c:.2f}")
    out = reply_json(text)
    parts, tag_days, bad = list_parts(out, days, bl)
    if not tag_days and (out.get("agents") or bl):
        raise RuntimeError("the reply had no list of goals: the last agents are kept")
    if bad:
        log(f"  {bad} block number(s) in its list don't exist: left out")
    return finish(model, known, parts, tag_days, out, kn, c, t0, log, read=days)


def log_prompt(days, bl, kn):
    return (LOG_INTRO.replace("{n}", str(len(days))).replace("{a}", days[0]).replace("{z}", days[-1]) + LOG_BODY + real_note()
            + "\n\nWHAT ALREADY EXISTS:\n\n" + known_text(kn, details=True)
            + f"\n\nACTIVITY LOG, {days[0]} to {days[-1]}:\n\n" + "\n".join(_line(b, {}) for b in bl) + LOG_END)


def list_parts(out, days, bl):
    """The reply's own list in the shape of a weekly list, so everything that reads those works on it (the notes on an
    agent's page, the recheck, the Goals tab). -> (parts, {tag: days}, how many block numbers were made up). A block
    number that isn't in the log is dropped, and the days are the ones it gives that were read, with its blocks' own."""
    day_of, goals, pats, tag_days, bad = {str(b["first"]): b["_day"] for b in bl}, [], [], {}, 0
    one = lambda v: " ".join(str(v or "").split())
    for x in out.get("list") or []:
        t = _tags([x.get("tag")]) if isinstance(x, dict) else []
        if not t or t[0] in tag_days or not one(x.get("goal")):
            continue
        tag, ids = t[0], [re.sub(r"\D", "", str(i)) for i in x.get("blocks") or []]
        real = [i for i in dict.fromkeys(ids) if i in day_of]
        bad += sum(i not in day_of for i in ids)
        ds = sorted(({str(d) for d in x.get("days") or []} & set(days)) | {day_of[i] for i in real})
        tag_days[tag] = set(ds)
        when = ", ".join(f"{int(d[8:])} {dt.date.fromisoformat(d):%b}" for d in ds)
        ev = "- **Evidence:** " + (", ".join(f"b{i}" for i in real) or "none")
        if " P" in tag:
            pats.append(f"[{tag}] **Pattern:** {one(x['goal'])}\n- **Days:** {when}\n{ev}\n- **What they seem to be doing:** {one(x.get('did'))}")
        else:
            goals.append(f"## [{tag}] {one(x['goal'])}\n- **Days:** {when}\n- **What they did:** {one(x.get('did'))}\n"
                         f"- **Where it stands:** {one(x.get('stands')) or 'not clear'}\n- **Stakes:** {one(x.get('stakes')) or 'none'}\n{ev}")
    left = [f"- **Left out:** {' | '.join(one(x.get(k)).replace('|', '/') for k in ('what', 'when', 'why'))}"
            for x in out.get("left_out") or [] if isinstance(x, dict) and one(x.get("what"))]
    part = (f"=== WEEK 1: {days[0]} to {days[-1]} ===\n\n# PART 1. GOALS\n\n" + "\n\n".join(goals)
            + "\n\n# PART 2. PATTERNS ACROSS DAYS\n\n" + "\n\n".join(pats)
            + "\n\n# PART 3. LEFT OUT\n\n" + ("\n".join(left) or "- **Left out:** none") + "\n")
    return [part], tag_days, bad


def _log_known(kn, log):
    log(f"  known: {len(kn['ideas'])} earlier ideas ({sum(i['deep'] for i in kn['ideas'])} with a deep dive,"
        f" {sum(bool(i.get('quiet')) for i in kn['ideas'])} gone quiet), {len(kn['workflows'])} workflows, {len(kn['outside'])} outside automations")


def build(model, known, parts, tag_days, cost, t0, log):
    """The set step over the weekly lists, then what code counts. Run on its own: --set (the weekly lists kept from the last run)."""
    kn = known_list()
    _log_known(kn, log)
    text, _, _, c = claude(_find(model), SYSTEM, SET_PROMPT + "\n\nWEEKLY GOALS AND PATTERNS:\n\n" + "\n\n".join(parts)
                           + "\n\nWHAT ALREADY EXISTS:\n\n" + known_text(kn), effort="high", call="pick")
    cost += c
    out = reply_json(text)
    log(f"  the set: ${c:.2f}")
    return finish(model, known, parts, tag_days, out, kn, cost, t0, log)


def finish(model, known, parts, tag_days, out, kn, cost, t0, log, read=None):
    """What code does with the set's reply: the counts, the checks, the time, and the files. `read`: the days of blocks
    it was picked from, when that was the log itself; earlier ideas then keep what only older days showed."""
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
    if not agents and OUT_JSON.exists() and load().get("agents"):   # runs on its own now: never empty the page
        raise RuntimeError("the set came back with no agents: the last ones are kept")
    for r_ in cov:   # coverage names an agent as the set wrote it; same_as may have changed its name below
        r_["_agent"] = (r_.get("agent") or "").strip().lower()
    kn_now = dict(kn, outside=kn["outside"] + [{"name": o.get("name", ""), "what": o.get("what", "")}
                                             for o in out.get("outside") or [] if o.get("name")])
    cost += recheck_built(agents, cov, parts, kn_now, days_of, model, log)
    renamed = settle(agents, kn_now)
    check_reads(agents, kn_now, log)
    for r_ in cov:
        r_["agent"] = renamed.get(r_.pop("_agent"), r_.get("agent"))
    if read:
        join_twins(agents)
        keep_details(agents, kn, known)
    cost += assign(agents, model, log, parts)
    place_by_case(agents, kn_now, log)   # after the time step, which writes each update's changes again
    cost += check_changes(agents, kn_now, recent()[1], model, log)
    for a in [a for a in agents if a.get("checked") and not a["changes"]]:   # nothing left to change: no update to
        agents.remove(a)                                                     # offer, its goals are the workflow's
        for r_ in cov:
            if r_.get("agent") == a["name"]:
                r_["agent"], r_["why"] = "", f"already built: {a['target'].get('title') or a['target']['name']}"
        out["dropped"] = (out.get("dropped") or []) + [{"name": a["name"], "why": ALREADY}]
        log(f"  {a['name']}: nothing left to change")
    ct, c_ = case_topics(agents, model, log)
    cost += c_
    carry(agents, kn, log, out.get("dropped") if read else None, known if read else None)
    outside(out.get("outside") or [], known[-1])
    names = {a["name"].strip().lower() for a in agents}
    no_agent = [{"goal": r.get("goal", ""), "tags": _tags(r.get("tags")), "why": r.get("why", ""),
                 "days": days_of(_tags(r.get("tags")))}
                for r in cov if (r.get("agent") or "").strip().lower() not in names]
    if read:   # with the agents its tags belong to, never before them: a run that fails leaves the last pair together
        WEEKS_TXT.write_text(json.dumps({"known": read, "parts": parts, "tag_days": {t: sorted(d) for t, d in tag_days.items()},
                                         "from_log": True}, ensure_ascii=False))
    OUT_JSON.write_text(json.dumps({"found": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "model": _find(model),
                                    "days": [known[0], known[-1]], "n_days": len(known), "cost": round(cost, 4),
                                    "read": [read[0], read[-1]] if read else None,
                                    "dropped": (out.get("dropped") or []) if read else [],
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
its work. Go through every line of the timeline to its end, the newest day too: one line can hold
replies to several people, so take each one that is this agent's job. An answer of their own sent
where the agent would have sent another ("in place of the refusal", "before booking anyone") is a
fix. One entry per fix, never several fixes in one, the biggest first. The changes the
weekly lists already found are under SO FAR: keep each one that the timeline shows, with its own
moment, and add the ones they missed. Add to the JSON:
"changes": [{"touches": "<'the tracker' for its own work (finding and filing, chasing, the
list of what's due), or the kind of case's name exactly as under ITS KINDS, or a new kind's name>",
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


def _timeline(mine, by_day, wide=180):
    """The agent's blocks day by day, each gap between them with what filled it. `wide`: how much of each note it shows."""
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
                       f"{(b.get('explainer') or b.get('title') or '')[:wide]}")
            prev, between = b, []
    return "\n".join(out)


def cited(parts):
    """{tag, and the goal's name in lower case: the numbers of the blocks its Evidence line names}, over the lists."""
    out = {}
    for m in re.finditer(r"\[(W\d+ #?P?\d+)\] (?:\*\*Pattern:\*\* )?([^\n]*)\n(.*?)(?=\n\n|\Z)", "\n\n".join(parts or []), re.S):
        ev = re.search(r"\*\*Evidence:\*\*([^\n]*)", m.group(3))
        ids = set(re.findall(r"\bb(\d+)", ev.group(1))) if ev else set()
        for k in (m.group(1), m.group(2).strip().lower()):
            out.setdefault(k, set()).update(ids)
    return out


def assign(agents, model=MODEL, log=lambda *a: print(*a, flush=True), parts=None):
    """Each agent's time saved per day, in two steps. One call matches the work's topics to the agents; then one call
    per agent (in parallel) reads its blocks as a timeline, gaps included, and estimates per day the hands-on time,
    the time waiting at the screen, and what the agent would save. Sets a["minutes"] (the matched blocks' time),
    a["hands"], a["wait"], a["saved"] (each {date: min}) and a["save_why"]. -> the calls' cost.
    A block has one topic, but two minutes of replies can be two agents' work: with `parts` (the lists of goals), each
    agent also reads the blocks its goals cite. They add no time of their own: that stays with the topic."""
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
    text, _, _, cost = claude(model, SYSTEM, ASSIGN_PROMPT + "\nAGENTS:\n" + ags + "\n\nTOPICS:\n" + "\n".join(lines), effort="low", call="time")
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

    ev, num = cited(parts), {str(b["first"]): b for b in bl if b.get("first")}
    for a in agents:
        keys = [t for c in a.get("covers") or [] for t in _tags(c.get("tags"))] + [str(g).strip().lower() for g in a.get("goals") or []]
        have = {id(b) for b in mine[id(a)]}
        for i in sorted(set().union(*[ev.get(k, set()) for k in keys]) if keys else (), key=int):
            if i in num and id(num[i]) not in have:
                mine[id(a)].append(num[i])
        mine[id(a)].sort(key=lambda b: (b["_day"], b.get("start", "")))

    kinds_of, made_of, built_of, steps_of, gone_of = {}, {}, {}, {}, {}
    if any(a.get("status") == "improves" for a in agents):
        kw = [w for w in known_list().get("workflows") or [] if w.get("skill")]
        kinds_of, made_of = {w["skill"]: w.get("case_kinds") or [] for w in kw}, {w["skill"]: w.get("made") or [] for w in kw}
        built_of = {w["skill"]: w.get("built") or "" for w in kw}
        steps_of = {w["skill"]: w.get("starts") or [] for w in kw}
        gone_of = {w["skill"]: w.get("dismissed") or [] for w in kw}

    def one(a):
        if not mine[id(a)]:
            return 0.0
        imp = a.get("status") == "improves" and (a.get("target") or {}).get("kind") == "workflow"
        brief = (f"AGENT: {a['name']}\nWHAT IT WOULD DO: " + "; ".join(o.get("do", "") for o in a.get("options") or [])
                 + f"\nABOUT: {a.get('topic', '')}; {', '.join(a.get('keywords') or [])}"
                 + (f"\nIT CHANGES: {a['target']['name']}, which already does: {a.get('already', '')}" if a.get("status") == "improves" and a.get("target") else "")
                 + (real_hands() if imp else "") + "\n\nTIMELINE:" + _timeline(mine[id(a)], by_day, 700 if imp else 180))   # a fix is often late in a note
        if imp:
            w = kinds_of.get(a["target"]["name"]) or []
            st = steps_of.get(a["target"]["name"]) or []
            brief += ("\n\nITS STEPS:" + "".join(f"\n- {x.get('name') or 'Each item'} ({x.get('when', '')}): " + "; ".join(x.get("steps") or []) for x in st) if st else "")
            brief += (f"\n\nITS KINDS: {', '.join(w) or 'none'}" + (f"\nBUILT: {built_of[a['target']['name']]}" if built_of.get(a["target"]["name"]) else "") + (f"\nALREADY MADE:{made_text(made_of.get(a['target']['name']))}" if made_of.get(a["target"]["name"]) else "")
                      + (f"\nTURNED DOWN:{dismissed_text(gone_of[a['target']['name']])}" if gone_of.get(a["target"]["name"]) else "") + "\nSO FAR:\n"
                      + "\n".join(f"- {c.get('touches', '')}: {c.get('what', '')} ({'; '.join(x.get('did', '') + ', ' + x.get('at', '') for x in c.get('seen') or [])})" for c in a.get("changes") or []))
        text, _, _, c = claude(model, SYSTEM, SAVE_PROMPT + (CHANGES_PROMPT if imp else "") + "\n" + brief, effort="medium" if imp else "low", call="time")
        out = reply_json(text) or {}
        if imp and _changes(out.get("changes")):
            reads = [c for c in a.get("changes") or [] if c.get("read")]   # the words it was tested with stay with it
            a["changes"] = after_built(_changes(out.get("changes")), built_of.get(a["target"]["name"]) or "")
            for ch in a["changes"]:   # never "c": that is this call's cost, returned below
                if reads and re.match(r"(what it reads|the tracker)$", ch["touches"], re.I) and re.search(r"pick up|read", ch["what"], re.I):
                    ch.update({k: reads[0][k] for k in ("read", "read_check") if reads[0].get(k)})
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


TEMP_DIRS = tuple(sorted({os.path.realpath(p) for p in ("/tmp", "/var/folders", tempfile.gettempdir())}))


def _gone(project):
    """A folder that isn't the person's any more, or never was: deleted, or a temporary one (a test's copy)."""
    if not project:
        return False
    p = os.path.realpath(project)
    return not os.path.isdir(p) or p.startswith(tuple(d + os.sep for d in TEMP_DIRS))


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
        if x.get("name"):
            ideas[x["name"].lower()]["now"] = x   # as the last run left it: newer than its folder's copy
    recorded = [str(d) for d in M.all_days()]
    for i in ideas.values():
        i["last"] = last_worked(i)
        i["quiet"] = gone_quiet(i, recorded)
    wfs = []
    for f in sorted(KNOWN_WF.glob("*.json")) if KNOWN_WF.is_dir() else []:
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if _gone(d.get("project")):
            continue
        wfs += [dict(w, project=d.get("project", ""), scripts=d.get("scripts", "")) for w in d.get("workflows") or []]
    made = {}   # changes made from an earlier idea's update (dashboard/memory/made.py): never suggested again
    for f in sorted(IDEAS_DIR.glob("*/made.json")) if IDEAS_DIR.is_dir() else []:
        try:
            xs = json.loads(f.read_text()).get("items") or []
        except (OSError, ValueError, AttributeError):
            continue
        for x in xs:
            if isinstance(x, dict) and x.get("skill") and x.get("summary"):
                made.setdefault(x["skill"], []).append(x)
    try:
        missed = json.loads((IDEAS_DIR / "missed.json").read_text())
    except (OSError, ValueError):
        missed = []
    try:
        gone = json.loads((IDEAS_DIR / "dismissed.json").read_text())   # changes the person dismissed (the Build page's Suggested update)
    except (OSError, ValueError):
        gone = []
    for w in wfs:
        w["dismissed"] = [x for x in gone if isinstance(x, dict) and x.get("what")
                          and x.get("skill") in [w.get("skill")] + list(w.get("was") or [])]
        w["missed"] = [x for x in missed if isinstance(x, dict) and x.get("skill") == w.get("skill") and x.get("text")]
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


def last_worked(i):
    """The last day an earlier idea was worked on: its work in the log, or its deep dive ("" when nothing says)."""
    x = i.get("now") or i.get("idea") or {}
    ds = [str(d) for d in x.get("days") or []] + [str(x.get("last_seen") or "")]
    for f in ("deep_dive.json", "build.json"):
        try:
            ds.append(str(dt.date.fromtimestamp((IDEAS_DIR / i["slug"] / f).stat().st_mtime)))
        except (OSError, KeyError):
            pass
    return max(ds)


def open_cases(x):
    return [c for c in ((x or {}).get("case") or {}).get("list") or [] if str(c.get("status", "")).lower() == "open"]


def gone_quiet(i, recorded):
    """No work on it for QUIET_DAYS, with QUIET_RECORDED days recorded since, and no open case: not kept any more. Its
    folder stays, and it comes back under its name when there is work on it again."""
    if not i["last"] or not recorded or open_cases(i.get("now") or i.get("idea")):
        return False
    away = (dt.date.fromisoformat(max(recorded)) - dt.date.fromisoformat(i["last"])).days
    return away > QUIET_DAYS and sum(d > i["last"] for d in recorded) >= QUIET_RECORDED


def idea_details(i):
    """What the last run knew about an earlier idea, for a run that can't see the days it came from."""
    x, out = i.get("now") or i.get("idea") or {}, []
    if i.get("last"):
        out.append(f"last worked on: {i['last']}")
    st = x.get("stakes") or {}
    if st.get("why"):
        out.append(f"at stake ({st.get('kind', '')}, {st.get('level', '')}): {st['why']}")
    if x.get("options"):
        out.append("would do: " + "; ".join(o.get("do", "") for o in x["options"]))
    if x.get("improves"):
        out.append(f"improves: {x['improves']}" + (f"; missing: {x['missing']}" if x.get("missing") else ""))
    for c in x.get("changes") or []:
        seen = "; ".join(", ".join(filter(None, (s.get("did"), s.get("at")))) for s in c.get("seen") or [] if isinstance(s, dict))
        out.append(f"change: {c.get('what', '')}" + (f" (seen: {seen})" if seen else ""))
    cs = x.get("case") or {}
    if x.get("shape") == "case" and cs.get("type"):
        out.append(f"cases: {cs['type']}, told apart by {cs.get('key', '')}; ends when {cs.get('ends', '')}; {cs.get('flow', '')};"
                   f" kinds: {', '.join(k.get('name', '') for k in cs.get('kinds') or [])}")
    for c in open_cases(x):
        news = c.get("last_news") or x.get("last_seen") or i.get("last")
        out.append(f"open case: {c.get('key', '')}: {c.get('what', '')} ({c.get('kind', '')}); waits on {c.get('waiting_on') or 'no one'}"
                   + (f" for {c['owed']}" if c.get("owed") else "") + (f"; since {c['since']}" if c.get("since") else "")
                   + (f"; last news {news}" if news else ""))
    asked = [q for c in x.get("covers") or [] for q in c.get("asked") or [] if q]
    ev = [c["evidence"] for c in x.get("covers") or [] if c.get("evidence")]
    if asked:
        out.append("asked: " + "; ".join(asked[:4]))
    if ev:
        out.append("evidence: " + "; ".join(ev[:4]))
    elif x.get("notes"):
        out.append("evidence: " + "; ".join(f"{n.get('title', '')}: {n.get('did', '')}" for n in x["notes"][:4]))
    return "".join(f"\n    {o}" for o in out)


def _notes(parts):
    """{tag: {"title", "did", "stands"}} of the goals in the lists (the board's today.week_notes reads them the same way)."""
    out = {}
    for part in parts or []:
        for m in re.finditer(r"^## \[([^\]]+)\]\s*(.+?)\n(.*?)(?=^## \[|^# PART|\Z)", str(part), re.S | re.M):
            f = {k.strip().lower(): v.strip() for k, v in re.findall(r"^- \*\*([^*:]+):\*\*\s*(.+)$", m.group(3), re.M)}
            out[m.group(1).strip()] = {"title": m.group(2).strip(), "did": f.get("what they did", ""), "stands": f.get("where it stands", "")}
    return out


def old_notes(kn):
    """Each earlier idea's own notes from the last run, before its lists are replaced: {name: notes}."""
    try:
        notes = _notes(json.loads(WEEKS_TXT.read_text()).get("parts"))
    except (OSError, ValueError):
        notes = {}
    out = {}
    for i in kn["ideas"]:
        x = i.get("now") or {}
        ts = dict.fromkeys(t for c in x.get("covers") or [] for t in _tags(c.get("tags")))
        out[i["name"].lower()] = [notes[t] for t in ts if t in notes][:6] or x.get("notes") or []
    return out


def join_twins(agents):
    """The set sometimes gives one agent twice, once from the log and once as an earlier idea: one of each name, the one
    with work in the log first, what both cover joined."""
    first = {}
    for a in sorted(agents, key=lambda a: not a.get("covers")):
        k = first.setdefault(a["name"].strip().lower(), a)
        if k is a:
            continue
        for f in ("covers", "changes"):
            k[f] = (k.get(f) or []) + [x for x in a.get(f) or [] if x not in (k.get(f) or [])]
        k["options"] = k.get("options") or a.get("options") or []
        k["goals"] = list(dict.fromkeys((k.get("goals") or []) + (a.get("goals") or [])))
        k["days"] = sorted(set(k.get("days") or []) | set(a.get("days") or []))
        k["n_days"] = len(k["days"])
        if open_cases(a) and not open_cases(k):
            k["case"], k["shape"] = a["case"], "case"
    agents[:] = [a for a in agents if first[a["name"].strip().lower()] is a]


def keep_details(agents, kn, window):
    """An agent that was suggested before keeps what only older days showed: the days it was seen on (inside the weeks the
    page counts), when it was last worked on, and, with no work on it in this log, its notes and anything left blank."""
    by, notes = {i["name"].lower(): i for i in kn["ideas"]}, old_notes(kn)
    for a in agents:
        i = by.get(a["name"].lower())
        fresh = list(a.get("days") or [])
        a["last_seen"] = max(fresh + [i["last"] if i else ""], default="")
        if not i:
            continue
        x = i.get("now") or i.get("idea") or {}
        a["days"] = sorted(set(fresh) | (set(x.get("days") or []) & set(window)))
        a["n_days"] = len(a["days"])
        if fresh:
            continue
        a["notes"] = notes.get(a["name"].lower()) or []
        for k in ("topic", "keywords", "apps", "options", "goals", "stops", "why_specific", "business"):
            a[k] = a.get(k) or x.get(k) or a.get(k)
        if not (a.get("stakes") or {}).get("why") and (x.get("stakes") or {}).get("why"):
            a["stakes"] = _stakes(x["stakes"])
        if open_cases(x) and not ((a.get("case") or {}).get("list")):
            a["case"], a["shape"] = x["case"], "case"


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


def dismissed_text(xs):
    """The changes the person dismissed on a workflow, for the known list and the time pass."""
    if not xs:
        return ""
    return (" The person turned down these changes: " + "; ".join(x["what"].rstrip(".") + (f" ({x['why'].lower()})" if x.get("why") else "")
                                                                  for x in xs[-20:])
            + ". Never suggest them again, in these words or others.")


def missed_text(missed):
    """What the person said a workflow missed (its page's You missed this), for the set to weigh."""
    if not missed:
        return ""
    return " The person said it missed: " + "; ".join(f"{m['text']} ({m.get('at', '')[:10]})" for m in missed[-5:]) + "."


def known_text(kn, details=False):
    """The known list as the set reads it. details: each earlier idea with what the last run knew about it, and the ones
    gone quiet apart (for a run that picks from the log, which can't see older days)."""
    lines = ["EARLIER AGENT IDEAS"]
    lines += [f"- {i['name']}: {i['summary'] or '; '.join(o.get('do', '') for o in i['idea'].get('options') or [])}"
              + (" (worked on: has a deep dive)" if i["deep"] else "") + (idea_details(i) if details else "")
              for i in kn["ideas"] if not i.get("built_into") and not (details and i.get("quiet"))] or ["- none"]
    quiet = [i for i in kn["ideas"] if details and i.get("quiet") and not i.get("built_into")]
    if quiet:
        lines += ["", "GONE QUIET (earlier ideas with no work for weeks: only bring one back, under its name, if the log shows work on it)"]
        lines += [f"- {i['name']}: {i['summary']}" for i in quiet]
    lines += ["", "WORKFLOWS ALREADY BUILT (Delegate)"]
    lines += [f"- {w['skill']}" + (f" ({w['title']})" if w.get("title") else "") + f": {w['about']} Ran {w['runs']} times" + (f", last {w['last_run']}" if w["last_run"] else "")
              + (f"; scheduled {w['schedule']}" if w["schedule"] else "") + f"; last changed {w['changed']}." + checkin_text(w.get("checkins"))
              + (f" A case tracker; its own steps solve its kinds of case: {', '.join(w['case_kinds'])}"
                 + (f" (built from the ideas {', '.join(w['kind_agents'])}: work on these kinds improves this workflow,"
                    " never a separate agent)" if w.get("kind_agents") else "") + "." if w.get("case_kinds") else "")
              + (f" Built {w['built']} from the person's work up to then: hand work before {w['built']} is what it was built to"
                 " do, never an improvement; only work by hand after it, around it, is." if w.get("built") else "")
              + made_text(w.get("made")) + dismissed_text(w.get("dismissed"))
              + (f" What it picks up: {w['reads']}" if w.get("reads") else "")
              + missed_text(w.get("missed"))
              for w in kn["workflows"]] or ["- none"]
    lines += ["", "AUTOMATIONS SEEN OUTSIDE DELEGATE"]
    lines += [f"- {o['name']}: {o.get('what', '')} (seen {o.get('first', '')} to {o.get('last', '')})" for o in kn["outside"]] or ["- none"]
    if kn.get("looked"):
        lines += ["", "LOOKED INTO WITH THE USER, NOT AN AGENT (don't suggest these as agents again)"]
        lines += [f"- {x['text']}: {x['why']}" for x in kn["looked"]]
    return "\n".join(lines)


RECHECK_PROMPT = """One workflow the person built, and one goal from their recorded work that was judged
"already built" by it. The goal's notes show work done by hand after the workflow was built (its "Built"
time). Decide whether that later hand work is something the workflow should do and doesn't: a step it
got wrong, redid or took over, an item it would never pick up, or a promise it doesn't keep. Only work
in the workflow's own job, for the same business; never what it already does.

Reply with ONLY JSON: {"improves": true | false, "why": "<one line>", "already": "<what it does, one
line>", "missing": "<what it should do and doesn't, one line>", "summary": "<the change itself, under
16 words>", "changes": [{"touches": "<'the tracker', a kind of case's name as listed, 'what it reads',
or a new kind's name>", "adds": false, "what": "<under 12 words>", "read": "<only for 'what it reads':
the sender or subject words that would catch it, joined by +>", "seen": "<what the person did by hand
that shows it, with the day and time, under 18 words>"}]}. At most 4 changes, the biggest first; none
when "improves" is false.
"""


_COMMON = set("""about after again their there these those which while where would could should other first every
since still today until under before being doing makes takes reads keeps sends drafts finds works each items email
emails message messages person their what when with your yours from into over also only just more most than then
them they this that have been were will what""".split())


def _goal_notes(parts, tags):
    """The weekly note of each tag ("## [W2 #10] ..." up to the next one), joined."""
    out = []
    for part in parts:
        for m in re.finditer(r"^## \[([^\]]+)\].*?(?=^## \[|\Z)", str(part), re.S | re.M):
            if m.group(1).strip() in tags:
                out.append(m.group(0).strip())
    return "\n\n".join(out)


def _after_built(notes, built):
    """Whether the notes name a moment ("19 Dec 11:55") later than the workflow's Built time ("2026-12-19 10:58")."""
    try:
        b = dt.datetime.strptime(built[:16], "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return False
    for d, mo, h, mi in re.findall(r"\b(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{1,2})[:.](\d{2})\b", notes):
        try:
            t = dt.datetime.strptime(f"{b.year} {d} {mo} {h}:{mi}", "%Y %d %b %H:%M")
        except ValueError:
            continue
        if t > b:
            return True
    return False


def _wf_steps(w, cap=9000):
    """A workflow's own text, for a recheck: its SKILL.md from ## Trigger on, and its kind files. "" when unreadable."""
    import glob
    root = os.path.join(w.get("project") or "", ".claude", "skills", w["skill"])
    try:
        md = open(os.path.join(root, "SKILL.md"), encoding="utf-8").read()
    except OSError:
        return ""
    i = md.find("## Trigger")
    out = md[i if i >= 0 else 0:]
    for f in sorted(glob.glob(os.path.join(root, "kinds", "*.md"))):
        try:
            out += "\n\n" + open(f, encoding="utf-8").read()
        except OSError:
            pass
    return out[:cap]


def recheck_built(agents, cov, parts, kn, days_of, model=MODEL, log=print):
    """A goal whose notes show hand work after a workflow was built (one the set called "already built", or one built
    on the goal's days): the set sometimes reads a goal several workflows share as covered, or as one workflow's,
    against its own rule. Ask once per such workflow with no update yet, on its own, and add an "improves" agent when
    the later hand work is a change to it. -> the calls' cost."""
    wfs = {k.lower(): w for w in kn["workflows"] for k in (w["skill"], w.get("title") or "") if k}
    taken = {str(a.get("improves") or "").lower() for a in agents if a.get("status") == "improves"}
    todo = []
    for r in cov:
        why = str(r.get("why") or "")
        notes = _goal_notes(parts, set(_tags(r.get("tags"))))
        if not notes:
            continue
        named = [wfs.get(x.strip().lower()) for x in why.split(":", 1)[1].split(",")] if why.lower().startswith("already built:") else []
        days = set(days_of(_tags(r.get("tags"))))   # and any workflow built on the goal's days, before work in its notes
        same_day = [w for w in kn["workflows"] if (w.get("built") or "")[:10] in days]
        for w in {w["skill"]: w for w in reversed(named + same_day) if w}.values():   # one per skill (folders share names)
            n = w.get("title") or w["skill"]
            if not ({w["skill"].lower(), n.lower()} & taken) and _after_built(notes, w.get("built") or ""):
                todo.append((r, n, w, notes))   # each goal it may belong to: the first that shows a change wins
    def words(t):
        return {x for x in re.findall(r"[a-z][a-z'-]{4,}", t.lower())} - _COMMON
    def overlap(w, notes):   # distinctive words the goal shares with what the workflow does and picks up
        return len(words(" ".join([w.get("title") or "", w.get("about") or "", w.get("reads") or "", " ".join(w.get("case_kinds") or [])])) & words(notes))
    todo = sorted(((overlap(w, nt), r, n, w, nt) for r, n, w, nt in todo), key=lambda x: -x[0])
    cost = 0.0
    for sc, r, n, w, notes in [x for x in todo if x[0] >= 3][:8]:
        if {w["skill"].lower(), n.lower()} & taken:
            continue
        text, _, _, c = claude(model, SYSTEM, RECHECK_PROMPT + "\nTHE WORKFLOW:\n" + known_text({"ideas": [], "workflows": [w], "outside": []}).split("\n", 3)[-1]
                               + "\n\nITS STEPS, AS WRITTEN (what it really does; only what these say is already done):\n" + (_wf_steps(w) or "(not readable)")
                               + "\n\nTHE GOAL:\n" + notes, effort="medium")
        cost += c
        try:
            x = reply_json(text)
        except ValueError:
            continue
        log(f"  recheck {n}: {'improves' if x.get('improves') else 'covered'} ({str(x.get('why', ''))[:90]}) · ${c:.2f}")
        if not x.get("improves") or not x.get("changes"):
            continue
        ts = _tags(r.get("tags"))
        agents.append({"name": n, "status": "improves", "improves": n, "same_as": "", "already": x.get("already", ""),
                       "missing": x.get("missing", ""), "summary": x.get("summary", ""), "changes": x["changes"][:4],
                       "options": [{"do": c_.get("what", "")} for c_ in x["changes"][:4]], "shape": "case" if w.get("case_kinds") else "job",
                       "covers": [{"tags": ts, "asked": [], "evidence": x.get("why", "")}], "goals": [r.get("goal", "")],
                       "days": days_of(ts), "n_days": len(days_of(ts)), "kind": "general", "topic": "", "keywords": [], "apps": [],
                       "stakes": _stakes(None), "rechecked": True})
        if not r.get("agent"):
            r["agent"], r["why"] = n, ""   # the goal is this update's now
    return cost


def check_reads(agents, kn, log=print):
    """A change to what a workflow reads comes with the words that would catch it ("read"): test them on the emails
    the watcher has seen (the board's watch.py rule --check, in that workflow's folder) before it is shown, so the
    change says what the rule would wake it for. Words that would wake it for nothing new are dropped; the change stays."""
    import subprocess
    by_skill = {w["skill"]: w for w in kn["workflows"]}
    for a in agents:
        w = by_skill.get((a.get("target") or {}).get("name") or "")
        for c in a.get("changes") or []:
            rule = str(c.get("read") or "").strip()
            if not (w and rule and w.get("scripts") and w.get("project")):
                continue
            try:
                r = subprocess.run([sys.executable, "-I", os.path.join(w["scripts"], "watch.py"), "rule", w["skill"], rule, "--check"],
                                   cwd=w["project"], capture_output=True, text=True, timeout=60)
                b = json.loads(r.stdout).get("backtest")
            except (OSError, ValueError, subprocess.SubprocessError):
                b = None
            if b is None:
                continue
            c["read_check"] = {"seen": b["seen"], "would_wake": b["would_wake"], "new": b["new_wakes"], "examples": (b.get("new_examples") or b["examples"])[:3]}
            log(f"  read rule {rule!r} for {w['skill']}: {b['new_wakes']} new of {b['seen']} emails seen")
            if not b["new_wakes"]:
                c["read"] = ""   # catches nothing it doesn't already: the words are wrong, the change still stands


CHECK_PROMPT = """Someone built a workflow. Below is what it really does, as written, and changes suggested to it from
work they did by hand. Check each change against the text and the log. For each give:
- verdict: "keep" when the log shows the person doing it by hand AND the workflow's text doesn't already say to do it;
  "already" when its steps, kinds or rules already do it (also when it does it but asks first: doing a step's own job
  while the workflow waits is not a change); "not shown" only when log lines were given and contradict what "seen"
  claims, or show something else entirely at that time: a line that fits it in general terms (an email sent to a
  candidate) is enough, and no lines given is "keep";
  "not its job" when the item belongs to another workflow listed; "same" when it is part of another change in this
  list, from the same moment (word that one to cover both), or when ITS OWN RUNS ALREADY SUGGESTED it: the same
  moment, or the same change in other words.
- why: under 15 words.
- now: for "keep", what the workflow does today at that point, under 14 words, from its text, starting with a verb
  ("Offers a trial shift").
- what: for "keep", the change as an instruction to the workflow, under 14 words, starting with a verb and naming the
  situation it applies to ("Offer a phone call first when an applicant lacks one requirement"), never a description of
  what was seen. Say only what the hand work shows.
- did: for "keep", what the person did, corrected to what the log says, under 18 words, starting with a verb. Never add
  a thing, a person or a document the log lines don't have.

Reply with ONLY JSON: {"changes": [{"n": 1, "verdict": "", "why": "", "now": "", "what": "", "did": ""}]}"""


def _case_keys(kn):
    """{skill: the keys of the cases it keeps}, from each case workflow's own case file."""
    import glob
    out = {}
    for w in kn["workflows"]:
        own = str(w.get("from_agent") or "")
        for f in glob.glob(os.path.join(w.get("project") or "", ".delegate-data", "history", "work", "agent-*", "cases.json")) if own else []:
            if os.path.basename(os.path.dirname(f)) not in (f"agent-{own}", f"agent-{w.get('board_id')}"):
                continue
            try:
                d = json.loads(open(f, encoding="utf-8").read())
            except (OSError, ValueError):
                continue
            cs = d.get("cases") if isinstance(d, dict) else d
            cs = list(cs.values()) if isinstance(cs, dict) else cs or []
            out.setdefault(w["skill"], set()).update(str(c.get("key")).strip().lower() for c in cs if isinstance(c, dict) and c.get("key"))
    return out


def _names(text, key):
    """Whether the text names the case: its whole key, or the name before the key's first comma ("Amara Bello, …")."""
    return any(re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", text) for k in (key, key.split(",")[0].strip()) if len(k) >= 5)


def place_by_case(agents, kn, log=print):
    """A moment of hand work belongs to the workflow whose case file holds its case, whatever the set filed it under
    (a courier's note read for a customer's case is that case's, not a repair job's). Moves each such change to that
    workflow's update, or drops it when that workflow has none this run."""
    keys, mine = _case_keys(kn), {}
    for a in agents:
        if (a.get("target") or {}).get("kind") == "workflow":
            mine.setdefault(a["target"]["name"], a)
    for sk, a in list(mine.items()):
        stay = []
        for c in a.get("changes") or []:
            text = " ".join([str(x.get(k, "")) for x in c.get("seen") or [] for k in ("case", "did")]).lower()
            if any(_names(text, k) for k in keys.get(sk, ())):
                stay.append(c)
                continue
            other = next((o for o, ks in keys.items() if o != sk and any(_names(text, k) for k in ks)), None)
            if not other:
                stay.append(c)
            elif other in mine:
                mine[other]["changes"] = (mine[other].get("changes") or []) + [dict(c, touches="the tracker", step="", moved=True)]
                log(f"  moved to {other}: {c['what'][:70]}")
            else:
                log(f"  not {sk}'s case ({other}'s): {c['what'][:70]}")
        a["changes"] = stay


def _near(c, blocks, span=20, each=8):
    """The log's lines around each moment of a change, the closest in time first chosen: at most `each` a moment, in the
    log's own order. A moment with a day but no time gets that day's lines that share its words."""
    out = []
    for x in c.get("seen") or []:
        w = _when(x.get("at") or x.get("did", ""), int((blocks[-1]["_day"] if blocks else str(dt.date.today()))[:4]))
        if not w:
            continue
        day, t = str(w[0].date()), w[0].hour * 60 + w[0].minute
        mine = [b for b in blocks if b["_day"] == day]
        if not mine:   # an older day than the finder read: its blocks are still kept
            try:
                mine = [dict(b, _day=day) for b in review.read_blocks(w[0].date()) if b.get("first")]
            except (OSError, ValueError):
                mine = []
        words = {k for k in re.findall(r"[a-z0-9-]{4,}", (x.get("case", "") + " " + x.get("did", "")).lower())} - _COMMON
        def far(b):
            s, e = _hm(b.get("start")), _hm(b.get("end"))
            if s is None or not w[1]:
                return 0
            e = s if e is None else e
            return 0 if s <= t <= e else min(abs(s - t), abs(e - t))
        hit = lambda b: sum(k in _line(b, {}).lower() for k in words)
        near = [b for b in mine if far(b) <= span] if w[1] else [b for b in mine if hit(b) >= 2]
        pick = sorted(near, key=lambda b: (far(b) > 1, -hit(b), far(b)))[:each]
        out += [_line(b, {})[:900] for b in sorted(pick, key=lambda b: str(b.get("start")))]
    return list(dict.fromkeys(out))


def own_suggestions(w):
    """What the workflow's own runs already suggest and nobody has answered: the board lists them beside these."""
    f = os.path.join(w.get("project") or "", ".delegate-data", "history", "knowledge-suggestions", f"{w['skill']}.json")
    try:
        d = json.loads(open(f, encoding="utf-8").read())
    except (OSError, ValueError):
        return []
    xs = d if isinstance(d, list) else next((v for v in d.values() if isinstance(v, list)), []) if isinstance(d, dict) else []
    return [f"{x['text']}" + (f" (seen: {x['saw']})" if x.get("saw") else "") + "".join(f" · {e['case']}" for e in x.get("evidence") or [] if e.get("case"))
            for x in xs if isinstance(x, dict) and x.get("text") and x.get("status") == "new"]


def check_changes(agents, kn, blocks, model=MODEL, log=print):
    """Each suggested change, checked once more on its own: one call per workflow with its text as written and the log
    around each moment. The set reads a week and thirty listings at once, and offered what a workflow already does, or a
    note nobody wrote. Keeps what holds, with what the workflow does now beside it. A check that fails keeps the
    changes as they were. -> the calls' cost."""
    by_skill = {w["skill"]: w for w in kn["workflows"]}
    todo = [(a, by_skill[a["target"]["name"]]) for a in agents if a.get("changes") and (a.get("target") or {}).get("kind") == "workflow"
            and a["target"].get("name") in by_skill]
    others = lambda w: "\n".join(f"- {o.get('title') or o['skill']}: {str(o.get('about') or '')[:160]}" for o in kn["workflows"]
                                 if o is not w and o.get("project") == w.get("project"))

    def one(aw):
        a, w = aw
        steps = _wf_steps(w, 40000)
        if not steps:
            return 0.0
        rows = []
        for n, c in enumerate(a["changes"], 1):
            rows.append(f"{n}. {c['what']}" + (f" (at: {c['step']})" if c.get("step") else "") + "\n   seen: "
                        + "; ".join(" · ".join(str(x.get(k)) for k in ("case", "did", "at") if x.get(k)) for x in c.get("seen") or [])
                        + "\n   the log then:\n" + ("\n".join("     " + ln for ln in _near(c, blocks)) or "     (nothing in the days read)"))
        try:
            text, _, _, cost = claude(model, SYSTEM, CHECK_PROMPT + f"\n\nTHE WORKFLOW: {w.get('title') or w['skill']}\n{steps}"
                                      + real_hands() + f"\n\nTHE OTHER WORKFLOWS HERE:\n{others(w) or '- none'}\n\nITS OWN RUNS ALREADY SUGGESTED:\n"
                                      + ("\n".join("- " + x for x in own_suggestions(w)) or "- nothing") + "\n\nTHE CHANGES:\n" + "\n".join(rows),
                                      effort="medium", call="check changes")
        except Exception as e:  # noqa: BLE001
            log(f"  check of {w['skill']} failed, kept as they were: {str(e)[:90]}")
            return 0.0
        try:
            v = {int(x["n"]): x for x in reply_json(text).get("changes") or [] if str(x.get("n", "")).isdigit()}
        except (ValueError, AttributeError, TypeError):
            return cost
        apply_check(a, v, log)
        return cost
    with ThreadPoolExecutor(4) as ex:
        return sum(ex.map(one, todo))


def apply_check(agent, verdicts, log=print):
    """The verdicts on an agent's changes ({n: {verdict, now, what, did}}): the ones that hold, worded as an instruction."""
    keep = []
    for n, c in enumerate(agent["changes"], 1):
        x = verdicts.get(n)
        verdict = str((x or {}).get("verdict", "keep")).strip().lower()
        # words that wake it for more ("read") were tested on the emails seen, so only "already" drops such a change
        if verdict in ("already", "not shown", "not its job", "same"):
            log(f"  dropped ({verdict}): {c['what'][:60]} · {str(x.get('why', ''))[:80]}")
            continue
        if x:
            c = dict(c, now=str(x.get("now") or "").strip(), what=str(x.get("what") or c["what"]).strip())
            if x.get("did") and len(c.get("seen") or []) == 1:
                c["seen"] = [dict(c["seen"][0], did=str(x["did"]).strip())]
        keep.append(c)
    if len(keep) < len(agent["changes"]) or any(c.get("now") for c in keep):
        agent["options"] = [{"do": c["what"]} for c in keep]
        agent["missing"] = "; ".join(c["what"].rstrip(".") for c in keep)
        agent["summary"] = keep[0]["what"] if keep else ""
    agent["changes"], agent["checked"] = keep, True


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
    slug_name = {i["slug"]: i["name"] for i in kn["ideas"] if i.get("slug")}
    origin = {w["from_agent"]: w["skill"] for w in kn["workflows"] if w.get("from_agent")}   # idea folder -> the workflow it built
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
        if st == "improves" and kind == "workflow":   # a name kept from an earlier run that is another workflow's own idea
            mine = re.sub(r"[^a-z0-9]+", "-", a["name"].lower()).strip("-")[:60]   # (its folder built that one) would
            other = origin.get(mine)                                               # open that workflow's page and folder:
            own = slug_name.get(x.get("from_agent") or "")                         # the update takes the name of the idea
            if other and other != x.get("skill") and own and not any(b is not a and b["name"].lower() == own.lower() for b in agents):
                a["name"] = a["same_as"] = own                                     # its own workflow was built from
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
                    "for": str(c.get("for", "")).strip(), "seen": sn,
                    **{k: c[k] for k in ("read", "read_check", "now") if c.get(k)}})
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


ALREADY = "already does it"   # an agent whose every change was dropped (finish)


def carry(agents, kn, log, dropped=None, window=None):
    """Step 2b: an idea someone has worked on (a deep dive) that this run left out comes back as it was, marked. Picking
    from the log (`window`: the days the page counts), so does any earlier idea left out without a word: `dropped` is
    what the set named, with why. One gone quiet doesn't, nor one whose changes were all dropped because its workflow
    already does them: that is built, not an idea to build."""
    have = {a["name"].lower() for a in agents} | {x.strip().lower() for a in agents for x in a.get("absorbs") or []}
    said = {str(x.get("name", "")).strip().lower() for x in dropped or [] if isinstance(x, dict) and str(x.get("why", "")).strip()}
    built = {str(x.get("name", "")).strip().lower() for x in dropped or [] if isinstance(x, dict) and x.get("why") == ALREADY}
    on_page = lambda i: window is not None and i.get("now") and not i.get("built_into") and i["name"].lower() not in said
    back = [i for i in kn["ideas"] if (i["deep"] or on_page(i)) and i["name"].lower() not in have | built and i["idea"]
            and not (window is not None and i.get("quiet"))]
    notes = old_notes(kn) if window is not None else {}
    for i in back:
        x = (i.get("now") or i["idea"]) if window is not None else i["idea"]
        a = dict(x, name=i["name"], status="same", same_as=i["name"], carried=True, covers=[], changes=[])   # "same": no update to offer
        a.setdefault("stakes", _stakes(None))
        if window is not None:
            a["last_seen"], a["notes"] = i.get("last", ""), notes.get(i["name"].lower()) or []
            a["days"] = [d for d in a.get("days") or [] if d in window]
            a["n_days"] = len(a["days"])
            for k in ("minutes", "hands", "wait", "saved"):   # only the weeks the page counts over
                a[k] = {d: v for d, v in (a.get(k) or {}).items() if d in window}
        agents.append(a)
    if back:
        log(f"  carried: {', '.join(i['name'] for i in back)}")
    if window is not None and any(i.get("quiet") for i in kn["ideas"]):
        log(f"  gone quiet: {', '.join(i['name'] for i in kn['ideas'] if i.get('quiet'))}")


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
    if w.get("from_log"):   # picked from the log: there are no lists to go over again
        return run(model, log)
    log(f"the set again, from the weekly lists of {w['known'][0]} to {w['known'][-1]} · model {_find(model)}")
    return build(model, w["known"], w["parts"], {t: set(d) for t, d in w["tag_days"].items()}, 0.0, time.time(), log)


if __name__ == "__main__":
    (reassign if "--time" in sys.argv else recases if "--cases" in sys.argv else rebuild if "--set" in sys.argv else run)("opus" if "opus" in sys.argv else MODEL)
