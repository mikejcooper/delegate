#!/usr/bin/env python3
"""Test of the agent finder's link between a built case tracker and the ideas for its kinds (mac/agent_ideas.py
built_into, known_text, settle). Made-up ideas and workflows only; nothing real is read or written.

  1  a tracker built from its idea, with one kind: the kind's job idea is built into that workflow, even when its
     kind is worded differently ("Product fault claims" for "Product faults")
  2  an idea of another case type, or a tracker of its own, is never built into it
  3  with two kinds, only the idea whose kind matches is built into it
  4  the finder's list names the kind's idea under the workflow, not among the earlier ideas
  5  the tracker and the kind's idea both changing the workflow come back as one change, the options and what's
     missing joined, the idea named as taken in, and its goals renamed to the tracker
  6  the kind's idea alone (no tracker this run) still changes the workflow, as it is
  7  a kind's idea that names no target still changes the tracker's workflow
  8  an update that kept a name from an earlier run, where that name's idea built another workflow (one business's
     "Customer cases" now changing another business's tracker), takes the name of the idea its own workflow was
     built from, so its page and folder are its own workflow's; an update named for its own workflow's idea keeps it

    python3 -I test_built_into.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAC = os.path.join(os.path.dirname(os.path.dirname(HERE)), "mac")
os.environ["DAY_RECORDER_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, MAC)
import agent_ideas as A  # noqa: E402

fails = []


def check(n, cond, what):
    print(("ok  " if cond else "FAIL") + f" {n}  {what}")
    if not cond:
        fails.append(n)


def wf(kinds, **kw):
    return dict({"skill": "workflow-new-warranty-claims", "title": "Warranty claims", "about": "Keeps claims moving.",
                 "runs": 0, "last_run": "", "schedule": "", "changed": "2026-12-14", "published": False, "tries": 0,
                 "from_agent": "warranty-claims", "case_kinds": kinds}, **kw)


def ideas():
    return [{"name": "Warranty claims", "summary": "", "deep": True, "built": True, "slug": "warranty-claims",
             "idea": {"shape": "case", "case": {"type": "Warranty claims"}}},
            {"name": "Answer warranty claims", "summary": "", "deep": False, "built": False,
             "idea": {"shape": "job", "case_type": "Warranty claims", "case_kind": "Product fault claims"}},
            {"name": "Prepare dispute replies", "summary": "", "deep": False, "built": False,
             "idea": {"shape": "job", "case_type": "Disputes", "case_kind": "Demands"}}]


# 1, 2
I, W = ideas(), [wf(["Product faults"])]
A.built_into(I, W)
check(1, I[1].get("built_into") == "workflow-new-warranty-claims" and W[0].get("kind_agents") == ["Answer warranty claims"],
      "the kind's idea is built into the tracker's workflow")
check(2, not I[0].get("built_into") and not I[2].get("built_into"), "the tracker itself and another case type are not")

# 3
I2 = ideas() + [{"name": "Chase supplier claims", "summary": "", "deep": False, "built": False,
                 "idea": {"shape": "job", "case_type": "Warranty claims", "case_kind": "Supplier returns"}}]
A.built_into(I2, [wf(["Product faults", "Late deliveries"])])
check(3, I2[1].get("built_into") and not I2[3].get("built_into"), "two kinds: only the matching idea is built in")

# 4
kn = {"ideas": I, "workflows": W, "outside": [], "looked": []}
t = A.known_text(kn)
early = t.split("WORKFLOWS ALREADY BUILT")[0]
check(4, "Answer warranty claims" not in early and "built from the ideas Answer warranty claims" in t
      and "Product faults" in t, "the list names it under the workflow")

# 5
agents = [{"name": "Warranty claims", "status": "improves", "improves": "workflow-new-warranty-claims", "shape": "case",
           "options": [{"do": "Keep every claim's owner"}], "missing": "Tracking what's owed.", "days": ["2026-12-14"],
           "goals": ["g1"], "covers": [{"tags": ["W2 #7"]}]},
          {"name": "Answer warranty claims", "status": "improves", "improves": "workflow-new-warranty-claims",
           "shape": "job", "options": [{"do": "Check past claims"}, {"do": "keep every claim's owner"}],
           "missing": "Checking past claims.", "days": ["2026-12-13"], "goals": ["g2"], "covers": [{"tags": ["W2 P27"]}]}]
ren = A.settle(agents, kn)
a = agents[0] if len(agents) == 1 else {}
check(5, len(agents) == 1 and a.get("name") == "Warranty claims" and [o["do"] for o in a["options"]] == ["Keep every claim's owner", "Check past claims"]
      and a["missing"] == "Tracking what's owed; Checking past claims." and a["absorbs"] == ["Answer warranty claims"]
      and a["days"] == ["2026-12-13", "2026-12-14"] and ren.get("answer warranty claims") == "Warranty claims",
      "one change to the workflow, the two joined")

# 6
one = [{"name": "Answer warranty claims", "status": "improves",
       "improves": "workflow-new-warranty-claims", "shape": "job", "options": [], "missing": "Checking past claims."}]
A.settle(one, kn)
check(6, len(one) == 1 and one[0]["status"] == "improves" and one[0]["target"]["name"] == "workflow-new-warranty-claims",
      "alone, it still changes the workflow")

# 7
none = [{"name": "Answer warranty claims", "status": "same", "same_as": "Answer warranty claims", "shape": "job",
         "options": [], "missing": ""}]
A.settle(none, kn)
check(7, none[0]["status"] == "improves" and none[0]["target"]["name"] == "workflow-new-warranty-claims",
      "naming no target, it changes the tracker's workflow")

# 8
kn8 = {"ideas": [{"name": "Acme customer cases", "summary": "", "deep": True, "built": True, "slug": "acme-customer-cases",
                  "idea": {"shape": "case"}},
                 {"name": "Repair jobs", "summary": "", "deep": True, "built": True, "slug": "repair-jobs", "idea": {"shape": "case"}},
                 {"name": "Customer cases", "summary": "", "deep": False, "built": False, "idea": {"shape": "case"}}],
       "workflows": [wf([], skill="workflow-new-customer-cases", title="Customer cases", from_agent="customer-cases"),
                     wf([], skill="workflow-new-acme-cases", title="Acme customer cases", from_agent="acme-customer-cases"),
                     wf([], skill="workflow-new-repair-jobs", title="Repair jobs", from_agent="repair-jobs")],
       "outside": [], "looked": []}
up = [{"name": "Customer cases", "status": "improves", "improves": "workflow-new-acme-cases", "shape": "case", "options": [], "missing": ""},
      {"name": "Repair jobs", "status": "improves", "improves": "workflow-new-repair-jobs", "shape": "case", "options": [], "missing": ""}]
ren8 = A.settle(up, kn8)
check(8, up[0]["name"] == "Acme customer cases" and up[0]["target"]["name"] == "workflow-new-acme-cases"
      and ren8.get("customer cases") == "Acme customer cases" and up[1]["name"] == "Repair jobs",
      "an update kept another workflow's idea name: renamed to its own workflow's idea")

# 9
w9 = wf([], skill="workflow-new-candidates", title="Candidates", reads="Woken only by emails whose sender or subject has: application:.",
        missed=[{"text": "a job email with no Application: subject", "at": "2026-12-19T14:05:18"}])
t9 = A.known_text({"ideas": [], "workflows": [w9], "outside": []})
stub = tempfile.mkdtemp()
with open(os.path.join(stub, "watch.py"), "w") as fh:   # the board's watch.py rule --check, as it answers
    fh.write("import json,sys\nn={'barista':1}.get(sys.argv[3],0)\n"
             "print(json.dumps({'backtest':{'seen':31,'would_wake':n,'new_wakes':n,'examples':['Barista job?'][:n],'new_examples':['Barista job?'][:n]}}))\n")
w9.update(scripts=stub, project=stub)
ag9 = [{"name": "Candidates", "target": {"name": "workflow-new-candidates"},
        "changes": [{"what": "Also pick up job emails", "read": "barista"}, {"what": "Also pick up others", "read": "zzz"}]}]
A.check_reads(ag9, {"workflows": [w9]}, log=lambda *_: None)
c9 = ag9[0]["changes"]
check(9, "What it picks up: Woken only by" in t9 and "said it missed: a job email" in t9
      and c9[0]["read_check"]["new"] == 1 and c9[0]["read"] == "barista" and c9[1]["read"] == "",
      "the finder sees what a workflow picks up and what it missed; a read rule is tested, words catching nothing new dropped")

# 10
check(10, A._after_built("On 19 Dec 11:55 you handled a repeat fault", "2026-12-19 10:58")
      and not A._after_built("On 19 Dec 10:05 you replied", "2026-12-19 10:58")
      and A._goal_notes(["## [W2 #1] A\n- x\n## [W2 #2] B\n- y"], {"W2 #2"}).startswith("## [W2 #2] B"),
      "a goal called already built is rechecked only for hand work after the build")

# 11
import bundle  # noqa: E402
under = [{"app": "Notion", "title": "Ops", "text": "Set up   [9 BW-20 Clicking   Brew Scale • Claude is using your computer December 10"}]
chat = [{"app": "Claude", "title": "Claude", "text": "• Claude is using your computer"},
        {"app": "Notion", "title": "Ops", "text": 'the recorder sees "Claude is using your computer" on screen'}]
check(11, bundle.claude_driving({"app": "Notion"}, under) and not bundle.claude_driving({"app": "Notion"}, chat)
      and not bundle.claude_driving({"app": "Claude"}, under),
      "a capture under Claude's banner is Claude's; a chat quoting the words is not")

# 12
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import new_workflow  # noqa: E402
import search  # noqa: E402
check(12, new_workflow.watch_words("Crema Tech FlowRight Spark") == "Crema, Tech, FlowRight, Spark"
      and new_workflow.watch_words("acme + order, bid deadline") == "acme + order, bid deadline"
      and search._fts("espresso leak visit") == '"espresso" "leak" "visit"*'
      and search._fts("espresso leak", any_word=True) == '"espresso"* OR "leak"*',
      "run-together watch words become groups; memory search can fall back to any word")

# 13
import agent_build  # noqa: E402
check(13, agent_build._sub("Add it to {shared}/due.json; notes in {work}", "`work`/x", "`work`/agent-y")
      == "Add it to the kept `due.json`; notes in `work`/x",
      "a kept file named in a step reads as the kept file, with no folder path")

# 14
K = [{"label": "Faults", "steps": [{"label": "Customer reports fault"}, {"label": "Reply"}, {"label": "Send it"}]}]
rows = [{"key": "A-1", "kind": "faults", "step": "Send it", "trail": [
            {"step": "reply", "at": "2026-01-02T10:05", "text": "You replied", "where": "Outlook"},
            {"step": "Customer reports fault", "at": "2026-01-02T10:00", "text": "Emailed"}]},
        {"key": "A-2", "kind": "Faults", "step": "Customer reports fault"},
        {"key": "B-1", "kind": "Other", "step": "x"}]
ok = agent_build.seed_trails(rows, K) is None
t = rows[0]["trail"]
missing = agent_build.seed_trails([{"key": "A-3", "kind": "Faults", "step": "Reply"}], K)
off = agent_build.seed_trails([{"key": "A-4", "kind": "Faults", "status": "closed",
                                "trail": [{"step": "Refund", "text": "x"}]}], K)
check(14, ok and [x["step"] for x in t] == ["Customer reports fault", "Reply"] and t[1]["run"] == "memory"
      and t[1]["details"] == [["Seen in", "Outlook"]] and "trail" not in rows[1]
      and missing and "A-3" in missing and off and "Refund" in off,
      "a tracker's first cases carry what was seen at each step; one past its first step without it is refused")

print("all passed" if not fails else f"{len(fails)} failed: {fails}")
sys.exit(1 if fails else 0)
