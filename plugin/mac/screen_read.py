"""What was on screen at one capture, read two ways and merged, with positions.

OCR (Apple Vision) reads the screenshot: it decides what is actually showing.
Accessibility reads each window's own text: exact wording, but it also reports text that
isn't showing (scrolled out of panels, screen-reader labels, icon names).

Merge rule, per window:
  ax        accessibility text with a size that OCR also saw (most of its words) → stored, trusted wording
  ocr_only  OCR text accessibility doesn't have (images, thumbnails)   → stored, marked ocr
  ax_hidden accessibility text OCR didn't see, or with no size        → kept for debugging only
            (Chrome reports off-screen parts of a page with zero width or height)
  ocr_dup   OCR text accessibility already gave                        → kept for debugging only

Stored per capture in events.screen_items as zlib-compressed JSON:
  {"v": 1, "screen": [x, y, w, h], "windows": [{"app", "title", "bounds"}],
   "items": [[src, win, x, y, w, h, text, role], ...], "ax_ms": {app: ms}, "ax_cut": [apps]}
Positions are global screen points; "screen" is the box around all displays. `win` indexes windows (None = outside any window).

  python screen_read.py            read the screen now and print a summary (saves nothing)
"""
import json
import re
import time
import zlib
from difflib import SequenceMatcher

import ApplicationServices as AX
from AppKit import NSWorkspace

AX_BUDGET_S = 1.0          # total accessibility time per capture, front window first
AX_WINDOW_MAX_S = 0.7      # ...and per window
TERMINALS = {"iTerm2", "Terminal", "Warp", "Ghostty", "kitty", "Alacritty", "WezTerm"}
TEXT_ROLES = {"AXStaticText", "AXTextField", "AXTextArea", "AXHeading", "AXCell"}
LEAF_ROLES = {"AXButton", "AXLink", "AXMenuItem", "AXCheckBox", "AXRadioButton", "AXTab"}
CLIP_ROLES = {"AXScrollArea", "AXWebArea", "AXList", "AXTable", "AXOutline", "AXSplitGroup"}
SEEN_SHARE = 0.6           # share of a piece's words the other reader must have seen


def _attr(el, name):
    err, v = AX.AXUIElementCopyAttributeValue(el, name, None)
    return v if err == 0 else None


def _frame(el):
    p, s = _attr(el, "AXPosition"), _attr(el, "AXSize")
    if p is None or s is None:
        return None
    _, pt = AX.AXValueGetValue(p, AX.kAXValueCGPointType, None)
    _, sz = AX.AXValueGetValue(s, AX.kAXValueCGSizeType, None)
    return (pt.x, pt.y, sz.width, sz.height)


def _inter(a, b):
    x, y = max(a[0], b[0]), max(a[1], b[1])
    r, bt = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (x, y, r - x, bt - y) if r > x and bt > y else None


_PIDS = {}


def _app_root(name):
    pid = _PIDS.get(name)
    if pid is None:
        apps = [a for a in NSWorkspace.sharedWorkspace().runningApplications() if a.localizedName() == name]
        if not apps:
            return None
        pid = _PIDS[name] = apps[0].processIdentifier()
    root = AX.AXUIElementCreateApplication(pid)
    AX.AXUIElementSetAttributeValue(root, "AXManualAccessibility", True)   # Chrome/Electron expose web text
    return root


def _window_el(root, title, bounds):
    """The app's window matching `bounds` (several windows per app are common)."""
    wins = list(_attr(root, "AXWindows") or [])
    for w in wins:
        f = _frame(w)
        if f and abs(f[0] - bounds[0]) < 4 and abs(f[1] - bounds[1]) < 4 and abs(f[2] - bounds[2]) < 4:
            return w
    return _attr(root, "AXMainWindow") or _attr(root, "AXFocusedWindow") or (wins[0] if wins else None)


