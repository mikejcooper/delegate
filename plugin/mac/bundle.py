"""Turn stored captures into the text an LLM gets.

capture_payloads(rows)   the simple version: per capture, each window's full layout
                         text the first time, then its changed lines (for comparison)
compress_bundle(rows)    the compact version actually sent: one bundle for a run of
                         captures, built for finding workflows:

  1. Lines are remembered across the whole bundle: a line goes out once, the first time.
  2. Lines are compared loosely (case, spacing, digits, small misreads), sent exactly.
  3. Layout padding is squeezed: runs of spaces become " │ ", so columns still read.
  4. Lines that keep changing by themselves (spinners, clocks) are dropped.
  5. Focus on the window acted in; other windows get a title (and a few lines the
     first time they appear).
  6. Runs are merged: scrolls in a row, typing then Enter.
  7. Scrolls send at most a few new lines; repeated window details say "same window".

Window text comes from the capture's merged screen (screen_items: accessibility wording where it was on
screen, OCR for the rest) when it has one, else from the older OCR-only layout.
"""

import difflib
import json
import re
from datetime import datetime

SEP = " │ "
FIRST_VIEW_MAX = 60     # lines sent the first time you act in a window
BACKGROUND_MAX = 8      # lines sent the first time a background window appears
STEP_NEW_MAX = 30       # new lines per step
SCROLL_NEW_MAX = 10     # new lines per scroll step
REMOVED_MAX = 6         # disappeared lines per step (e.g. an archived row)
FUZZY = 0.86            # how alike two lines must be to count as the same
USE_SCREEN_ITEMS = True  # build window text from screen_items when a capture has them
COLUMN_GAP = 14         # points between two pieces on a row that make them separate columns


def _row_text(pieces):
    """Pieces [(x, y, w, h, text)] of one window -> its text, top to bottom, one line per row."""
    # the same text twice in about the same place (a heading and its label): keep one
    seen, uniq = [], []
    for p in sorted(pieces, key=lambda p: (p[1], p[0])):
        key = re.sub(r"\s+", " ", p[4]).strip()
        if not key or any(k == key and abs(q[0] - p[0]) < 8 and abs(q[1] - p[1]) < 8 for k, q in seen):
            continue
        seen.append((key, p))
        uniq.append((p[0], p[1], p[2], p[3], key))
    # drop containers: a piece whose box holds other pieces whose text it repeats (a list, a row, a link
    # made of its labels). The pieces inside say the same, placed where they really are.
    def holds(c, q):
        return (q is not c and len(c[4]) > len(q[4]) and q[4] in c[4] and c[0] - 2 <= q[0]
                and q[0] + q[2] <= c[0] + c[2] + 2 and c[1] - 2 <= q[1] and q[1] + q[3] <= c[1] + c[3] + 2)
    keep = [c for c in uniq if not any(holds(c, q) for q in uniq)]
    rows = []
    for p in sorted(keep, key=lambda p: p[1] + p[3] / 2):
        cy = p[1] + p[3] / 2
        if rows and abs(cy - rows[-1]["cy"]) <= max(4, 0.5 * min(p[3], rows[-1]["h"])):
            rows[-1]["ps"].append(p)
        else:
            rows.append({"cy": cy, "h": p[3], "ps": [p]})
    lines = []
    for r in rows:
        ps, texts = [], set()
        for p in sorted(r["ps"], key=lambda p: p[0]):    # the same text twice on one row: once
            if p[4] not in texts:
                texts.add(p[4])
                ps.append(p)
        line, end = "", None
        for p in ps:
            if end is not None:
                line += "   " if p[0] - end > COLUMN_GAP else " "
            line += p[4].replace("\n", " ")
            end = p[0] + p[2]
        lines.append(line)
    return "\n".join(lines)


