"""One Path (Core steps UI): kind files with sub-steps and When lines read and write back the same, the Path model
(path_model.py) gives every step one grey line and no tags, a case's report-back is checked (sub-step, drafts, its own
call), and what it carries lands on the case file (case_file.carry)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import case_file  # noqa: E402
import path_model as P  # noqa: E402
import skill_kinds as K  # noqa: E402

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(("ok  " if ok else "FAIL"), name, "" if ok else f"\n  got  {got!r}\n  want {want!r}")


KIND = """---
kind: Warranty faults
handled by: you
takes: same day to 2 weeks
---
# Warranty faults

A customer emails that something they bought broke.

Where: Outlook · Support inbox
Ends: replaced, repaired or declined
Learned from: KO-11702

## Spot it
Arrives: Outlook support inbox
- the item broke after use

## Path
Each step: who does it, how long it usually waits, and whether it asks you first (no; if new: only when the case is new to the tracker; always).
1. **Check the order** · by the tracker · asks: no
   In short: Reads the **order** and any earlier claim before anything else.
   Tracker: reads the order and any earlier claim
2. **Photo in hand?** · by the customer · waits 1-5 days · asks: if new
   Tracker: asks for the photo and chases once
   2.1 **Ask for the photo** · by the tracker · asks: no
       Tracker: sends your reply asking for a photo
   2.2 **Chase once** · by the tracker · waits 2 working days · asks: no
       Tracker: chases once
3. **Decide the answer** · by you · asks: always
4. **Ship the replacement** · by Jamie · waits same day · asks: no
   When: only after Replace
5. **Tell the supplier** · by Fellpole · waits 2-3 days · asks: no
   When: pole or tent faults

## Decisions
- At **Decide the answer**: In warranty? Replace or repair; past it decline

