"""A simulated day of audio cases, to test how what was heard is joined with what was on screen.

    python sim/audio_cases.py            write ~/.day-recorder-sim/audio-cases/data/events.db (replaces it)

Each case is screen captures (the real format: layout = windows with their text) plus spoken lines and
audio_start / audio_end, as the recorder would have logged them. EXPECT says what should happen.
"""
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
ROOT = Path.home() / ".day-recorder-sim" / "audio-cases" / "data"
DAY = dt.date(2026, 11, 25)

EXPECT = {
    "1 in the call": "Teams window in front, you speaking about Q4 targets, then editing the Q4 goals doc: ONE block, talk + doc",
    "2 debugging on a call": "you in iTerm on the login bug, talking it through with Tom: ONE block, talk + terminal",
    "3 all-hands while working": "silent all-hands about pricing / office move while you reply to invoice emails: "
                                 "work block about invoices only; all-hands heard alongside",
    "4 silent call, related work": "you silent on a marketing sync about signups, Amplitude open on the same numbers: "
                                   "joined (maybe -> with)",
    "5 video behind code": "YouTube on interest rates playing while you code a CSV export: code block only; video alongside",
    "6 watching a video": "YouTube tab in front, you watch and read comments: a 'watched' block with what it said",
    "7 call, nothing on screen": "a 1:1 call with nothing captured: a listening block of its own",
    "8 tutorial while coding": "pandas groupby tutorial behind VS Code where you write groupby code: maybe; the model decides",
}


def t(hms):
    return dt.datetime.combine(DAY, dt.time.fromisoformat(hms)).timestamp()


class Day:
    def __init__(self, path):
        if path.exists():
            path.unlink()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path)
        self.con.execute("""create table events (id integer primary key, ts real, kind text, app text, title text,
                            url text, detail text, n_lines integer, raw_chars integer)""")
        from describe import ensure_columns
        ensure_columns(self.con)
        self.rows = []

    def cap(self, hms, app, title, text, trigger="check", target="", url="", also=()):
        wins = [{"app": app, "title": title, "text": text}] + [{"app": a, "title": ti, "text": tx} for a, ti, tx in also]
        self.rows.append((t(hms), "capture", app, title, url, "", dict(trigger=trigger, target=target,
                          layout=json.dumps(wins), raw_chars=str(len(text)))))

    def say(self, sid, app, title, lines, url=""):
        """lines: [(HH:MM:SS, who, text)]"""
        for hms, who, text in lines:
            self.rows.append((t(hms), "speech", app, title, url, text, dict(target=who, trigger=sid, how="sim")))

    def session(self, sid, app, kind, a, b):
        self.rows.append((t(a), "audio_start", app, "", "", json.dumps({"kind": kind}), dict(trigger=sid)))
        self.rows.append((t(b), "audio_end", app, "", "", json.dumps({"kind": kind}), dict(trigger=sid)))

    def save(self):
        # in time order, except speech: logged ~1 min after it was said (as live), so its ids come later
        order = sorted(self.rows, key=lambda r: r[0] + (70 if r[1] == "speech" else 0))
        for ts, kind, app, title, url, detail, extra in order:
            cols = ["ts", "kind", "app", "title", "url", "detail"] + list(extra)
            self.con.execute(f"insert into events ({','.join(cols)}) values ({','.join('?' * len(cols))})",
                             [ts, kind, app, title, url, detail] + list(extra.values()))
        self.con.commit()


def every(a, b, step):
    s, e = t(a), t(b)
    while s <= e:
        yield dt.datetime.fromtimestamp(s).strftime("%H:%M:%S")
        s += step


