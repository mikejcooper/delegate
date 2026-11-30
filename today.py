"""Today page: what you worked on by day / week / month, and the agent suggestions that came from that work.

Served by ai_tasks_page at /today. The page (today.html) fetches /today-data, which is built here from the
memory files on every request: time blocks, day digests, work types and the agent items in the registry.
No AI calls here."""
import datetime as dt
import json
from pathlib import Path

import memory_build as M
import review
from workflows import claude

PAGE = Path(__file__).resolve().parent / "today.html"
from describe import DATA_DIR
PAUSED = DATA_DIR / "paused"                   # the recorder checks this file every loop (recorder.py)
DECISIONS = review.REG / "decisions.json"     # agent id -> "setup" | "watch" | "dismiss"
CHOICES = ("setup", "watch", "dismiss")


def _hm(s):
    h, m = s.split(":")[:2]
    return int(h) * 60 + int(m)


def _sim_name(day):
    mk = M.day_dir(day) / "SIMULATED.json"
    if not mk.exists():
        return None
    try:
        return json.loads(mk.read_text()).get("sim") or "simulated"
    except Exception:
        return "simulated"


def day_steps(day, threads):
    """The day's steps (the facts: when, which app, what) with the thread each belongs to, if threaded."""
    ddir = M.day_dir(day)
    if not (ddir / "steps.tsv").exists():
        return []
    rows = [l.split("\t") for l in (ddir / "steps.tsv").read_text().splitlines()]
    rows = [f for f in rows if len(f) >= 3 and f[0][:2].isdigit()]
    tids = {}
    if (ddir / "step_threads.tsv").exists():                    # written in the same order as steps.tsv
        for k, l in enumerate((ddir / "step_threads.tsv").read_text().splitlines()):
            f = l.split("\t")
            if len(f) >= 3:
                tids[k] = f[2].strip()
    out = []
    for k, f in enumerate(rows):
        a, _, b = f[0].replace("-", "–").partition("–")
        try:
            s = _hm(a.strip())
            e = _hm(b.strip()) if b.strip()[:2].isdigit() else s + 1
        except ValueError:
            continue
        th = threads.get(tids.get(k, ""))
        out.append([s, max(s + 1, e), f[1], f[2], th["title"] if th else ""])
    return out


def memory_days():
    out = []
    return M.all_days()


def day_segments(day, area_index):
    """Non-overlapping [start_min, end_min, area_index] runs. Each minute is counted once: where blocks
    overlap, the one that started later wins (same rule as Surface's By hour view)."""
    owner = {}
    for b in sorted(review.read_blocks(day), key=lambda b: b["start"]):
        try:
            s, e = _hm(b["start"]), _hm(b["end"])
        except ValueError:
            continue
        for m in range(s, max(s + 1, e)):
            owner[m] = area_index(b["area"])
    segs = []
    for m in sorted(owner):
        i = owner[m]
        if segs and segs[-1][1] == m and segs[-1][2] == i:
            segs[-1][1] = m + 1
        else:
            segs.append([m, m + 1, i])
    return segs


def load_decisions():
    try:
        return json.loads(DECISIONS.read_text())
    except Exception:
        return {}


def set_decision(agent_id, choice):
    assert choice in CHOICES and (review.ITEMS / f"{agent_id}.json").exists()
    d = load_decisions()
    d[agent_id] = {"choice": choice, "at": dt.datetime.now().isoformat(timespec="seconds")}
    DECISIONS.write_text(json.dumps(d, indent=1))


def agents():
    decisions = load_decisions()
    out = []
    for it in review.load_items().values():
        if it.get("type") != "agent":
            continue
        card = it.get("card") or {}
        out.append({
            "id": it["id"], "name": card.get("name") or it.get("name", it["id"]), "area": it.get("area", ""),
            "maturity": card.get("maturity") or it.get("maturity") or "emerging",
            "created": it.get("created") or it.get("first_seen"),
            "dates": sorted({r["date"] for r in it.get("runs", []) if r.get("date")}),
            "summary": card.get("summary") or it.get("summary", ""),
            "signals": it.get("signals", []),
            "watches": card.get("watches", []), "keeps": card.get("keeps", []),
            "does": card.get("does", []), "asks_you": card.get("asks_you", []),
            "why_now": card.get("why_now", ""), "to_mature": card.get("to_mature", ""),
            "minutes_per_week": card.get("minutes_per_week") or it.get("minutes_per_week"),
            "updates": it.get("card_updates", []),            # [{date, added: [...]}] from review.go_deeper
            "decision": (decisions.get(it["id"]) or {}).get("choice"),
        })
    return out


