#!/usr/bin/env python3
"""Test of cards.py: the words on a workflow's GOES IN and COMES OUT cards. The model is a stand-in, so nothing is
paid for; the starter workflow, in a throwaway folder, is what it writes about.

  1  the answer checks: a good one passes; long, jargon, timing, a dropped or doubled ending and a date are refused
  2  a wrong answer is asked again with what was wrong; three wrong ones save nothing
  3  a written card is kept: asked again only when the start or the endings change, and only that part goes stale
  4  writing one never makes a draft; the build passes it to the page and leaves an old part off
  5  what each step says: the answer checks, only a changed step asked about again, a wrong one left out, an old one
     off the page
  6  no claude command: it says so and saves nothing
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
S = os.path.join(ROOT, "dashboard", "scripts")
SK = "workflow-news-nyt-briefing"
FAILS = []


def ok(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


T = os.path.realpath(tempfile.mkdtemp(prefix="cards-"))
os.makedirs(os.path.join(T, ".claude", "skills"))
os.chdir(T)
os.environ["CLAUDE_PROJECT_DIR"] = T
subprocess.run([sys.executable, os.path.join(S, "starter.py"), "add"], capture_output=True, text=True, cwd=T)
sys.dont_write_bytecode = True
sys.path.insert(0, S)
import board_store  # noqa: E402
import cards  # noqa: E402
import step_text  # noqa: E402

try:
    defs = board_store.load_all()
    w = next(x for x in defs["workflows"] if cards.skill_of(x) == SK)
    key, start = "workflow:" + w["id"], cards.starts_of(w)[0]
    f, labels = cards.facts(defs, w, start)
    good = {"start": {"title": "New York Times stories", "item": "a story", "arrives": "appears on",
                      "place": "The New York Times", "with": "the 5 newest stories"},
            "ends": [{"result": "A page with a sentence on each story", "when": "the stories were read",
                      "endings": list(range(1, len(labels) + 1))}]}

    def bad(part, **kw):
        a = copy.deepcopy(good)
        (a["start"] if part == "start" else a["ends"][0]).update(kw)
        return cards.problems(f, a)
    ok(len(labels) > 0 and cards.problems(f, good) == [], "1 a good answer passes")
    ok(all((bad("start", title="Stories"), bad("start", title="Stories read every morning"), bad("start", item="story"),
            bad("start", **{"with": "today's date"}), bad("start", place=""), bad("ends", result="Runs the dispatcher"),
            bad("ends", when="one two three four five six seven eight nine"), bad("ends", endings=[]),
            bad("ends", result="A page."))), "1 each kind of wrong answer is refused")
    ok(cards.problems(dict(f, source="none: the user hands it the item"), good), "1 no source: nothing may arrive")

    asked, told = [], []

    def steps_say(msg, break_=()):
        q = json.JSONDecoder().raw_decode(msg.split("Facts:\n", 1)[1])[0]["steps"]
        told.append([x["title"] for x in q])
        return {"steps": [{"number": x["number"], "says": "Runs `it`." if x["title"] in break_ else "Does this one thing for you now.", "points": [],
                           "answers": [{"if": a["if"], "then": "It carries on"} for a in x.get("answers") or []]} for x in q]}, 0.001, ""

    def fake(*answers):
        def ask(msg, prompt=None, schema=None):
            if prompt:   # the steps' words, not the cards'
                return steps_say(msg)
            asked.append(msg)
            return copy.deepcopy(answers[min(len(asked), len(answers)) - 1]), 0.001, ""
        asked.clear()
        cards.ask = ask
    wrong = copy.deepcopy(good)
    wrong["start"]["title"] = "Stories"
    fake(wrong)
    ok(cards.write([SK])["written"] == [] and not asked, "2 the starter ships with a card that is up to date")
    was = board_store.load_all()["cards"]
    r = cards.write([SK], force=True)
    ok(len(asked) == 3 and r.get("failed") and board_store.load_all()["cards"][key][start] == was[key][start],
       "2 three wrong answers save nothing")
    fake(wrong, good)
    r = cards.write([SK], force=True)
    card = board_store.load_all()["cards"][key][start]
    ok(len(asked) == 2 and "title is 1 words" in asked[1] and card["title"] == "New York Times stories", "2 asked again with what was wrong")
    ok(card["ends"][0]["paths"] == labels, "2 its endings are kept by their paths' names")

    ok(cards.write([SK])["written"] == [] and len(asked) == 2, "3 an unchanged workflow isn't asked about again")
    d2 = board_store.load_all()
    w2 = next(x for x in d2["workflows"] if x["id"] == w["id"])
    d2["entries"][start]["name"] = "Something else"
    part, old = cards.fresh(d2, w2)
    ok(old and "title" not in part[start] and part[start]["ends"], "3 a changed start drops the start only")

    d2 = board_store.load_all()
    d2["cards"][key][start]["of"]["ends"] = "old"
    board_store.save_all(d2)
    other = copy.deepcopy(good)
    other["start"]["title"], other["ends"][0]["result"] = "Top news stories", "One page of stories"
    fake(other)
    cards.write([SK])
    card = board_store.load_all()["cards"][key][start]
    ok(card["title"] == "New York Times stories" and card["ends"][0]["result"] == "One page of stories",
       "3 only the endings changed: the start keeps its words")

    st = subprocess.run([sys.executable, os.path.join(S, "skill_history.py"), "status"], capture_output=True, text=True, cwd=T)
    ok('"draft": true' not in st.stdout, "4 a card never makes a draft")
    b = subprocess.run([sys.executable, os.path.join(S, "build_workflows.py")], capture_output=True, text=True, cwd=T)
    ok("ERROR" not in b.stdout and "WARN cards" not in b.stdout, "4 the build is clean")
    d3 = board_store.load_all()
    d3["cards"][key][start]["of"]["ends"] = "old"
    board_store.save_all(d3)
    b = subprocess.run([sys.executable, os.path.join(S, "build_workflows.py")], capture_output=True, text=True, cwd=T)
    ok("WARN cards" in b.stdout and w["id"] in b.stdout, "4 the build names a card that is out of date")
    ledger = [json.loads(x) for x in open(os.path.join(cards.paths.HISTORY, "costs.jsonl"), encoding="utf-8")]
    ok(ledger and ledger[-1]["kind"] == "edit" and ledger[-1]["workflows"] == [SK], "4 what it cost counts as editing")

    # 5: what each step says when it is opened
    qf = {"title": "How many?", "hint": "How many are kept?", "does": "Keeps 10 or max_n", "answers": [{"if": "Not set", "then": "10"}, {"if": "Set", "then": "that many"}]}
    qa = {"number": 1, "says": "Works out how many to keep.", "points": [], "answers": [{"if": "You didn't say", "then": "up to 10"}, {"if": "You did", "then": "that many"}]}
    say = lambda **kw: step_text.problems(qf, dict(qa, **kw))
    ok(say() == [], "5 a good step passes")
    ok(all((say(says="Keeps max_n of them for you."), say(says="Reads `a file` for you."), say(says="Works out how many"),
            say(says="How many are kept?"), say(answers=qa["answers"][:1]), say(says="The dispatcher picks how many."),
            say(points=[{"label": "A", "text": "b"}, {"label": "C", "text": "d"}]))), "5 each kind of wrong step is refused")
    ok(step_text._low("It stops", {}) == "it stops" and step_text._low("Slack gets it", {}) == "Slack gets it"
       and step_text._low("Acme gets it", {"does": "tells Acme"}) == "Acme gets it", "5 after an arrow: small, unless a name")
    kf = {"part of": "Lost parcels cases", "title": "Ask Jo", "who does it": "Jo", "does": "Only when it is late: checks the courier",
          "Claude's part": "drafts the ask", "done when": "Jo has replied"}
    ka = {"number": 1, "says": "Jo checks the courier, only if it is late.", "answers": [],
          "points": [{"label": "Claude", "text": "drafts the ask"}, {"label": "Done when", "text": "Jo has replied"}]}
    kay = lambda **kw: step_text.problems(kf, dict(ka, **kw))
    ok(kay() == [], "5 a kind's step passes")
    ok(all((kay(says="Checks the courier, only if it is late."), kay(points=ka["points"][:1]), kay(points=ka["points"][1:]),
            kay(says="Jo checks the courier."))), "5 it names who does it, Claude's part, when it is done and its condition")
    fake(good)
    cards.write([SK], force=True)
    told.clear()
    cards.write([SK])
    ok(not told, "5 unchanged steps aren't asked about again")
    d5 = board_store.load_all()
    w5 = next(x for x in d5["workflows"] if x["id"] == w["id"])
    w5["steps"][0]["what"] = "Something new"
    ok(step_text.attach(d5, w5) and "told" not in w5["steps"][0] and "told" in w5["steps"][1], "5 a changed step loses its old words, the others keep theirs")
    board_store.save_all(dict(d5, workflows=[dict(x, steps=[{k: v for k, v in s.items() if k != "told"} for s in x["steps"]]) for x in d5["workflows"]]))
    real, t0 = steps_say, w5["steps"][0]["title"]
    steps_say = lambda msg: real(msg, (t0,))
    r = cards.write([SK])
    ok(told == [[t0]] * 3 and list(r["failed"]) == [f"{w['id']} · step {w5['steps'][0]['key']}"], "5 only the changed step is asked about; still wrong after three, it is left out")

    import importlib
    importlib.reload(cards)
    cards.claude_bin = lambda: None
    r = cards.write([SK], force=True)
    ok(r["written"] == [] and "isn't installed" in str(r["failed"]), "6 no claude command: says so, saves nothing")
finally:
    os.chdir("/")
    shutil.rmtree(T, ignore_errors=True)
print("FAILED: " + "; ".join(FAILS) if FAILS else "all passed")
sys.exit(1 if FAILS else 0)
