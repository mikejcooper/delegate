#!/usr/bin/env python3
"""Test of the Playbook: where each rule came from, and the version that added it.

  1  a source becomes a short label: cases, a run, you, a change you asked for, something of yours, Claude, nobody
  2  "my guess" anywhere in a source makes the rule a guess; the source itself is kept
  3  a skill's ## Rules are read with their step and source; an older ## Rules without either is not the Playbook's
  4  what new_workflow writes reads back the same, and a rule nobody sourced stays "Not recorded"
  5  a rule goes under its step; one with no step comes first, under Whole workflow
  6  changing a workflow: a retitled step's rules follow it, and steps changed with no rule changed says so
  7  a "#channel" in a Definition is text, "# note" is a comment
  8  a kind's rules that name no step it has are not lost
  9  the page draws it: the label, the opened source, a case workflow's kinds one at a time, a page with no saved rules

    python3 -I test_playbook.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
os.environ["DELEGATE_HOME"] = tempfile.mkdtemp()
import build_workflows as B  # noqa: E402
import change_workflow as C  # noqa: E402
import entries  # noqa: E402
import new_workflow as N  # noqa: E402
import path_model as P  # noqa: E402

FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


CASES = ["KO-101 Ann Lee", "KO-102 Bo Diaz", "BW-7"]
for src, guess, want in [
        ("Bo Diaz 4 Dec, Ann Lee 2 Dec", False, "2 cases, 2 and 4 Dec"),
        ("KO-101, KO-102 and BW-7, 2-8 Dec", False, "3 cases, 2 to 8 Dec"),
        ("Ann Lee, RMA 5531, 4 Dec", False, "1 case, 4 Dec"),
        ("Ann Lee 30 Dec, Bo Diaz 2 Jan", False, "2 cases, 30 Dec and 2 Jan"),
        ("8 cases", False, "8 cases"), ("0 cases: none yet", True, "Guess"),
        ("their one reply took 2 days", True, "Guess"),
        ("run wf-1a2b3c4d", False, "1 run"),
        ("you, when it was built", False, "You decided"), ("you, 12 Dec: skip videos", False, "You asked, 12 Dec"),
        ("your reply to Cy, 19 Dec 10:07", False, "Your reply to Cy, 19 Dec"),
        ("your Slack notes, 3 to 5 Dec", False, "Your Slack notes, 3 to 5 Dec"),
        ("Claude", True, "Claude chose"), ("", True, "Claude chose"), ("", False, "Not recorded")]:
    got = P.rule_source(src, guess, CASES)["label"]
    ok(got == want, f"1 {src!r} -> {got!r}" + ("" if got == want else f", want {want!r}"))
ok(P.rule_source("Ann Lee", False, CASES)["cases"] == ["KO-101 Ann Lee"], "1 the cases it came from can be opened")

le = P.lesson("No photo under £50", "Bo Diaz 8 Dec, my guess from 1 case", False, "", CASES)
ok(le["guess"] and le["src"]["label"] == "Guess, 1 case, 8 Dec", f"2 a guess inside the source: {le['src']['label']}")
ok(P.lesson("x", "my guess: slow", True)["f"] == "slow", "2 the words after it are the source")

rules = [{"rule": "Skip videos.", "step": "Pick it", "by": "you"}, {"rule": "Only you see it", "by": "claude"},
         {"rule": "Lead with the note", "step": "Write it?", "from": "your Slack notes, 3 Dec"}, {"rule": "Stop at 10"}]
body = "\n".join(N.rule_md(r) for r in rules)
real, tmp = entries.skill_file, tempfile.mkdtemp()
path = os.path.join(tmp, "SKILL.md")
entries.skill_file = lambda name: ("user", path)


def skill(text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


W = {"match": {"skill": "workflow-x"}}
skill("# X\n\n## Rules\n- Never open a link.\n- Report only.\n\n## Report\nx\n")
ok(B.skill_rules(W) == [], "3 an older ## Rules, with no step or source, is left out")
skill("# X\n\n## Your rules\n- Only you see it.\n\n## Report\nx (from y)\n")
ok([x["src"]["label"] for _s, x in B.skill_rules(W)] == ["Not recorded"], "3 ## Your rules with no idea to ask: Not recorded")
skill(f"# X\n\n## Rules\n{body}\n\n## Report\nx\n")
got = [(s, x["t"], x["src"]["label"], x["guess"]) for s, x in B.skill_rules(W)]
ok(got == [("Pick it", "Skip videos.", "You decided", False), ("", "Only you see it.", "Claude chose", True),
           ("Write it?", "Lead with the note.", "Your Slack notes, 3 Dec", False), ("", "Stop at 10.", "Not recorded", False)],
   f"4 written and read back: {got}")

skill("# X\n\n## Rules\n- At **In a branch**: Old one. (from Claude, since v2)\n- No source. (since v1)\n")
got = [(x["t"], x["src"]["label"], x.get("since")) for _s, x in B.skill_rules(W)]
ok(got == [("Old one.", "Claude chose", "v2"), ("No source.", "Not recorded", "v1")], f"4 an older rule says the version it was in: {got}")
wb = dict(W, path=[{"key": "a", "title": "Pick it", "short": "x"}, {"key": "c", "title": "Last", "short": "x"}],
          steps=[{"key": "a", "title": "Pick it"}, {"key": "b", "title": "In a branch"}, {"key": "c", "title": "Last"}])
B.step_playbook({"workflows": [wb]})
ok([x["title"] for x in wb["playbook"]] == ["Whole workflow", "Pick it", "In a branch", "Last"], "5 a step inside a choice gets its own row, in order")
skill(f"# X\n\n## Rules\n{body}\n\n## Report\nx\n")

st = lambda k, t: {"key": k, "title": t, "short": "x"}
w = dict(W, path=[st("a", "Pick it"), st("b", "Write it?")])
B.step_playbook({"workflows": [w]})
got = [(x["title"], len(x.get("rules") or [])) for x in w["playbook"]]
ok(got == [("Whole workflow", 2), ("Pick it", 1), ("Write it?", 1)], f"5 under their steps: {got}")
entries.skill_file = real

orig = {"rules": body, "steps": {"a": ["Pick it", "old"], "b": ["Write it?", "t"]}}
ch = {"sections": {"Rules": body}}
note = C.follow_rules(ch, orig, [{"key": "a", "title": "Choose it", "text": "new"}, {"key": "b", "title": "Write it?", "text": "t"}])
ok("At **Choose it**: Skip videos." in ch["sections"]["Rules"] and "Pick it" not in ch["sections"]["Rules"], "6 its rules follow a retitled step")
ok(bool(note), "6 the steps changed and no rule did: it says so")
ok(C.follow_rules({"sections": {"Rules": body}}, orig, [{"key": "a", "title": "Pick it", "text": "old"}, {"key": "b", "title": "Write it?", "text": "t"}]) is None,
   "6 nothing changed: no note")

d = entries.parse_definition("## Definition\n```yaml\nuses:\n  slack: posts in #ops and DMs   # its own\n```\n")
ok(d == {"uses": {"slack": "posts in #ops and DMs"}}, f"7 {d}")

k = {"steps": [{"label": "A", "kids": [{"label": "A1"}]}], "known_cases": CASES, "assumed": [
    {"step": "A", "text": "in"}, {"step": "A1", "text": "in too"}, {"step": "Gone", "text": "Kept", "from": "Ann Lee 4 Dec"}, {"text": "Never pays", "basis": "mine"}]}
ok([(x["t"], x["src"]["label"]) for x in P.loose_rules(k)] == [("Kept.", "1 case, 4 Dec"), ("Never pays.", "Claude chose")], "8 rules with no step are kept")


def page():
    if not shutil.which("node"):
        print("skip 9: no node")
        return
    with open(os.path.join(os.path.dirname(HERE), "workflow-viewer.html"), encoding="utf-8") as fh:
        src = fh.read()

    def func(name):
        m = re.search(r"^function " + name + r"\(.*?(?=^(?:function |/\*|var ))", src, re.S | re.M)
        return m.group(0)
    js = """var UI={},esc=function(t){return String(t==null?"":t)};function casesOf(v){return{cases:v.cases||[]}}function cmdName(){return"x"}
