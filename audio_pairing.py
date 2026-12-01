"""Is what was heard part of what was being done on screen at the time? One answer per spoken line.

    with   part of the screen work, for a clear reason: its window was in front (the call window, the
           video's tab, the same site), you were dictating or recording, or you were talking on the call
    only   nothing on screen (idle, or no capture for IDLE_GAP_S): the listening was the activity
    maybe  playing in the background while something else was in front: whether it was part of that
           work (a call about the doc being edited) or not (an all-hands while answering email) is for the
           audio-topic model to judge, from what was said and what the screen showed (audio_steps.py).
           Its answer is "with" or "alongside"; until then the words aren't used in the screen's steps.

Timestamps decide what can pair (only audio and screen at the same time), these rules the clear cases,
and the model everything else.

TODO: improve / check how audio and screen recording get grouped together. Further work needed:
  - "Nothing on screen" comes from the recorder's idle (no typing or clicks for 2+ min), so reading
    while a video plays counts as just listening, and background videos become blocks of their own
    (1 Dec: 459 lines "only", e.g. 11:25-11:38 and 12:30-12:36).
  - "Its window was in front" treats any time the video's tab is in front, even a glance, as watching.
  - Not yet checked on a real call (you talking, working on what's discussed, and multitasking).
  Rules can be changed here and a day rebuilt to compare (python heard.py --rebuild <date>, then the
  day's audio topics, steps and blocks), without touching recorded data.

    python audio_pairing.py 2026-12-01 [HH:MM HH:MM]    print the pairing of that day's lines (reads only)
"""
import bisect
import re
import sys

from titles import same_title

IDLE_GAP_S = 300       # no capture this long before a line (captures come on changes, and a check every
                       # ~30s while active), or the recorder saw no input (idle): nothing on screen
STARTING_S = 120       # a capture this soon after a line with nothing before it: the screen it goes with
TAKING_PART_S = 300    # you spoke on the call this close to the line: you were taking part
BROWSERS = {"Google Chrome", "Google Chrome Canary", "Chromium", "Microsoft Edge", "Brave Browser", "Arc",
            "Vivaldi", "Opera", "Safari", "Safari Technology Preview", "Firefox"}


class Pairing:
    """Pairs spoken lines with the screen. Load once for a stretch of time, then ask per line."""

    def __init__(self, con, t0, t1):
        import json
        self.caps = con.execute("select * from events where kind='capture' and ts >= ? and ts <= ? order by ts",
                                (t0 - IDLE_GAP_S, t1 + STARTING_S)).fetchall()
        self.cap_ts = [r["ts"] for r in self.caps]
        self.idle = con.execute("select ts, kind from events where kind in ('idle_start', 'idle_end') and ts >= ? and ts <= ? "
                                "order by ts", (t0 - 86400, t1)).fetchall()
        import heard
        heard.ensure(con)
        self.kind = {s: k for s, k in con.execute("select session, kind from session_inferred")}   # concluded (heard.py)
        self.you = {}    # session -> sorted times you spoke
        for trig, ts in con.execute("select trigger, ts from heard where target='you' and ts >= ? and ts <= ? "
                                    "order by ts", (t0 - TAKING_PART_S, t1 + TAKING_PART_S)):
            self.you.setdefault(trig, []).append(ts)

    def _front(self, ts):
        """The capture in force at ts (the last one at or before it), or None if nothing was on screen."""
        i = bisect.bisect_right(self.cap_ts, ts) - 1
        if i < 0 or ts - self.cap_ts[i] > IDLE_GAP_S:
            # nothing before it, but activity starts just after (sat down as the call began): that screen
            j = i + 1
            return self.caps[j] if j < len(self.caps) and self.cap_ts[j] - ts <= STARTING_S else None
        last_idle = next(((t, k) for t, k in reversed(self.idle) if t <= ts), None)
        if last_idle and last_idle[1] == "idle_start" and last_idle[0] > self.cap_ts[i]:
            return None   # gone idle since the last capture
        return self.caps[i]

    def kind_of(self, session, who):
        k = self.kind.get(session)
        if k:
            return k
        return "call" if who == "them" else "recording" if who == "you" else "playback"

    def pair(self, line):
        """line: a speech row / dict with ts, trigger (session), target (who), app, title. -> (pair, why)"""
        ts, sess, who = line["ts"], line["trigger"], line["target"] or ""
        front = self._front(ts)
        if front is None:
            return "only", "nothing on screen"
        app, title = line["app"] or "", line["title"] or ""
        if is_source(front, app, title):
            return "with", "its window was in front"
        if front["app"] == app and app in BROWSERS and site_of(title) and site_of(title) == site_of(front["title"]):
            return "with", f"same site in front ({site_of(title)}): one activity"
        kind = self.kind_of(sess, who)
        if kind == "dictation":
            return "with", "you were dictating"
        if kind == "recording":
            return "with", "you were recording"
        spoke = self.you.get(sess, [])
        if kind == "call" and spoke:
            i = bisect.bisect_left(spoke, ts - TAKING_PART_S)
            if i < len(spoke) and spoke[i] <= ts + TAKING_PART_S:
                return "with", "you were taking part in the call"
        return "maybe", f"{'a call' if kind == 'call' else 'audio'} in the background while {front['app']} was in front"


def is_source(capture, app, title):
    """Is this capture's front window where the sound came from? (Same app; for browsers, same tab.)"""
    if capture["app"] != app:
        return False
    return app not in BROWSERS or not title or not capture["title"] or same_title(capture["title"], title)


_SITE_RE = re.compile(r"\s[-–—|]\s([^-–—|]+?)\s*(?:[\U0001F507-\U0001F50A]\s*)?$")


def site_of(title):
    """The site a browser tab title names at its end ("… - YouTube" -> "youtube"), or ""."""
    m = _SITE_RE.search(title or "")
    return m.group(1).strip().lower() if m and len(m.group(1)) <= 30 else ""


def pair_lines(con, lines):
    """Pairing for spoken lines (rows or dicts with ts, trigger, target, app, title), in one go.
    -> [(pair, why)] in the same order."""
    if not lines:
        return []
    p = Pairing(con, min(l["ts"] for l in lines), max(l["ts"] for l in lines))
    return [p.pair(l) for l in lines]


if __name__ == "__main__":
    import datetime as dt
    import sqlite3
    from describe import DB_PATH
    day = dt.date.fromisoformat(sys.argv[1])
    t0 = dt.datetime.combine(day, dt.time()).timestamp()
    a, b = t0, t0 + 86400
    if len(sys.argv) > 3:
        a = dt.datetime.combine(day, dt.time.fromisoformat(sys.argv[2])).timestamp()
        b = dt.datetime.combine(day, dt.time.fromisoformat(sys.argv[3])).timestamp()
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    lines = con.execute("select * from heard where ts >= ? and ts < ? order by ts", (a, b)).fetchall()
    for l, (pr, why) in zip(lines, pair_lines(con, lines)):
        t = dt.datetime.fromtimestamp(l["ts"]).strftime("%H:%M:%S")
        print(f"{t} {pr:6} {l['target']:6} {(l['title'] or l['app'])[:40]:40} {why[:60]:60} {l['detail'][:50]}")