def build():
    d = Day(ROOT / "events.db")
    TEAMS, TT = "Microsoft Teams", "Q4 planning | Microsoft Teams"
    DOC, DOCT = "Google Chrome", "Q4 Goals 2027 - Google Docs"

    # --- 1 + 2: a Teams call 10:00–10:20: Q4 targets (Teams in front, then the doc), then the login bug in iTerm
    sid = "2026-11-25T100000Z_Microsoft-Teams"
    d.session(sid, TEAMS, "call", "10:00:00", "10:20:30")
    teams_text = "Q4 planning\nSarah Chen  Tom Reid  Mike Cooper\nMeeting chat\nSarah Chen: agenda: Q4 targets, login bug\n00:04:12"
    for h in every("10:00:05", "10:04:35", 30):
        d.cap(h, TEAMS, TT, teams_text, "check")
    d.cap("10:04:50", DOC, DOCT, "Q4 Goals 2027\nTargets\nRevenue growth: 15%\nNew customers: 120\nChurn: under 3%\nOwner: Sarah",
          "switch; click", url="https://docs.google.com/document/d/q4goals")
    d.cap("10:05:30", DOC, DOCT, "Q4 Goals 2027\nTargets\nRevenue growth: 20%\nNew customers: 120\nChurn: under 3%\nOwner: Sarah",
          "typed 3 keys", url="https://docs.google.com/document/d/q4goals")
    d.cap("10:06:40", DOC, DOCT, "Q4 Goals 2027\nTargets\nRevenue growth: 20%\nNew customers: 150\nChurn: under 3%\nOwner: Sarah",
          "typed 3 keys", url="https://docs.google.com/document/d/q4goals")
    d.cap("10:08:10", DOC, DOCT, "Q4 Goals 2027\nTargets\nRevenue growth: 20%\nNew customers: 150\nChurn: under 2.5%\n"
          "Owner: Sarah\nHiring: two account managers in January", "typed 52 keys", url="https://docs.google.com/document/d/q4goals")
    d.say(sid, TEAMS, TT, [
        ("10:00:20", "them", "Okay, let's start with the Q4 targets for next year."),
        ("10:00:31", "them", "Last quarter we grew revenue 15%, I think we can push that."),
        ("10:01:05", "you", "Agreed, I'd go for 20% growth if we get the two account managers."),
        ("10:01:40", "them", "20% is ambitious but fine. What about new customers?"),
        ("10:02:15", "you", "We had 120 this year, I'd say 150."),
        ("10:03:00", "them", "And churn, can we commit to under 2.5%?"),
        ("10:03:30", "you", "Yes, under 2.5%. Let me update the goals doc now."),
        ("10:05:00", "you", "Okay revenue growth is now 20% in the doc."),
        ("10:06:30", "you", "New customers 150, churn under 2.5%."),
        ("10:07:20", "them", "And add hiring, two account managers starting in January."),
        ("10:08:30", "you", "Done, it's in the Q4 goals doc. Sarah, you're the owner."),
        ("10:09:10", "them", "Great. Tom, the login bug, where are we?"),
        ("10:09:40", "them", "Users get logged out after the redirect from the payment page."),
        ("10:10:20", "you", "I'm looking at the auth service logs now."),
        ("10:11:30", "you", "The session cookie is set with SameSite strict, so the redirect drops it."),
        ("10:12:15", "them", "So if we set SameSite to lax it should survive the redirect?"),
        ("10:13:00", "you", "Yes, changing it to lax in session config and restarting."),
        ("10:15:40", "you", "Logged in, went through payment, still logged in. That fixed it."),
        ("10:16:20", "them", "Nice one. Can you push that to staging today?"),
        ("10:17:00", "you", "Pushing to staging now."),
        ("10:19:50", "them", "Thanks all, see you next week."),
    ])
    ITERM, IT = "iTerm2", "auth-service — zsh"
    d.cap("10:10:10", ITERM, IT, "$ tail -f logs/auth.log\n10:09:58 POST /payment/return 302\n10:09:58 session missing: "
          "cookie not sent (SameSite=Strict)\n10:09:59 redirect /login", "switch; typed 22 keys; enter")
    d.cap("10:11:20", ITERM, IT, "$ grep -n samesite config/session.py\n14: SESSION_COOKIE_SAMESITE = 'Strict'", "typed 36 keys; enter")
    d.cap("10:13:10", ITERM, IT, "$ sed -i 's/Strict/Lax/' config/session.py\n$ systemctl restart auth\nauth.service restarted",
          "typed 60 keys; enter")
    d.cap("10:15:30", ITERM, IT, "10:15:21 POST /payment/return 302\n10:15:21 session ok user=mike\n10:15:22 GET /account 200",
          "check")
    d.cap("10:17:10", ITERM, IT, "$ git commit -am 'Session cookie SameSite=Lax: keep login after payment redirect'\n"
          "$ git push staging main\nDeployed to staging", "typed 90 keys; enter")

    # --- 3: all-hands on Zoom 11:00–11:20, you silent, replying to invoice emails in Outlook
    sid = "2026-11-25T110000Z_zoom.us"
    d.session(sid, "zoom.us", "call", "11:00:00", "11:20:10")
    d.say(sid, "zoom.us", "Zoom Meeting", [
        ("11:00:15", "them", "Morning everyone, welcome to the November all hands."),
        ("11:01:00", "them", "First, the new pricing goes live on the first of January, the starter plan moves to £49."),
        ("11:03:10", "them", "Second, the London office moves to Shoreditch in March, more details from facilities."),
        ("11:06:00", "them", "Customer satisfaction is at 87%, up 4 points."),
        ("11:09:30", "them", "Engineering shipped the new onboarding flow, thanks to the platform team."),
        ("11:13:00", "them", "The Christmas party is on the eighteenth of December at the Shoreditch venue."),
        ("11:17:40", "them", "Any questions, drop them in the chat. Thanks everyone."),
    ])
    OUT = "Microsoft Outlook"
    inv = [("11:00:30", "Invoice 4471 overdue - Brightline Supplies", "From: accounts@brightline\nInvoice 4471 for £2,350 is 30 days overdue.\nPlease confirm payment date.", "click"),
           ("11:02:40", "RE: Invoice 4471 overdue - Brightline Supplies", "Hi Jo, payment for invoice 4471 (£2,350) is scheduled for Friday 28 Nov.\nThanks, Mike", "typed 96 keys"),
           ("11:05:20", "Invoice 4502 query - Northfield Print", "From: billing@northfield\nInvoice 4502: you were charged twice for the October run.", "click"),
           ("11:08:10", "RE: Invoice 4502 query - Northfield Print", "Hi Sam, thanks, we've raised a credit note for the duplicate October charge on 4502.\nMike", "typed 120 keys"),
           ("11:12:30", "Invoice 4519 - Calder Logistics", "From: ar@calder\nInvoice 4519 attached: £780 for November deliveries.", "click"),
           ("11:15:50", "RE: Invoice 4519 - Calder Logistics", "Approved, forwarded to finance for payment run on 5 Dec.\nMike", "typed 70 keys; enter")]
    for h, title, text, trig in inv:
        d.cap(h, OUT, title, text, trig)
        d.cap(dt.datetime.fromtimestamp(t(h) + 60).strftime("%H:%M:%S"), OUT, title, text, "check")

    # --- 4: Teams marketing sync 14:00–14:10, you silent; Amplitude open on the numbers being discussed
    sid = "2026-11-25T140000Z_Microsoft-Teams"
    d.session(sid, TEAMS, "call", "14:00:00", "14:10:30")
    d.say(sid, TEAMS, "Marketing sync | Microsoft Teams", [
        ("14:00:20", "them", "Quick one today, how did signups do last week?"),
        ("14:00:50", "them", "I think signups were up, someone check Amplitude."),
        ("14:02:10", "them", "Weekly signups were 1,240, up from 980."),
        ("14:03:30", "them", "And the pricing page conversion was 3.2%."),
        ("14:05:00", "them", "That conversion drop on mobile though, pricing page mobile is only 1.9%."),
        ("14:07:30", "them", "Let's look at the mobile pricing page next week."),
    ])
    AMP, AT = "Google Chrome", "Signups dashboard - Amplitude"
    for h, text in [("14:01:05", "Signups dashboard\nWeekly signups\nLast week: 1,240\nPrevious: 980\n+26.5%"),
                    ("14:02:40", "Signups dashboard\nWeekly signups 1,240\nPricing page conversion\nAll: 3.2%\nDesktop: 3.9%\nMobile: 1.9%"),
                    ("14:04:50", "Pricing page conversion by device\nDesktop 3.9%\nMobile 1.9%\nTablet 2.8%"),
                    ("14:06:30", "Pricing page conversion by device\nMobile 1.9%\nSegment: mobile visitors 14,212")]:
        d.cap(h, AMP, AT, text, "switch; click" if h == "14:01:05" else "click", url="https://app.amplitude.com/dash/signups")

    # --- 5: YouTube behind VS Code 15:00–15:15
    sid = "2026-11-25T150000Z_Google-Chrome"
    YT1 = "How the Bank of England Sets Interest Rates - YouTube"
    d.session(sid, "Google Chrome", "playback", "15:00:00", "15:15:10")
    d.say(sid, "Google Chrome", YT1, [(h, "audio", x) for h, x in [
        ("15:00:20", "The Bank of England's Monetary Policy Committee meets eight times a year."),
        ("15:02:00", "Nine members vote on the bank rate, which is currently 4.75%."),
        ("15:04:30", "If inflation runs above the 2% target, the committee tends to raise rates."),
        ("15:07:10", "Mortgage rates usually follow the bank rate within weeks."),
        ("15:10:00", "Quantitative tightening means the bank sells the gilts it bought."),
        ("15:13:30", "Markets now expect two cuts next year."),
    ]], url="https://www.youtube.com/watch?v=boerates")
    VS = "Code"
    for n, h in enumerate(every("15:00:40", "15:14:40", 70)):
        d.cap(h, VS, "csv_export.py — reports", "def export_csv(rows, path):\n    with open(path, 'w', newline='') as f:\n"
              f"        writer = csv.DictWriter(f, fieldnames=FIELDS)\n        writer.writeheader()\n        # step {n}: quote text fields\n"
              "        for row in rows:\n            writer.writerow(clean(row))", "typed 40 keys" if n % 2 else "click")

    # --- 6: watching a YouTube video, tab in front, 16:00–16:08
    sid = "2026-11-25T160000Z_Google-Chrome"
    YT2 = "Why Container Ships Got So Big - YouTube"
    d.session(sid, "Google Chrome", "playback", "16:00:00", "16:08:10")
    d.say(sid, "Google Chrome", YT2, [(h, "audio", x) for h, x in [
        ("16:00:15", "In 1956 the first container ship carried 58 containers."),
        ("16:01:40", "Today the biggest ships carry 24,000 containers."),
        ("16:03:20", "Bigger ships cut the cost per container, but ports had to dredge deeper channels."),
        ("16:05:00", "The Suez Canal blockage in 2021 showed the risk of these giant ships."),
        ("16:07:00", "So the next generation may actually be smaller and faster to unload."),
    ]], url="https://www.youtube.com/watch?v=shipsbig")
    for h in every("16:00:10", "16:07:40", 50):
        d.cap(h, "Google Chrome", YT2, "Why Container Ships Got So Big\n2.1M views\nComments\n@sailor: the Ever Given clip at 5:00\n"
              "@logistics_nerd: port dredging is the hidden cost", "scroll" if h > "16:03" else "check",
              url="https://www.youtube.com/watch?v=shipsbig")

    # --- 7: a 1:1 call with nothing on screen 17:00–17:10 (laptop lid half closed / screen locked)
    sid = "2026-11-25T170000Z_Microsoft-Teams"
    d.session(sid, TEAMS, "call", "17:00:00", "17:10:20")
    d.say(sid, TEAMS, "Sarah Chen | Microsoft Teams", [
        ("17:00:20", "them", "Hi Mike, quick one-to-one, how are you finding the new role?"),
        ("17:01:10", "you", "Good, the onboarding project is taking most of my time."),
        ("17:03:00", "them", "I'd like you to own the customer onboarding metrics from January."),
        ("17:04:30", "you", "Happy to. I'll need access to the Amplitude onboarding funnel."),
        ("17:06:10", "them", "I'll sort access. Can you send me a one page plan by Friday?"),
        ("17:07:00", "you", "Yes, one page plan by Friday."),
        ("17:09:30", "them", "Great, speak next week."),
    ])

    # --- 8: pandas tutorial on YouTube behind VS Code 18:00–18:12, you write the same groupby code
    sid = "2026-11-25T180000Z_Google-Chrome"
    YT3 = "Pandas groupby Tutorial: aggregate like a pro - YouTube"
    d.session(sid, "Google Chrome", "playback", "18:00:00", "18:12:10")
    d.say(sid, "Google Chrome", YT3, [(h, "audio", x) for h, x in [
        ("18:00:20", "Today we'll use pandas groupby to summarise a sales dataframe."),
        ("18:00:45", "First import pandas as pd and read the CSV into a dataframe."),
        ("18:01:20", "Our sales data has a region column, a revenue column and an orders column."),
        ("18:02:00", "Call dataframe dot groupby on the region column, then aggregate revenue with sum."),
        ("18:02:40", "Groupby on its own just gives you a grouped object, nothing is calculated yet."),
        ("18:04:30", "Use the agg function with a dictionary to get revenue sum and orders count."),
        ("18:07:00", "Then reset_index so region becomes a column again."),
        ("18:09:40", "Finally sort_values by revenue descending to see the top regions."),
    ]], url="https://www.youtube.com/watch?v=pandasgb")
    code = ["import pandas as pd\nsales = pd.read_csv('sales_2026.csv')",
            "summary = sales.groupby('region')",
            "summary = sales.groupby('region').agg({'revenue': 'sum', 'orders': 'count'})",
            "summary = sales.groupby('region').agg({'revenue': 'sum', 'orders': 'count'}).reset_index()",
            "summary = (sales.groupby('region').agg({'revenue': 'sum', 'orders': 'count'})\n  .reset_index().sort_values('revenue', ascending=False))\nprint(summary.head())"]
    for n, h in enumerate(every("18:00:50", "18:11:20", 80)):
        d.cap(h, VS, "regional_sales.py — analysis", code[min(n // 2, 4)], "typed 30 keys" if n % 2 else "click")

    d.save()
    print(f"wrote {ROOT / 'events.db'}: {len(d.rows)} events on {DAY}")
    for k, v in EXPECT.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    build()