def screen_windows_text(row):
    """[{"app", "title", "text"}] from a capture's screen_items (stored pieces with a size), or None."""
    if not USE_SCREEN_ITEMS:
        return None
    try:
        blob = row["screen_items"]
    except (IndexError, KeyError):
        return None
    if blob is None:
        return None
    import screen_read
    sc = screen_read.remerge(screen_read.unpack(blob))   # tags under the current rule, also for older captures
    import screen_read
    out = []
    for i, w in enumerate(sc["windows"]):
        mine = [it for it in sc["items"] if it[1] == i and it[4] >= 1 and it[5] >= 1]
        if w["app"] in screen_read.TERMINALS:
            # one history line per screen row: the one most like what OCR read there, else OCR's own reading
            ax_at = {}
            for it in mine:
                if it[0] == "ax":
                    ax_at.setdefault(tuple(it[2:6]), []).append(it[6])
            ps, used = [], set()
            # rows with an exact history line first; then OCR fragments only on rows that have none
            for it in sorted(mine, key=lambda it: tuple(it[2:6]) not in ax_at):
                if it[0] in ("ocr_only", "ocr_dup"):
                    if tuple(it[2:6]) not in ax_at and any(abs((q[1] + q[3] / 2) - (it[3] + it[5] / 2)) < it[5] / 2 for q in ps):
                        continue
                    cands = ax_at.get(tuple(it[2:6]), [])
                    best = max(cands, key=lambda t: difflib.SequenceMatcher(None, t, it[6]).ratio(), default=it[6])
                    if best in used:          # OCR split one row in two: the history line is already placed
                        continue
                    used.add(best)
                    ps.append((it[2], it[3], it[4], it[5], best))
        else:
            ps = [(x, y, ww, hh, t) for src, wi, x, y, ww, hh, t, _ in mine if src in ("ax", "ocr_only")]
        out.append({"app": w["app"], "title": w["title"], "text": _row_text(ps)})
    return out


def row_windows(row):
    """A capture's windows with their text: the merged screen when recorded, else the OCR layout."""
    wins = screen_windows_text(row)
    if wins is not None:
        return wins
    return json.loads(row["layout"]) if row["layout"] else []


# Claude's own banner while it drives the computer (computer use): "• Claude is using your computer", over the window
# being used. A Claude chat quoting the words is not it: Claude's own windows are never read for it.
CLAUDE_DRIVING = re.compile(r"[•●◉·]\s*claude is using your computer\b", re.I)   # its dot, then the words (OCR may run
# the banner into a line of the window under it)


def claude_driving(row, windows=None):
    """Whether this capture was taken while Claude had the screen: its banner is on screen."""
    if (row["app"] or "") == "Claude":
        return False
    for w in windows if windows is not None else row_windows(row):
        if (w.get("app") or "") == "Claude":
            continue
        if CLAUDE_DRIVING.search(w.get("text") or ""):
            return True
    return False


# ---- simple version (for comparison) --------------------------------------------
def window_key(win):
    return f"{win['app']}: {win['title']}" if win["title"] else win["app"]


def diff_lines(old, new):
    a, b = old.splitlines(), new.splitlines()
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("replace", "delete"):
            out += [f"- {l.strip()}" for l in a[i1:i2] if l.strip()]
        if tag in ("replace", "insert"):
            out += [f"+ {l.strip()}" for l in b[j1:j2] if l.strip()]
    return out


def header(row):
    when = datetime.fromtimestamp(row["ts"]).strftime("%H:%M:%S")
    h = f"#{row['id']} {when} {row['trigger'] or row['kind']}"
    if row["target"]:
        h += f" on {row['target']}"
    h += f" | {row['app']}"
    if row["title"]:
        h += f": {row['title']}"
    if row["url"]:
        h += f" | {row['url']}"
    return h


def capture_payloads(rows):
    """[(row, text, {"windows": [...]})]: the simple, uncompressed version."""
    seen, out = {}, []
    for row in rows:
        if not row["layout"]:
            out.append((row, header(row) + "\n(no visible change)", {"windows": []}))
            continue
        parts, windows = [header(row)], []
        for win in json.loads(row["layout"]):
            key, text = window_key(win), win["text"]
            if not text:
                parts.append(f"[{key}]  (not recorded)")
                windows.append({"key": key, "mode": "hidden", "full": ""})
                continue
            before = seen.get(key)
            if before is None:
                mode, body = "full", text
            elif before == text:
                mode, body = "unchanged", ""
            else:
                changes = diff_lines(before, text)
                mode, body = ("changed", "\n".join(changes)) if len("\n".join(changes)) < len(text) else ("full", text)
            seen[key] = text
            parts.append(f"[{key}]  {mode}" + (f"\n{body}" if body else ""))
            windows.append({"key": key, "mode": mode, "full": text})
        out.append((row, "\n".join(parts), {"windows": windows}))
    return out


# ---- compact version ----------------------------------------------------------------
def squeeze(line):
    return re.sub(r" {3,}", SEP, line.strip())


def line_key(line):
    """Loose identity of a line: lower case, digits as #, letters and # only."""
    return re.sub(r"[^a-z#]", "", re.sub(r"\d", "#", line.lower()))


