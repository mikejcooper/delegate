"""Audio recorded by the app (macos/AudioRecorder.swift) -> events, at the times it happened.

Each app that played or recorded sound (a video, a Loom, a call) is a session: a folder in
data/audio/ with meta.json and, once the app has turned it into text, transcript.json (the audio
is then deleted). For each finished session this logs, in the events table (trigger = session id,
the folder name, on all of them):
  audio_start  at its start: app = e.g. "Google Chrome", detail = {"folder", "kind", "bundle"}
  speech       one per spoken line, at the time it was said:
                 title / url = where it came from (the tab or window), title_norm for grouping,
                 target = who: you (your mic) · them (the other side of a call) · audio (a video,
                          music…) · unknown (two tabs playing at once, or a browser we can't read)
                 how = how that was decided (see attribute())
                 detail = the text
  audio_end    at its end: detail = {"folder", "kind", "seconds", "lines", "how", "transcript", "mic", "out", "errors"}
kind: what happened (audio_kind.py): call, dictation, recording, playback or sound, with kind_reason;
devices = what the app saw (mic and/or sound played).
Where each line came from uses the audio_context samples logged while it played (audio_context.py).
Lines are logged while the session is still going: the app turns each ~1 min file into text as
it's finished (<file>.lines.json), so a line shows up about a minute after it was said. audio_start
is logged with the first lines; the rest, and audio_end, once the session's text is ready (meta.json
"transcript": done), or when that failed or isn't available (the audio is kept then). A line is
never logged twice (same session, time and text).

Echoes: through laptop speakers your mic also hears what's playing. A "you" line is dropped when
most of its words were played by any app (this one or another) within ECHO_WINDOW_S, so a "you"
line waits until every session playing at the time has its text up to then.

    python audio.py        list the recorded sessions (reads only)
"""
import json
import re
import time

from describe import DATA_DIR
import audio_kind
from titles import norm_title, same_title, strip_status

AUDIO_DIR = DATA_DIR / "audio"
# macOS's own sound processes: not logged (the app skips them too, from version 0.1.2 builds after 30 Nov).
IGNORED_APPS = {"systemsoundserverd", "coreaudiod", "corespeechd", "PowerChime", "loginwindow"}
# Chrome's "Audio playing" mark comes after the sound starts (its check plus our 2s reads) and stays
# ~2s after it stops ("recently audible"). A tab's marked time, moved back by this, is when it played.
# The same shift at both ends, so a tab that hands over to another (or renames) doesn't overlap it.
MARK_LAG_S = 2.5
START_LOOKBACK_S = 15   # the capture this soon before the sound started shows where play was clicked
STICKY_S = 15 * 60      # a tab last marked playing this recently is still the likely source
FRESH_TAB_S = 60        # ...and within this, it beats what was in front when the sound started
RESTART_QUIET_S = 15    # sound again after this long without: a new start (else a pause in the video)
CONTEXT_WINDOW_S = 45.0   # samples are logged on change and every 30s: a line uses the one in force
ECHO_WINDOW_S = 2.0
ECHO_SHARE = 0.6      # a "you" line is an echo when this share of its words was played at the time
WORD_RE = re.compile(r"[a-z0-9']+")


def read_meta(path):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None   # being written


def words(text):
    return set(WORD_RE.findall(text.lower()))


def pieces(folder):
    """Text of the ~1 min files already turned into text while recording: [{"file", "track" (mic /
    out), "start", "until" (seconds from the session's start), "lines": [{"start", "end", "text"}]}]."""
    return [p for f in sorted(folder.glob("*.lines.json")) if (p := read_meta(f))]


def session_lines(m, folder):
    """Every line with text so far, times from the session's start: [{"start", "end", "who", "text"}].
    who: you (mic) or other (what the app played: the other side of a call, or a video…, decided by
    the session's kind, audio_kind.py)."""
    if m.get("transcript") == "done":
        return (read_meta(folder / "transcript.json") or {}).get("lines", [])
    if m.get("transcript"):
        return []   # failed / unavailable
    ps = pieces(folder)
    return sorted(({**l, "who": "you" if p["track"] == "mic" else "other"} for p in ps for l in p["lines"]),
                  key=lambda l: l["start"])


