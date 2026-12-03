"""Window and tab titles: one place for the noise browsers add, and for the status words their tab
bars show (playing audio, using the microphone).

  norm_title(t)   stable title for grouping events into blocks: no 🔊, unread counters, tab
                  status notes ("- Memory usage - 245 MB"), browser / profile suffixes
  tab_status(t)   (plays_sound, uses_mic) from a tab's accessible name / help text
  same_title(a,b) the same page, allowing for "…": Chrome shortens long window titles in the
                  middle ("Buying an $8M Restoration …ith $0 Down"), while tab names are in full

Chromium browsers (Chrome, Edge, Brave, Arc…) add the status to each tab's name, the same text as
the tab's tooltip, e.g. "Planning - YouTube – Audio playing" (en dash), "Meet – Microphone recording". Safari shows a
speaker button inside the tab instead; its label is passed in too.
"""
import re

SOUND_RE = re.compile(r"\b(audio playing|playing audio|this tab is playing audio|mute tab|mute this tab)\b", re.I)
MUTED_RE = re.compile(r"\b(audio muted|unmute tab|unmute this tab)\b", re.I)
MIC_RE = re.compile(r"\b(microphone recording|camera and microphone recording|media recording|"
                    r"using your (camera or )?microphone|using your microphone|recording audio)\b", re.I)

# " - <status>" notes Chromium appends to tab names (tooltips)
_STATUS = (r"audio playing|playing audio|audio muted|microphone recording|camera recording|"
           r"camera and microphone recording|media recording|recording|sharing (your )?screen|"
           r"sharing (this )?tab|pinned|network error|crashed|"
           r"(high )?memory usage - [\d.,]+\s*[kmg]b|inactive tab - [\d.,]+\s*[kmg]b freed up")
_STATUS_RE = re.compile(rf"\s+[-–—]\s+({_STATUS})\b.*?(?=\s+[-–—]\s+|$)", re.I)
_BROWSER_SUFFIX_RE = re.compile(r"\s+[-–—]\s+(Google Chrome( Canary)?|Chromium|Microsoft Edge|Brave Browser|Arc|"
                                r"Safari|Firefox|Mozilla Firefox)(\s+[-–—]\s+.*)?$")
_COUNTER_RE = re.compile(r"^\(\d+\)\s+")              # "(31) YouTube"
_MARKS_RE = re.compile(r"[\U0001F507-\U0001F50A]")     # 🔇🔈🔉🔊


# Tabs that are calls, by title: used when the browser doesn't mark which tab has the microphone
# (Chrome doesn't put it in the tab's name).
CALL_SITE_RE = re.compile(r"^meet\s*[–-]\s|google meet|microsoft teams|teams meeting|zoom meeting|zoom workplace|"
                          r"zoom\.us|cisco webex|webex meeting|whereby|jitsi meet|huddle\b.*\| slack|slack huddle|"
                          r"discord \| |bluejeans|gotomeeting|ringcentral video", re.I)


def looks_like_call(title):
    return bool(CALL_SITE_RE.search(title or ""))


def tab_status(text):
    """(plays_sound, uses_mic) from a tab's name plus any label inside it."""
    text = text or ""
    sound = bool(SOUND_RE.search(text) or "🔊" in text) and not MUTED_RE.search(text)
    return sound, bool(MIC_RE.search(text))


def strip_status(title):
    """Title without the browser's status notes, for display ("(31) X - YouTube")."""
    t = _MARKS_RE.sub("", title or "")
    while True:
        new = _STATUS_RE.sub("", t)
        if new == t:
            break
        t = new
    return _BROWSER_SUFFIX_RE.sub("", t).strip()


def same_title(a, b):
    """Same page? Compares norm_title()s; a "…" in either stands for the part Chrome cut out."""
    a, b = norm_title(a), norm_title(b)
    if not a or not b:
        return False
    if a == b:
        return True
    if "…" in a and "…" in b:   # both shortened, at different points: their known starts and ends must agree
        (ha, _, ta), (hb, _, tb) = (x.partition("…") for x in (a, b))
        ha, ta, hb, tb = ha.rstrip(), ta.lstrip(), hb.rstrip(), tb.lstrip()
        return (min(len(ha), len(hb)) >= 8 and min(len(ta), len(tb)) >= 4
                and (ha.startswith(hb) or hb.startswith(ha)) and (ta.endswith(tb) or tb.endswith(ta)))
    for short, full in ((a, b), (b, a)):
        if "…" in short:
            head, _, tail = short.partition("…")
            head, tail = head.rstrip(), tail.lstrip()
            if (len(head) + len(tail) >= 12 and full.startswith(head) and full.endswith(tail)
                    and len(full) >= len(head) + len(tail)):
                return True
    return False


def norm_title(title):
    """Stable title for grouping: status notes, counters, sound marks and browser names removed."""
    return _COUNTER_RE.sub("", strip_status(title)).strip()
