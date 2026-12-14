"""Change mode's Definition step numbers follow their steps (change_workflow.renumber)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import change_workflow as C  # noqa: E402

D = "loop: for each claim · steps 1-3 · combined by step 4\nmore starts:\n  - m: Morning · steps 5-6"
K = ["find", "kind", "draft", "sum", "read", "list"]
fails = 0


def check(name, keys, want, definition=None):
    global fails
    ch = {"definition": definition or D}
    try:
        C.renumber(ch, {"definition": D, "keys": K}, keys)
        got = ch["definition"]
    except C.Stop as e:
        got = "Stop: " + str(e)
    ok = got == want if not want.startswith("Stop") else got.startswith("Stop")
    fails += not ok
    print(("ok  " if ok else "FAIL"), name, "" if ok else f"\n  got  {got!r}\n  want {want!r}")


check("a step added inside the loop", ["find", "kind", "new", "draft", "sum", "read", "list"],
      "loop: for each claim · steps 1-4 · combined by step 5\nmore starts:\n  - m: Morning · steps 6-7")
check("a step taken out of the loop", ["find", "draft", "sum", "read", "list"],
      "loop: for each claim · steps 1-2 · combined by step 3\nmore starts:\n  - m: Morning · steps 4-5")
check("the loop's first step taken out", ["kind", "draft", "sum", "read", "list"],
      "loop: for each claim · steps 1-2 · combined by step 3\nmore starts:\n  - m: Morning · steps 4-5")
check("nothing changed", K, D)
hand = D.replace("steps 1-3", "steps 1-2")
check("numbers edited by hand are kept", ["find", "kind", "new", "draft", "sum", "read", "list"], hand, hand)
check("every step of a range gone", ["find", "kind", "draft", "sum"], "Stop")
print("all passed" if not fails else f"{fails} failed")
sys.exit(1 if fails else 0)