function summaryOf(){return"S"}function ckShort(l){return l}function cNs(v,n){return n+" cases"}function usesOf(v){return v.uses||[]}
function connOf(n){return{mail:{system:"Mail",status:"ok"},shop:{system:"Shop",status:"setup"}}[n]}function connSt(c){return c.status==="ok"?["Connected","ok"]:["Needs setup","warn"]}
""" + "".join(func(n) for n in ("cap1", "pbRows", "pbLessons", "pbVer", "pbDay", "pbCard", "pbLead", "pbWays", "pbSources", "pbHtml", "pbMarkdown"))
    L = lambda t, src, guess=False, v="v1": dict(P.lesson(t, src, guess, "", CASES), v=v)
    data = {
        "own": {"uses": [{"name": "mail", "what": "new mail"}, {"name": "shop", "what": "prices"}, {"name": "web", "what": "pages", "builtin": True}],
                "history": [{"v": "v1"}], "playbook": [
            {"n": "1", "title": "Pick", "key": "a", "rules": [L("Skip videos", "you, when it was built"), L("Cap 10", "", True, "draft")]},
            {"n": "2", "title": "Bare", "key": "b", "le": {"t": "nothing", "src": {"label": "Not recorded", "kind": "none"}}}]},
        "none": {"playbook": [{"n": "1", "title": "Pick", "key": "a", "le": {"t": "Picks", "v": "v1", "src": {"label": "Not recorded", "kind": "none"}}}]},
        "kinds": {"kinds_from": "skill", "cases": [{"key": "KO-101 Ann Lee"}], "case_kinds": [
            {"label": "One", "from_cases": CASES, "path": [{"n": "1", "title": "Look", "key": "Look", "learned": [L("First rule", "Ann Lee 4 Dec")]}]},
            {"label": "Two", "path": [{"n": "1", "title": "Look", "key": "Look", "learned": [L("Second rule", "8 cases")]}], "loose": [L("Never pays", "", True)]}]}}
    js += f"var D={json.dumps(data)},o={{}};" + """o.own=pbHtml(D.own);UI.pbOpen="w|1|1";o.open=pbHtml(D.own);UI.pbOpen=null;o.none=pbHtml(D.none);o.k0=pbHtml(D.kinds);