def _walk(win, bounds, deadline):
    """Text pieces inside the window, clipped by scroll areas. -> ([(x, y, w, h, text, role)], cut_short)"""
    out, stack = [], [(win, tuple(bounds))]
    while stack:
        if time.time() > deadline:
            return out, True
        el, clip = stack.pop()
        role = _attr(el, "AXRole") or ""
        if _attr(el, "AXHidden") or _attr(el, "AXSubrole") == "AXSecureTextField":
            continue
        f = _frame(el)
        if f is not None and f[2] > 0 and f[3] > 0:
            vis = _inter(f, clip)
            if vis is None:
                continue
            if role in CLIP_ROLES:
                clip = vis
        kids = _attr(el, "AXChildren") or []
        if role in TEXT_ROLES or (role in LEAF_ROLES and not kids):
            v = _attr(el, "AXValue") if role in TEXT_ROLES else None
            v = v if isinstance(v, str) and v.strip() else (_attr(el, "AXTitle") or _attr(el, "AXDescription"))
            if isinstance(v, str) and v.strip() and f:
                out.append((f[0], f[1], f[2], f[3], v.strip(), role[2:]))
        stack.extend((k, clip) for k in reversed(list(kids)))
    return out, False


def _terminal_lines(win):
    """A terminal hands over its whole history: the text area's string."""
    stack = [win]
    while stack:
        el = stack.pop()
        if _attr(el, "AXRole") == "AXTextArea":
            v = _attr(el, "AXValue") or ""
            return [l.rstrip() for l in v.replace("\x00", " ").splitlines() if l.strip()]
        stack.extend(_attr(el, "AXChildren") or [])
    return []


def _sq(s):
    return re.sub(r"\s+", " ", s).strip()


def _tokens(s):
    return [t.lower() for t in re.findall(r"[A-Za-z0-9]{2,}", s)]


def _share_seen(text, vocab):
    ts = _tokens(text)
    return bool(ts) and sum(t in vocab for t in ts) / len(ts) >= SEEN_SHARE


STACK_MIN = 3             # this many different texts at one spot: the page is reporting rows it isn't showing


def _stacked(pieces):
    """Indexes of pieces piled at the same spot with different text (Chrome does this for long lists)."""
    at = {}
    for k, p in enumerate(pieces):
        at.setdefault((round(p[0] / 3), round(p[1] / 3)), []).append(k)
    out = set()
    for ks in at.values():
        if len({pieces[k][4] for k in ks}) >= STACK_MIN:
            out.update(ks)
    return out


def _on_screen(piece, ocr_vocab):
    x, y, w, h, text = piece[:5]
    return w >= 1 and h >= 1 and _share_seen(text, ocr_vocab)


def remerge(screen):
    """Re-tag a stored capture's items with the current rule (positions and text are all kept, so this
    needs no screen). Used to compare rules on old captures."""
    items = screen["items"]
    out = []
    for i, w in enumerate(screen["windows"]):
        mine = [it for it in items if it[1] == i]
        ocr = [it for it in mine if it[0] in ("ocr_only", "ocr_dup")]
        axs = [it for it in mine if it[0] in ("ax", "ax_hidden")]
        vocab = {t for it in ocr for t in _tokens(it[6])}
        term = w["app"] in TERMINALS
        tagged = []
        piled = set() if term else _stacked([it[2:7] for it in axs])
        for k, it in enumerate(axs):
            on = (it[0] == "ax") if term else (k not in piled and _on_screen(it[2:7], vocab))
            tagged.append(["ax" if on else "ax_hidden"] + it[1:])
        ax_vocab = {t for it in tagged if it[0] == "ax" for t in _tokens(it[6])}
        out += tagged
        out += [[("ocr_dup" if axs and _share_seen(it[6], ax_vocab) else "ocr_only")] + it[1:] for it in ocr]
    out += [it for it in items if it[1] is None]
    return {**screen, "items": out}


