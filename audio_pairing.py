"""Is what was heard part of what was being done on screen at the time? One answer per spoken line.

    with       part of the screen work: its source was the window in front (the call window, the video's
               tab), you were speaking (taking part in a call, dictating), or screen and speech share words
               (see maybe) and a model confirmed it
    alongside  not part of it: a video or a call playing while you did something else, sharing nothing
               with the screen. Recorded on its own (audio steps, audio.md), never described in the work
    only       nothing on screen (no capture within IDLE_GAP_S before it): the listening was the activity
    maybe      undecided: a call or video in the background that shares distinctive words or numbers with
               what was on screen around then; the audio-step model decides (audio_steps.py)

Timestamps decide what can pair (only audio and screen at the same time); the rules here decide the
clear cases; a model only the maybe ones, quoting its evidence.

    python audio_pairing.py 2026-12-01 [HH:MM HH:MM]    print the pairing of that day's lines (reads only)
"""
import bisect
import json
import re
import sys

from titles import same_title

IDLE_GAP_S = 300       # no capture this long before a line (captures come on changes, and a check every
                       # ~30s while active), or the recorder saw no input (idle): nothing on screen
TAKING_PART_S = 300    # you spoke on the call this close to the line: you were taking part
SHARED_S = 120         # screen text this close to a line is compared with it
STARTING_S = 120       # a capture this soon after a line with nothing before it: the screen it goes with
STRETCH_S = 180        # background lines this close to a "maybe" one are judged with it
SHARED_MIN = 3         # weight of what both say, for "maybe": a number (3+ digits) counts 2, a long word 1
STOP = set("""should things little really around always before people please thanks thank
someone almost enough second minute moment better course looked looking either inside itself myself
another anything anyone anybody because before between business company companies
different doesn't everyone everything everybody something someone somebody without whether actually
basically probably definitely obviously important interesting understand question questions problem
problems already another remember happened happening thinking looking working talking getting saying
through thought minutes seconds morning evening tonight tomorrow yesterday together whatever whenever
however wouldn't couldn't shouldn't they're there's that's what's people really""".split())
WORD_RE = re.compile(r"[a-z][a-z-]{5,}|\d[\d,.]*\d")


def distinctive(text):
    """Words and numbers that say what something is about: numbers of 3+ digits, words of 6+ letters
    that aren't everyday words. (Short or common words match by chance.)"""
    out = set()
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "").replace("_", " ")   # code: reset_index, sortValues
    for w in WORD_RE.findall(text.lower()):
        w = w.replace(",", "").strip(".-")
        if w[:1].isdigit():
            if sum(c.isdigit() for c in w) >= 3 or ("." in w and len(w) >= 3):   # 1,240 · 3.2 · 4.75
                out.add(w)
        elif w not in STOP and "'" not in w:
            out.add(w)
    return out


def weight(words):
    return sum(2 if w[:1].isdigit() else 1 for w in words)


