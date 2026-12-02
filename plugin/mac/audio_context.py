"""While apps make sound, record their context: which app, its windows and, for browsers, which tab
is playing sound and which is using the microphone. audio.py uses these samples to tie each spoken
line to the right window / tab, so speech lands in the same blocks as the screenshots.

The app (macos/AudioRecorder.swift) writes data/audio-now.json every 2s: the apps making sound now
(session id = folder in data/audio/, app, owner_pid = the app's main process, mic, sound). For each
one this logs an `audio_context` event: when the session starts, every SAMPLE_EVERY_S, and when the
app's window titles or mic/sound state change.
  app, title = front window of that app, url = front tab URL (browsers), trigger = session id,
  detail = {"browser", "windows", "front_tab", "tabs_with_sound", "tab_with_mic", "tabs_read",
            "only_window", "mic", "sound"}
Windows on another desktop (Space) can't be read through Accessibility (no tab bar: tabs_read = 0);
the window list still has their titles, so a browser with a single window gives only_window.
Only what matters is stored: for browsers the sounding / mic / front tab (not every open tab or
window), for other apps their window titles (e.g. the meeting's name). Works for windows behind others (window list and Accessibility don't need them on screen).

    python audio_context.py      print what it would log for the apps making sound now (saves nothing)
"""
import json
import subprocess
import time

import ApplicationServices as AX
import Quartz

from describe import DATA_DIR
from titles import looks_like_call, norm_title, same_title, strip_status, tab_status

NOW_PATH = DATA_DIR / "audio-now.json"
STALE_S = 20            # audio-now.json older than this = the app isn't running: ignore it
CHECK_EVERY_S = 2       # read the sounding apps' windows / tabs this often (short clips, tab switches)...
SAMPLE_EVERY_S = 30     # ...log a sample when something changed, and at least this often
TABS_BUDGET_S = 0.5     # Accessibility time per browser per sample
MAX_WINDOWS = 6

# Browsers whose tab bars say which tab plays sound / uses the mic (see titles.py for the words).
BROWSERS = {"Google Chrome", "Google Chrome Canary", "Chromium", "Microsoft Edge", "Brave Browser",
            "Arc", "Vivaldi", "Opera", "Safari", "Safari Technology Preview"}


def read_now(now=None):
    """Sessions in audio-now.json, or [] when it's missing or stale."""
    try:
        doc = json.loads(NOW_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    if (now or time.time()) - doc.get("ts", 0) > STALE_S:
        return []
    return doc.get("sessions", [])


def app_windows(pid):
    """Titles of an app's normal windows, on-screen ones first (front to back), then the rest
    (minimised, other desktops). -> [(title, on_screen)]"""
    opts = Quartz.kCGWindowListOptionAll | Quartz.kCGWindowListExcludeDesktopElements
    on, off = [], []
    for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        if w.get("kCGWindowOwnerPID") != pid or w.get("kCGWindowLayer", 1) != 0:
            continue
        title = (w.get("kCGWindowName") or "").strip()
        b = w.get("kCGWindowBounds") or {}
        if not title or b.get("Width", 0) < 200 or b.get("Height", 0) < 100:
            continue
        (on if w.get("kCGWindowIsOnscreen") else off).append((title, bool(w.get("kCGWindowIsOnscreen"))))
    return on + off


def _attr(el, name):
    err, v = AX.AXUIElementCopyAttributeValue(el, name, None)
    return v if err == 0 else None


def browser_tabs(pid, budget=TABS_BUDGET_S):
    """Tabs of every window of a browser, from Accessibility: [{"title", "sound", "mic", "selected"}].
    Skips page content (web areas): the tabs are in the browser's own UI."""
    root = AX.AXUIElementCreateApplication(pid)
    AX.AXUIElementSetAttributeValue(root, "AXManualAccessibility", True)
    deadline = time.time() + budget
    tabs = []
    # AXWindows only lists windows on the current desktop (Space); the main / focused window is
    # reachable from any desktop, so its tabs are read even when you're elsewhere.
    wins = list(_attr(root, "AXWindows") or []) or [w for w in (_attr(root, "AXMainWindow"),
                                                                  _attr(root, "AXFocusedWindow")) if w is not None][:1]
    for win in wins:
        stack = [(win, 0)]
        while stack and time.time() < deadline:
            el, depth = stack.pop()
            role = _attr(el, "AXRole") or ""
            if role == "AXWebArea" or depth > 12:
                continue
            kids = list(_attr(el, "AXChildren") or [])
            if (role == "AXRadioButton" and _attr(el, "AXSubrole") == "AXTabButton") or role == "AXTab":
                name = str(_attr(el, "AXTitle") or _attr(el, "AXDescription") or "")
                # Safari: a speaker / mute button inside the tab; Chromium: status in the name
                labels = " ".join(str(_attr(k, "AXDescription") or _attr(k, "AXTitle") or _attr(k, "AXHelp") or "")
                                  for k in kids)
                sound, mic = tab_status(f"{name} {labels} {_attr(el, 'AXHelp') or ''}")
                if name:
                    tabs.append({"title": strip_status(name), "sound": sound, "mic": mic,
                                 "selected": bool(_attr(el, "AXValue"))})
                continue
            stack.extend((k, depth + 1) for k in reversed(kids))
    return tabs


TAB_SCRIPTS = {   # (title, URL) of the front tab of the front window
    "Safari": 'tell application "Safari" to get {name, URL} of current tab of front window',
}
for _b in BROWSERS - {"Safari", "Safari Technology Preview"}:
    TAB_SCRIPTS[_b] = f'tell application "{_b}" to get {{title, URL}} of active tab of front window'


def front_tab_url(app, title, clean):
    """URL of the front tab, only if its title is `title`: AppleScript talks to one copy of the app,
    which may not be the one making sound (two Chrome profiles), and a wrong URL is worse than none."""
    script = TAB_SCRIPTS.get(app)
    if not script or not title:
        return ""
    try:
        out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=2).stdout.strip()
    except subprocess.TimeoutExpired:
        return ""
    got_title, _, url = out.rpartition(", ")
    return clean(url) if url and same_title(got_title, title) else ""


