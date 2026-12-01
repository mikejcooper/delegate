"""What kind of audio a session was, from what happened in it, not just which devices it used.

The app (macos/AudioRecorder.swift) only knows that an app used the mic and/or played sound, so a
dictation tool that plays a chime looked like a call. Here the kind comes from the text, the app and
the screen:

    call       speech on both sides taking turns (2+ lines each within 10 min), or a call app / site
               (Teams, Zoom, Meet…) with speech from the other side (a call you only listened to)
    dictation  only your speech, and what you said shows up on screen right after (or a dictation app)
    recording  only your speech, not typed out (recording a Loom, a voice memo), or a recorder app
    playback   speech from the app only (a video, a podcast, a Loom you watch)
    sound      no speech at all (chimes, music)

-> (kind, reason). While a session is still going the kind is provisional (audio.py settles it at the end).

    python audio_kind.py                 show the kind of every logged session, old vs new (reads only)
    python audio_kind.py --reclassify    store the new kinds and fix who said what (them / audio)
"""
import json
import re
import sys

from titles import looks_like_call

CALL_APPS = {"Microsoft Teams", "Microsoft Teams (work or school)", "zoom.us", "Zoom", "FaceTime", "Webex",
             "Cisco Webex Meetings", "Slack", "Discord", "Skype", "Around", "Whereby", "Tuple", "Pop", "Gather",
             "fakecall"}
DICTATION_APPS = {"Vowen", "Wispr Flow", "Superwhisper", "MacWhisper", "Aqua Voice", "Whisper Transcription",
                  "VoiceInk", "Dictation", "DictationIM"}
RECORDER_APPS = {"Loom", "QuickTime Player", "Voice Memos", "Screen Studio", "CleanShot X", "OBS", "Rewind",
                 "audio-recorder"}
TURNS_S = 600          # both sides speaking within this window = a conversation
REPLY_S = 120          # ...or one line each this close: a short exchange
TYPED_S = 30           # your words on screen this soon after saying them = dictation
WORD_RE = re.compile(r"[a-z0-9']{3,}")
COMMON = set("""the and you that this with have for not are but what can was all your just like they its
it's i'm don't yes yeah okay one get got will would there their them then than been from out now how
let's let see some more about into very really also our we're you're""".split())


def _words(text):
    return {w for w in WORD_RE.findall((text or "").lower()) if w not in COMMON}


def turn_taking(lines):
    """A conversation: 2+ lines from you and 2+ from the other side within TURNS_S, or (a short one) a line
    each within REPLY_S."""
    you = [l["ts"] for l in lines if l["who"] == "you"]
    other = [l["ts"] for l in lines if l["who"] != "you"]
    for t in you:
        if sum(1 for x in you if abs(x - t) <= TURNS_S) >= 2 and sum(1 for x in other if abs(x - t) <= TURNS_S) >= 2:
            return True
        if any(abs(x - t) <= REPLY_S for x in other):
            return True
    return False


def typed_share(con, you_lines, sample=20):
    """Of your lines (up to `sample`), the share whose words show up on screen within TYPED_S after:
    text near the cursor, or the front window's text."""
    import sqlite3
    from bundle import acted_window, row_windows
    from describe import DB_PATH
    con = sqlite3.connect(DB_PATH, timeout=30)   # its own: rows by column name
    con.row_factory = sqlite3.Row
    checked = typed = 0
    for l in you_lines[:sample]:
        words = _words(l["text"])
        if len(words) < 2:
            continue
        checked += 1
        seen = set()
        for r in con.execute("select * from events where kind='capture' and ts >= ? and ts <= ? order by ts",
                             (l["ts"], l["ts"] + TYPED_S)):
            try:
                w = acted_window(r, row_windows(r)) or {}
            except Exception:
                w = {}
            seen |= _words((r["near_text"] or "") + " " + (w.get("text") or ""))
        if len(words & seen) >= max(2, 0.6 * len(words)):
            typed += 1
    return (typed / checked if checked else 0.0), checked


def call_titles(con, sid):
    """Window / tab titles seen for a session: its spoken lines' sources and its audio_context samples."""
    out = {t for (t,) in con.execute("select distinct title from events where trigger=? and kind in ('speech', 'audio_context')", (sid,)) if t}
    for (d,) in con.execute("select detail from events where kind='audio_context' and trigger=?", (sid,)):
        try:
            c = json.loads(d or "{}")
        except json.JSONDecodeError:
            continue
        out |= set(c.get("tabs_with_sound") or []) | {c.get("tab_with_mic") or "", c.get("front_tab") or ""}
    return {t for t in out if t}


