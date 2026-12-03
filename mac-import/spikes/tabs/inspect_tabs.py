"""Read-only: print each browser window's tabs as Accessibility reports them (role, title,
description, help, value), to find how "playing audio" / "using microphone" shows up.
    python inspect_tabs.py [app names...]   (default: Google Chrome, Safari)
"""
import re
import sys
import time

import ApplicationServices as AX
from AppKit import NSWorkspace

TAB_ROLES = {"AXRadioButton", "AXTab"}


def attr(el, name):
    err, v = AX.AXUIElementCopyAttributeValue(el, name, None)
    return v if err == 0 else None


def walk(el, depth, out, deadline, path=""):
    if depth > 14 or time.time() > deadline:
        return
    role = attr(el, "AXRole") or ""
    sub = attr(el, "AXSubrole") or ""
    if role in TAB_ROLES or sub in ("AXTabButton",) or "tab" in (attr(el, "AXRoleDescription") or "").lower():
        out.append({k: attr(el, a) for k, a in [("role", "AXRole"), ("subrole", "AXSubrole"), ("roledesc", "AXRoleDescription"),
                    ("title", "AXTitle"), ("desc", "AXDescription"), ("help", "AXHelp"), ("value", "AXValue"),
                    ("selected", "AXSelected")]} | {"path": path})
    for i, c in enumerate(attr(el, "AXChildren") or []):
        walk(c, depth + 1, out, deadline, f"{path}/{role}")


def main(names):
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        if app.localizedName() not in names:
            continue
        root = AX.AXUIElementCreateApplication(app.processIdentifier())
        print(f"== {app.localizedName()} (pid {app.processIdentifier()})")
        for w in attr(root, "AXWindows") or []:
            tabs = []
            walk(w, 0, tabs, time.time() + 3)
            seen, shown = set(), []
            for t in tabs:
                key = (t["title"], t["desc"], t["help"])
                if key in seen or t["role"] not in TAB_ROLES:
                    continue
                seen.add(key)
                text = " | ".join(str(x) for x in (t["title"], t["desc"], t["help"], t["value"]) if x not in (None, "", True, False, 0, 1))
                # Chrome appends states (" - Memory usage - 182 MB"); show tabs with any other state
                rest = re.sub(r" - (Memory usage|High memory usage|Inactive tab)[^|]*", "", text)
                if ALL or re.search(r" - |audio|mute|micro|camera|record|playing|sound", rest, re.I):
                    shown.append(rest)
            print(f"  window: {attr(w, 'AXTitle')!r}  ({len(seen)} tabs, {len(shown)} with other states)")
            for x in shown:
                print("    ", x)


ALL = "--all" in sys.argv
if __name__ == "__main__":
    main(set(a for a in sys.argv[1:] if a != "--all") or {"Google Chrome", "Safari"})