def read(ocr_items, windows, screen_box, exclude=(), redact=lambda s: s):
    """ocr_items: [(text, (x, y, w, h))] in screen points, from recorder.ocr_desktop.
    windows: [(app, title, (x, y, w, h))] front to back, from recorder.screen_windows.
    -> the dict described at the top of this file."""
    def owner(cx, cy):
        for i, (_, _, (wx, wy, ww, wh)) in enumerate(windows):
            if wx <= cx < wx + ww and wy <= cy < wy + wh:
                return i
        return None

    ocr = [(t, b, owner(b[0] + b[2] / 2, b[1] + b[3] / 2)) for t, b in ocr_items]
    items, ax_ms, cut = [], {}, []
    budget_end = time.time() + AX_BUDGET_S
    for i, (app, title, bounds) in enumerate(windows):
        if app in exclude:
            continue
        mine = [(t, b) for t, b, w in ocr if w == i]
        ocr_vocab = {tok for t, _ in mine for tok in _tokens(t)}
        ax = []
        t0 = time.time()
        if time.time() < budget_end:
            try:
                root = _app_root(app)
                win = _window_el(root, title, bounds) if root is not None else None
                if win is not None and app in TERMINALS:
                    # no positions: place each history line on the OCR line it matches (only those are on screen)
                    lines = [o for o in ((_sq(t), b) for t, b in mine) if len(o[0]) >= 2]
                    exact = {s: b for s, b in lines}
                    for line in _terminal_lines(win)[-150:]:   # the screen holds far fewer rows than this
                        s = _sq(line)
                        if len(s) < 2 or not lines:
                            continue
                        b = exact.get(s)
                        if b is None:
                            best, score = None, 0.6
                            for o, ob in lines:
                                m = SequenceMatcher(None, s, o)
                                if m.real_quick_ratio() > score and m.quick_ratio() > score:
                                    r = m.ratio()
                                    if r > score:
                                        best, score = ob, r
                            b = best
                        if b is not None:
                            ax.append((b[0], b[1], b[2], b[3], s, "TextArea", True))
                elif win is not None:
                    pieces, short = _walk(win, bounds, min(budget_end, t0 + AX_WINDOW_MAX_S))
                    if short:
                        cut.append(app)
                    piled = _stacked(pieces)
                    ax = [p + (k not in piled and _on_screen(p, ocr_vocab),) for k, p in enumerate(pieces)]
            except Exception:
                ax = []
            ax_ms[app] = round((time.time() - t0) * 1000)
        ax_vocab = {tok for p in ax if p[6] for tok in _tokens(p[4])}
        for x, y, w, h, text, role, on in ax:
            items.append(["ax" if on else "ax_hidden", i, round(x), round(y), round(w), round(h), redact(text), role])
        for text, (x, y, w, h) in mine:
            src = "ocr_dup" if ax and _share_seen(text, ax_vocab) else "ocr_only"
            items.append([src, i, round(x), round(y), round(w), round(h), redact(text), ""])
    for text, (x, y, w, h), win in ocr:
        if win is None:
            items.append(["ocr_only", None, round(x), round(y), round(w), round(h), redact(text), ""])
    return {"v": 1, "screen": [round(v) for v in screen_box],
            "windows": [{"app": a, "title": t, "bounds": [round(v) for v in b]} for a, t, b in windows],
            "items": items, "ax_ms": ax_ms, "ax_cut": cut}


def pack(screen):
    return zlib.compress(json.dumps(screen, ensure_ascii=False, separators=(",", ":")).encode(), 6)


def unpack(blob):
    if blob is None:
        return None
    if isinstance(blob, str):
        blob = blob.encode("latin-1")
    return json.loads(zlib.decompress(blob))


if __name__ == "__main__":
    import tempfile
    from collections import Counter
    from pathlib import Path
    import recorder
    shots = recorder.capture_desktop(Path(tempfile.mkdtemp()))
    items = recorder.ocr_desktop(shots)
    wins = recorder.screen_windows()
    t = time.time()
    s = read(items, wins, recorder.screen_box(shots), exclude=recorder.EXCLUDE_APPS, redact=recorder.redact)
    print(f"read in {time.time() - t:.2f}s · ax ms {s['ax_ms']} · cut {s['ax_cut']}")
    print(Counter((s['windows'][i[1]]['app'] if i[1] is not None else '-', i[0]) for i in s["items"]))
    print(f"packed {len(pack(s)):,} bytes · json {len(json.dumps(s)):,}")