def data():
    types = M.load_types()
    names = [t["name"] for t in types.get("areas", [])]

    def area_index(name):
        if name not in names:
            names.append(name)
        return names.index(name)

    import workthreads
    threads = workthreads.load_all()
    days = {}
    for d in memory_days():
        try:
            dg = json.loads(review.digest_path(d).read_text())
        except Exception:
            dg = {}
        segs = day_segments(d, area_index)
        blocks = []
        for b in review.read_blocks(d):
            try:
                th = threads.get(b.get("thread") or "")
                blocks.append([_hm(b["start"]), _hm(b["end"]), area_index(b["area"]), b["explainer"]] + ([th["title"]] if th else []))
            except ValueError:
                pass
        days[d.isoformat()] = {
            "segs": segs,
            "blocks": blocks,
            "steps": day_steps(d, threads),             # [start_min, end_min, app, what, thread title]                           # [start_min, end_min, area_index, what was done]
            "headline": dg.get("headline", ""),
            "sim": _sim_name(d),                         # made-up test day (sim/to_memory.py), or None
            "areas": {a.get("area"): {"summary": a.get("summary", ""), "score": a.get("delegable"), "why": a.get("delegable_why", "")}
                      for a in dg.get("areas", []) if a.get("area")},
        }
    for a in agents():
        area_index(a["area"])
    try:
        status = json.loads(M.STATUS.read_text())
    except Exception:
        status = {}
    home = str(Path.home())
    folder = str(M.MEMORY_DIR)
    return {"today": dt.date.today().isoformat(), "areas": names,
            "threads": {t["title"]: {"id": t["id"], "status": t.get("status", ""), "kind": t.get("kind", ""), "keys": t.get("keys", [])}
                    for t in threads.values() if t.get("title")},
            "memory_dir": "~" + folder[len(home):] if folder.startswith(home) else folder, "days": days, "agents": agents(),
            "memory_updated": status.get("updated"), "waiting": status.get("waiting"),
            "paused": PAUSED.exists()}


# ---------------------------------------------------------------------------------------------- actions
# One-click asks about the period on screen (Summarise / Draft a standup). Sonnet, from memory files only;
# each result is kept in features/actions/ so reopening the page shows it without another call.

ACTIONS_DIR = review.REG.parent / "actions"
ACTION_MODEL = "sonnet"
ACTIONS = {
    "summary": """Below is one person's work record for {period}, from their own memory: time blocks or, for longer \
periods, each day's headline and areas with minutes. Write a short summary of what they did, for them to read.

Format: 3 to 6 bullets ("- "), most time first, each max 20 words, plain language, outcomes over activities. \
Then one line starting "Most time:" naming where the time went. No heading, no preamble. Leave out personal \
browsing unless it took most of the time. Use only what is in the record.""",
    "standup": """Below is one person's work record for {period}, from their own memory, plus their OPEN ITEMS. \
Write a standup update they could paste into their team chat.

Format exactly:
**Done**
- outcome, max 15 words (3 to 5 bullets, most important first)
**Next**
- likely next step, from the open items and where the work stopped (2 to 3 bullets)
**Waiting on**
- only if the record shows they are waiting on someone; otherwise leave this section out

First person, no names of the tool or of this record, no preamble, under 120 words. Leave out personal \
browsing and private matters (family, legal, health) unless they are clearly work. Use only what is in the record.""",
}


def _period_text(start, end):
    days = [d for d in memory_days() if start <= d <= end]
    if not days:
        return ""
    if start == end:
        d = days[0]
        dg = {}
        try:
            dg = json.loads(review.digest_path(d).read_text())
        except Exception:
            pass
        lines = [f"{b['start']}-{b['end']} | {b['area']} | {b['activity']} | {b['explainer']}" for b in review.read_blocks(d)]
        return f"DAY {d:%A %d %B}\nHeadline: {dg.get('headline', '')}\nTIME BLOCKS (start-end | area | activity | what was done):\n" + "\n".join(lines)
    out = []
    for d in days:
        per = {}
        for b in review.read_blocks(d):
            per[b["area"]] = per.get(b["area"], 0) + review.block_minutes(b)
        try:
            dg = json.loads(review.digest_path(d).read_text())
        except Exception:
            dg = {}
        summ = {a.get("area"): a.get("summary", "") for a in dg.get("areas", [])}
        rows = "\n".join(f"  - {a} ({m:.0f}m): {summ.get(a, '')}" for a, m in sorted(per.items(), key=lambda x: -x[1]))
        out.append(f"{d:%A %d %B}: {dg.get('headline', '')}\n{rows}")
    return "\n\n".join(out)


