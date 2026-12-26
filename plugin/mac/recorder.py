#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = [
#   "pyobjc-framework-Quartz",
#   "pyobjc-framework-Vision",
#   "pyobjc-framework-Cocoa",
#   "pyobjc-framework-ApplicationServices",
#   "pillow",
#   "pynput",
# ]
# ///
"""Day recorder.

Takes a screenshot of the whole desktop (every display) when you click, pause
typing, stop scrolling, use a shortcut like paste or save, or switch window.
Each capture is turned into text on this Mac:

  - the control you clicked (e.g. button "Approve"), via Accessibility
  - the text near the click / cursor, and text that newly appeared anywhere
  - the focused app, window title, browser URL and the other visible windows

It never records which keys you press: only how many, plus shortcuts such as
cmd+c / cmd+v. Password fields and the apps in EXCLUDE_APPS are never
captured. Screenshots are deleted straight away, unless "Describe screens with
Claude" is on, in which case a small copy waits in data/pending until
describe.py has sent it (then it is deleted).

Normally started by Day Recorder.app. For development:
    uv run recorder.py -v
"""

import argparse
import json
import os
import concurrent.futures
import queue
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from collections import OrderedDict
from pathlib import Path

import ApplicationServices as AX
import Quartz
import Vision
from AppKit import NSPasteboard, NSWorkspace
from Foundation import NSDate, NSRunLoop, NSURL
from PIL import Image, ImageChops, ImageDraw, ImageStat
from pynput import keyboard, mouse

import screen_read
from audio import AudioEvents
from audio_context import AudioContext
from titles import norm_title
from cleanup import cleanup_screenshots
from shots import ShotWriter
from describe import DATA_DIR, DB_PATH, PENDING_DIR, describe_enabled, describe_pending, ensure_columns

SHOTS_DIR = DATA_DIR / "shots"   # screenshots kept to show workflows (see cleanup.py)

# ---- settings -------------------------------------------------------------
TICK_S = 0.25            # main loop
CONTEXT_EVERY_S = 2.0    # check focused app / window / URL / clipboard / idle
CLICK_DELAY_S = 0.35     # capture this long after a click, once the screen has updated
TYPING_PAUSE_S = 0.5     # a typing burst ends after this long without a key...
TYPING_MAX_KEYS = 40     # ...or after this many keys
SCROLL_PAUSE_S = 1.0     # capture when scrolling stops
FALLBACK_CHECK_S = 30    # with no input, look for changes (videos, loading) this often
QUICK_EVERY_S = 30       # how often to see whether there is something new to look at, while a trial of the quick look is on
IDLE_AFTER_S = 120       # no input for this long = idle, recording pauses
SAME_SCREEN = 0.05       # mean pixel difference below this = identical screen (typing changes very little)
CHANGE_THRESHOLD = 4.0   # for fallback checks, how much must change to keep a capture
NEAR_BOX = (600, 400)    # points around the click / cursor read as "near" text
DESCRIBE_EVERY_S = 600   # send pending screenshots to Claude this often (when on)
AUDIO_EVERY_S = 5        # look for audio sessions the app finished recording (see audio.py)
SLOW_PASS_S = 10   # a pass slower than this is logged as "slow: …"
IMAGE_WIDTH = 1600       # desktop image width sent to Claude
SHOT_WIDTH = 1728        # kept screenshots: whole desktop at this width (1 pixel per point on a laptop)
SHOT_SAME = 1.5          # a kept screenshot this similar to the last kept one is skipped
SHOT_SCROLL_EVERY_S = 20 # during scrolling, keep at most one screenshot this often
SHOT_SCROLL_CHANGE = 8.0 # ...and only if the screen changed this much
CAPTURE_SHORTCUTS = {"cmd+v", "cmd+s", "cmd+enter", "ctrl+v", "ctrl+s", "enter"}

# All new text on screen is kept only for these apps (e.g. {"Xero", "Microsoft Excel"}).
# Everywhere else we keep the clicked control and the text near the click/cursor in
# the window under it, which is what finding automations needs, without storing
# everything visible (other people's messages, feeds, customer data).
FULL_TEXT_APPS = set()

# Logged as "used this app" only: no title, URL, screenshots or clicks.
EXCLUDE_APPS = {
    "1Password", "1Password 7", "Bitwarden", "Keychain Access", "Passwords",
    "Messages", "WhatsApp", "Signal", "loginwindow", "ScreenSaverEngine",
}
IGNORE_APPS = {
    "Window Server", "Dock", "Control Centre", "Control Center",
    "Notification Centre", "Notification Center", "SystemUIServer", "Spotlight",
    "UserNotificationCenter", "universalAccessAuthWarn", "SecurityAgent", "CoreServicesUIAgent",
    "Day Recorder", "DayRecorder", "Day Recorder 2", "DayRecorder2", "Delegate",
}
BROWSER_URL_SCRIPTS = {
    name: f'tell application "{name}" to get URL of active tab of front window'
    for name in ("Google Chrome", "Brave Browser", "Microsoft Edge", "Arc")
}
BROWSER_URL_SCRIPTS["Safari"] = 'tell application "Safari" to get URL of front document'
BROWSER_IDS = {"Google Chrome": "com.google.Chrome", "Brave Browser": "com.brave.Browser",
               "Microsoft Edge": "com.microsoft.edgemac", "Arc": "company.thebrowser.Browser", "Safari": "com.apple.Safari"}
# Day Recorder 2 sets this to its folder, where its setup notes each browser's answer (browser-<id>). Asking a
# browser that wasn't allowed there would make macOS pop up its "wants to control" box at a random moment,
# so only allowed ones are asked. Unset (v1): every browser is asked, as before.
BROWSER_GATE = os.environ.get("DAY_RECORDER_BROWSER_GATE")


def browser_allowed(app):
    if not BROWSER_GATE:
        return True
    try:
        return (Path(BROWSER_GATE) / f"browser-{BROWSER_IDS[app]}").read_text().strip() == "allowed"
    except (KeyError, OSError):
        return False

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
LONG_NUMBER_RE = re.compile(r"\b(?:\d[ -]?){8,}\b")  # card / account numbers


