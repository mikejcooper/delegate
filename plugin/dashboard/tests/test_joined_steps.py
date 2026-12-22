"""bundle.joined_steps (which captures the Raw page shows as one step) says the same as compress_bundle, which the
model's text comes from. Made-up captures.   ~/.delegate/.venv/bin/python test_joined_steps.py"""
import json
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mac"))
import bundle  # noqa: E402

BANNER = [["ocr_only", 0, 10, 10, 80, 12, "• Claude is", ""], ["ocr_only", 0, 92, 10, 140, 12, "using your computer", ""]]


def cap(i, trigger, app="Chrome", title="Docs", target="", banner=False, text="Some words here"):
    items = [["ax", 0, 10, 40 + i, 200, 12, f"{text} {i}", "AXStaticText"]] + (BANNER if banner else [])
    screen = {"v": 1, "windows": [{"app": app, "title": title}, {"app": "Notes", "title": ""}], "items": items}
    return {"id": i, "ts": 1.7e9 + i, "kind": "capture", "trigger": trigger, "target": target, "app": app, "title": title,
            "url": "", "layout": "[]", "screen_items": zlib.compress(json.dumps(screen).encode())}


rows = [cap(1, "scroll"), cap(2, "scroll"), cap(3, "scroll", banner=True), cap(4, "scroll", banner=True), cap(5, "typed 4 keys"),
        cap(6, "typed 3 keys"), cap(7, "enter"), cap(8, "typed 2 keys"), cap(9, "click", target="Save"), cap(10, "scroll", title="Mail"),
        cap(11, "scroll", text="Claude is using your computer, it said"), cap(12, None), dict(cap(13, "scroll"), screen_items=None,
        layout=json.dumps([{"app": "Chrome", "title": "Docs", "text": "old layout"}]))]
_, per = bundle.compress_bundle(rows)
want = []
for r in rows:
    t = per[r["id"]]
    if t.startswith("(merged into the step above: "):
        want[-1]["ids"].append(r["id"])
        want[-1]["trigger"] = t[len("(merged into the step above: "):-1]
    else:
        want.append({"ids": [r["id"]], "trigger": r["trigger"] or ""})
got = bundle.joined_steps(rows)
ids = [g["ids"] for g in got]
checks = [(got == want, "1 the same steps as the model's text"), ([1, 2] in ids and [3, 4] in ids, "2 Claude's own scrolls are kept apart"),
          ([5, 6, 7] in ids, "3 typing then Enter is one step")]
for c, what in checks:
    print(("ok   " if c else "FAIL ") + what)
sys.exit(not all(c for c, _ in checks))