class Pairing:
    """Pairs spoken lines with the screen. Load once for a stretch of time, then ask per line."""

    def __init__(self, con, t0, t1):
        self.con = con
        rows = con.execute("select * from events where kind='capture' and ts >= ? and ts <= ? order by ts",
                           (t0 - IDLE_GAP_S - SHARED_S, t1 + SHARED_S)).fetchall()
        self.idle = con.execute("select ts, kind from events where kind in ('idle_start', 'idle_end') and ts >= ? and ts <= ? "
                                "order by ts", (t0 - 86400, t1)).fetchall()
        self.caps = rows
        self.cap_ts = [r["ts"] for r in rows]
        self._text = {}
        self.kind = {}
        for trig, detail in con.execute("select trigger, detail from events where kind='audio_start' and ts <= ?", (t1,)):
            try:
                self.kind[trig] = json.loads(detail or "{}").get("kind", "")
            except json.JSONDecodeError:
                pass
        self.you = {}    # session -> sorted times you spoke
        for trig, ts in con.execute("select trigger, ts from events where kind='speech' and target='you' and ts >= ? and ts <= ? "
                                    "order by ts", (t0 - TAKING_PART_S, t1 + TAKING_PART_S)):
            self.you.setdefault(trig, []).append(ts)

    def _front(self, ts):
        """The capture in force at ts (the last one at or before it), or None if none within IDLE_GAP_S."""
        i = bisect.bisect_right(self.cap_ts, ts) - 1
        if i < 0 or ts - self.cap_ts[i] > IDLE_GAP_S:
            # nothing before it, but activity starts just after (sat down as the call began): that screen
            j = i + 1
            return self.caps[j] if j < len(self.caps) and self.cap_ts[j] - ts <= STARTING_S else None
        last_idle = next((k for t, k in reversed(self.idle) if t <= ts), None)
        if last_idle == "idle_start" and next(t for t, k in reversed(self.idle) if t <= ts) > self.cap_ts[i]:
            return None   # gone idle since the last capture
        return self.caps[i]

    def _screen_words(self, ts, app, title):
        """Distinctive words on screen around ts, in windows other than the audio's own (a video's page
        repeats what it says)."""
        from bundle import acted_window, row_windows
        words = set()
        lo, hi = bisect.bisect_left(self.cap_ts, ts - SHARED_S), bisect.bisect_right(self.cap_ts, ts + SHARED_S)
        for r in self.caps[lo:hi]:
            if is_source(r, app, title):
                continue
            if r["id"] not in self._text:
                try:
                    wins = row_windows(r)
                    w = acted_window(r, wins)
                    self._text[r["id"]] = distinctive((w or {}).get("text", "") + " " + (r["title"] or ""))
                except Exception:
                    self._text[r["id"]] = set()
            words |= self._text[r["id"]]
        return words

    def kind_of(self, session, who):
        k = self.kind.get(session)
        if k:
            return k
        return "call" if who == "them" else "recording" if who == "you" else "playback"

    def pair(self, line, nearby_text=""):
        """line: a speech row / dict with ts, trigger (session), target (who), app, title, detail (text).
        nearby_text: the text of the lines around it from the same source (for shared words).
        -> (pair, why)"""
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
            return "with", "you were dictating into it"
        if kind == "recording":
            return "with", "you were recording"
        spoke = self.you.get(sess, [])
        if kind == "call" and spoke:
            i = bisect.bisect_left(spoke, ts - TAKING_PART_S)
            if i < len(spoke) and spoke[i] <= ts + TAKING_PART_S:
                return "with", "you were taking part in the call"
        shared = distinctive((line["detail"] or "") + " " + nearby_text) & self._screen_words(ts, app, title)
        if weight(shared) >= SHARED_MIN:
            return "maybe", "screen and speech share: " + ", ".join(sorted(shared)[:6])
        return "alongside", f"{'a call' if kind == 'call' else 'audio'} in the background, nothing in common with the screen"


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


BROWSERS = {"Google Chrome", "Google Chrome Canary", "Chromium", "Microsoft Edge", "Brave Browser", "Arc",
            "Vivaldi", "Opera", "Safari", "Safari Technology Preview", "Firefox"}


def pair_lines(con, lines):
    """Pairing for spoken lines (rows or dicts with ts, trigger, target, app, title, detail), in one go.
    -> [(pair, why)] in the same order. Shared words use the lines within 90s from the same session."""
    if not lines:
        return []
    p = Pairing(con, min(l["ts"] for l in lines), max(l["ts"] for l in lines))
    by_sess = {}
    for l in lines:
        by_sess.setdefault(l["trigger"], []).append(l)
    out = []
    for l in lines:
        near = " ".join(x["detail"] or "" for x in by_sess[l["trigger"]] if abs(x["ts"] - l["ts"]) <= 90 and x is not l)
        out.append(p.pair(l, near))
    # judged over a stretch, not line by line: background lines near ones that share words with the screen
    # are undecided too (the model looks at the stretch as a whole)
    maybe_ts = {}
    for l, (pr, _) in zip(lines, out):
        if pr == "maybe":
            maybe_ts.setdefault(l["trigger"], []).append(l["ts"])
    for k, (l, (pr, why)) in enumerate(zip(lines, out)):
        near = [x for x in maybe_ts.get(l["trigger"], []) if abs(x - l["ts"]) <= STRETCH_S]
        if pr == "alongside" and near:
            out[k] = ("maybe", "near lines that share words with the screen")
    return out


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
    lines = con.execute("select * from events where kind='speech' and ts >= ? and ts < ? order by ts", (a, b)).fetchall()
    for l, (pr, why) in zip(lines, pair_lines(con, lines)):
        t = dt.datetime.fromtimestamp(l["ts"]).strftime("%H:%M:%S")
        print(f"{t} {pr:9} {l['target']:6} {(l['title'] or l['app'])[:40]:40} {why[:60]:60} {l['detail'][:50]}")