# ---- storage --------------------------------------------------------------
def open_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=30)   # other jobs and the audio thread write too: wait, don't fail
    db.execute(
        """create table if not exists events (
            id integer primary key, ts real, kind text, app text, title text,
            url text, detail text, n_lines integer, raw_chars integer)"""
    )
    ensure_columns(db)
    # Write-ahead logging: the memory jobs' long reads of this file no longer block the recorder's writes (it
    # stays on in the file, for every connection). A partial index so finding screenshots waiting to be described
    # reads a handful of rows, not the whole table, about once a minute.
    try:
        db.execute("pragma journal_mode=wal")
        db.execute("pragma synchronous=normal")
        db.execute("create index if not exists events_pending_img on events(id) where img is not null")
        # Every lookup by kind and session (audio, speech) or by kind and time (the echo check, a day's active time)
        # reads the index, never the whole table: without them one echo check read the 1.3 GB table ~1,500 times
        # and froze the recorder for hours (21 Dec).
        db.execute("create index if not exists events_kind_trigger on events(kind, trigger)")
        db.execute("create index if not exists events_kind_ts on events(kind, ts)")
        db.commit()
    except sqlite3.OperationalError as ex:
        print(f"database setup postponed: {ex}", flush=True)
    return db


_unsaved = []          # events a busy database refused, written with the next event that gets in
_log_lock = threading.Lock()


def log(db, kind, app="", title="", url="", detail="", ts=None, **extra):
    """Write one event. When the database stays busy past the connection's wait, the event is kept in memory
    and written with the next one, so a busy moment never loses an event or stops the recorder. Returns the
    new row's id, or None when it was kept for later."""
    if title and "title_norm" not in extra:
        extra["title_norm"] = norm_title(title)   # stable key for grouping (titles.py)
    cols = ["ts", "kind", "app", "title", "url", "detail"] + list(extra)
    vals = [ts or time.time(), kind, app, title, url, detail] + list(extra.values())
    with _log_lock:
        _unsaved.append((cols, vals))
        try:
            for c, v in _unsaved:
                cur = db.execute(f"insert into events ({', '.join(c)}) values ({', '.join('?' * len(c))})", v)
            db.commit()
        except sqlite3.OperationalError as ex:
            db.rollback()
            if len(_unsaved) > 5000:
                del _unsaved[:1000]
            print(f"{time.strftime('%H:%M:%S')} kept for later ({len(_unsaved)} waiting): {ex}", flush=True)
            return None
        _unsaved.clear()
        return cur.lastrowid


def redact(text):
    return LONG_NUMBER_RE.sub("[num]", EMAIL_RE.sub("[email]", text or ""))


# ---- input: clicks, scrolls, key counts, shortcuts -------------------------
class InputWatcher:
    """Listens to the mouse and keyboard. Never keeps which character was typed."""

    MODS = {
        keyboard.Key.cmd: "cmd", keyboard.Key.cmd_r: "cmd",
        keyboard.Key.ctrl: "ctrl", keyboard.Key.ctrl_r: "ctrl",
        keyboard.Key.alt: "alt", keyboard.Key.alt_r: "alt",
        keyboard.Key.shift: "shift", keyboard.Key.shift_r: "shift",
    }

    def __init__(self):
        self.events = queue.Queue()
        self.mods = set()
        # What was clicked is looked up straight away, off the listener thread: the main loop can be busy
        # with a capture for a second or two, and by then a Send/Comment button may be gone.
        self.lookups = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.mouse = mouse.Listener(on_click=self.on_click, on_scroll=self.on_scroll)
        self.keys = keyboard.Listener(on_press=self.on_press, on_release=self.on_release)

    def start(self):
        self.mouse.start()
        self.keys.start()

    def on_click(self, x, y, button, pressed):
        if pressed:
            self.events.put(("click", time.time(), (x, y), self.lookups.submit(element_at, (x, y))))

    def on_scroll(self, x, y, dx, dy):
        self.events.put(("scroll", time.time(), (x, y), None))

    def on_press(self, key):
        mod = self.MODS.get(key)
        if mod:
            self.mods.add(mod)
            return
        shortcut = None
        if self.mods & {"cmd", "ctrl"}:
            name = getattr(key, "char", None) or getattr(key, "name", None)
            if name:
                if len(name) == 1 and ord(name) < 32:  # ctrl+c arrives as "\x03"
                    name = chr(ord(name) + 96)
                mods = sorted(self.mods - {"shift"})
                shortcut = "+".join(mods + [name.lower()])
        elif key == keyboard.Key.enter:
            shortcut = "enter"
        self.events.put(("key", time.time(), None, shortcut))

    def on_release(self, key):
        mod = self.MODS.get(key)
        if mod:
            self.mods.discard(mod)


# ---- what's on screen -----------------------------------------------------
def front_window():
    """(app, window title, window id) of the focused app's top window."""
    focused = NSWorkspace.sharedWorkspace().frontmostApplication()
    pid = focused.processIdentifier() if focused else None
    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        if w.get("kCGWindowLayer", 1) != 0:
            continue
        if pid is not None and w.get("kCGWindowOwnerPID") != pid:
            continue
        app = w.get("kCGWindowOwnerName") or ""
        if app in IGNORE_APPS:
            continue
        b = w.get("kCGWindowBounds") or {}
        if b.get("Width", 0) < 200 or b.get("Height", 0) < 150:
            continue
        return app, (w.get("kCGWindowName") or ""), int(w.get("kCGWindowNumber"))
    name = focused.localizedName() if focused else ""
    return ("" if name in IGNORE_APPS else name), "", None


def screen_windows():
    """Visible normal windows, front to back: [(app, title, (x, y, w, h))]."""
    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    out = []
    for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        app = w.get("kCGWindowOwnerName") or ""
        b = w.get("kCGWindowBounds") or {}
        if (w.get("kCGWindowLayer", 1) != 0 or app in IGNORE_APPS
                or b.get("Width", 0) < 200 or b.get("Height", 0) < 150):
            continue
        out.append((app, clean_title(w.get("kCGWindowName") or ""),
                    (b.get("X", 0), b.get("Y", 0), b.get("Width", 0), b.get("Height", 0))))
    return out