def classify(con, sid, app, lines):
    """lines: [{"ts", "who" (you / anything else), "text"}] -> (kind, reason)."""
    you = [l for l in lines if l["who"] == "you"]
    other = [l for l in lines if l["who"] != "you"]
    if not lines:
        return "sound", "no speech"
    is_call_app = app in CALL_APPS
    call_site = next((t for t in call_titles(con, sid) if looks_like_call(t)), "") if not is_call_app else ""
    where = app if is_call_app else f'"{call_site[:50]}"' if call_site else ""
    if you and app in DICTATION_APPS:
        return "dictation", f"{app} is a dictation app"
    if you and other:
        if turn_taking(lines):
            return "call", f"both sides spoke, taking turns ({len(you)} line{'s' if len(you) != 1 else ''} from you, {len(other)} from the other side)"
        if where:
            return "call", f"a call ({where}), both sides spoke"
    if other and not you:
        if where:
            return "call", f"a call ({where}) you listened to"
        return "playback", "speech from the app only"
    if you and (not other or len(you) >= 3 * len(other)):
        if app in DICTATION_APPS:
            return "dictation", f"{app} is a dictation app"
        share, n = typed_share(con, you)
        if n and share >= 0.5:
            return "dictation", f"what you said showed up on screen right after ({share:.0%} of {n} lines)"
        if app in RECORDER_APPS:
            return "recording", f"{app} records"
        return "recording", "only your speech, not typed out"
    return "playback", f"mostly speech from the app ({len(other)} lines vs {len(you)} from you)"


def other_who(kind):
    """What the app's (not your mic's) lines are, for a kind: the other side of a call, or audio."""
    return "them" if kind == "call" else "audio"


OF_SESSION = "(trigger=? or (coalesce(trigger, '')='' and url=?))"   # older lines kept the session in url


def session_lines_db(con, sid):
    return [{"ts": ts, "who": "you" if who == "you" else "other", "text": text}
            for ts, who, text in con.execute("select ts, target, detail from events where kind='speech' and " + OF_SESSION
                                             + " order by ts", (sid, f"audio/{sid}"))]


def reclassify(con, write=False, log=print):
    """Every logged session: its kind from what happened. With write, store it (audio_start / audio_end
    detail: kind, kind_reason; audio_steps.kind) and fix the app's lines' who (them in a call, else audio)."""
    con.row_factory = __import__("sqlite3").Row
    changed = 0
    for trig, url, app, detail in con.execute("select trigger, url, app, detail from events where kind='audio_start' order by ts").fetchall():
        sid = trig or (url or "").removeprefix("audio/")   # older rows kept the session id in url
        app = app or ""
        if not sid:
            continue
        old = (json.loads(detail or "{}") or {}).get("kind", "")
        kind, why = classify(con, sid, app, session_lines_db(con, sid))
        flag = "" if kind == old else "  ← changed"
        log(f"{sid[:19]} {app[:18]:18} {old:9} -> {kind:9} {why}{flag}")
        changed += flag != ""
        if write:
            apply(con, sid, kind, why)
    if write:
        con.commit()
    return changed


def apply(con, sid, kind, why):
    """Store a session's kind (audio_start / audio_end detail: kind, kind_reason; audio_steps.kind) and fix
    who said what for the app's lines: them on a call, else audio."""
    if True:
        for ev in ("audio_start", "audio_end"):
            for rid, d in con.execute("select id, detail from events where kind=? and (trigger=? or url=?)",
                                      (ev, sid, f"audio/{sid}")).fetchall():
                dd = json.loads(d or "{}")
                dd.update(kind=kind, kind_reason=why)
                con.execute("update events set detail=? where id=?", (json.dumps(dd), rid))
        # the app's lines: "them" only on a call. (Browser lines keep tab-based answers: audio for a tab
        # that isn't the call, unknown when unsure.)
        if kind == "call":
            con.execute("update events set target='them' where kind='speech' and " + OF_SESSION + " and target='audio' "
                        "and coalesce(how, '') in ('app-window', 'app-only', '', 'sim')", (sid, f"audio/{sid}"))
        else:
            con.execute("update events set target='audio' where kind='speech' and " + OF_SESSION
                        + " and target in ('them', 'unknown')", (sid, f"audio/{sid}"))
        try:
            con.execute("update audio_steps set kind=? where session=?", (kind, sid))
        except Exception:
            pass
    con.commit()


if __name__ == "__main__":
    import sqlite3
    from describe import DB_PATH
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    n = reclassify(con, write="--reclassify" in sys.argv)
    print(f"{n} session(s) {'changed' if '--reclassify' in sys.argv else 'would change'}")