UI.pbOpen="0|1|0";o.kcase=pbHtml(D.kinds);UI.pbKind=1;o.k1=pbHtml(D.kinds);UI.pbKind=-1;o.kx=pbHtml(D.kinds);o.md=pbMarkdown(D.kinds);o.n=pbLessons(D.kinds).length;console.log(JSON.stringify(o))"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    if r.returncode:
        ok(False, "9 the page runs: " + r.stderr[:600])
        return
    o = json.loads(r.stdout)
    ok("You decided <i>· v1</i>" in o["own"] and "Claude chose <i>· Draft</i>" in o["own"] and "pb-card" not in o["own"], "9 each rule's label: source · version")
    ok("Connected" in o["own"] and 'data-ptab="connections">Needs setup' in o["own"] and "Public" in o["own"], "9 each account, and whether it's connected")
    ok("Bare" not in o["own"] and "1 guess to check" in o["own"], "9 a step with no rule or choice isn't listed")
    ok(o["open"].count("pb-card") == 1 and "Claude’s own choice" in o["open"] and "Correct it" in o["open"] and "not published yet" in o["open"], "9 a label opens its source under it")
    ok("these are its steps" in o["none"] and "Not recorded" in o["none"], "9 no saved rules: its steps, and it says so")
    ok("First rule" in o["k0"] and "Second rule" not in o["k0"] and "Two" in o["k0"], "9 the first kind is open")
    ok('data-casepg="KO-101 Ann Lee"' in o["kcase"], "9 a rule's case can be opened")
    ok("Second rule" in o["k1"] and "Never pays" in o["k1"] and "First rule" not in o["k1"], "9 one kind at a time")
    ok("First rule" not in o["kx"] and "Second rule" not in o["kx"], "9 or none")
    ok(all(t in o["md"] for t in ("First rule. _(1 case, 4 Dec, v1)_", "Second rule", "Never pays")) and o["n"] == 3, "9 the download and the tab's number have every kind")


page()
print("all passed" if not FAILS else f"{len(FAILS)} failed")
sys.exit(1 if FAILS else 0)