def _open_items():
    out = []
    for it in review.load_items().values():
        if it.get("type") == "task" and it.get("status") == "open":
            out.append(f"- task: {it.get('name')}: next step {it.get('next_step') or '?'}"
                       + (f", waiting on {it['waiting_on']}" if it.get("waiting_on") else "")
                       + (f", deadline {it['deadline']}" if it.get("deadline") else ""))
    return "\n".join(out) or "(none)"


def _action_file(action, start, end):
    return ACTIONS_DIR / f"{action}-{start.isoformat()}-{end.isoformat()}.json"


def cached_actions(start, end):
    out = {}
    for a in ACTIONS:
        f = _action_file(a, start, end)
        if f.exists():
            out[a] = json.loads(f.read_text())
    return out


def run_action(action, start, end, label):
    """Run one action over [start, end]; the result is saved and returned. Raises on unknown action or no data."""
    assert action in ACTIONS and start <= end and (end - start).days <= 31
    text = _period_text(start, end)
    if not text:
        raise ValueError("Nothing recorded in this period yet")
    period = label or (f"{start:%A %d %B}" if start == end else f"{start:%d %b} to {end:%d %b}")
    body = text + ("\n\nOPEN ITEMS:\n" + _open_items() if action == "standup" else "")
    result, _, _, cost = claude(ACTION_MODEL, ACTIONS[action].format(period=period), body)
    rec = {"action": action, "start": start.isoformat(), "end": end.isoformat(), "text": result.strip(),
           "made": dt.datetime.now().isoformat(timespec="minutes"), "cost": round(cost, 4)}
    ACTIONS_DIR.mkdir(parents=True, exist_ok=True)
    _action_file(action, start, end).write_text(json.dumps(rec, indent=1, ensure_ascii=False))
    return rec


def set_paused(paused):
    if paused:
        PAUSED.write_text(dt.datetime.now().isoformat(timespec="seconds"))
    else:
        PAUSED.unlink(missing_ok=True)


# ---------------------------------------------------------------------------------------------- demo
# A made-up case-work Monday (Outlook, Salesforce, Intercom) to see how the page holds up. Only shown with
# /today?demo=1; never written to memory.

DEMO_DAY = "2026-11-23"
DEMO_CASES = [
    ("Acme Logistics", "#48213", "a double charge to refund"),
    ("Brightwell Health", "#48219", "SSO login failing since the update"),
    ("Northwind Foods", "#48230", "an invoice address change"),
    ("Kestrel Partners", "#48197", "CSV export timing out"),
    ("Halcyon Retail", "#48241", "a cancellation, asking for a discount"),
    ("Orbit Media", "#48244", "API rate limit questions"),
    ("Pinecrest Schools", "#48202", "a GDPR data deletion request"),
    ("Sable & Co", "#48250", "follow-up from the onboarding call"),
]
DEMO_STEPS = [
    (6, "Read {c}'s new message on {n} in Intercom: {t}."),
    (8, "Looked up {c}'s account, plan and past cases in Salesforce for {n}."),
    (9, "Drafted and sent a reply to {c} on {n} in Intercom."),
    (4, "Updated {n} in Salesforce: status, notes and next step."),
    (5, "Emailed {c}'s account manager in Outlook about {n}."),
]