def trigger_kind(trigger):
    t = trigger or ""
    if t.startswith("scroll"):
        return "scroll"
    if t.startswith("typed") and "enter" not in t and "cmd" not in t:
        return "typing"
    return "other"


class Bundle:
    def __init__(self):
        self.sent = set()          # line keys already sent (or on screen) in this bundle
        self.prev = {}             # window -> [(key, line)] in its last snapshot
        self.acted = set()         # windows acted in so far
        self.shown = set()         # windows whose title has been mentioned
        self.new_rows = {}         # window -> [(top-index set, bottom-index set)] of recently new lines

    def seen_before(self, key, window):
        if key in self.sent:
            return True
        candidates = [k for k, _ in self.prev.get(window, [])]
        return bool(candidates and difflib.get_close_matches(key, candidates, n=1, cutoff=FUZZY))

    def window_lines(self, window, text):
        lines = [squeeze(l) for l in text.splitlines() if l.strip()]
        return [(line_key(l), l) for l in lines if len(line_key(l)) >= 3]

    def changes(self, window, text, is_scroll):
        """(new lines, removed lines) for the window acted in."""
        lines = self.window_lines(window, text)
        n = len(lines)
        new, idx_top, idx_bottom = [], set(), set()
        history = self.new_rows.get(window, [])
        vol_top = set.intersection(*[h[0] for h in history[-2:]]) if len(history) >= 2 else set()
        vol_bottom = set.intersection(*[h[1] for h in history[-2:]]) if len(history) >= 2 else set()
        for i, (k, l) in enumerate(lines):
            if self.seen_before(k, window):
                continue
            idx_top.add(i)
            idx_bottom.add(n - 1 - i)
            if i in vol_top or (n - 1 - i) in vol_bottom:
                continue  # this row has changed by itself in each recent snapshot: a spinner/clock
            new.append(l)
        self.new_rows[window] = (history + [(idx_top, idx_bottom)])[-3:]

        removed = []
        if not is_scroll and window in self.prev:
            now_keys = [k for k, _ in lines]
            for k, l in self.prev[window]:
                if k not in now_keys and not difflib.get_close_matches(k, now_keys, n=1, cutoff=FUZZY):
                    removed.append(l)
        self.prev[window] = lines
        self.sent.update(k for k, _ in lines)
        return new, removed

    def background(self, window, text):
        """First appearance of a background window: a few of its lines."""
        lines = self.window_lines(window, text)
        fresh = [l for k, l in lines if k not in self.sent][:BACKGROUND_MAX]
        self.sent.update(k for k, _ in lines)
        self.prev[window] = lines
        return fresh


def acted_window(row, windows):
    for w in windows:
        if w["app"] == row["app"] and w["title"] == (row["title"] or ""):
            return w
    for w in windows:
        if w["app"] == row["app"]:
            return w
    return windows[0] if windows else None


IDLE_GAP_S = 300       # speech this long after a step, with no capture since, was heard away from the screen
SPEECH_MAX = 600       # characters of speech per source per step (a long video or call is summarised from its start)
SPEECH_WHO = {"you": "you said", "them": "they said (call)", "audio": "played", "unknown": "heard"}


def speech_lines(speech, last_src=None):
    """Speech during one step -> (bundle lines, its last source): one line per run from the same source
    and speaker; a source already named just before is "same source"."""
    runs = []
    for sp in speech:
        src = re.sub(r"\s*[\U0001F507-\U0001F50A]", "", sp["title"] or "") or sp["app"]
        # audio that isn't part of the screen work (audio_pairing.py: alongside, or not yet decided):
        # only that it was playing, never its words; it's recorded on its own (audio steps)
        apart = sp.get("pair") in ("alongside", "maybe")
        who = "apart" if apart else sp["who"]
        if runs and runs[-1]["src"] == src and runs[-1]["who"] == who:
            runs[-1]["text"].append(sp["text"]); runs[-1]["end"] = sp["ts"]; runs[-1]["n"] += 1
        else:
            runs.append({"src": src, "app": sp["app"], "who": who, "ts": sp["ts"], "end": sp["ts"], "text": [sp["text"]], "n": 1})
    out = []
    for r in runs:
        if r["who"] == "apart":
            t0, t1 = (datetime.fromtimestamp(x).strftime("%H:%M:%S") for x in (r["ts"], r["end"]))
            src = r["app"] if r["src"] == r["app"] else f"{r['app']}: {r['src']}"
            out.append(f"  ♪ also playing {t0}–{t1[3:]}, not part of this step [{src}]")
            continue
        text = " ".join(r["text"])
        if len(text) > SPEECH_MAX:
            text = text[:SPEECH_MAX].rsplit(" ", 1)[0] + f" … (+{len(text) - SPEECH_MAX} chars)"
        t0, t1 = (datetime.fromtimestamp(x).strftime("%H:%M:%S") for x in (r["ts"], r["end"]))
        when = t0 if t0 == t1 else f"{t0}–{t1[3:]}"
        src = r["app"] if r["src"] == r["app"] else f"{r['app']}: {r['src']}"
        shown = "same source" if src == last_src else src
        last_src = src
        out.append(f"  🎙 {SPEECH_WHO.get(r['who'], 'heard')} {when} [{shown}]: \"{text}\"")
    return out, last_src