def screen_by_window(items, windows):
    """Assign every line read on screen to the frontmost window containing it.
    -> [{"app", "title", "lines"}] front to back; excluded apps and the menu bar left out."""
    groups = OrderedDict()
    for app, title, _ in windows:
        groups.setdefault((app, title), [])
    for text, (x, y, w, h) in items:
        cx, cy = x + w / 2, y + h / 2
        for app, title, (wx, wy, ww, wh) in windows:
            if wx <= cx < wx + ww and wy <= cy < wy + wh:
                groups[(app, title)].append(text)
                break
    out = []
    for (app, title), lines in groups.items():
        if app in EXCLUDE_APPS:
            out.append({"app": app, "title": "", "lines": []})
        else:
            out.append({"app": app, "title": title, "lines": [redact(l) for l in readable(lines)]})
    return out


LAYOUT_COL_PT, LAYOUT_ROW_PT = 6.5, 15.0   # screen points per character column / text row
LAYOUT_KEEP_RE = re.compile(r"[A-Za-z]{2,}|\d{2,}")


def layout_text(items, box):
    """Draw the text read inside `box` (x, y, w, h) back onto a character grid at its
    positions, so rows, columns and label/value pairs keep their layout."""
    bx, by, bw, bh = box
    cols, rows = int(bw / LAYOUT_COL_PT) + 1, int(bh / LAYOUT_ROW_PT) + 1
    grid = [[" "] * cols for _ in range(rows)]
    for text, (x, y, w, h) in items:
        cx, cy = x + w / 2, y + h / 2
        if not (bx <= cx < bx + bw and by <= cy < by + bh) or not LAYOUT_KEEP_RE.search(text):
            continue
        r = min(max(int((cy - by) / LAYOUT_ROW_PT), 0), rows - 1)
        c = max(int((x - bx) / LAYOUT_COL_PT), 0)
        while c < cols and grid[r][c] != " ":  # don't overwrite: nudge right
            c += 1
        if c > 0 and grid[r][c - 1] != " ":    # keep a gap between neighbouring texts
            c += 1
        for i, ch in enumerate(text):
            if c + i < cols:
                grid[r][c + i] = ch
    out, blank = [], 0
    for line in ("".join(row).rstrip() for row in grid):
        blank = blank + 1 if not line else 0
        if blank <= 1:
            out.append(line)
    while out and not out[0]:
        out.pop(0)
    while out and not out[-1]:
        out.pop()
    return textwrap.dedent("\n".join(out))  # drop the left margin every line shares


def screen_layout(items, windows):
    """Layout text of the windows you can actually see, front to back: [{"app", "title", "text"}].

    Each line of text belongs only to the frontmost window containing it, so windows hidden
    behind others don't get copies of text that isn't theirs. Windows with nothing visible
    are left out."""
    owned = [[] for _ in windows]
    for item in items:
        x, y, w, h = item[1]
        cx, cy = x + w / 2, y + h / 2
        for i, (_, _, (wx, wy, ww, wh)) in enumerate(windows):  # front to back
            if wx <= cx < wx + ww and wy <= cy < wy + wh:
                owned[i].append(item)
                break
    out = []
    for (app, title, box), mine in zip(windows, owned):
        if not mine:
            continue
        if app in EXCLUDE_APPS:
            out.append({"app": app, "title": "", "text": ""})
        else:
            out.append({"app": app, "title": title, "text": redact(layout_text(mine, box))})
    return out


def visible_windows(limit=8):
    """Other windows on screen, front to back: 'App: title'."""
    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    out = []
    for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        app = w.get("kCGWindowOwnerName") or ""
        b = w.get("kCGWindowBounds") or {}
        if (w.get("kCGWindowLayer", 1) != 0 or app in IGNORE_APPS
                or b.get("Width", 0) < 200 or b.get("Height", 0) < 150):
            continue
        title = "" if app in EXCLUDE_APPS else clean_title(w.get("kCGWindowName") or "")
        entry = f"{app}: {title[:60]}" if title else app
        if entry not in out:
            out.append(entry)
        if len(out) >= limit:
            break
    return out


def window_at(point):
    """(app, title) of the frontmost normal window containing `point`, or None."""
    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        b = w.get("kCGWindowBounds") or {}
        x, y, wd, ht = b.get("X", 0), b.get("Y", 0), b.get("Width", 0), b.get("Height", 0)
        if (w.get("kCGWindowLayer", 1) == 0 and wd >= 200 and ht >= 150
                and x <= point[0] < x + wd and y <= point[1] < y + ht):
            app = w.get("kCGWindowOwnerName") or ""
            return (None if app in IGNORE_APPS else (app, clean_title(w.get("kCGWindowName") or "")))
    return None


def window_bounds_at(point):
    """(x, y, w, h) of the frontmost normal window containing `point`, or None."""
    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        if w.get("kCGWindowLayer", 1) != 0:
            continue
        b = w.get("kCGWindowBounds") or {}
        x, y, wd, ht = b.get("X", 0), b.get("Y", 0), b.get("Width", 0), b.get("Height", 0)
        if wd >= 200 and ht >= 150 and x <= point[0] < x + wd and y <= point[1] < y + ht:
            return (x, y, wd, ht)
    return None


def clean_title(title):
    # Drop leading spinners / status symbols (e.g. "◐ Claude Code") that change constantly.
    return re.sub(r"^[^\w(\[]+", "", title).strip()


def ctx_key(app, title, url):
    # Counters like "Inbox (3)" changing shouldn't count as a window switch.
    return (app, re.sub(r"\d+", "#", title), url)


def browser_url(app):
    script = BROWSER_URL_SCRIPTS.get(app)
    if not script or not browser_allowed(app):
        return ""
    try:
        out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=2)
    except subprocess.TimeoutExpired:
        return ""
    return clean_url(out.stdout.strip())


# Query parameters kept for these sites (they name the page: which video); all others are dropped.
KEEP_QUERY = {"youtube.com": {"v"}, "m.youtube.com": {"v"}}


def clean_url(url):
    """URL without its query string and fragment, except the parameters in KEEP_QUERY."""
    base, _, rest = url.partition("?")
    base = base.split("#")[0]
    host = re.sub(r"^https?://(www\.)?", "", base).split("/")[0].lower()
    keep = KEEP_QUERY.get(host)
    if not keep or not rest:
        return base
    params = [p for p in rest.split("#")[0].split("&") if p.split("=")[0] in keep]
    return base + ("?" + "&".join(params) if params else "")


def idle_seconds():
    return Quartz.CGEventSourceSecondsSinceLastEventType(
        Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGAnyInputEventType
    )


