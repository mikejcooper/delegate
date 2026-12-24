#!/usr/bin/env python3
"""A workflow is a readable skill folder (core-architect rule 35), end to end, on a throwaway folder. Nothing real is
touched: the made-up case workflow in fixtures/customer-cases is copied into a temp project, with its board file and case file.

  1  the kind files read back the same, knowledge.md and always-asks parse, the build takes the kinds from the folder
     (keeping each kind's evidence from the board file)
  2  a draft: a real run reads the published version (its copy, version "v1", not "v1+draft"); a test reads the draft
  3  the brief names the files a run reads and the always-asks steps
  4  the runner: an automatic approval of an always-asks case step is refused; of an if-new step it is written
  5  the report-back: a case on a step its kind doesn't have is refused; a fitting one is stamped with the version
     and its suggestion kept (twice the same: one suggestion, two pieces of evidence); the case file records the version
  6  publishing moves open cases to v2 and flags the one whose step the draft renamed
  7  Change mode still reads the folder's SKILL.md with no diff

    python3 -I test_skill_folder.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
ITEM_ID = os.path.join(os.path.dirname(os.path.dirname(HERE)), "skills", "core-dispatcher", "item_id.py")
FIX = os.path.join(HERE, "fixtures", "customer-cases")   # its own made-up workflow: what is installed here never matters
SK = "workflow-support-customer-cases"
FAILS = []


def ok(cond, what, extra=""):
    print(("ok   " if cond else "FAIL ") + what + ("" if cond else f"   [{str(extra)[:400]}]"))
    if not cond:
        FAILS.append(what)


def run(proj, script, *args, raw=False):
    r = subprocess.run([sys.executable, "-I", script if os.path.isabs(script) else os.path.join(SCRIPTS, script),
                        *args], cwd=proj, env=dict(os.environ, CLAUDE_PROJECT_DIR=proj), capture_output=True,
                       text=True)
    if raw:
        return r
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"raw": r.stdout[-500:], "err": r.stderr[-800:], "code": r.returncode}


def py(proj, code):
    r = subprocess.run([sys.executable, "-I", "-c", f"import sys;sys.path.insert(0,{SCRIPTS!r})\n" + code], cwd=proj,
                       env=dict(os.environ, CLAUDE_PROJECT_DIR=proj), capture_output=True, text=True)
    return r.stdout + r.stderr


def main():
    src = os.path.join(FIX, "skill")
    proj = os.path.realpath(tempfile.mkdtemp(prefix="dl-folder-"))
    home = os.path.join(proj, ".delegate-data")
    dst = os.path.join(proj, ".claude", "skills", SK)
    shutil.copytree(src, dst)
    os.makedirs(os.path.join(home, "config", "board"))
    shutil.copy(os.path.join(FIX, "board.json"),
                os.path.join(home, "config", "board", SK + ".json"))
    cf = os.path.join(home, "history", "work", "agent-customer-cases", "cases.json")
    os.makedirs(os.path.dirname(cf))
    with open(cf, "w", encoding="utf-8") as fh:
        json.dump({"cases": [
            {"key": "KO-1", "kind": "Order changes", "step": "Pull it if picked", "status": "open", "what": "move"},
            {"key": "KO-2", "kind": "Warranty faults", "step": "Check the order", "status": "open", "what": "stove"},
            {"key": "KO-3", "kind": "Warranty faults", "step": "Tell the supplier", "status": "closed", "what": "x"}]},
            fh)
    with open(os.path.join(home, "config", "settings.json"), "w") as fh:
        json.dump({"auto_approve": True}, fh)   # the default: it must not cover what always asks
    try:
        # 1 ---------------------------------------------------------------- the folder reads
        ck = run(proj, "skill_kinds.py", "check", SK)
        ok(ck.get("ok") is True, "every kind file reads back the same", ck)
        asks = run(proj, "skill_kinds.py", "asks", SK)
        ok("a refund" in asks.get("actions", []) and asks["steps"]["Order changes"]["Make the change"] == "always"
           and asks["steps"]["Order changes"]["Pull it if picked"] == "if_new", "always-asks: actions and step modes", asks)
        kn = run(proj, "skill_kinds.py", "knowledge", SK)
        ok(len(kn) >= 4 and all(k["applies"] and k["evidence"] for k in kn), "knowledge.md entries parse", kn)
        b = run(proj, "build_workflows.py", raw=True)
        data = open(os.path.join(home, "system", "board", "workflows-data.js"), encoding="utf-8").read()
        defs = json.loads(data[data.index("=") + 1:data.rstrip().rindex(";")])
        w = next(x for x in defs["workflows"] if (x.get("match") or {}).get("skill") == SK)
        ok(w.get("kinds_from") == "skill" and len(w["case_kinds"]) == 5 and all(k.get("steps") for k in w["case_kinds"]),
           "the build takes the kinds from the skill folder", b.stdout[-300:] + b.stderr[-300:])
        ok(any(k.get("found") for k in w["case_kinds"]), "the build keeps each kind's evidence from the board file")
        # 2 ---------------------------------------------------------------- published vs draft
        st = run(proj, "skill_history.py", "start")
        ok(st.get("saved") or st.get("started"), "history starts: v1", st)
        kpath = os.path.join(dst, "kinds", "order-changes.md")
        t = open(kpath, encoding="utf-8").read()
        with open(kpath, "w", encoding="utf-8") as fh:   # a draft: a step renamed
            fh.write(t.replace("**Pull it if picked**", "**Pull it once picked**"))
        cur = run(proj, "skill_history.py", "current", SK)
        pub = run(proj, "skill_history.py", "published", SK)
        ok(cur.get("version") == "v1+draft", "a test reads the draft: v1+draft", cur)
        ok(pub.get("version") == "v1" and pub.get("draft") and pub["folder"] != dst
           and "Pull it if picked" in open(os.path.join(pub["folder"], "kinds", "order-changes.md")).read(),
           "a real run reads the published copy: v1, the old step name", pub)
        # 3 ---------------------------------------------------------------- the brief
        br = run(proj, "run_brief.py", "check case news", "dispatch-t1", raw=True).stdout
        ok("published/" + SK + "/v1/SKILL.md" in br and "kinds/order-changes.md" in br,
           "the brief points a real run at the published folder and names its files", br[:600])
        ok("Order changes: Make the change" in br and "waits on the Inbox whatever Approve automatically says" in br,
           "the brief says what always asks, whatever the switch", br[-1500:])
        # 4 ---------------------------------------------------------------- the runner's guard
        req = "dispatch-t1"
        run(proj, "run_item.py", "line", req, json.dumps({"header": True, "run": req, "request": "check case news",
                                                          "started": "2026-12-16T09:00:00Z"}))
        bt = run(proj, "run_item.py", "batch", req, "--entry", "case-news", "--skill", SK, "--label", "Case news")
        rid = bt.get("run", "")
        chk = run(proj, ITEM_ID, "check", "case-news", "msg-1")
        wf = chk.get("wf", "")
        s1 = run(proj, "run_item.py", "start", req, "--wf", wf, "--attempt", "1", "--entry", "case-news", "--item",
                 "msg-1", "--label", "KO-1 move", "--skill", SK, "--input", '{"case_key":"KO-1"}', "--batch", rid)
        item = s1.get("run", "")
        ok(item.endswith("-a1"), "an item starts in the batch", s1)
        led = [json.loads(x) for x in open(os.path.join(home, "history", "done-list.jsonl")) if x.strip()]
        ok(any(r.get("trace") == item + ".jsonl" and r.get("version") == "v1" for r in led),
           "the real run is recorded on v1 (published), not the draft", led[-1:])
        bad = run(proj, "run_item.py", "line", item, json.dumps({
            "type": "Approved Automatically", "step": "Draft the next move", "status": "done", "kind": "Order changes",
            "case_step": "Make the change", "result": "Approved automatically: the address change"}), raw=True)
        ok(bad.returncode != 0 and "always asks" in (bad.stdout + bad.stderr),
           "an automatic approval of an always-asks step is refused", bad.stdout + bad.stderr)
        bad2 = run(proj, "run_item.py", "line", item, json.dumps({
            "type": "Approved Automatically", "step": "Draft the next move", "status": "done",
            "result": "Approved automatically: a refund of £40", "ask": {"q": "Send the refund?"}}), raw=True)
        ok(bad2.returncode != 0, "an automatic approval of a refund is refused (## Always asks)", bad2.stdout)
        good = run(proj, "run_item.py", "line", item, json.dumps({
            "type": "Approved Automatically", "step": "Draft the next move", "status": "done", "kind": "Order changes",
            "case_step": "Pull it if picked", "result": "Approved automatically: ask Jamie to pull it"}), raw=True)
        ok(good.returncode != 0 and "waits for your yes on the Inbox" in good.stdout + good.stderr,
           "a case agent's own question at an if-new step is never answered for you", good.stdout)
        # 5 ---------------------------------------------------------------- the report-back
        wrong = run(proj, "run_item.py", "end", item, "--status", "done", json.dumps({
            "summary": "x", "verdict": "x", "attention": "none",
            "case": {"key": "KO-1", "kind": "Order changes", "step": "Pull it once picked"}}), raw=True)
        ok(wrong.returncode != 0 and "not on the Order changes path" in (wrong.stdout + wrong.stderr),
           "a case on a step the published kind doesn't have is refused", wrong.stdout + wrong.stderr)
        sug = {"kind": "Order changes", "step": "Pull it if picked", "text": "A picked order that is already in a van "
               "goes to a redirect"}
        fine = run(proj, "run_item.py", "end", item, "--status", "done", json.dumps({
            "summary": "Asked Jamie to pull KO-1", "verdict": "Pulled", "attention": "none",
            "case": {"key": "KO-1", "kind": "Order changes", "step": "Pull it if picked", "new_to_me": False,
                     "drafted": ["ask for Jamie"], "suggest": [sug]}}))
        ok(fine.get("ended") == item and "suggestions" in fine, "a fitting case is accepted and its suggestion kept", fine)
        endl = [json.loads(x) for x in open(os.path.join(home, "history", "runs", item + ".jsonl")) if x.strip()][-1]
        ok((endl.get("case") or {}).get("version") == "v1", "the report-back is stamped with v1", endl)
        upd = run(proj, "case_file.py", "update", cf, "--run", item, "--cases",
                  json.dumps([{"key": "KO-1", "step": "Pull it if picked", "last_event": "Asked Jamie"}]))
        cases = {c["key"]: c for c in json.load(open(cf))["cases"]}
        ok(cases["KO-1"].get("version") == "v1", "the case file records the version the run used", upd)
        # 5b --------------------------------------------------------------- your own choices for one case
        st = run(proj, "case_file.py", "set", "--skill", SK, "--key", "KO-1", "--step", "Pull it if picked",
                 "--mode", "ask")
        ok(st.get("modes", {}).get("Pull it if picked") == "ask", "a case's step is set to ask you first", st)
        again = run(proj, "run_item.py", "line", item, json.dumps({
            "type": "Approved Automatically", "step": "Draft the next move", "status": "done", "kind": "Order changes",
            "case": "KO-1", "case_step": "Pull it if picked", "result": "Approved automatically: ask Jamie"}), raw=True)
        ok(again.returncode != 0 and "ask you first" in (again.stdout + again.stderr),
           "an automatic approval at a step you set to ask is refused, for that case", again.stdout + again.stderr)
        other = run(proj, "run_item.py", "line", item, json.dumps({
            "type": "Approved Automatically", "step": "Draft the next move", "status": "done", "kind": "Order changes",
            "case": "KO-2", "case_step": "Pull it if picked", "result": "Approved automatically: ask Jamie"}), raw=True)
        ok(other.returncode != 0 and "ask you first" not in other.stdout + other.stderr,
           "your choice for one case is not another case's reason", other.stdout)
        run(proj, "case_file.py", "set", "--skill", SK, "--key", "KO-1", "--step", "Pull it if picked", "--mode", "mine")
        sent = run(proj, "run_item.py", "line", item, json.dumps({
            "type": "Slack Message Sent", "step": "Draft the next move", "status": "done", "case": "KO-1",
            "case_step": "Pull it if picked", "result": "Asked Jamie"}), raw=True)
        ok(sent.returncode != 0 and "leave it to you" in (sent.stdout + sent.stderr),
           "a write at a step you kept for yourself is refused", sent.stdout + sent.stderr)
        al = run(proj, "case_file.py", "set", "--skill", SK, "--key", "KO-1", "--step", "Make the change", "--mode", "own")
        ok(not al.get("error") and (al.get("modes") or {}).get("Make the change") == "own",
           "a step that always asks starts on ask me first but can be switched to handle it for one case", al)
        sw = run(proj, "run_item.py", "line", item, json.dumps({
            "type": "Approved Automatically", "step": "Draft the next move", "status": "done", "kind": "Order changes",
            "case": "KO-1", "case_step": "Make the change", "result": "Approved automatically: the address change"}))
        ok("wrote" in sw, "switched to handle it on that case, its automatic approval is written", sw)
        rf = run(proj, "run_item.py", "line", item, json.dumps({
            "type": "Approved Automatically", "step": "Draft the next move", "status": "done", "kind": "Order changes",
            "case": "KO-1", "case_step": "Make the change", "result": "Approved automatically: a refund of £40",
            "ask": {"q": "Send the refund?"}}), raw=True)
        ok(rf.returncode != 0, "an action under ## Always asks still waits for a yes, whatever the switch", rf.stdout)
        nt = run(proj, "case_file.py", "set", "--skill", SK, "--key", "KO-1", "--note", "use the courier's form")
        c1 = {c["key"]: c for c in json.load(open(cf))["cases"]}["KO-1"]
        ok(nt.get("notes") == 1 and c1["history"][0].get("by") == "you" and c1["notes"][0]["text"] == "use the courier's form",
           "a note is kept on the case, with a line by you in its history", c1.get("history", [])[:2])
        wt = run(proj, "case_file.py", "waiting", "--skill", SK, "--key", "KO-1")
        ok(wt.get("wf") is None and "no run waits on you" in str(wt.get("why")), "approve finds no run waiting on a case that isn't", wt)
        cmd = run(proj, "commands.py", "parse", 'delegate case KO-1 of workflow support-customer-cases: at "Pull it if picked": ask me first')
        ok(cmd.get("skill") == "core-dispatcher", "the board's case line is a dispatcher command", cmd)
        run(proj, "case_file.py", "set", "--skill", SK, "--key", "KO-1", "--step", "Pull it if picked", "--mode", "own")
        # the same suggestion from a second case: one entry, two pieces of evidence
        out2 = py(proj, f"import skill_kinds\nskill_kinds.suggest({SK!r},'wf-x-a1','KO-9',[{sug!r}],'v1')\n"
                        f"import json;print(json.dumps(skill_kinds.suggestions({SK!r})))")
        ss = json.loads(out2.strip().splitlines()[-1])
        ok(len(ss) == 1 and len(ss[0]["evidence"]) == 2, "the same suggestion twice: one entry, two cases", ss)
        # 6 ---------------------------------------------------------------- publish moves the cases
        sv = run(proj, "skill_history.py", "save", "--via", "architect", "--message", "Rename a step", "--only", SK)
        mv = ((sv.get("cases") or {}).get(SK) or {})
        cases = {c["key"]: c for c in json.load(open(cf))["cases"]}
        ok(sv.get("saved") and mv.get("version") == "v2" and mv.get("moved") == 2, "publishing moves the 2 open cases to v2", sv)
        ok("Pull it if picked" in (cases["KO-1"].get("clash") or "") and not cases["KO-2"].get("clash")
           and cases["KO-2"].get("version") == "v2" and cases["KO-3"].get("version") != "v2",
           "the case on a renamed step is flagged; the others move; a closed one stays", cases)
        pub2 = run(proj, "skill_history.py", "published", SK)
        ok(pub2.get("version") == "v2" and not pub2.get("draft") and pub2["folder"] == dst,
           "once published, a real run reads the skill's own folder: v2", pub2)
        # 7 ---------------------------------------------------------------- Change mode still fits
        op = run(proj, "change_workflow.py", "open", SK)
        ap = run(proj, "change_workflow.py", "apply", SK, "--note", "x", "--summary", "x", "--check")
        ok(op.get("opened") and ap.get("skill_diff") == [] and ap.get("board_diff") == [],
           "Change mode opens the folder's SKILL.md and writes it back with no diff", ap)
    finally:
        shutil.rmtree(proj, ignore_errors=True)
    print(f"\n{'FAIL: ' + str(len(FAILS)) if FAILS else 'all passed'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