## Rules
- At **Photo in hand?** (Limits): Under £50, no photo needed (from Dev Patel, 8 Dec)
"""

k = K.parse_kind(KIND)
check("a kind with sub-steps and When lines writes back the same", K.render_kind(k), KIND)
check("sub-steps are read under their step", [x["label"] for x in k["steps"][1].get("kids", [])],
      ["Ask for the photo", "Chase once"])
check("a When line is read", k["steps"][3].get("when"), "only after Replace")

path = P.from_kind(k, [{"title": "A known batch fault skips the photo",
                        "applies": [{"kind": "Warranty faults", "step": "Photo in hand?"}], "evidence": ["your step-in"]}])
check("numbers, sub-steps numbered 2.1", [s["n"] for s in path] + [x["n"] for x in path[1]["kids"]],
      ["1", "2", "3", "4", "5", "2.1", "2.2"])
check("faces: the agent, someone's initial, you", [s["face"]["t"] for s in path], ["✦", "C", "You", "J", "F"])
check("the grey line says who, how long and whether it asks you", path[1]["line"],
      "the customer · 1-5 days · asks you first if it’s new")
check("when it applies goes in the grey line, not a tag", path[3]["line"], "Jamie · same day · only after Replace")
check("a bare condition reads as 'only for …'", path[4]["line"], "Fellpole · 2-3 days · only for pole or tent faults")
check("a decision you make starts on Ask me first", (path[2]["ask"], path[2].get("always")), ("ask", True))
check("a step the agent does starts on Handle it", path[0]["ask"], "handle")
check("a step with sub-steps says how many", path[1]["out"], "2 steps")
check("why it works this way: rules, then Knowledge", [w["g"] for w in path[1]["why"]], ["Limits", "Knowledge"])
told = P.from_kind(k, None, {"kind:Warranty faults/Photo in hand?": {"says": "Asks for a photo.", "points": [["Never", "asks under £50"]], "answers": []},
                              "kind:Warranty faults/Chase once": {"says": "Chases once.", "points": [], "answers": []}})
check("a kind's step carries its written words, sub-steps too, and a step without any keeps its own text",
      (told[1].get("told"), told[1]["kids"][1].get("told"), told[0].get("told"), bool(told[0]["prose"])),
      ({"says": "Asks for a photo.", "points": [["Never", "asks under £50"]]}, {"says": "Chases once."}, None, True))
check("find a sub-step by name", (P.find(path, "Chase once") or {}).get("n"), "2.2")

k7 = dict(k, steps=k["steps"] + [{"label": f"Extra {i}", "by": "the tracker"} for i in range(2)])
check("more than 6 at the top is too long", P.too_long(P.from_kind(k7)), True)

W = {"steps": [{"key": "a", "title": "Read it", "what": "reads the page", "makes": "the text", "stage": "s1"},
               {"key": "b", "title": "Which kind?", "type": "dec", "stage": "s2",
                "alts": [{"when": "Sport", "then": "compare"}, {"when": "Other", "then": "summary", "ends": True}]},
               {"key": "c", "title": "Compare outlets", "on": {"step": "b", "alt": 0}}],
     "stages": [{"key": "s1", "title": "Read the article", "makes": "the article's text"},
                {"key": "s2", "title": "Check it", "makes": "a verdict"}]}
one = P.from_workflow(W)
check("a stage of one step is that step, never a part with 1 step",
      [(s["n"], s["key"], len([k for k in s.get("kids") or [] if "#" not in k["key"]])) for s in one], [("1", W["steps"][0]["key"], 0), ("2", "b", 0)])
check("a decision on its own there keeps its ways", [k["title"] for k in one[1]["kids"]], ["Sport", "Other"])
W2 = dict(W, steps=W["steps"] + [{"key": "a2", "title": "Note its date", "stage": "s1"}, {"key": "b2", "title": "Write it up", "stage": "s2"}])
wp = P.from_workflow(W2)
check("a workflow's stages are its steps", [s["title"] for s in wp], ["Read the article", "Check it"])
check("a stage counts the rows it opens to", [s["out"] for s in wp], ["2 steps", "2 steps"])
check("one level of nesting: a decision inside a stage keeps its ways on the right",
      (wp[1]["kids"][0].get("kids"), wp[1]["kids"][0]["out"]), (None, "2 ways"))
flat = P.from_workflow(dict(W, stages=[]))
check("without stages, a decision's ways are its sub-steps", [x["title"] for x in flat[1]["kids"]], ["Sport", "Other"])
check("a way that ends says so", flat[1]["kids"][1]["out"], "ends")

# a case's report-back, checked against the kind files
with tempfile.TemporaryDirectory() as d:
    os.makedirs(os.path.join(d, "kinds"))
    with open(os.path.join(d, "kinds", "warranty-faults.md"), "w", encoding="utf-8") as fh:
        fh.write(KIND)
    ok = {"key": "KO-1", "kind": "Warranty faults", "step": "Photo in hand?", "sub": "Chase once"}
    check("a sub-step under its step fits", K.check_case(None, ok, d), [])
    check("a sub-step may be the case's step", K.check_case(None, dict(ok, step="Chase once", sub=None), d), [])
    bad = K.check_case(None, dict(ok, sub="Ship it"), d)
    check("a sub-step not under its step is refused", len(bad) == 1 and "not under" in bad[0], True)
    check("drafts need their text word for word",
          bool(K.check_case(None, dict(ok, drafts=[{"to": "Hannah"}]), d)), True)
    call = {"title": "replace now", "why": "batch R-0322", "changes": [
        {"step": "Ship the replacement", "what": "when", "was": "same day", "now": "today"},
        {"step": "Check the batch list", "what": "added", "after": "Tell the supplier", "now": "adds it"}]}
    check("its own call with a change of when and an added step fits", K.check_case(None, dict(ok, call=call), d), [])
    check("a change must say what kind of change it is",
          bool(K.check_case(None, dict(ok, call={"changes": [{"step": "x", "what": "colour"}]}), d)), True)
    check("an added step must say where it goes",
          bool(K.check_case(None, dict(ok, call={"changes": [{"step": "x", "what": "added"}]}), d)), True)

    # what the report-back carries lands on the case file, and goes when it no longer waits on you
    f = os.path.join(d, "cases.json")
    with open(f, "w", encoding="utf-8") as fh:
        json.dump({"cases": [{"key": "KO-1", "kind": "Warranty faults", "step": "Photo in hand?"}]}, fh)
    tm = case_file.test_mode
    case_file.test_mode = lambda: False
    try:
        dr = [{"to": "Hannah", "via": "Outlook", "step": "Photo in hand?", "text": "Hi Hannah, could you send a photo?"}]
        case_file.carry(f, "KO-1", dict(ok, drafts=dr, call=call, new_to_me=True), "wf-1-a1", True)
        c = json.load(open(f))["cases"][0]
        check("drafts, its call, the sub-step and new_to_me are on the case",
              (c.get("drafts"), c.get("call", {}).get("title"), c.get("sub"), c.get("new_to_me")),
              (dr, "replace now", "Chase once", True))
        case_file.carry(f, "KO-1", {"key": "KO-1", "kind": "Warranty faults", "step": "Decide the answer"}, "wf-1-a2", False)
        c = json.load(open(f))["cases"][0]
        check("a run that no longer waits on you clears its drafts and sub-step; its call stays",
              ("drafts" in c, "sub" in c, c.get("call", {}).get("title")), (False, False, "replace now"))
        check("a case not in the file is left alone", case_file.carry(f, "KO-9", ok, "wf-9-a1", True), None)
        # what happened at each step: the run's trail lines, kept across runs (Core steps UI 13)
        tr = [{"step": "Photo in hand?", "at": "2026-12-03T09:12", "text": "Asked Isla for a **photo**",
               "details": [["To", "Isla · Outlook"]], "quote": "Could you send a photo?"},
              {"step": "Photo in hand?", "text": "**Chased once**"}]
        check("trail lines on its steps fit", K.check_case(None, dict(ok, trail=tr), d), [])
        check("a trail line on a step not on the path is refused",
              bool(K.check_case(None, dict(ok, trail=[{"step": "Fly to Mars", "text": "x"}]), d)), True)
        check("a trail line needs its text", bool(K.check_case(None, dict(ok, trail=[{"step": "Photo in hand?"}]), d)), True)
        check("details are label-value pairs",
              bool(K.check_case(None, dict(ok, trail=[dict(tr[0], details=["To Isla"])]), d)), True)
        case_file.carry(f, "KO-1", dict(ok, trail=tr), "wf-1-a3", False)
        case_file.carry(f, "KO-1", dict(ok, trail=[{"step": "Decide the answer", "text": "You chose **replace**"}]), "wf-1-a4", False)
        c = json.load(open(f))["cases"][0]
        check("each run's trail lines are added, with its run and a time",
              [(x["run"], x["text"], bool(x.get("at"))) for x in c["trail"]],
              [("wf-1-a3", "Asked Isla for a **photo**", True), ("wf-1-a3", "**Chased once**", True),
               ("wf-1-a4", "You chose **replace**", True)])
        check("its details and quote are kept", (c["trail"][0]["details"], c["trail"][0]["quote"]),
              ([["To", "Isla · Outlook"]], "Could you send a photo?"))
        case_file.carry(f, "KO-1", dict(ok, trail=[{"step": "Photo in hand?", "text": "Asked again"}]), "wf-1-a3", False)
        c = json.load(open(f))["cases"][0]
        check("the same run reporting again replaces its own lines", [x["text"] for x in c["trail"]],
              ["You chose **replace**", "Asked again"])
    finally:
        case_file.test_mode = tm

print("all passed" if not fails else f"{fails} failed")
# an opened step's explainer: In short (else What), and the facts
check("In short is read", k["steps"][0].get("short"), "Reads the **order** and any earlier claim before anything else.")
check("In short is written back first", "   In short: Reads the **order**" in K.render_kind(k), True)
check("the step's sentence is its In short", path[0]["short"], "Reads the **order** and any earlier claim before anything else.")
ph = P.find(path, "Photo in hand?")
check("the facts leave out what the grey line shows", [f[0] for f in ph["facts"]], [])
check("the grey line still says how long", "1-5 days" in ph["line"], True)
k_no = K.parse_kind(KIND.replace("   In short: Reads the **order** and any earlier claim before anything else.\n", "")
                    .replace("   Tracker: reads the order and any earlier claim", "   What: The order and any earlier claim\n   Tracker: reads the order and any earlier claim"))
check("no In short: the sentence is its What", P.from_kind(k_no)[0]["short"], "The order and any earlier claim")

check("an In short with the tracker words repeats its row",
      K.short_repeats({"label": "Send a label", "short": "It **creates the label and drafts the email**.",
                       "tracker": "creates the label and drafts the email"}), "grey line")
check("one that adds to the row does not",
      K.short_repeats({"label": "Send a label", "short": "Gets the item on its way back.",
                       "tracker": "creates the label and drafts the email"}), "")
check("the deep dive's short reaches the kind file", "short" in open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
      "..", "scripts", "agent_build.py")).read().split('keep = ("label"')[1][:20], True)


# every workflow, not only case kinds: a loop is one step with its steps as sub-steps; the grey line is the tip and,
# opened, the what, never the line again
WF = {"id": "w", "loops": [{"key": "each", "each": "story", "title": "For each story", "max": 5,
                            "steps": ["read", "write"]}],
      "steps": [{"key": "get", "title": "Get the stories", "tip": "Read the front page.", "what": "Read the front page."},
                {"key": "read", "title": "Read it", "tip": "Read the story.", "what": "Opens the story and reads its text."},
                {"key": "write", "title": "Write a line", "tip": "Writes one sentence about…",
                 "what": "Writes one sentence about what it says."},
                {"key": "send", "title": "Send it", "tip": "Send the list.", "what": "Send the list. Then mark it sent."}]}
wp = P.from_workflow(WF)
check("a loop is one step", [s["title"] for s in wp], ["Get the stories", "For each story", "Send it"])
check("its steps are its sub-steps, numbered 2.1", [k["n"] for k in wp[1]["kids"]], ["2.1", "2.2"])
check("the loop says how many, up to what, and the steps inside it", (wp[1]["out"], wp[1]["line"]), ("2 steps", "Each story in turn, up to 5: Read it → Write a line"))
check("a what that only repeats the tip adds nothing", "short" in wp[0], False)
check("a different what opens under the tip", wp[1]["kids"][0]["short"], "Opens the story and reads its text.")
check("a tip cut from its what: the whole sentence is the line, nothing repeats it",
      (wp[1]["kids"][1]["line"], "short" in wp[1]["kids"][1]), ("Writes one sentence about what it says.", False))
check("a what that starts with the tip opens on the rest", wp[2]["short"], "Then mark it sent.")

dw = P.from_workflow({"id": "w", "steps": [{"key": "q", "type": "dec", "title": "Due?", "what": "Is it due", "alts": [{"when": "Yes", "then": "Sends"}, {"when": "No", "then": "Stops"}],
                                            }, {"key": "s", "title": "Send", "what": "Sends it", "told": {"says": "Sends it.", "points": [], "answers": []}}]})
check("a decision with no written words opens to its answers as they are", dw[0]["told"], {"answers": [["Yes", "Sends"], ["No", "Stops"]]})
check("its answers stay rows for a run to mark", [k["key"] for k in dw[0]["kids"]], ["q#0", "q#1"])
check("a step's written words reach its Path, empty parts left out", dw[1]["told"], {"says": "Sends it."})

# a stage's grey line says what happens in it (its tip), not only what it makes
ST = {"id": "s", "stages": [{"key": "a", "title": "Find it", "makes": "the place", "tip": "Find where it is."},
                            {"key": "b", "title": "Tell you", "makes": "a message"}],
      "steps": [{"key": "x", "title": "X", "stage": "a"}, {"key": "x2", "title": "X2", "stage": "a"},
                {"key": "y", "title": "Y", "stage": "b"}, {"key": "y2", "title": "Y2", "stage": "b"}]}
check("a stage's line is its tip, else what it makes", [s["line"] for s in P.from_workflow(ST)],
      ["Find where it is.", "a message"])


# Simple | Details (path.js): a plan's titles alone with an ⓘ, or each line under its title
def rows(view, opts):
    js = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "path.js")
    code = ("global.document={addEventListener:function(){},querySelector:function(){return null}};"
            "global.localStorage={getItem:function(){return %s},setItem:function(){}};" % json.dumps(view)
            + open(js, encoding="utf-8").read() + ";console.log(Path.list([{n:'1',title:'Check',line:'The **date** \"settles\" it',"
            "face:{k:'ag',t:'*'}},{n:'2',title:'Bare',line:'',face:{k:'ag',t:'*'}}]," + opts + "))")
    return subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout


if shutil.which("node"):
    simple, details = rows(None, "{plan:true}"), rows("details", "{plan:true}")
    check("Simple is the default: no line under the title", "pa-s" in simple, False)
    check("its ⓘ holds the line, bold kept for the card, and a step with no line has none",
          (simple.count('class="pa-ii"'), 'data-tip="The **date** &quot;settles&quot; it"' in simple), (1, True))
    check("Details: the line under the title, no ⓘ", ("<b>date</b>" in details, "pa-ii" in details), (True, False))
    check("what happened always shows, in Simple too",
          "It was in date" in rows(None, "{plan:true,said:function(s){return s.n==='1'?'It was in date':null}}"), True)
    check("a list that isn't a plan ignores the switch", ("<b>date</b>" in rows(None, "{}"), "pa-ii" in rows(None, "{}")),
          (True, False))

sys.exit(1 if fails else 0)