def played_until(m, folder):
    """Up to when (absolute) what this session's app played has text: all of it once it's done; while
    recording, to the end of its last file turned into text. A session that played nothing: all."""
    if m.get("transcript") or not (m.get("out") or any(folder.glob("out*"))):
        return float("inf")
    outs = [p["until"] for p in pieces(folder) if p["track"] == "out"]
    return m["started_ts"] + max(outs) if outs else m["started_ts"]


def played_lines(m, folder):
    """Absolute-time lines an app played (not mic) in a session: [(start, end, words)]."""
    return [(m["started_ts"] + l["start"], m["started_ts"] + l["end"], words(l["text"]))
            for l in session_lines(m, folder) if l["who"] != "you"]


def is_echo(line_start, line_end, text, played):
    mine = words(text)
    if not mine:
        return False
    heard = set().union(*[w for a, b, w in played if a < line_end + ECHO_WINDOW_S and b > line_start - ECHO_WINDOW_S] or [set()])
    return len(mine & heard) / len(mine) >= ECHO_SHARE


def context_samples(db, session_id):
    """audio_context samples logged while a session played (audio_context.py), oldest first."""
    out = []
    for ts, title, url, detail in db.execute(
            "select ts, title, url, detail from events where kind='audio_context' and trigger=? order by ts", (session_id,)):
        try:
            out.append({"ts": ts, "url": url or "", **json.loads(detail or "{}")})
        except json.JSONDecodeError:
            pass
    return out


def nearest(samples, t, ahead=2.0):
    """The sample in force at time t: the last one logged by then (a sample is logged on change and
    every 30s, and the state holds until the next one). `ahead`: a sample just after t counts too,
    as a line's start time and the 2s checks don't line up exactly. Else the first one after t."""
    before = [s for s in samples if s["ts"] <= t + ahead]
    if before and t - before[-1]["ts"] <= CONTEXT_WINDOW_S:
        return before[-1]
    after = [s for s in samples if s["ts"] > t + ahead]
    return after[0] if after and after[0]["ts"] - t <= 10 else None


def tab_intervals(samples):
    """When each tab played, from the samples' marks: {tab: [(start, end)]}, moved back for Chrome's lag.
    Samples are logged on change, so a mark holds from the sample that shows it to the next one that doesn't."""
    out, open_at, name = {}, {}, {}
    for smp in samples:
        now = {}
        for tab in smp.get("tabs_with_sound") or []:
            # one tab: "(31) X" and "(32) X", and a shortened window title "Who is…discuss" and its full name
            key = next((k for k in list(now) + list(name) if same_title(k, tab)), norm_title(tab))
            if key not in now or "…" in now[key]:
                now[key] = tab
        for key in now.keys() - open_at.keys():
            open_at[key] = smp["ts"]
        for key in open_at.keys() - now.keys():
            out.setdefault(name[key], []).append((open_at.pop(key) - MARK_LAG_S, smp["ts"] - MARK_LAG_S))
        for key, tab in now.items():   # show the full name when one was seen
            if key not in name or "…" not in tab:
                name[key] = tab
    for key, start in open_at.items():   # still marked at the last sample
        out.setdefault(name[key], []).append((start - MARK_LAG_S, samples[-1]["ts"] + 5 - MARK_LAG_S))
    return out


def playing_at(samples, t):
    """Tabs that were playing at time t (see tab_intervals)."""
    return sorted(tab for tab, spans in tab_intervals(samples).items() if any(a <= t <= b for a, b in spans))


def same_tab(a, b):
    return same_title(a, b)