def screen_recording_allowed():
    """Checks without asking: a screenshot attempt without permission makes macOS prompt again."""
    try:
        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        return True


def mouse_position():
    p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return (p.x, p.y)


# ---- accessibility: what was clicked / focused ----------------------------
SYSTEM_WIDE = AX.AXUIElementCreateSystemWide()
try:
    AX.AXUIElementSetMessagingTimeout(SYSTEM_WIDE, 0.5)
except Exception:
    pass
POINT_TYPE = getattr(AX, "kAXValueCGPointType", 1)
SIZE_TYPE = getattr(AX, "kAXValueCGSizeType", 2)


def ax_attr(el, name):
    try:
        err, value = AX.AXUIElementCopyAttributeValue(el, name, None)
        return value if err == 0 else None
    except Exception:
        return None


VALUE_IS_LABEL = {"AXStaticText", "AXLink", "AXButton", "AXMenuItem", "AXCell", "AXTab", "AXRadioButton", "AXCheckBox"}


def ax_label(el):
    for attr in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp"):
        v = ax_attr(el, attr)
        if v and str(v).strip():
            return str(v).strip()
    # Text, links and buttons often carry their words only as their value. (Never for
    # text fields: their value is what was typed.)
    if str(ax_attr(el, "AXRole") or "") in VALUE_IS_LABEL:
        v = ax_attr(el, "AXValue")
        if isinstance(v, str) and v.strip():
            return " ".join(v.split())
    return ""


ACTIONABLE = {"AXButton", "AXLink", "AXMenuItem", "AXMenuBarItem", "AXCheckBox", "AXRadioButton", "AXTab",
              "AXTextField", "AXTextArea", "AXComboBox", "AXPopUpButton", "AXMenuButton", "AXDisclosureTriangle",
              "AXSearchField", "AXSlider", "AXIncrementor", "AXCell", "AXRow"}
ACTIONABLE_UP = 6   # how many levels up to look for it


def actionable(el):
    """The element itself, or the nearest one above it that is a button, link, field, tab…
    Web pages put an unnamed box (a div, an icon) under the pointer inside the real button."""
    cur = el
    for _ in range(ACTIONABLE_UP + 1):
        if cur is None:
            break
        if str(ax_attr(cur, "AXRole") or "") in ACTIONABLE:
            return cur
        cur = ax_attr(cur, "AXParent")
    return el


def inner_text(el, limit=60):
    """The words inside an element (a button whose label is only its text), first `limit` characters."""
    out, stack, n = [], [el], 0
    while stack and n < 40 and len(" ".join(out)) < limit:
        cur, n = stack.pop(), n + 1
        if str(ax_attr(cur, "AXRole") or "") == "AXStaticText":
            v = ax_attr(cur, "AXValue")
            if isinstance(v, str) and v.strip():
                out.append(" ".join(v.split()))
        stack.extend(reversed(list(ax_attr(cur, "AXChildren") or [])))
    return " ".join(out)[:limit]


def describe_element(el):
    """('button "Approve"', is_password)"""
    el = actionable(el)
    role = str(ax_attr(el, "AXRole") or "")
    if str(ax_attr(el, "AXSubrole") or "") == "AXSecureTextField" or role == "AXSecureTextField":
        return "password field", True
    kind = str(ax_attr(el, "AXRoleDescription") or role.replace("AX", "").lower())
    label = ax_label(el)
    if not label and role in ACTIONABLE and role not in ("AXTextField", "AXTextArea", "AXSearchField"):
        label = inner_text(el)
    if not label:
        parent = ax_attr(el, "AXParent")
        label = ax_label(parent) if parent is not None else ""
    label = redact(label)[:60]
    return (f'{kind} "{label}"' if label else kind), False


_accessibility_on = set()


def enable_app_accessibility(pid):
    """Ask Chrome-based apps (Chrome, Edge, Brave, Arc, Slack, VS Code…) to expose links and
    buttons to Accessibility, as they do for screen readers. Otherwise a click on a web page
    only reports the whole page. Harmless for apps that don't support it."""
    if pid is None or pid in _accessibility_on:
        return
    _accessibility_on.add(pid)
    try:
        AX.AXUIElementSetAttributeValue(AX.AXUIElementCreateApplication(pid), "AXManualAccessibility", True)
    except Exception:
        pass


def element_pid(el):
    try:
        err, pid = AX.AXUIElementGetPid(el, None)
        return pid if err == 0 else None
    except Exception:
        return None


def element_at(point):
    """('button "Approve"', is_password, owning process id)"""
    try:
        err, el = AX.AXUIElementCopyElementAtPosition(SYSTEM_WIDE, point[0], point[1], None)
    except Exception:
        return "", False, None
    if err != 0 or el is None:
        return "", False, None
    text, secure = describe_element(el)
    return text, secure, element_pid(el)


RECT_TYPE = getattr(AX, "kAXValueCGRectType", 3)


def caret_point(el):
    """Centre of the text cursor in `el`, if the app reports it."""
    try:
        rng = ax_attr(el, "AXSelectedTextRange")
        if rng is None:
            return None
        err, bounds = AX.AXUIElementCopyParameterizedAttributeValue(el, "AXBoundsForRange", rng, None)
        if err != 0 or bounds is None:
            return None
        ok, r = AX.AXValueGetValue(bounds, RECT_TYPE, None)
        if ok and r.size.height > 0 and (r.origin.x or r.origin.y):
            return (r.origin.x + r.size.width / 2, r.origin.y + r.size.height / 2)
    except Exception:
        pass
    return None


def focused_element():
    """(description, is_password, where the typing is) for the focused control.

    Where the typing is: the text cursor if the app reports it, else the mouse if it is
    over the control, else the control's centre."""
    el = ax_attr(SYSTEM_WIDE, "AXFocusedUIElement")
    if el is None:
        return "", False, None
    text, secure = describe_element(el)
    point = caret_point(el)
    if point is None:
        try:
            ok1, pos = AX.AXValueGetValue(ax_attr(el, "AXPosition"), POINT_TYPE, None)
            ok2, size = AX.AXValueGetValue(ax_attr(el, "AXSize"), SIZE_TYPE, None)
            if ok1 and ok2 and size.width > 0:
                mx, my = mouse_position()
                if pos.x <= mx <= pos.x + size.width and pos.y <= my <= pos.y + size.height:
                    point = (mx, my)
                else:
                    point = (pos.x + size.width / 2, pos.y + size.height / 2)
        except Exception:
            pass
    return text, secure, point


