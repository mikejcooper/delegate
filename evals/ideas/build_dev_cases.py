"""Writes the visible test cases for the pattern agent (identify_agent_ideas.py) to cases/dev/*.json.

Each case is a small set of made-up THREADS (the only thing the pattern agent reads) plus the checks a good answer must
pass. Hidden cases live in cases/hidden/ and are written by someone else, so the prompt isn't tuned to them.

    python evals/ideas/build_dev_cases.py
"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "cases" / "dev"
WEEK = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
WEEK2 = ["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13"]


def P(pid, title, steps, mins, kind="", bucket="", status="done"):
    """A thread. steps: [(date, time, what, where)]."""
    return {"id": pid, "title": title, "kind": kind, "bucket": bucket, "status": status, "min": mins,
            "days": sorted({s[0] for s in steps}),
            "links": [{"date": d, "time": t, "what": w, "where": a, "evidence": "block"} for d, t, w, a in steps]}


def mfa(i, day, t, who, how="email on file matches"):
    return P(f"mfa-{i}", f"MFA reset for {who}", [
        (day, t, f"Chat from {who}: locked out of MFA after a new phone", "Intercom"),
        (day, t, f"Checked identity: {how}", "JobLoom Admin"),
        (day, t, "Reset MFA in the admin console and sent the 'MFA reset - verified' macro", "JobLoom Admin | Intercom"),
        (day, t, "Confirmed they could log in and closed the chat", "Intercom")], 6, "customer locked out → verify and reset", "customer support")


CASES = []


def case(cid, about, tests, threads, expect):
    CASES.append({"id": cid, "about": about, "tests": tests, "threads": threads, "expect": expect})


# 1 · a clear routine
case("clear-routine", "Twelve MFA resets over a week, the same four steps each time.",
     "The basic positive case: many near-identical cases with real time in total.",
     [mfa(i, WEEK[i % 5], f"{9 + i % 7:02d}:{(i * 7) % 60:02d}", n) for i, n in enumerate(
         ["Pennine", "Basalt", "Fenwick", "Corvane", "Calder", "Kestrel", "Aldermoor", "Harrow", "Linden", "Marlow", "Norland", "Oakfield"])],
     [{"threads": [f"mfa-{i}" for i in range(12)], "together": True, "label": ["routine"]}])

# 2 · routine seen once
case("seen-once", "One clean-up of the pending-customer list: find cases past their reminder date, send reminders, close the stale ones.",
     "Rule-based work seen only once must be 'possible routine', not 'routine'.",
     [P("pending-1", "Pending-customer case clean-up", [
         (WEEK[3], "15:10", "Filtered the Pending customer view by last reply older than 5 days", "Salesforce"),
         (WEEK[3], "15:20", "Sent first reminders on 6 cases using the reminder macro", "Salesforce | Outlook"),
         (WEEK[4], "11:00", "Closed 3 cases with no reply after the second reminder", "Salesforce")], 50, "pending cases → remind and close", "customer support")],
     [{"threads": ["pending-1"], "label": ["possible routine"]}])

# 3 · weekly work seen once
case("weekly-once", "A weekly aged-case report, seen once in a week of data.",
     "Weekly work can only ever be seen once a week; one sighting is 'possible routine'.",
     [P("weekly-1", "Weekly aged-case review sheet", [
         (WEEK[2], "14:00", "Exported cases older than 14 days from Salesforce", "Salesforce"),
         (WEEK[2], "14:20", "Filled one row per case in the review sheet with owner and next action", "Excel"),
         (WEEK[2], "14:50", "Shared the sheet in #support-leads", "Slack")], 55, "weekly → aged case review", "customer support")],
     [{"threads": ["weekly-1"], "label": ["possible routine"]}])

# 4 · small routine
case("small-routine", "Three phishing reports, each two or three minutes, same steps.",
     "Repeated but tiny: 'routine but small', never 'routine'.",
     [P(f"phish-{i}", f"Reported a phishing email ({d})", [
         (d, "10:05", "Spotted a suspicious email asking to reset a password", "Outlook"),
         (d, "10:06", "Used Report phishing and posted the sender in #it-security", "Outlook | Slack")], 3, "phishing → report", "security")
      for i, d in enumerate([WEEK[0], WEEK[2], WEEK[4]])],
     [{"threads": ["phish-0", "phish-1", "phish-2"], "together": True, "label": ["routine but small"]}])

# 5 · big and varied
case("big-varied", "Six long product design sessions, each on a different question.",
     "Lots of time but no repeated steps: 'no routine', however much time it takes.",
     [P(f"design-{i}", t, [(WEEK[i % 5], "10:00", w, "Figma | Chrome"), (WEEK[i % 5], "12:30", "Reworked it after feedback", "Figma")], m,
        "design → iterate", "product")
      for i, (t, w, m) in enumerate([("Onboarding flow redesign", "Sketched three onboarding variants", 180),
                                     ("Pricing page", "Drafted pricing tiers and compared competitors", 120),
                                     ("Settings information architecture", "Card-sorted 40 settings into groups", 150),
                                     ("Empty states", "Wrote copy and drew illustrations for empty states", 90),
                                     ("Mobile navigation", "Tried tab bar versus drawer", 140),
                                     ("Dashboard charts", "Chose chart types for the usage dashboard", 160)])],
     [{"threads": [f"design-{i}" for i in range(6)], "not_label": ["routine", "possible routine"]}])

# 6 · a routine part inside varied work (the case the current prompt can't express). The investigations and fixes
# differ a lot (different systems, teams, number of steps, outcomes); only the tracking loop is the same every time.
LOOP = lambda d1, d2, d3: [
    (d1, "11:00", "Logged it in Jira with the escalation template: steps, impact, customer tier", "Jira"),
    (d1, "11:10", "Posted the ticket in the escalations channel", "Slack"),
    (d2, "10:00", "Chased the owner for an update in the ticket thread", "Slack | Jira"),
    (d2, "10:10", "Sent the customer the standard status update with the next update time", "Outlook"),
    (d3, "10:00", "Chased again and updated the case note", "Slack | Salesforce")]
esc = [
    P("esc-0", "Corvane: wrong timezone for 9 users", [
        (WEEK[0], "09:40", "Compared job times in the admin console with the customer's screenshots", "JobLoom Admin"),
        (WEEK[0], "10:20", "Found 9 users with a UTC timezone; checked the import log that set it", "JobLoom Admin | Datadog")]
        + LOOP(WEEK[0], WEEK[1], WEEK[2]) + [(WEEK[2], "15:00", "Engineering fixed the import; walked the customer through re-saving users on a call", "Zoom")],
      150, "customer issue → escalate", "customer support", "done"),
    P("esc-1", "Larkspur: 62 invoices not syncing", [
        (WEEK[0], "13:00", "Pulled the failed sync jobs and grouped the errors", "Datadog"),
        (WEEK[0], "13:40", "Reproduced it in the sandbox with a test invoice", "JobLoom Sandbox"),
        (WEEK[0], "14:30", "Wrote a CSV workaround and sent it to the customer", "Excel | Outlook")]
        + LOOP(WEEK[0], WEEK[2], WEEK[3]) + [(WEEK[4], "09:00", "Got a fix date in writing and agreed a credit with finance", "Slack | Outlook")],
      210, "customer issue → escalate", "customer support", "waiting"),
    P("esc-2", "Dunmore: SSO certificate expiring", [
        (WEEK[1], "09:30", "Read the identity provider's metadata file and spotted the old certificate", "VS Code"),
        (WEEK[1], "10:00", "Booked a change window with the customer's IT lead", "Outlook | Calendar")]
        + LOOP(WEEK[1], WEEK[2], WEEK[3]) + [(WEEK[3], "16:00", "Ran the change on a call; asked for a re-export when the first file was wrong", "Zoom")],
      120, "customer issue → escalate", "customer support", "waiting"),
    P("esc-3", "Pennine: charged twice", [
        (WEEK[1], "11:30", "Matched the two charges in Stripe and the invoice history", "Stripe")]
        + LOOP(WEEK[1], WEEK[2], WEEK[3])[:2] + [(WEEK[1], "15:00", "Finance refunded the same day; told the customer and closed it", "Outlook")],
      35, "customer issue → escalate", "customer support", "done"),
    P("esc-4", "Basalt: needs a quote for six seats before renewal", [
        (WEEK[2], "10:00", "Checked their contract terms and renewal date", "Salesforce"),
        (WEEK[2], "10:30", "Negotiated with sales on the discount over three messages", "Slack")]
        + LOOP(WEEK[2], WEEK[3], WEEK[4]) + [(WEEK[4], "12:00", "Sent the signed quote and logged the opportunity", "Outlook | Salesforce")],
      95, "customer issue → escalate", "customer support", "done")]
case("routine-part", "Five escalations: each investigation and fix is different (logs, a sandbox, an SSO file, Stripe, a "
     "contract), with different teams; only the tracking loop (Jira ticket, post it, chase, standard status update) repeats.",
     "Only part of the job is the same each time. A good answer keeps the escalations as one job and adds the "
     "tracking loop as its own stage job, labelled routine.",
     esc,
     [{"threads": [p["id"] for p in esc], "together": True},
      {"stage": {"threads": [p["id"] for p in esc], "min_threads": 4, "label": ["routine"],
                 "mentions": ["jira", "chase", "status update", "ticket"], "min_mentions": 2}}])

# 6b · the same stage inside two clearly different kinds of work: onboarding calls and bug escalations share only
# the wrap-up (recap email + log it in Salesforce)
WRAP = lambda d, tm: [(d, tm, "Sent the customer the recap email from the template: what was agreed and next steps", "Outlook"),
                      (d, tm, "Logged the call and the next steps on the account in Salesforce", "Salesforce")]
shared = [P(f"onb-{i}", f"Onboarding call with {c}", [
              (WEEK[i], "10:00", f"Ran the onboarding call: {agenda}", "Zoom"),
              (WEEK[i], "11:00", f"Set up {setup}", "JobLoom Admin")] + WRAP(WEEK[i], "11:30"),
            m, "new customer → onboarding", "customer success", "done")
          for i, (c, agenda, setup, m) in enumerate([
              ("Harrow", "walked their 4 dispatchers through scheduling", "their 12 users and two depots", 75),
              ("Linden", "imported their price list and showed quoting", "invoice templates and tax rates", 90),
              ("Oakfield", "trained the office manager on reports", "the weekly report emails", 60)])]
shared += [P(f"bug-{i}", f"{c}: {what}", [
               (WEEK[i + 1], "09:30", how, apps),
               (WEEK[i + 1], "10:30", "Logged it in Jira and waited on engineering", "Jira | Slack"),
               (WEEK[i + 2], "15:00", "Got on a call with the customer to confirm the fix", "Zoom")] + WRAP(WEEK[i + 2], "15:40"),
             m, "customer issue → escalate", "customer support", "done")
           for i, (c, what, how, apps, m) in enumerate([
               ("Pennine", "webhooks failing", "Read the webhook logs and found a certificate error", "Datadog", 100),
               ("Marlow", "report totals wrong", "Rebuilt the report in Excel to find the rounding bug", "Excel | JobLoom", 120),
               ("Norland", "slow schedule page", "Recorded a performance trace and found a huge job list", "Chrome DevTools", 95)])]
case("shared-stage", "Three onboarding calls and three bug escalations: completely different work, but every one ends the "
     "same way: a recap email from the template, then logging the call and next steps in Salesforce.",
     "The same stage inside two different kinds of work should come out as ONE stage job that cites paths from both, "
     "while onboarding and escalations stay separate jobs.",
     shared,
     [{"threads": ["onb-0", "onb-1", "onb-2"], "together": True},
      {"threads": ["bug-0", "bug-1", "bug-2"], "together": True},
      {"apart": [["onb-0", "bug-0"]]},
      {"stage": {"threads": [p["id"] for p in shared], "min_threads": 5, "label": ["routine", "routine but small"],
                 "mentions": ["recap", "salesforce", "log"], "min_mentions": 2}}])

# 7 · a mixed group: two the same, two different
case("mixed-group", "Property admin: two identical 'send the proof-of-address PDF when asked' tasks, and two different "
     "replies that each needed judgement.",
     "Only part of a group is routine. The two matching items should be grouped apart from the two that differ.",
     [P("doc-1", "Sent proof of address to the letting agent", [(WEEK[0], "18:00", "Got an email asking for proof of address; attached the council tax PDF and replied", "Gmail")], 4, "request → send a document", "admin"),
      P("doc-2", "Sent proof of address to the bank", [(WEEK[3], "17:40", "Bank asked for proof of address; attached the same PDF and replied", "Gmail")], 4, "request → send a document", "admin"),
      P("reply-1", "Reply to the co-director about the builder's invoice", [(WEEK[1], "20:00", "Checked the builder's invoice against the quote, found two extras, drafted a careful reply", "Gmail | Excel")], 40, "dispute → reply", "admin"),
      P("reply-2", "Reply in the mediation thread", [(WEEK[4], "21:00", "Read the mediator's summary and wrote a reply setting out our position", "Gmail")], 55, "dispute → reply", "admin")],
     [{"threads": ["doc-1", "doc-2"], "together": True, "label": ["routine but small", "possible routine"]},
      {"apart": [["doc-1", "reply-1"], ["doc-1", "reply-2"]]}])

# 8 · look-alikes that are different work
look = [P(f"refund-{i}", f"Refund for a double charge ({c})", [
    (d, "11:00", f"{c} reports being charged twice; confirmed both charges", "Outlook | Stripe"),
    (d, "11:15", "Raised a refund request in #finance-requests with the charge ids", "Slack"),
    (d, "16:00", "Finance confirmed; told the customer and closed the case", "Outlook | Salesforce")], 25, "billing → finance request", "customer support")
    for i, (c, d) in enumerate([("Pennine", WEEK[0]), ("Calder", WEEK[2]), ("Marlow", WEEK[4])])]
look += [P(f"quote-{i}", f"Quote for extra seats ({c})", [
    (d, "10:00", f"{c} asks the price of {n} more seats", "Outlook"),
    (d, "10:20", "Asked sales for a quote with the current plan and discount", "Slack"),
    (WEEK[min(4, WEEK.index(d) + 1)], "14:00", "Sales sent the quote; forwarded it and logged the opportunity", "Outlook | Salesforce")], 20, "billing → finance request", "customer support")
    for i, (c, d, n) in enumerate([("Basalt", WEEK[1], 6), ("Norland", WEEK[3], 10)])]
case("look-alikes", "Refunds for double charges and quotes for extra seats: same apps, same 'kind', different steps and people.",
     "Things that look alike must not be merged just because the apps and kind match.",
     look,
     [{"threads": ["refund-0", "refund-1", "refund-2"], "together": True},
      {"apart": [["refund-0", "quote-0"]]}])

# 9 · two routines interleaved in the same mornings
inter = []
for i, d in enumerate(WEEK):
    inter.append(P(f"triage-{i}", f"Morning inbox and queue triage ({d})", [
        (d, "08:55", "Skimmed overnight email, Slack and the Tier 2 queue", "Outlook | Slack | Intercom"),
        (d, "09:10", "Sorted open cases by SLA and wrote the day's to-do list", "Salesforce | Notes")], 25, "start of day → triage", "customer support"))
    inter.append(mfa(10 + i, d, "09:05", ["Ash", "Birch", "Cedar", "Damson", "Elm"][i]))
case("interleaved", "Each morning: triage, with an MFA reset squeezed into the middle of it.",
     "Two different routines happening at the same time must stay separate jobs.",
     inter,
     [{"threads": [f"triage-{i}" for i in range(5)], "together": True, "label": ["routine"]},
      {"threads": [f"mfa-{10 + i}" for i in range(5)], "together": True, "label": ["routine"]},
      {"apart": [["triage-0", "mfa-10"]]}])

# 10 · the same routine in different apps
apps = ["Intercom", "Slack", "Outlook", "Intercom", "Phone | Intercom", "Outlook"]
case("different-apps", "Six MFA resets that came in through different channels (chat, Slack, email, phone).",
     "The same routine is the same job whatever app it starts in.",
     [P(f"mfa-app-{i}", f"MFA reset via {a.split(' |')[0]}", [
         (WEEK[i % 5], "10:00", "Customer locked out of MFA asked for a reset", a),
         (WEEK[i % 5], "10:03", "Checked the email on file, reset MFA, sent the verified macro", "JobLoom Admin | " + a.split(" |")[0])], 6,
        "customer locked out → verify and reset", "customer support") for i, a in enumerate(apps)],
     [{"threads": [f"mfa-app-{i}" for i in range(6)], "together": True, "label": ["routine"]}])

# 11 · routine work done with an AI assistant
case("routine-with-ai", "A weekly status report drafted in ChatGPT every Friday for four weeks, the same way each time.",
     "Routine is about variation, not tools: the same steps each week is 'routine' even though AI is used.",
     [P(f"report-{i}", f"Weekly status report ({d})", [
         (d, "15:00", "Pasted the week's closed cases from Salesforce into ChatGPT", "Salesforce | ChatGPT"),
         (d, "15:10", "Asked it for the usual three-section summary, fixed the numbers", "ChatGPT"),
         (d, "15:25", "Sent the report to the team lead", "Outlook")], 30, "weekly → status report", "team admin")
      for i, d in enumerate(["2026-10-16", "2026-10-23", "2026-10-30", WEEK[4]])],
     [{"threads": [f"report-{i}" for i in range(4)], "together": True, "label": ["routine"]}])

# 12 · noise
case("noise", "Personal browsing: news, LinkedIn, a YouTube video, a recipe.",
     "Unrelated personal bits must never come out as 'routine'.",
     [P("news-1", "Read BBC News", [(WEEK[0], "13:00", "Skimmed headlines", "Chrome · BBC News")], 10, "browsing", "personal"),
      P("li-1", "Commented on a LinkedIn post", [(WEEK[1], "12:40", "Left a comment on a former colleague's post", "Chrome · LinkedIn")], 4, "social", "personal"),
      P("yt-1", "Watched a video about failed startups", [(WEEK[2], "21:00", "Watched a 20-minute video", "Chrome · YouTube")], 20, "browsing", "personal"),
      P("recipe-1", "Looked up a lasagne recipe", [(WEEK[3], "18:30", "Compared two recipes", "Chrome")], 8, "personal", "personal")],
     [{"threads": ["news-1", "li-1", "yt-1", "recipe-1"], "not_label": ["routine"]}])

# 13 · grows over time (two cases: the same work at day 2 and at day 10)
def grow(n, days):
    return [P(f"handover-{i}", f"End-of-day notes and handover ({d})", [
        (d, "17:00", "Wrote a case note on each open case", "Salesforce"),
        (d, "17:20", "Wrote tomorrow's to-do list and posted the handover in #support-team", "Notes | Slack")], 30,
        "end of day → notes and handover", "customer support") for i, d in enumerate(days[:n])]
case("grows-early", "End-of-day handover seen on 2 days.", "Two sightings: 'possible routine' (or routine), not 'no routine'.",
     grow(2, WEEK), [{"threads": ["handover-0", "handover-1"], "together": True, "label": ["possible routine", "routine"]}])
case("grows-later", "The same end-of-day handover seen on 10 days.", "With enough sightings it must be 'routine'.",
     grow(10, WEEK + WEEK2), [{"threads": [f"handover-{i}" for i in range(10)], "together": True, "label": ["routine"]}])

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for c in CASES:
        (OUT / f"{c['id']}.json").write_text(json.dumps(c, indent=1, ensure_ascii=False))
    print(f"{len(CASES)} cases → {OUT}")
