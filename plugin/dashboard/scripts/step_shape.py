#!/usr/bin/env python3
"""The shape a step line needs so the board can open it into its sections (RUN-TRACE-lines.md, "How a step opens"):
Started from (io.in), Looked at (io.out.seen), Evidence (io.out.quote, shot), Found (the other io.out fields),
Because, Did (made), Asked you (ask), Needs you. The board draws only what a line has, so nothing here is required;
it names what would show badly. run_item.py line prints these as a warning; it never refuses a line.

    step_shape.py '<json>'      prints {"problems": [...]} for one step line
"""
import json
import re
import sys

LINKISH = {"seen", "quote", "quote_from", "link", "url", "href", "file", "path", "thread_ts", "reply_ts", "message_id",
           "id", "page"}
FOUND_MAX = 6
VALUE_LIKE = re.compile(r"^[\d$£€~+<>≈-]|\d[\d,.]*\s*(%|k|m|bn|b)\b", re.I)


def is_step(obj):
    return isinstance(obj, dict) and not (obj.get("header") or obj.get("end") or obj.get("hand")) \
        and bool(obj.get("step") or obj.get("title")) and "status" in obj


def check(obj):
    """What would make this step open badly on the board, each a short line saying what to do instead."""
    if not is_step(obj):
        return []
    out = []
    io = obj.get("io") if isinstance(obj.get("io"), dict) else {}
    o = io.get("out") if isinstance(io.get("out"), dict) else {}
    if obj.get("status") in ("done", "uncertain", "skipped") and not (obj.get("because") or "").strip():
        out.append('add "because": the reason or rule behind what the step did, one line (the board\'s Because)')
    q = o.get("quote")
    if q is not None:
        qs = q if isinstance(q, list) else [q]
        if not all(isinstance(x, str) for x in qs):
            out.append('io.out.quote is the exact words from the source: a string, or a list of strings')
        elif any(len(x) > 300 for x in qs):
            out.append('io.out.quote: quote only the sentence the step relied on (under 300 characters), never a body')
    if "seen" in o and not isinstance(o["seen"], list):
        out.append('io.out.seen is a list, one line per item: "<name> · <source> · <time> · <id> · kept|stopped: <why>"')
    found = [k for k, v in o.items() if k not in LINKISH and not isinstance(v, (dict,))]
    if len(found) > FOUND_MAX:
        out.append(f"io.out has {len(found)} facts: keep the {FOUND_MAX} or fewer that matter (the board's Found); "
                   "the rest still show under Raw")
    odd = [k for k in found if VALUE_LIKE.search(k) or len(k) > 24]
    if odd:
        out.append("io.out names each fact and puts the value after it, e.g. {\"revenue\": \"$5M ARR, self-reported\"}"
                   f", not {json.dumps(odd[0], ensure_ascii=False)} as a name")
    m = obj.get("made")
    if m is not None and not (isinstance(m, dict) and m.get("name") and m.get("href")):
        out.append('"made" needs "name" (2-4 words) and "href" (where to open it)')
    s = obj.get("shot")
    if s is not None and not (isinstance(s, str) and s.startswith("shots/")):
        out.append('"shot" is a file the board serves: "shots/<file>"')
    return out


if __name__ == "__main__":
    print(json.dumps({"problems": check(json.loads(sys.argv[1]))}, ensure_ascii=False))
