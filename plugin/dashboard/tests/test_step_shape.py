#!/usr/bin/env python3
"""Test of step_shape.py: what would make a step line open badly on the board (RUN-TRACE-lines.md, "How a step opens").

Checks check(line):
  1  a well-formed step (because, a quote, a few named facts, made with name and href): nothing to say
  2  a done step with no because: says so
  3  a value used as a fact's name ("$5M ARR"): says so
  4  more than 6 facts: says so; links, ids, seen and the quote don't count
  5  a quote that is a whole body, a seen that isn't a list, made without href, a shot outside shots/: each said
  6  headers, end lines and lines changed by hand: never checked

    python3 -I test_step_shape.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import step_shape  # noqa: E402

fails = 0


def check(n, cond, what):
    global fails
    print(("ok  " if cond else "FAIL ") + f"{n} {what}")
    fails += 0 if cond else 1


good = {"step": "Read the email", "status": "done", "because": "the rule says so",
        "io": {"out": {"quote": "Bid deadline: 2 Dec", "quote_from": "Savills email", "price": "$525,000",
                       "seen": ["a · kept"], "link": "https://x", "message_id": "AAMk"}},
        "made": {"name": "Notion page", "href": "https://notion.so/x"}, "shot": "shots/a.png"}
check(1, step_shape.check(good) == [], "a well-formed step says nothing")
p = step_shape.check({"step": "x", "status": "done"})
check(2, any("because" in x for x in p), "a done step with no because")
p = step_shape.check(dict(good, io={"out": {"$5M ARR": "self-reported"}}))
check(3, any("names each fact" in x for x in p), "a value used as a name")
many = {f"f{i}": "v" for i in range(7)}
p = step_shape.check(dict(good, io={"out": dict(many, link="l", seen=[], quote="q")}))
p2 = step_shape.check(dict(good, io={"out": dict({f"f{i}": "v" for i in range(6)}, link="l", seen=[], quote="q")}))
check(4, any("7 facts" in x for x in p) and not any("facts:" in x for x in p2), "more than 6 facts, links not counted")
p = step_shape.check(dict(good, io={"out": {"quote": "x" * 400, "seen": "a"}}, made={"name": "n"}, shot="/tmp/a.png"))
check(5, len(p) == 4, "long quote, seen not a list, made without href, shot outside shots/")
check(6, all(step_shape.check(x) == [] for x in ({"header": True, "step": "x", "status": "done"},
                                                  {"end": True, "status": "done"},
                                                  {"hand": True, "step": "x", "status": "done"})),
      "header, end and hand lines are never checked")
sys.exit(1 if fails else 0)