def capture_title(db, app, title, around):
    """The form of `title` the screen captures used (Chrome shortens window titles: "…"), so speech
    groups with them. Looks at the app's titles within an hour of `around`; else `title` as is."""
    if not title or "|" in title:
        return title
    rows = db.execute("select distinct title from events where app=? and kind in ('capture', 'switch') "
                      "and ts between ? and ? and title != ''", (app, around - 3600, around + 3600)).fetchall()
    for (t,) in rows:
        if same_title(t, title):
            return t
    return title


def sound_starts(db, app, samples, session_start):
    """When the sound started (the session's start, and each time it came back after a pause), with what
    was in front then: [(ts, title, url)]. You usually just clicked play there: the capture of that click
    (the app's last capture up to START_LOOKBACK_S before, or just after) is the likely source."""
    times, quiet_since = [session_start], None
    for smp in samples:   # a restart: sound again after RESTART_QUIET_S of none (not a pause in a video)
        if smp.get("sound"):
            if quiet_since is not None and smp["ts"] - quiet_since >= RESTART_QUIET_S:
                times.append(smp["ts"])
            quiet_since = None
        elif quiet_since is None:
            quiet_since = smp["ts"]
    out = []
    for t in times:
        r = db.execute("select title, url from events where kind='capture' and app=? and ts >= ? and ts <= ? "
                       "order by ts desc limit 1", (app, t - START_LOOKBACK_S, t + 2)).fetchone()
        if not r:
            smp = next((x for x in samples if t - 1 <= x["ts"] <= t + 5), None)
            r = (smp.get("front_raw", ""), smp.get("url", "")) if smp else None
        if r and r[0]:
            out.append((t, strip_status(r[0]), r[1] or ""))
    return out


def last_known(samples, starts, t):
    """The likeliest source at t when no single tab is marked playing then: the more recent of the last
    tab marked playing alone (this session) and what was in front when the sound last (re)started.
    -> (title, url, how) or None."""
    tab_end, tab = None, None
    for name, spans in tab_intervals(samples).items():
        for a, b in spans:
            if b <= t and (tab_end is None or b > tab_end) and t - b <= STICKY_S:
                tab_end, tab = b, name
    start = next(((ts, ti, u) for ts, ti, u in reversed(starts) if ts <= t + 2), None)
    fresh_tab = tab_end is not None and t - tab_end <= FRESH_TAB_S   # marked playing a moment ago: trust it
    if start and not fresh_tab and (tab_end is None or start[0] >= tab_end):
        return start[1], start[2], "at-start"
    if tab:
        return tab, "", "last-tab"
    return None


def attribute(t, from_mic, session_kind, samples, end=None, starts=()):
    """Where a line said at time t came from. -> (title, url, who, how)
    how: tab-flag   the browser's tab bar showed which tab plays sound / uses the mic
         call-site  (your mic lines) the tab whose title is a call (Meet, Teams, Zoom…): Chrome
                    doesn't mark which tab has the mic
         last-tab   no tab marked at that moment: the last tab marked playing (alone) in this session
         at-start   ... or what was in front when the sound (re)started, if that was more recent
                    (you just clicked play there). Not: the window title's 🔊, which Chrome shows
                    when ANY tab in that window plays, not just the front one.
         window-guess  sound, but no readable tab marked: it came from the one window Accessibility
                    couldn't read (another desktop) — its front tab, probably the one playing
         app-window not a browser: the app's (front) window
         ambiguous  several tabs played sound at once
         app-only   nothing more specific known: the app alone"""
    s = nearest(samples, t)
    app_who = "them" if session_kind == "call" else "audio"
    if s is None:
        return "", "", "you" if from_mic else app_who, "app-only"
    if not s.get("browser"):
        title = (s.get("windows") or [""])[0]
        return title, s.get("url", ""), "you" if from_mic else app_who, "app-window" if title else "app-only"

    def url_of(tab):   # the URL is only known for the front tab
        return s.get("url", "") if same_tab(tab, s.get("front_tab")) else ""

    mic_tab = s.get("tab_with_mic", "")
    mic_how = s.get("mic_from") or "tab-flag"   # tab-flag: the browser said so; call-site: by its title
    if from_mic:
        return (mic_tab, url_of(mic_tab), "you", mic_how) if mic_tab else ("", "", "you", "app-only")
    # Which tab played, judged at the middle of the line, from the marks' time ranges.
    playing = playing_at(samples, (t + end) / 2 if end else t + 1)
    if len(playing) == 1:
        tab = playing[0]
        return tab, url_of(tab), "them" if same_tab(tab, mic_tab) else "audio", "tab-flag"
    if len(playing) > 1:
        return " | ".join(playing), "", "unknown", "ambiguous"
    guess = last_known(samples, starts, (t + end) / 2 if end else t + 1)
    if guess:
        tab, url, how = guess
        return tab, url, "them" if same_tab(tab, mic_tab) else "audio", how
    # Sound but no readable tab marked: it's from a window Accessibility couldn't read (another
    # desktop). Exactly one such window: that one (if it's the call, them).
    hidden = s.get("unreadable_windows") or ([s["only_window"]] if s.get("only_window") else [])
    if len(hidden) == 1 and s.get("sound", True):
        who = "them" if same_tab(hidden[0], mic_tab) else ("unknown" if session_kind == "call" else "audio")
        return hidden[0], "", who, "window-guess"
    # A browser playing sound we can't place: in a call session it may be the call or something else.
    return "", "", "unknown" if session_kind == "call" else "audio", "app-only"