def same_step(prev, step):
    """Whether a capture carries on the step before it: scrolls in a row, or typing then more typing / Enter."""
    return prev["window"] == step["window"] and prev["claude"] == step["claude"] and (
        (prev["kind"] == "scroll" and step["kind"] == "scroll")
        or (prev["kind"] == "typing" and step["kind"] in ("typing", "other") and not step["target"]))


def join_trigger(prev, step):
    """The step's trigger once this capture is part of it."""
    if prev["kind"] == "scroll":
        prev["scrolls"] += 1
        prev["trigger"] = f"scroll ×{prev['scrolls']}"
    else:
        keys = sum(int(n) for n in re.findall(r"typed (\d+) keys", prev["trigger"] + " " + step["trigger"]))
        tail = "; enter" if "enter" in step["trigger"] else ""
        prev["trigger"] = f"typed {keys} keys{tail}"
        prev["kind"] = "typing" if not tail else "other"


def _window_and_driver(row):
    """(the window acted in, whether Claude was driving) without building the windows' text, the slow part. Only a
    screen with every word of Claude's banner in one window needs its text: the words are never split between pieces."""
    try:
        blob = row["screen_items"] if USE_SCREEN_ITEMS else None
    except (IndexError, KeyError):
        blob = None
    if blob is None:
        windows = row_windows(row)
        return acted_window(row, windows), claude_driving(row, windows)
    import screen_read
    sc = screen_read.unpack(blob)
    words = {}
    for it in sc["items"]:
        t = it[6].lower()
        for w in ("claude", "using", "your", "computer"):
            if w in t:
                words.setdefault(it[1], set()).add(w)
    return acted_window(row, sc["windows"]), any(len(v) == 4 for v in words.values()) and claude_driving(row)


def joined_steps(rows):
    """Which captures compress_bundle joins into one step, by the same rule, without the text:
    [{"ids", "trigger"}] in order."""
    steps = []
    for row in rows:
        win, claude = _window_and_driver(row)
        kind = trigger_kind(row["trigger"])
        step = dict(ids=[row["id"]], trigger=row["trigger"] or row["kind"], target=row["target"] or "", kind=kind,
                    window=window_key(win) if win else row["app"], scrolls=1 if kind == "scroll" else 0, claude=claude,
                    own=row["trigger"] or "")
        if steps and same_step(steps[-1], step):
            steps[-1]["ids"].append(row["id"])
            join_trigger(steps[-1], step)
        else:
            steps.append(step)
    return [{"ids": s["ids"], "trigger": s["trigger"] if len(s["ids"]) > 1 else s["own"]} for s in steps]