def demo_day(area_index):
    import random
    r = random.Random(23)
    support, team, kb, mail = (area_index(a) for a in ("Customer support cases", "Team and internal", "Help centre articles", "Email and admin"))
    blocks, t = [], 8 * 60 + 30

    def add(i, m, text, thread=""):
        nonlocal t
        blocks.append([t, t + m, i, text, thread])
        t += m

    add(mail, 22, "Cleared the overnight Outlook inbox and flagged three customer emails to pick up.")
    k, done = 0, set()
    while t < 17 * 60 + 20:
        if t >= 10 * 60 and "standup" not in done:
            done.add("standup"); add(team, 15, "Team standup on Slack huddle: queue size, two escalations and who covers chat.")
            continue
        if t >= 12 * 60 + 30 and "lunch" not in done:
            done.add("lunch"); t += 45
            continue
        if t >= 14 * 60 + 30 and "kb" not in done:
            done.add("kb"); add(kb, 28, "Updated the help-centre article on SSO setup after the third similar case this week.")
            continue
        if t >= 16 * 60 + 50 and "handover" not in done:
            done.add("handover"); add(team, 14, "Wrote the end-of-day handover in Slack with the open cases and who is waiting on whom.")
            continue
        c, n, topic = DEMO_CASES[k % len(DEMO_CASES)]
        k += 1
        steps = DEMO_STEPS[:3] + ([DEMO_STEPS[3]] if r.random() < .8 else []) + ([DEMO_STEPS[4]] if r.random() < .3 else [])
        if n == "#48219" and k > 8:
            steps = steps + [(7, "Escalated {n} to engineering in Slack with the steps to reproduce.")]
        if n == "#48213" and k > 8:
            steps = steps + [(3, "Approved the duplicate £1,240 refund for {c} in Salesforce.")]
        if n == "#48241":
            steps = steps[:3] + [(4, "Offered {c} 20% off for three months instead of cancelling, in Intercom.")] + steps[3:]
        for m, text in steps:
            add(support, m + r.randint(-2, 3), text.format(c=c, n=n, t=topic), f"{c} {n}")
        if r.random() < .25:
            add(mail, 4, "Checked Outlook for replies from customers and account managers.")
        t += r.randint(0, 3)
    segs = [[b[0], b[1], b[2]] for b in blocks]
    decisions = {
        "Brightwell Health #48219": [
            {"id": "d-esc", "what": "Escalated to engineering", "status": "known",
             "why": "The same SSO error came back after the 22 Nov release, and engineering already had a ticket open",
             "next": "yes", "data": "Release date, error and ticket are all in Salesforce and Jira",
             "rule": "Escalate when an error matches an open engineering ticket"},
            {"id": "d-hold", "what": "Sent a holding reply before escalating", "status": "guess",
             "why": "The whole team was locked out, so they needed an answer fast", "next": "partly",
             "data": "Urgency read from the customer's message. Watching for more cases like this"}],
        "Acme Logistics #48213": [
            {"id": "d-refund", "what": "Approved a £1,240 refund straight away", "status": "unknown",
             "why": "Not clear from the screen. No check with finance, no look at their history", "next": "no",
             "data": "The reason wasn't on screen",
             "question": "Why did you refund Acme straight away?",
             "options": [["It was clearly a duplicate charge", "Duplicate charges: refund, then tell you"],
                         ["It was under my approval limit", "Refunds under your limit: approve, then tell you"],
                         ["They're an important customer", "Ask you before refunding a key account"],
                         ["Something else", "Keep asking you about refunds"]]}],
        "Halcyon Retail #48241": [
            {"id": "d-discount", "what": "Offered 20% off for three months instead of letting them cancel", "status": "unknown",
             "why": "Not clear. A standing policy, or a judgment about this customer?", "next": "no",
             "data": "No discount policy seen anywhere on screen",
             "question": "When do you offer a discount to someone who wants to cancel?",
             "options": [["Always, before any cancellation", "Offer 20% off when someone asks to cancel"],
                         ["Only for bigger accounts", "Offer 20% to bigger accounts; ask you about the rest"],
                         ["It was a one-off", "Never offer discounts; always ask you"]]}],
        "Kestrel Partners #48197": [
            {"id": "d-skip", "what": "Replied once without checking Salesforce", "status": "guess",
             "why": "A known contact with a simple question", "next": "partly",
             "data": "Seen once. Watching before drafting without the look-up"}],
    }
    # intent per thread: what they're trying to achieve, as goal-level steps (done / now / next)
    intents = {
        "Brightwell Health #48219": {"goal": "Get their team back in", "steps": [["Find the cause", "done"], ["Give a workaround", "done"], ["Fix with engineering", "now"], ["Confirm it's fixed", "next"]]},
        "Acme Logistics #48213": {"goal": "Sort out the double charge", "steps": [["Confirm it's a duplicate", "done"], ["Refund it", "done"], ["Tell them", "done"]]},
        "Halcyon Retail #48241": {"goal": "Keep them as a customer", "steps": [["Understand why they're leaving", "done"], ["Make an offer", "done"], ["Hear back", "now"]]},
        "Kestrel Partners #48197": {"goal": "Get their CSV export working", "steps": [["Reproduce it", "done"], ["Give a workaround", "now"], ["Hand to engineering", "next"]]},
        "Northwind Foods #48230": {"goal": "Change their invoice address", "steps": [["Confirm the new address", "done"], ["Update billing", "done"]]},
        "Orbit Media #48244": {"goal": "Answer their API limit questions", "steps": [["Check their plan's limits", "done"], ["Explain the limits", "done"], ["Offer a higher plan", "next"]]},
        "Pinecrest Schools #48202": {"goal": "Delete their data (GDPR)", "steps": [["Verify the request", "done"], ["Delete the data", "now"], ["Confirm in writing", "next"]]},
        "Sable & Co #48250": {"goal": "Finish their onboarding", "steps": [["Recap the call", "done"], ["Send the setup guide", "now"], ["Check in next week", "next"]]},
    }
    day = {"segs": segs, "blocks": blocks, "decisions": decisions, "intents": intents, "headline": "Customer cases across Intercom, Salesforce and Outlook",
           "areas": {
               "Customer support cases": {"summary": "Worked 8 customer cases, from refunds to an SSO escalation", "score": 70,
                                          "why": "Looking up accounts and drafting replies yes; refunds and tone are yours"},
               "Team and internal": {"summary": "Standup and the end-of-day handover", "score": 35, "why": "Handover could be drafted; standup is yours"},
               "Help centre articles": {"summary": "Updated the SSO setup article", "score": 55, "why": "First draft from the cases yes; review is yours"},
               "Email and admin": {"summary": "Cleared the inbox and chased replies", "score": 60, "why": "Sorting and flagging follow your rules"}}}
    agent = {"id": "demo-case-prep", "name": "Case prep and reply drafts", "area": "Customer support cases", "maturity": "likely",
             "created": DEMO_DAY, "dates": [DEMO_DAY], "updates": [], "decision": None, "minutes_per_week": 720,
             "summary": "When a case comes in or gets a reply, pulls the customer's account and past cases from Salesforce, and drafts the reply in Intercom for you to check and send.",
             "why_now": "You opened Salesforce before nearly every reply, and the same three steps repeated across 8 cases.",
             "signals": [{"signal": "New input arrives on its own", "evidence": "Intercom messages and Outlook replies all day"},
                         {"signal": "Same steps each time", "evidence": "Read in Intercom → look up in Salesforce → reply → update the case"},
                         {"signal": "Context it can reach", "evidence": "Account, plan and past cases are all in Salesforce"}],
             "watches": ["New Intercom messages assigned to you", "Customer replies in Outlook"],
             "keeps": ["Each customer's plan, past cases and open promises", "Which cases are waiting on whom"],
             "does": ["Pulls the account and case history before you open the case", "Drafts the reply and the Salesforce update"],
             "asks_you": ["Refunds, discounts and exceptions", "Anything that sounds upset", "Every send"],
             "to_mature": "A week of drafts you send with few edits would make it clear.",
             "recipe": ["New message in Intercom", "Look up the account in Salesforce", "Draft the reply", "Send", "Update the case"],
             "sizing": {"per_week": 720, "line": "~12h a week of looking up accounts and drafting replies, across about 35 cases",
                        "each": "about 20m of each 45m case is lookup and drafting"},
             "needs": [["Salesforce", "read accounts and cases"], ["Intercom", "draft replies, never send"], ["Outlook", "read replies"]],
             "replay": [
                 {"thread": "Brightwell Health #48219", "at": "15:18",
                  "came_in": "“Still can't log in with SSO since your update this morning. Whole team is locked out.”",
                  "pulled": ["Enterprise plan, 140 seats, renews in March", "2 past SSO cases (#47810, #48011), both fixed by re-uploading the IdP certificate", "Open engineering ticket ENG-2291 on SSO after the 22 Nov release"],
                  "draft": "Hi Priya, sorry about this. Today's update changed how we read SSO certificates, and engineering is already on it (ENG-2291). In the meantime your admin can sign in with the backup link I've just sent them. I'll update you by 3pm at the latest.",
                  "case_update": "Status: escalated · linked ENG-2291 · next update due 15:00",
                  "you_sent": "Sent a similar reply at 15:31 without the backup sign-in link, then escalated at 15:45."},
                 {"thread": "Acme Logistics #48213", "at": "08:52",
                  "came_in": "“We've been charged twice for November. Can you sort this out?”",
                  "pulled": ["Two charges of £1,240 on 1 Nov, 3 minutes apart", "Card payment, Growth plan, no past billing issues"],
                  "draft": "Hi Tom, you're right, you were charged twice on 1 November. I've asked for the duplicate £1,240 to be refunded; it should reach your card in 3–5 working days.",
                  "case_update": "Status: waiting on refund approval",
                  "note": "The refund itself stays yours: it drafts the message and holds the case until you approve."}]}
    return day, agent


def data_with_demo():
    d = data()
    names = d["areas"]

    def area_index(name):
        if name not in names:
            names.append(name)
        return names.index(name)

    day, agent = demo_day(area_index)
    d["days"][DEMO_DAY] = day
    d["agents"].append(agent)
    d["demo"] = True
    return d