class AudioEvents:
    """Logs audio_start / audio_end for each finished session, once."""

    def __init__(self, db, log):
        self.db, self.log = db, log
        self.done = None      # sessions with audio_end logged, loaded on first use
        self.started = None   # sessions with audio_start logged
        self.seen = {}        # session id -> {(seconds from its start, text)} of lines logged
        self.kinds = {}       # session id -> kind it was logged with
        self.kind_cache = {}  # session id -> ((lines, finished), kind, reason)

    def _seen(self, sid, start):
        if sid not in self.seen:
            self.seen[sid] = {(round(ts - start, 1), text) for ts, text in self.db.execute(
                "select ts, detail from events where kind='speech' and trigger=?", (sid,))}
        return self.seen[sid]

    def sync(self):
        """Log new lines of every session, and sessions that finished. -> [(kind, app, url)]"""
        if not AUDIO_DIR.exists():
            return []
        if self.done is None:   # session ids already logged (older rows kept it in url as audio/<id>)
            self.done = {(trigger or url or "").removeprefix("audio/") for trigger, url in self.db.execute(
                "select trigger, url from events where kind='audio_end'")}
            self.started = {t for (t,) in self.db.execute("select trigger from events where kind='audio_start'")}
        logged = []
        sessions = []   # (folder, meta) of every session, for echoes across apps
        for meta_path in sorted(AUDIO_DIR.glob("*/meta.json")):
            m = read_meta(meta_path)
            if m and m.get("started_ts"):
                sessions.append((meta_path.parent, m))
        now = time.time()
        for folder, m in sessions:
            sid = folder.name
            if sid in self.done or m.get("app") in IGNORED_APPS:
                continue
            app, start = m.get("app", ""), m["started_ts"]
            finished = bool(m.get("ended_ts") and m.get("transcript"))
            lines = session_lines(m, folder)
            if not lines and not finished:
                continue   # nothing to log yet
            lines = [dict(l, who="you" if l["who"] == "you" else "other") for l in lines]
            # what kind of audio it was, from what happened (provisional until it has finished)
            if self.kind_cache.get(sid, (None,))[0] != (len(lines), finished):   # again only when new lines came in
                self.kind_cache[sid] = ((len(lines), finished), *audio_kind.classify(
                    self.db, sid, app, [{"ts": start + l["start"], "who": l["who"], "text": l["text"]} for l in lines]))
            _, kind, why = self.kind_cache[sid]
            folder_rel = f"audio/{sid}"
            if sid not in self.started:
                self.log(self.db, "audio_start", app, "", "", ts=start, trigger=sid,
                         detail=json.dumps({"folder": folder_rel, "kind": kind, "kind_reason": why, "bundle": m.get("bundle", ""),
                                            "devices": m.get("kind", "")}))
                self.started.add(sid)
                self.kinds[sid] = kind
            elif self.kinds.get(sid) not in (None, kind):
                audio_kind.apply(self.db, sid, kind, why)   # settled differently: fix it and who said what
            self.kinds[sid] = kind
            seen, samples = self._seen(sid, start), None
            for l in lines:
                key = (round(l["start"], 1), l["text"])
                if key in seen:
                    continue
                a, b = start + l["start"], start + l.get("end", l["start"])
                if l["who"] == "you":
                    # echo check: wait until every app playing then has its text past this line
                    around = [(f, o) for f, o in sessions
                              if o["started_ts"] < b + ECHO_WINDOW_S and o.get("ended_ts", now) > a - ECHO_WINDOW_S]
                    if any(played_until(o, f) < b + ECHO_WINDOW_S for f, o in around):
                        continue   # not yet: try again on the next sync
                    if is_echo(a, b, l["text"], [p for f, o in around for p in played_lines(o, f)]):
                        seen.add(key)
                        continue
                if samples is None:
                    samples = context_samples(self.db, sid)
                    starts = sound_starts(self.db, app, samples, start)
                title, url, who, how = attribute(a, l["who"] == "you", kind, samples, end=b, starts=starts)
                title = capture_title(self.db, app, title, a)
                self.log(self.db, "speech", app, title, url, ts=a, target=who, how=how, trigger=sid, detail=l["text"])
                seen.add(key)
            if not finished:
                continue
            # The session is over and all its text is in: log its end (once every "you" line is decided).
            mine = {(round(l["start"], 1), l["text"]) for l in lines}
            if not mine <= seen:
                continue
            hows = dict(self.db.execute("select how, count(*) from events where kind='speech' and trigger=? "
                                        "group by how", (sid,)).fetchall())
            stored = self.db.execute("select detail from events where kind='audio_start' and trigger=?", (sid,)).fetchone()
            if stored and json.loads(stored[0] or "{}").get("kind") != kind:
                audio_kind.apply(self.db, sid, kind, why)
            self.log(self.db, "audio_end", app, "", "", ts=m["ended_ts"], trigger=sid, detail=json.dumps({
                "folder": folder_rel, "kind": kind, "kind_reason": why, "devices": m.get("kind", ""), "seconds": round(m.get("seconds", 0)), "lines": sum(hows.values()),
                "how": hows, "echo_lines_dropped": len(mine) - sum(hows.values()), "context_samples": len(samples or []),
                "transcript": m["transcript"], "mic": m.get("mic", []), "out": m.get("out", []),
                "errors": m.get("errors", []) + ([m["transcribe_error"]] if m.get("transcribe_error") else []),
            }))
            self.done.add(sid)
            self.seen.pop(sid, None)
            self.kinds.pop(sid, None)
            self.kind_cache.pop(sid, None)
            logged.append((kind, app, folder_rel))
        return logged


if __name__ == "__main__":
    metas = sorted(AUDIO_DIR.glob("*/meta.json")) if AUDIO_DIR.exists() else []
    if not metas:
        print(f"no audio yet ({AUDIO_DIR})")
    for meta_path in metas:
        m = read_meta(meta_path)
        if not m:
            continue
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(m.get("started_ts", 0)))
        length = f"{m['seconds'] / 60:.0f} min" if m.get("seconds") else "in progress"
        text = {"done": f"{m.get('spoken_lines', 0)} lines of text, audio deleted",
                "failed": "text failed, audio kept", "unavailable": "no text (needs macOS 26), audio kept",
                None: "turning into text…" if m.get("ended_ts") else "recording…"}.get(m.get("transcript"))
        print(f"{when}  {m.get('kind', ''):10} {m.get('app', '?'):20} {length:8} {text}")
        t = read_meta(meta_path.parent / "transcript.json") or {}
        for line in t.get("lines", [])[:20]:
            print(f"    {line['start']:6.1f}s {line['who']:5} {line['text']}")