def compress_bundle(rows, speech=None):
    """-> (bundle text, {capture id: its step text or "merged into the step above"}).
    speech: spoken lines during these captures, [{"ts", "who", "app", "title", "text"}] (audio.py's
    speech events), each shown under the step it was said in."""
    b = Bundle()
    steps = []  # dicts: ids, ts, trigger, target, window, where, new, removed, also
    for row in rows:
        windows = row_windows(row)
        win = acted_window(row, windows)
        wkey = window_key(win) if win else row["app"]
        is_scroll = trigger_kind(row["trigger"]) == "scroll"
        new, removed, also = [], [], []
        if win and win["text"]:
            first = wkey not in b.acted
            new, removed = b.changes(wkey, win["text"], is_scroll)
            b.acted.add(wkey)
            limit = FIRST_VIEW_MAX if first else (SCROLL_NEW_MAX if is_scroll else STEP_NEW_MAX)
            new = new[:limit] + ([f"… +{len(new) - limit} more lines"] if len(new) > limit else [])
            removed = removed[:REMOVED_MAX] + ([f"… +{len(removed) - REMOVED_MAX} more"] if len(removed) > REMOVED_MAX else [])
        for w in windows:
            k = window_key(w)
            if w is win or k in b.shown or k in b.acted:
                continue
            b.shown.add(k)
            lines = b.background(k, w["text"]) if w["text"] else []
            also.append((k, lines))
        where = f"{row['app']}" + (f": {row['title']}" if row["title"] else "") + (f" · {row['url']}" if row["url"] else "")
        step = dict(ids=[row["id"]], ts=row["ts"], end=row["ts"], trigger=row["trigger"] or row["kind"],
                    target=row["target"] or "", window=wkey, where=where, new=new, removed=removed, also=also,
                    kind=trigger_kind(row["trigger"]), scrolls=1 if is_scroll else 0, claude=claude_driving(row, windows))

        prev = steps[-1] if steps else None
        if prev and same_step(prev, step):
            # merge: scrolls in a row, or typing followed by more typing / Enter
            prev["ids"] += step["ids"]
            prev["end"] = step["ts"]
            prev["new"] = [l for l in prev["new"] if not l.startswith("… +")] + step["new"]
            cap = SCROLL_NEW_MAX * 2 if prev["kind"] == "scroll" else STEP_NEW_MAX
            if len(prev["new"]) > cap:
                prev["new"] = prev["new"][:cap] + [f"… +{len(prev['new']) - cap} more lines"]
            prev["removed"] += step["removed"]
            prev["also"] += step["also"]
            join_trigger(prev, step)
            continue
        steps.append(step)

    out, per_capture, last_where = [], {}, None
    speech, last_src = sorted((x for x in speech or [] if x.get("pair") != "only"), key=lambda x: x["ts"]), None
    # (heard with nothing on screen: those become listening steps of their own, from the audio steps)

    def nothing_on_screen(heard_lines):
        """Speech while nothing was captured (away from the keyboard, or just watching / listening): an
        entry of its own at its own time, not part of the step before or after it."""
        nonlocal last_src
        lines, last_src = speech_lines(heard_lines, last_src)
        t0, t1 = (datetime.fromtimestamp(x["ts"]).strftime("%H:%M:%S") for x in (heard_lines[0], heard_lines[-1]))
        out.append(f"(no screen activity) {t0}–{t1[3:]} — only sound was recorded\n" + "\n".join(lines))

    for n, s in enumerate(steps):
        if n == 0:   # speech before the first step
            early = [x for x in speech if x["ts"] < s["ts"] - IDLE_GAP_S]
            if early:
                nothing_on_screen(early)
                speech = speech[len(early):]
        t0 = datetime.fromtimestamp(s["ts"]).strftime("%H:%M:%S")
        t1 = datetime.fromtimestamp(s["end"]).strftime("%H:%M:%S")
        when = t0 if t0 == t1 else f"{t0}–{t1[3:]}"
        what = s["trigger"] + (f" on {s['target']}" if s["target"] else "")
        where = "same window" if s["where"] == last_where else s["where"]
        last_where = s["where"]
        ids = f"#{s['ids'][0]}" + (f"-{s['ids'][-1]}" if len(s["ids"]) > 1 else "")
        lines = [f"{ids} {when} {what} — {where}" + (" [Claude driving]" if s["claude"] else "")]
        lines += [f"  + {l}" for l in s["new"]]
        lines += [f"  - {l}" for l in s["removed"]]
        for k, extra in s["also"]:
            lines.append(f"  also visible: {k}")
            lines += [f"    {l}" for l in extra]
        # speech from this step until the next one; what comes over IDLE_GAP_S after it, with no capture
        # in between, is an entry of its own (see nothing_on_screen)
        until = steps[n + 1]["ts"] if n + 1 < len(steps) else float("inf")
        mine = [x for x in speech if x["ts"] < until]
        speech = speech[len(mine):]
        here = [x for x in mine if x["ts"] <= s["end"] + IDLE_GAP_S]
        heard, last_src = speech_lines(here, last_src)
        lines += heard
        text = "\n".join(lines)
        out.append(text)
        if len(here) < len(mine):
            nothing_on_screen(mine[len(here):])
        per_capture[s["ids"][0]] = text
        for i in s["ids"][1:]:
            per_capture[i] = f"(merged into the step above: {s['trigger']})"
    return "\n".join(out), per_capture