def sample(session, url_for=None):
    """One context sample for a session from audio-now.json."""
    app, pid = session.get("app", ""), session.get("owner_pid", 0)
    pids = session.get("owner_pids") or ([pid] if pid else [])   # every copy making sound
    wins = [w for p in pids for w in app_windows(p)]
    browser = app in BROWSERS
    out = {
        "browser": browser,
        "windows": [] if browser else [strip_status(t) for t, _ in wins[:MAX_WINDOWS]],
        "front_raw": wins[0][0] if wins and wins[0][1] else "",   # keeps 🔊 when the front tab plays sound
        "mic": bool(session.get("mic")), "sound": bool(session.get("sound")),
        "front_tab": "", "tabs_with_sound": [], "tab_with_mic": "", "tabs_read": 0, "only_window": "",
    }
    if out["browser"] and pids:
        tabs = [t for p in pids for t in browser_tabs(p)]
        out["tabs_read"] = len(tabs)
        # Windows Accessibility couldn't read (other desktops): their titles (= their front tab) from
        # the window list, which covers every desktop. Their sound isn't marked there, but if the
        # browser plays and no readable tab does, it comes from one of these (audio.py).
        # same_title, not ==: Chrome shortens window titles with "…", so a readable window's title is
        # often a shortened copy of one of its tab names (counting it again made one video "two tabs")
        known = [t["title"] for t in tabs]
        out["unreadable_windows"] = []
        for title, _ in wins:
            if not any(same_title(title, k) for k in known):
                known.append(title)
                out["unreadable_windows"].append(strip_status(title))
                sound, mic = tab_status(title)
                tabs.append({"title": strip_status(title), "sound": sound, "mic": mic, "selected": True})
        out["unreadable_windows"] = out["unreadable_windows"][:MAX_WINDOWS]
        if not tabs and len(wins) == 1:   # tab bar unreadable (other desktop): its one window's title
            out["only_window"] = strip_status(wins[0][0])
        out["tabs_with_sound"] = sorted({t["title"] for t in tabs if t["sound"]})
        out["tab_with_mic"] = next((t["title"] for t in tabs if t["mic"]), "")
        out["mic_from"] = "tab-flag" if out["tab_with_mic"] else ""
        if not out["tab_with_mic"] and out["mic"]:
            # The browser doesn't say which tab has the mic: a tab that looks like a call does.
            calls = sorted({t["title"] for t in tabs if looks_like_call(t["title"])})
            if len(calls) == 1:
                out["tab_with_mic"], out["mic_from"] = calls[0], "call-site"
        out["front_tab"] = strip_status(out["front_raw"])
    url = front_tab_url(app, out["front_tab"], url_for) if (url_for and out["browser"]) else ""
    return out, url


class AudioContext:
    """Called from the recorder's loop: logs audio_context samples while apps make sound."""

    def __init__(self, db, log, url_for=None):
        self.db, self.log, self.url_for = db, log, url_for
        self.last_check = 0.0
        self.state = {}   # session id -> (last sample time, what was seen)

    def tick(self, now):
        if now - self.last_check < CHECK_EVERY_S:
            return []
        self.last_check = now
        logged, live = [], set()
        for s in read_now(now):
            sid = s.get("id")
            if not sid:
                continue
            live.add(sid)
            ctx, url = sample(s, self.url_for)
            seen = (json.dumps(ctx, sort_keys=True), url)
            last = self.state.get(sid)
            if last and now - last[0] < SAMPLE_EVERY_S and last[1] == seen:
                continue   # nothing changed: the last sample still holds
            self.log(self.db, "audio_context", s.get("app", ""), strip_status(ctx["front_raw"]), url,
                     ts=now, trigger=sid, detail=json.dumps(ctx, ensure_ascii=False))
            self.state[sid] = (now, seen)
            logged.append((sid, ctx))
        for sid in set(self.state) - live:
            del self.state[sid]
        return logged


if __name__ == "__main__":
    sessions = read_now()
    if not sessions:
        print(f"nothing is making sound (or the app isn't running): {NOW_PATH}")
    for s in sessions:
        ctx, _ = sample(s)
        print(f"{s['app']} (pid {s.get('owner_pid')}, mic={s.get('mic')}, sound={s.get('sound')})")
        print(json.dumps(ctx, indent=2, ensure_ascii=False))