# ---- screenshots and text -------------------------------------------------
def displays():
    """Bounds (x, y, w, h) of each display, in global points."""
    err, ids, count = Quartz.CGGetActiveDisplayList(16, None, None)
    out = []
    for d in list(ids or [])[:count]:
        b = Quartz.CGDisplayBounds(d)
        out.append((b.origin.x, b.origin.y, b.size.width, b.size.height))
    return out


def capture_desktop(tmp_dir):
    """Screenshot every display: [((x, y, w, h), path)]."""
    shots = []
    for i, (x, y, w, h) in enumerate(displays()):
        path = tmp_dir / f"display{i}.png"
        subprocess.run(
            ["screencapture", "-x", "-t", "png", "-R", f"{int(x)},{int(y)},{int(w)},{int(h)}", str(path)],
            capture_output=True, timeout=10,
        )
        if path.exists() and path.stat().st_size > 0:
            shots.append(((x, y, w, h), path))
    return shots


def screen_box(shots):
    """(x, y, w, h) around all displays, in global points."""
    minx = min(b[0] for b, _ in shots)
    miny = min(b[1] for b, _ in shots)
    return (minx, miny, max(b[0] + b[2] for b, _ in shots) - minx, max(b[1] + b[3] for b, _ in shots) - miny)


def composite_plain(shots, width):
    """All displays in their real arrangement, `width` pixels wide, no marks.
    -> (image, function mapping a screen point to a pixel in it)."""
    minx = min(b[0] for b, _ in shots)
    miny = min(b[1] for b, _ in shots)
    maxx = max(b[0] + b[2] for b, _ in shots)
    maxy = max(b[1] + b[3] for b, _ in shots)
    s = width / (maxx - minx)
    canvas = Image.new("RGB", (int((maxx - minx) * s), int((maxy - miny) * s)), "black")
    for (x, y, w, h), path in shots:
        img = Image.open(path).convert("RGB").resize((max(1, int(w * s)), max(1, int(h * s))))
        canvas.paste(img, (int((x - minx) * s), int((y - miny) * s)))
    return canvas, (lambda p: ((p[0] - minx) * s, (p[1] - miny) * s))


def composite(shots, mark=None):
    """All displays in their real arrangement, scaled to IMAGE_WIDTH, with a red circle at `mark`."""
    minx = min(b[0] for b, _ in shots)
    miny = min(b[1] for b, _ in shots)
    maxx = max(b[0] + b[2] for b, _ in shots)
    maxy = max(b[1] + b[3] for b, _ in shots)
    s = min(1.0, IMAGE_WIDTH / (maxx - minx))
    canvas = Image.new("RGB", (int((maxx - minx) * s), int((maxy - miny) * s)), "black")
    for (x, y, w, h), path in shots:
        img = Image.open(path).convert("RGB").resize((max(1, int(w * s)), max(1, int(h * s))))
        canvas.paste(img, (int((x - minx) * s), int((y - miny) * s)))
    if mark:
        cx, cy, r = (mark[0] - minx) * s, (mark[1] - miny) * s, 16
        ImageDraw.Draw(canvas).ellipse((cx - r, cy - r, cx + r, cy + r), outline=(255, 0, 0), width=4)
    return canvas


def ocr_with_boxes(path):
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(str(path)), None)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setUsesLanguageCorrection_(False)
    handler.performRequests_error_([req], None)
    out = []
    for obs in req.results() or []:
        cand = obs.topCandidates_(1)
        if cand:
            b = obs.boundingBox()
            out.append((str(cand[0].string()), (b.origin.x, b.origin.y, b.size.width, b.size.height)))
    return out


def ocr(image_or_path):
    if isinstance(image_or_path, Image.Image):
        tmp = Path(tempfile.mkstemp(suffix=".png")[1])
        image_or_path.save(tmp)
        try:
            return ocr(tmp)
        finally:
            tmp.unlink(missing_ok=True)
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(
        NSURL.fileURLWithPath_(str(image_or_path)), None
    )
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setUsesLanguageCorrection_(False)
    handler.performRequests_error_([req], None)
    lines = []
    for obs in req.results() or []:
        cand = obs.topCandidates_(1)
        if cand:
            lines.append(str(cand[0].string()))
    return lines


def ocr_desktop(shots):
    """Read every display once: [(text, (x, y, w, h) in global points)], top to bottom."""
    items = []
    for (dx, dy, dw, dh), path in shots:
        for text, (nx, ny, nw, nh) in ocr_with_boxes(path):
            # Vision boxes are 0-1 with the origin bottom-left; convert to screen points.
            items.append((text, (dx + nx * dw, dy + (1 - ny - nh) * dh, nw * dw, nh * dh)))
    items.sort(key=lambda it: (round(it[1][1] / 8), it[1][0]))
    return items


def near_text(items, point, window=None):
    """Lines whose centre is in a NEAR_BOX-sized area around `point`, inside `window`."""
    left, top = point[0] - NEAR_BOX[0] / 2, point[1] - NEAR_BOX[1] / 2
    right, bottom = point[0] + NEAR_BOX[0] / 2, point[1] + NEAR_BOX[1] / 2
    if window:
        wx, wy, ww, wh = window
        left, top, right, bottom = max(left, wx), max(top, wy), min(right, wx + ww), min(bottom, wy + wh)
    near = [t for t, (x, y, w, h) in items if left <= x + w / 2 <= right and top <= y + h / 2 <= bottom]
    return readable(near)


WORD_RE = re.compile(r"[A-Za-z]*[AEIOUYaeiouy][A-Za-z]*")


def readable(lines):
    """Drop OCR junk from icons ("ıll 268") and fragments: keep lines that are mostly
    letters and contain at least one real word (3+ letters with a vowel)."""
    keep = []
    for line in lines:
        letters = sum(c.isalpha() for c in line)
        if letters < 0.5 * len(line.replace(" ", "")):
            continue
        if any(len(w) >= 3 for w in WORD_RE.findall(line)):
            keep.append(line)
    return keep


