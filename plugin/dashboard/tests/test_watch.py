#!/usr/bin/env python3
"""Test of watch.py (the watcher and its sweep) on a throwaway data folder. Nothing real is read, run or written:
the connector read, the done list and starting a run are all fakes.

Checks:
  1  how soon: as soon as it arrives, once a day, once a week, anything else not watched
  2  watch filter: a comma is OR, "+" is AND, matched against sender and subject; no filter keeps anything
  3  a look: what matched which rule is logged, the rest is "left for the sweep"; the woken workflow waits with the
     first match and its rule; matched keys and each item's sender and subject are remembered
  4  the woken line says what was seen and which rule matched (none named if none is known); a sweep's says it is
     the daily sweep
  5  a new sweep is learning: every day at 18:00 for 14 days, nothing to run until its first evening
  6  a sweep that is due is queued once, through the woken path, with its window from the last sweep
  7  delivering: a due sweep starts even for a once-a-day workflow, is marked as a sweep, and moves its last time;
     with Run each item once off it waits, or it would run everything again
  8  a sweep that has ended: what it ran that the watcher never matched is a miss, with the rule that would catch
     it; a miss puts a settled sweep back to learning; 14 days without one settles it on Mondays
  9  the suggested rule: the sender's domain, never a free mail domain
 11  add watch rule: a backtest over the emails seen; --check changes nothing; added, it is learned (in watch.json)
     and wakes the workflow; the miss it catches is marked; a workflow with no filter needs none
 13  a woken run that left no request trace failed: it is said, with why, until the workflow next runs; a failed sweep
     isn't "nothing new", and the next one goes back to the last that ran
 10  a background check waits for claude.ai's connectors (MCP_CONNECTION_NONBLOCKING=false), reads no settings,
     and keeps out every server it doesn't read

    python3 -I test_watch.py
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS)
import paths  # noqa: E402
import watch  # noqa: E402

FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def sub(tid, filt, soon="as soon as it arrives"):
    return {"trigger": tid, "workflow": "workflow-" + tid, "how_soon": soon, "soon": watch.how_soon(soon),
            "filter": filt, "connection": "outlook"}


def source(*subs):
    return {"key": "outlook", "kind": "connector", "label": "Outlook", "tool": "mcp__x__search", "args": "{}",
            "opts": {}, "subs": list(subs), "connection": "outlook"}


def main():
    tmp = tempfile.mkdtemp(prefix="watch-test-")
    watch.DIR = os.path.join(tmp, "watch")
    watch.STATE, watch.STATUS = os.path.join(watch.DIR, "state.json"), os.path.join(watch.DIR, "status.json")
    watch.RUNS, watch.TOOLS = os.path.join(watch.DIR, "runs"), os.path.join(watch.DIR, "tools.json")
    watch.CONF = os.path.join(tmp, "watch.json")
    paths.DONE_LIST, paths.SETTINGS = os.path.join(tmp, "done.jsonl"), os.path.join(tmp, "settings.json")
    watch.is_new = lambda trigger, key: True
    real_twins, watch.signed_out_twins = watch.signed_out_twins, lambda: ["claude.ai Slack"]
    started = []

    class Proc:
        pid = 424242

    woke_with = []

    def fake_popen(cmd, **kw):
        started.append(cmd[2])
        woke_with.append((cmd, kw.get("env", {})))
        return Proc()
    real_popen, subprocess.Popen = subprocess.Popen, fake_popen

    try:
        # 1 how soon
        ok(watch.how_soon("as soon as it arrives · listings go fast") == {"mode": "now"}, "1 as soon as it arrives")
        ok(watch.how_soon("once a day 08:30") == {"mode": "day", "at": "08:30"}, "1 once a day 08:30")
        ok(watch.how_soon("once a week mon 08:30") == {"mode": "week", "day": 0, "at": "08:30"}, "1 once a week mon 08:30")
        ok(watch.how_soon("at set times") is None and watch.how_soon("off") is None, "1 at set times / off: not watched")

        # 2 watch filter
        s = sub("revolut", ["revolut + approve", "savills"])
        ok(watch.rule_of(s, {"from": "no-reply@revolut.com", "subject": "Please approve a payment"}) == "revolut + approve",
           "2 every word of an AND group must be there")
        ok(watch.rule_of(s, {"from": "no-reply@revolut.com", "subject": "Your weekly summary"}) is None,
           "2 half an AND group is no match")
        ok(watch.rule_of(s, {"from": "agent@savills.com", "subject": "New listing"}) == "savills", "2 any group is enough (OR)")
        ok(watch.rule_of(sub("x", []), {"subject": "anything"}) == "any", "2 no filter: anything new")

        # 3 a look
        broker = sub("property-broker", ["savills", "bid deadline"])
        srcs = {"outlook": source(broker)}
        items = [{"key": "K1", "from": "agent@example-estates.com", "subject": "Bid Deadline: 1 Example Street"},
                 {"key": "K2", "from": "no-reply@revolut.com", "subject": "Your weekly expenses summary"}]
        watch.read_connectors = lambda group, since: ({"outlook": (items, False)}, 0.0004, 4.2, {})
        st = {"sources": {}, "pending": {}}
        now = watch.utcnow()
        log = watch.check(srcs, st, now, force=True)
        e = log[0]
        ok(e["ok"] and e["new"] == 2 and e["woke"] == ["property-broker"], "3 the look found 2 new and woke the workflow")
        ok(e["matches"]["property-broker"][0]["rule"] == "bid deadline"
           and e["matches"]["property-broker"][0]["subject"].startswith("Bid Deadline"), "3 the match and its rule are logged")
        ok(e["n_unmatched"] == 1 and e["unmatched"][0]["subject"] == "Your weekly expenses summary",
           "3 what matched nothing is logged, for the sweep")
        p = st["pending"]["property-broker"]
        ok(p["n"] == 1 and p["first"].startswith("Bid Deadline") and p["rule"] == "bid deadline", "3 it waits with its first match and rule")
        ok(st["matched"]["property-broker"] == ["K1"], "3 the matched key is remembered")
        ok(st["sources"]["outlook"]["items"]["K2"]["from"] == "no-reply@revolut.com", "3 each item's sender and subject are kept")
        again = watch.check(srcs, st, now + dt.timedelta(minutes=15), force=True)
        ok(again[0]["new"] == 0 and st["pending"]["property-broker"]["n"] == 1, "3 the same items again are not new")

        # 4 the woken line
        watch.wake("property-broker", p, broker)
        watch.wake("property-broker", {"n": 0, "first": "", "since": "2026-12-17T17:50:00Z", "source": "Outlook", "sweep": True}, broker)
        ok('by Outlook\'s watcher, 1 new: "Bid Deadline: 1 Example Street", matched "bid deadline"' in started[0],
           "4 a woken run's line says what was seen and the rule")
        ok("by the daily sweep's watcher, a full check" in started[1], "4 a sweep's line says it is the daily sweep")
        watch.wake("property-broker", {"n": 1, "first": "Older email", "since": "2026-12-18T09:00:00Z", "source": "Outlook"}, broker)
        ok(started[2].endswith('1 new: "Older email")'), "4 no rule known: the line doesn't name one")
        cmd, env = woke_with[0]
        ok(env.get("MCP_CONNECTION_NONBLOCKING") == "false", "4 a woken run waits for its connectors")
        ok(json.loads(cmd[cmd.index("--settings") + 1]) == {"deniedMcpServers": [{"serverName": "claude.ai Slack"}]},
           "4 a signed-out claude.ai copy is set aside, so the plugin's copy is used")
        watch.signed_out_twins = real_twins
        watch.server_status = lambda: {"claude.ai Slack": "needs-auth", "claude.ai Notion": "connected",
                                       "claude.ai Asana": "needs-auth"}
        watch.plugin_twin_names = lambda: {"slack", "notion"}
        ok(watch.signed_out_twins() == ["claude.ai Slack"],
           "4 set aside only when signed out and a plugin has a copy (not a connected one, not one with no copy)")

        # 5 a new sweep
        st = {"sources": {}, "pending": {}}
        sw = watch.sweep_of(st, "property-broker", now)
        v = watch.sweep_view(st, "property-broker", now)
        ok(sw["phase"] == "learning" and v["when"] == "every day 18:00" and v["days_left"] == 14, "5 a new sweep learns, daily at 18:00")
        ok(watch.plan_sweeps(srcs, st, now) == [], "5 nothing to sweep before its first evening")

        # 6 a sweep that is due
        sw["last"] = watch.iso(now - dt.timedelta(days=2))
        ok(watch.plan_sweeps(srcs, st, now) == ["property-broker"], "6 a due sweep is queued")
        q = st["pending"]["property-broker"]
        ok(q.get("sweep") is True and watch.parse(q["since"]) < now - dt.timedelta(days=1), "6 through the woken path, from the last sweep")
        ok(watch.plan_sweeps(srcs, st, now) == [], "6 queued once")

        # 7 delivering
        daily = sub("property-bid-deadline", ["savills"], "once a day 08:30")
        srcs2 = {"outlook": source(daily)}
        with open(watch.CONF, "w") as fh:
            json.dump({"runs": "headless"}, fh)
        st = {"sources": {}, "pending": {"property-bid-deadline": {"since": watch.iso(now), "n": 0, "first": "",
                                                                     "source": "Outlook", "sweep": True}}}
        watch.sweep_of(st, "property-bid-deadline", now)["last"] = watch.iso(now - dt.timedelta(days=1))
        watch.running = lambda st: None
        with open(paths.SETTINGS, "w") as fh:
            json.dump({"skip_done": False}, fh)
        watch.deliver(srcs2, st, now)
        ok("Run each item once" in st["pending"]["property-bid-deadline"].get("waits", ""), "7 with Run each item once off, the sweep waits")
        with open(paths.SETTINGS, "w") as fh:
            json.dump({"skip_done": True}, fh)
        n0 = len(started)
        ok(watch.deliver(srcs2, st, now) == ["property-bid-deadline"] and len(started) == n0 + 1,
           "7 a due sweep starts, even for a once-a-day workflow")
        ok(st["running"].get("sweep") and st["sweeps"]["property-bid-deadline"]["last"] == watch.iso(now),
           "7 the run is marked as a sweep, and its last time moves")
        ok("property-bid-deadline" not in st.get("delivered", {}), "7 a sweep doesn't count as the workflow's daily run")

        # 7b what the run that was going already read
        now_sub = {"outlook": source(sub("customer-case-news", ["bw-"], "as soon as it arrives"))}
        for ledger, keys, want, why in (
                ([("started", "M1")], ["M1"], 1, "a run that never finished doesn't count"),
                ([("started", "M1"), ("needs_user", None)], ["M1"], 0, "already run by the run that was going: no second run"),
                ([("started", "M1"), ("done", None)], ["M1", "M2"], 1, "one of two still new: it runs")):
            with open(paths.DONE_LIST, "w") as fh:
                for stt, k in ledger:
                    fh.write(json.dumps(dict({"t": watch.iso(now), "wf": "wf-z", "item": "BW-1 12:20", "entry": "customer-case-news",
                                              "status": stt}, **({"input": {"message_link": k}} if k else {}))) + "\n")
            st = {"sources": {}, "pending": {"customer-case-news": {"since": watch.iso(now), "n": len(keys), "first": "x",
                                                                    "source": "Outlook", "keys": keys}}}
            n0 = len(started)
            watch.deliver(now_sub, st, now)
            ok(len(started) - n0 == want and "customer-case-news" not in st["pending"], "7 " + why)
        os.remove(paths.DONE_LIST)

        # 8 a sweep that has ended
        t0 = now - dt.timedelta(minutes=5)
        st = {"pending": {}, "matched": {"property-broker": ["K1"]}, "sources": {"outlook": {"items": {
            "K1": {"subject": "Bid Deadline: 1 Example Street", "from": "agent@savills.com"},
            "K2": {"subject": "New instruction: 4 Mill Lane", "from": "Sam <sam@knightfrank.co.uk>"}}}}}
        watch.sweep_of(st, "property-broker", now).update(phase="settled", settled="2026-12-01")
        lines = [{"t": watch.iso(t0 + dt.timedelta(minutes=1)), "wf": "wf-a", "item": "property-broker:K1",
                  "entry": "property-broker", "status": "done", "label": "Bid Deadline: 1 Example Street"},
                 {"t": watch.iso(t0 + dt.timedelta(minutes=2)), "wf": "wf-b", "item": "property-broker:K2",
                  "entry": "property-broker", "status": "done", "label": "New instruction: 4 Mill Lane"},
                 {"t": watch.iso(t0 + dt.timedelta(minutes=3)), "wf": "wf-c", "item": "nyt:X", "entry": "nyt", "status": "done"},
                 {"t": watch.iso(t0 - dt.timedelta(days=1)), "wf": "wf-d", "item": "property-broker:K9",
                  "entry": "property-broker", "status": "done"}]
        with open(paths.DONE_LIST, "w") as fh:
            fh.write("\n".join(json.dumps(x) for x in lines))
        misses = watch.finish_sweep(st, {"trigger": "property-broker", "started": watch.iso(t0)}, now)
        ok([m["run"] for m in misses] == ["wf-b"], "8 only what the watcher never matched is a miss (not other workflows, not earlier runs)")
        ok(misses[0]["rule"] == "knightfrank" and misses[0]["from"].endswith("knightfrank.co.uk>"), "8 the miss carries the rule that would catch it")
        sw = st["sweeps"]["property-broker"]
        ok(sw["phase"] == "learning" and sw["misses"] == 1 and sw["result"] == "1 missed", "8 a miss puts a settled sweep back to learning")
        ok(sw["until"] == (now.astimezone().date() + dt.timedelta(days=14)).isoformat(), "8 for another 14 days")
        sw["until"] = now.astimezone().date().isoformat()
        with open(paths.DONE_LIST, "w") as fh:
            fh.write(json.dumps(lines[0]))
        ok(watch.finish_sweep(st, {"trigger": "property-broker", "started": watch.iso(t0)}, now) == [], "8 nothing missed")
        v = watch.sweep_view(st, "property-broker", now)
        ok(v["phase"] == "settled" and v["when"] == "every Monday 18:00", "8 14 days without a miss: settled, on Mondays")

        # 9 the suggested rule
        ok(watch.suggest({"from": "Jane <jane@knightfrank.co.uk>"}) == "knightfrank", "9 the sender's domain")
        ok(watch.suggest({"from": "someone@gmail.com"}) is None and watch.suggest({}) is None, "9 never a free mail domain, or nothing")

        # 10 a background check
        with open(watch.TOOLS, "w") as fh:
            json.dump({"_servers": ["claude.ai Microsoft 365", "claude.ai Gmail", "plugin:productivity:linear", "jobspy"],
                       "mcp__claude_ai_Microsoft_365__": ["mcp__claude_ai_Microsoft_365__outlook_email_search",
                                                          "mcp__claude_ai_Microsoft_365__outlook_send_mail"]}, fh)
        seen = {}

        def fake_run(cmd, **kw):
            seen.update(cmd=cmd, env=kw.get("env", {}))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        real_run, subprocess.run = subprocess.run, fake_run
        watch.claude_bin = lambda: "/bin/true"
        try:
            watch.haiku("sys", "call", ["mcp__claude_ai_Microsoft_365__outlook_email_search"])
        finally:
            subprocess.run = real_run
        cmd = seen["cmd"]
        ok(seen["env"].get("MCP_CONNECTION_NONBLOCKING") == "false", "10 it waits for claude.ai's connectors")
        ok(cmd[cmd.index("--setting-sources") + 1] == "", "10 it reads no project or user settings")
        deny = [d["serverName"] for d in json.loads(cmd[cmd.index("--settings") + 1])["deniedMcpServers"]]
        ok("claude.ai Microsoft 365" not in deny and {"claude.ai Gmail", "plugin:productivity:linear", "jobspy"} <= set(deny),
           "10 every server it doesn't read is kept out, the one it reads is not")
        ok("mcp__claude_ai_Microsoft_365__outlook_send_mail" in cmd, "10 the read's sibling tools are disallowed")
        # 11 add watch rule
        broker2 = sub("property-broker", ["savills"])
        watch.sources = lambda: ({"outlook": source(broker2)}, [])
        watch.status = lambda *a, **k: {}
        with open(watch.CONF, "w") as fh:
            json.dump({"runs": "headless"}, fh)
        watch.dump(watch.STATE, {"sources": {"outlook": {"items": {
            "K2": {"subject": "New instruction: 4 Mill Lane", "from": "sam@knightfrank.co.uk"},
            "K3": {"subject": "Weekly summary", "from": "no-reply@revolut.com"}}}},
            "sweeps": {"property-broker": {"phase": "learning", "found": [
                {"label": "New instruction: 4 Mill Lane", "subject": "New instruction: 4 Mill Lane", "from": "sam@knightfrank.co.uk"}]}}})
        r = watch.add_rule("broker", "Knightfrank", check_only=True)
        ok(r["backtest"]["would_wake"] == 1 and r["backtest"]["misses_caught"] == 1 and "rules" not in watch.conf(),
           "11 --check: the backtest, and nothing changed")
        r = watch.add_rule("broker", "knightfrank")
        ok(r.get("added") and watch.conf()["rules"] == {"property-broker": ["knightfrank"]}, "11 added as a learned rule")
        ok(watch.load(watch.STATE, {})["sweeps"]["property-broker"]["found"][0].get("fixed") == "knightfrank", "11 the miss it catches is marked")
        ok(watch.add_rule("broker", "knightfrank").get("note") == "it already has this rule", "11 the same rule twice: nothing to add")
        ok("error" in watch.add_rule("broker", "a, b") and "error" in watch.add_rule("nope", "x"), "11 one rule, one workflow")
        watch.sources = lambda: ({"outlook": source(sub("property-broker", []))}, [])
        ok("anything new" in watch.add_rule("broker", "x").get("note", ""), "11 no filter: it already wakes for anything")

        # 13 a woken run that never happened: it left no trace, so it failed, whatever its process said
        paths.REQUESTS = os.path.join(tmp, "requests")
        os.makedirs(paths.REQUESTS)
        os.makedirs(watch.RUNS, exist_ok=True)
        T = lambda h: watch.iso(now - dt.timedelta(hours=h))

        def trace(name, at, woken=True, tid="property-broker"):
            rows = [{"header": True, "run": name, "started": at}, {"entry_match": tid}] + ([{"type": "Woken"}] if woken else [])
            with open(os.path.join(paths.REQUESTS, name + ".jsonl"), "w") as fh:
                fh.write("\n".join(json.dumps(x) for x in rows))

        def woke(h, **kw):
            return dict({"trigger": "property-broker", "started": T(h), "log": "x.log",
                         "line": "delegate run triggers property-broker: (woken: since %s, by Outlook's watcher, 1 new)" % T(h + 1)}, **kw)
        with open(os.path.join(watch.RUNS, "x.log"), "w") as fh:
            fh.write("delegate run\n\n`core-dispatcher` came back as `Unknown skill`.")
        trace("dispatch-1", T(50))
        st = {"woken": [woke(2, first="Bid Deadline: 1 Example Street"), woke(26, sweep=True), woke(50, sweep=True)], "matched": {},
              "sweeps": {"property-broker": {"phase": "learning", "began": "2026-12-01", "until": "2099-01-01", "last": T(26),
                                             "sweeps": 3, "misses": 0, "found": [], "result": "nothing new"}}}
        watch.judge(st, now)
        ok([w["ok"] for w in st["woken"]] == [False, False, True], "13 no trace: failed; a trace with its Woken line: ran")
        ok(st["woken"][0]["why"].startswith("Delegate wasn"), "13 why, from its log")
        sw = st["sweeps"]["property-broker"]
        ok(sw["good"] == T(50) and sw["result"] == "failed", "13 a failed sweep isn't 'nothing new'")
        f = watch.failures(st, "property-broker")
        ok(f["n"] == 2 and f["since"] == T(27) and f["items"] == ["Bid Deadline: 1 Example Street"],
           "13 both failures are kept, with what they were for and how far back")
        watch.finish_sweep(st, dict(st["woken"][1], ok=False), now)
        ok(sw["sweeps"] == 3 and sw["good"] == T(50), "13 a failed sweep doesn't count as one")
        st["pending"] = {}
        sw["last"] = T(26)
        watch.plan_sweeps({"outlook": source(broker)}, st, now)
        ok(watch.parse(st["pending"]["property-broker"]["since"]) < now - dt.timedelta(hours=50), "13 the next sweep goes back to the last one that ran")
        trace("dispatch-2", T(1), woken=False)
        ok(watch.failures(st, "property-broker") is None, "13 run by hand since: nothing left to show")

        # 12 a workflow that reads several systems: watched on each, woken once by whichever finds something first
        ok(watch.systems_of("Outlook · new emails in the support inbox; Kestrel Slack · new posts in #warehouse")
           == ["Outlook", "Kestrel Slack"], "12 the systems in a reads line, ; between them")
        ok(watch.systems_of("outlook · last 24 hours") == ["outlook"] and watch.systems_of("Gmail and Slack · x") == ["Gmail", "Slack"],
           "12 one system, or several named together")
        real_def, real_load = watch.entries.definition, watch.load
        watch.entries.definition = lambda name: {"system": "Kestrel Slack"} if name == "connection-kestrel-slack" else {}
        watch.load = lambda path, default: {} if path.endswith("kestrel-slack.json") else real_load(path, default)
        why = watch.source_of("Kestrel Slack", {})
        ok(isinstance(why, str) and "isn't set up yet" in why and "kestrel-slack" in why, "12 a system not set up says so, by its connection's name")
        watch.entries.definition, watch.load = real_def, real_load
        cases = sub("case-news", [])
        slack = dict(source(cases), key="kestrel-slack", label="Kestrel Slack", connection="kestrel-slack")
        srcs = {"outlook": source(cases), "kestrel-slack": slack}
        watch.read_connectors = lambda group, since: ({s["key"]: ([{"key": s["key"] + "-1", "from": "laura", "subject": "KO-11760"}], False)
                                                       for s in group}, 0.0, 1.0, {})
        st = {"sources": {}, "pending": {}}
        watch.check(srcs, st, now, force=True)
        p = st["pending"]["case-news"]
        ok(p["n"] == 2 and set(p["source"].split(" + ")) == {"Outlook", "Kestrel Slack"},
           "12 news on both systems: one pending wake that names both")
        watch.dump(watch.CONF, dict(watch.conf(), runs="headless"))
        n0 = len(started)
        ok(watch.deliver(srcs, st, now) == ["case-news"] and len(started) == n0 + 1, "12 it starts one woken run, not one per system")
    finally:
        subprocess.Popen = real_popen
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