class SeenLines:
    """Remembers recent lines (whole desktop) so only newly appeared text is stored."""

    def __init__(self, max_lines=4000):
        self.lines = OrderedDict()
        self.max_lines = max_lines

    @staticmethod
    def norm(line):
        # digits -> '#', so ticking clocks and counters don't count as new
        return re.sub(r"\d", "#", re.sub(r"\s+", " ", line.strip().lower()))

    def new_lines(self, lines):
        fresh = []
        for line in lines:
            n = self.norm(line)
            if len(n) < 4:
                continue
            if n in self.lines:
                self.lines.move_to_end(n)
                continue
            self.lines[n] = True
            fresh.append(line.strip())
        while len(self.lines) > self.max_lines:
            self.lines.popitem(last=False)
        return fresh


def sleep(seconds):
    # Pump the run loop rather than time.sleep so AppKit state (focused app) stays fresh.
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))


# ---- the recorder -----------------------------------------------------------
class Recorder:
    def __init__(self, verbose=False):
        self.verbose = verbose
        self.db = open_db()
        self.inputs = InputWatcher()
        self.seen = SeenLines()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="day-recorder-"))
        self.pasteboard = NSPasteboard.generalPasteboard()
        self.clip_count = self.pasteboard.changeCount()
        self.ctx, self.app, self.title, self.url = None, "", "", ""
        self.idle = self.paused = False
        self.last_context = self.last_capture = 0.0
        self.last_thumb = None
        self.due_at, self.triggers, self.mark, self.target = None, [], None, ""
        self.typing_keys, self.typing_last, self.typing_point = 0, 0.0, None
        self.scroll_last, self.scroll_point = 0.0, None
        self.describer, self.last_describe = None, time.time()
        self.screen_ok, self.screen_checked = False, 0.0
        self.prev_screen = {}  # (app, title) -> set of normalised lines last seen in that window
        self.kept_thumb, self.last_scroll_shot, self.last_cleanup = None, 0.0, 0.0
        self.ai_tasks_job = None
        self.memory_job, self.last_memory = None, 0.0
        self.shot_writer = ShotWriter(SHOTS_DIR)

    def say(self, msg):
        if self.verbose:
            print(time.strftime("%H:%M:%S"), msg, flush=True)

    # schedule a capture; several triggers close together become one capture
    def schedule(self, trigger, delay, mark=None, target=None):
        now = time.time()
        self.due_at = min(self.due_at or now + delay, now + delay)
        if trigger not in self.triggers:
            self.triggers.append(trigger)
        if mark is not None and (self.mark is None or trigger == "click"):
            self.mark = mark      # a click's position wins over a scroll or typing in the same capture
        if target:
            self.target = target

    def excluded(self):
        return self.app in EXCLUDE_APPS

    def handle_inputs(self, now):
        while True:
            try:
                kind, ts, point, shortcut = self.inputs.events.get_nowait()
            except queue.Empty:
                break
            if self.paused or self.idle or self.excluded():
                continue
            if kind == "click":
                try:
                    target, secure, pid = shortcut.result(timeout=1.5)   # looked up at the moment of the click
                except Exception:
                    target, secure, pid = element_at(point)
                if pid is not None and pid in (os.getpid(), os.getppid()):
                    continue  # Day Recorder's own menu or window
                if secure:
                    self.say("click on a password field: not captured")
                    continue
                log(self.db, "click", self.app, self.title, self.url, detail=f"{round(point[0])},{round(point[1])}",
                    ts=ts, target=target)
                self.schedule("click", CLICK_DELAY_S, mark=point, target=target)
            elif kind == "scroll":
                self.scroll_last, self.scroll_point = ts, point
            elif kind == "key":
                if shortcut and shortcut != "enter":
                    log(self.db, "shortcut", self.app, self.title, self.url, detail=shortcut)
                    self.say(f"shortcut {shortcut} in {self.app}")
                if shortcut in CAPTURE_SHORTCUTS:
                    # Read near the text cursor (where the paste / save / send happened).
                    # The typing just before it, if any, goes into the same capture.
                    _, secure, where = focused_element()
                    if secure:
                        continue
                    if self.typing_keys:
                        self.triggers.append(f"typed {self.typing_keys} keys")
                        self.typing_keys = 0
                    self.schedule(shortcut, CLICK_DELAY_S, mark=where or self.typing_point)
                elif not shortcut:
                    if self.typing_keys == 0:
                        _, secure, centre = focused_element()
                        if secure:
                            continue
                        self.typing_point = centre or mouse_position()
                    self.typing_keys += 1
                    self.typing_last = ts

        # end of a typing burst
        if self.typing_keys and (now - self.typing_last >= TYPING_PAUSE_S or self.typing_keys >= TYPING_MAX_KEYS):
            _, secure, _ = focused_element()
            if not secure:
                self.schedule(f"typed {self.typing_keys} keys", 0, mark=self.typing_point)
            self.typing_keys = 0
        # end of scrolling
        if self.scroll_point and now - self.scroll_last >= SCROLL_PAUSE_S:
            self.schedule("scroll", 0, mark=self.scroll_point)
            self.scroll_point = None

    def check_context(self, now, schedule_capture=True):
        self.last_context = now
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        enable_app_accessibility(front.processIdentifier() if front else None)
        app, title, _ = front_window()
        if not app:
            return
        if app in EXCLUDE_APPS:
            title, url = "", ""
        else:
            title, url = clean_title(title), browser_url(app)
        ctx = ctx_key(app, title, url)
        if ctx != self.ctx:
            self.ctx, self.app, self.title, self.url = ctx, app, title, url
            log(self.db, "switch", app, title, url)
            self.say(f"switch -> {app} | {title[:60]} | {url[:60]}")
            if app not in EXCLUDE_APPS and schedule_capture:
                self.schedule("switch", 0.5)
        count = self.pasteboard.changeCount()
        if count != self.clip_count:
            self.clip_count = count
            if app not in EXCLUDE_APPS:
                text = self.pasteboard.stringForType_("public.utf8-plain-text") or ""
                log(self.db, "copy", app, title, url, detail=f"{len(text)} chars")

    def capture(self, now):
        trigger = "; ".join(self.triggers)
        mark, target = self.mark, self.target
        self.due_at, self.triggers, self.mark, self.target = None, [], None, ""
        self.last_capture = now
        self.check_context(now, schedule_capture=False)  # the app in front may have changed since the last 2-second check
        if self.excluded():
            return
        # A scroll (or a click that hasn't focused yet) happens in the window under the
        # mouse, which isn't always the focused one.
        app, title, url = self.app, self.title, self.url
        if mark and ("scroll" in trigger or "click" in trigger):
            under = window_at(mark)
            if under and under[0] != self.app:
                app, title, url = under[0], under[1], ""
                if app in EXCLUDE_APPS:
                    return
        if now - self.screen_checked > 30:
            ok = screen_recording_allowed()
            if ok != self.screen_ok or not self.screen_checked:
                self.say("Screen Recording allowed: capturing" if ok else
                         "waiting for Screen Recording permission: no screenshots until it's allowed")
            self.screen_ok, self.screen_checked = ok, now
        if not self.screen_ok:
            return

        shots = capture_desktop(self.tmp_dir)
        if not shots:
            self.say("screenshot failed (Screen Recording permission?)")
            return
        try:
            plain, to_px = composite_plain(shots, SHOT_WIDTH)
            thumb = plain.convert("L").resize((96, 54))
            diff = 255.0 if self.last_thumb is None else \
                ImageStat.Stat(ImageChops.difference(thumb, self.last_thumb)).mean[0]
            fallback = trigger == "check"
            if diff < (CHANGE_THRESHOLD if fallback else SAME_SCREEN):
                if not fallback:  # an action with no visible effect: keep the action
                    log(self.db, "capture", app, title, url, trigger=trigger,
                        target=target, detail="", n_lines=0, raw_chars=0)
                return
            self.last_thumb = thumb

            items = ocr_desktop(shots)
            lines = [t for t, _ in items]
            fresh = readable(self.seen.new_lines(lines))
            near = near_text(items, mark, window_bounds_at(mark)) if mark else []
            wins = screen_windows()
            layout = screen_layout(items, wins)
            # The same screen with positions, OCR merged with each window's accessibility text
            # (exact wording, checked against what OCR saw): what the raw-data page draws.
            try:
                screen_items = screen_read.pack(screen_read.read(
                    items, wins, screen_box(shots), exclude=EXCLUDE_APPS, redact=redact))
            except Exception as ex:
                screen_items = None
                self.say(f"screen read failed: {ex}")
            row = log(
                self.db, "capture", app, title, url,
                detail=redact("\n".join(fresh)) if app in FULL_TEXT_APPS else "",
                n_lines=len(fresh),
                raw_chars=sum(len(l) for l in lines), trigger=trigger, target=target,
                near_text=redact(" / ".join(near))[:800], visible=" | ".join(visible_windows()),
                layout=json.dumps(layout, ensure_ascii=False), screen_items=screen_items,
            )
            if row and not (DATA_DIR / "no-screenshots").exists():
                self.keep_screenshot(row, trigger, plain, thumb, to_px(mark) if mark else None, now)
            if row and describe_enabled():
                PENDING_DIR.mkdir(parents=True, exist_ok=True)
                composite(shots, mark).save(PENDING_DIR / f"{row}.jpg", "JPEG", quality=60)
                self.db.execute("update events set img=? where id=?", (f"{row}.jpg", row))
                self.db.commit()
            self.say(f"capture [{trigger}] {app} {target} | {len(fresh)} new lines"
                     f" | near: {' / '.join(near)[:60]}")
        finally:
            for _, path in shots:
                path.unlink(missing_ok=True)

    def with_changes(self, screen):
        """Add, per window, the lines that appeared and disappeared since that window was last seen."""
        norm = SeenLines.norm
        for win in screen:
            key = (win["app"], win["title"])
            now_set = {norm(l) for l in win["lines"]}
            before = self.prev_screen.get(key)
            if before is None:
                win["new_window"] = True
            else:
                win["added"] = [l for l in win["lines"] if norm(l) not in before]
                win["removed"] = len(before - now_set)
            self.prev_screen[key] = now_set
        if len(self.prev_screen) > 200:
            for k in list(self.prev_screen)[:-200]:
                del self.prev_screen[k]
        return screen

    def keep_screenshot(self, row, trigger, image, thumb, mark_px, now):
        """Keep the screenshot of real actions (as changed tiles, see shots.py), as evidence for
        workflows found later. Skipped: near-duplicates of the last kept one; most frames of a
        scroll run; periodic checks."""
        kind = "scroll" if trigger.startswith("scroll") else ("check" if trigger == "check" else "action")
        if kind == "check":
            return
        diff = 255.0 if self.kept_thumb is None else \
            ImageStat.Stat(ImageChops.difference(thumb, self.kept_thumb)).mean[0]
        if diff < SHOT_SAME:
            return
        if kind == "scroll" and (now - self.last_scroll_shot < SHOT_SCROLL_EVERY_S or diff < SHOT_SCROLL_CHANGE):
            return
        if kind == "scroll":
            self.last_scroll_shot = now
        self.kept_thumb = thumb
        self.shot_writer.save(row, image, mark_px, app=self.app)

    def maybe_cleanup(self, now):
        """Once a day: delete screenshots older than a week unless they are workflow evidence."""
        if now - self.last_cleanup < 24 * 3600:
            return
        self.last_cleanup = now
        threading.Thread(target=cleanup_screenshots, kwargs={"log": self.say}, daemon=True).start()

    def maybe_memory(self, now):
        """About once a minute: send step notes that are due (80 captures, or 15 minutes old) and refresh memory files."""
        if now - self.last_memory < 60 or (self.memory_job and self.memory_job.is_alive()):
            return
        self.last_memory = now

        def job():
            try:
                import memory_build
                memory_build.live_tick(log=self.say)
            except Exception as e:
                self.say(f"memory update failed: {e}")
        self.memory_job = threading.Thread(target=job, daemon=True)
        self.memory_job.start()

    def maybe_auto(self, now, idle=False):
        """About once a minute: the automatic runs (auto.py): today's topics and headline, threads, agent ideas and maps,
        each only when there's something new. idle: nobody at the Mac, so only the hourly update of what was recorded;
        the agent finder waits until you are back."""
        if now - getattr(self, "last_auto", 0) < 60 or (getattr(self, "auto_job", None) and self.auto_job.is_alive()):
            return
        self.last_auto = now

        def job():
            try:
                import auto
                auto.tick(log=self.say, idle=idle)
            except Exception as e:
                self.say(f"auto run failed: {e}")
        self.auto_job = threading.Thread(target=job, daemon=True)
        self.auto_job.start()

    def maybe_quick(self, now):
        """While a trial of the quick look is on (quick.py): starts the run there is something for, as
        a process of its own, one at a time. No trial: one look at whether its file is there."""
        if now - getattr(self, "last_quick", 0) < QUICK_EVERY_S or (getattr(self, "quick_job", None) and self.quick_job.is_alive()):
            return
        self.last_quick = now
        if not (DATA_DIR / "quick" / "state.json").exists():
            return

        def job():
            try:
                import quick
                kind = quick.wants()
                if kind:
                    r = subprocess.run([sys.executable, str(Path(quick.__file__)), kind], capture_output=True, text=True, timeout=1800)
                    for ln in (r.stdout.strip().splitlines() + (r.stderr.strip().splitlines()[-1:] if r.returncode else [])):
                        self.say(ln)
            except Exception as e:
                self.say(f"quick look failed: {e}")
        self.quick_job = threading.Thread(target=job, daemon=True)
        self.quick_job.start()

    def maybe_ai_tasks(self, now):
        """Once an evening (from 19:00, or the next time the recorder runs after that): AI Tasks check."""
        import ai_tasks
        stamp = DATA_DIR.parent / "features" / "ai-tasks" / ".last-nightly"
        today = time.strftime("%Y-%m-%d")
        if time.localtime(now).tm_hour < ai_tasks.NIGHTLY_HOUR or (self.ai_tasks_job and self.ai_tasks_job.is_alive()):
            return
        if stamp.exists() and stamp.read_text().strip() == today:
            return
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(today)

        def job():
            try:
                ai_tasks.run_nightly(log=self.say)
            except Exception as e:
                self.say(f"AI Tasks nightly run failed: {e}")
        self.ai_tasks_job = threading.Thread(target=job, daemon=True)
        self.ai_tasks_job.start()

    def maybe_describe(self, now):
        if now - self.last_describe < DESCRIBE_EVERY_S or (self.describer and self.describer.is_alive()):
            return
        self.last_describe = now
        self.describer = threading.Thread(target=describe_pending, kwargs={"log": self.say}, daemon=True)
        self.describer.start()

    def audio_loop(self):
        """Audio (videos, Looms, calls) is recorded by the app; log its lines and finished sessions as events, and
        work out what was heard (heard.py). Runs while idle too: watching a video or on a call you often don't touch
        the keyboard. On its own thread with its own database connection: working out what was heard can take a
        while, and it must never hold up screen captures and input (on the main loop it froze them for hours)."""
        events = AudioEvents(open_db(), log)
        while True:
            time.sleep(AUDIO_EVERY_S)
            t = time.monotonic()
            try:
                for kind, app, folder in events.sync():
                    self.say(f"audio ({kind}): {app} ({folder})")
            except Exception as ex:
                self.say(f"audio: {ex}")
            if time.monotonic() - t > SLOW_PASS_S:
                self.say(f"slow: audio pass took {time.monotonic() - t:.0f}s")

    def audio_context_loop(self):
        """While apps make sound, log which window / tab it comes from (audio_context.py). On its own
        thread with its own database connection: a screen capture (OCR) takes seconds, and tab marks
        change within seconds. Runs while idle too."""
        db = open_db()
        ctx = AudioContext(db, log, url_for=clean_url)
        while True:
            time.sleep(0.5)
            try:
                for sid, c in ctx.tick(time.time()):
                    where = c["tabs_with_sound"] or c["windows"][:1]
                    self.say(f"audio context: {sid} | sound: {', '.join(where)[:80]}"
                             + (f" | mic: {c['tab_with_mic'][:40]}" if c["tab_with_mic"] else ""))
            except Exception as ex:
                self.say(f"audio context: {ex}")

    def run(self):
        self.inputs.start()
        threading.Thread(target=self.audio_context_loop, daemon=True).start()
        threading.Thread(target=self.audio_loop, daemon=True).start()
        log(self.db, "start")
        self.say(f"recording to {DB_PATH} (Ctrl-C to stop)")
        last_pass = time.monotonic()   # stops while the Mac sleeps, so a sleep never reads as a slow pass
        while True:
            sleep(TICK_S)
            now = time.time()
            took = time.monotonic() - last_pass - TICK_S
            if took > SLOW_PASS_S:   # a pass of this loop held up captures and input: say so
                self.say(f"slow: main loop pass took {took:.0f}s")
            last_pass = time.monotonic()
            if os.environ.get("DAY_RECORDER_APP") and os.getppid() == 1:
                break  # the app that started us has gone

            paused = (DATA_DIR / "paused").exists()
            if paused != self.paused:
                self.paused = paused
                log(self.db, "pause" if paused else "resume")
                self.say("paused" if paused else "resumed")
            if paused:
                self.handle_inputs(now)  # drain and drop
                continue

            if idle_seconds() > IDLE_AFTER_S:
                if not self.idle:
                    self.idle = True
                    log(self.db, "idle_start")
                    self.say("idle")
                # recording stops, but what was recorded still moves on: the last sitting gets described and, once
                # its batch is 15 minutes old, reviewed into memory, with nobody at the Mac (it used to wait for input)
                self.maybe_describe(now)
                self.maybe_memory(now)
                self.maybe_quick(now)
                self.maybe_auto(now, idle=True)   # and the hourly update: the page never waits for you to come back
                continue
            if self.idle:
                self.idle, self.ctx, self.last_thumb = False, None, None
                log(self.db, "idle_end")
                self.say("back")

            if now - self.last_context >= CONTEXT_EVERY_S:
                self.check_context(now)
            self.handle_inputs(now)
            if self.due_at is None and now - self.last_capture >= FALLBACK_CHECK_S:
                self.schedule("check", 0)
            if self.due_at is not None and now >= self.due_at:
                self.capture(now)
            self.maybe_describe(now)
            self.maybe_cleanup(now)
            self.maybe_ai_tasks(now)
            self.maybe_memory(now)
            self.maybe_quick(now)
            self.maybe_auto(now)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-v", "--verbose", action="store_true", help="print each event")
    args = ap.parse_args()

    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    rec = Recorder(verbose=args.verbose)
    try:
        rec.run()
    except KeyboardInterrupt:
        pass
    log(rec.db, "stop")
    rec.say("stopped")


if __name__ == "__main__":
    main()
