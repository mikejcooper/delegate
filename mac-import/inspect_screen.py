"""What the recorder would store for the screen right now. Saves nothing. Run: sh dev.sh inspect"""
import tempfile
from pathlib import Path

import recorder as R

tmp = Path(tempfile.mkdtemp())
app, title, _ = R.front_window()
shots = R.capture_desktop(tmp)
front = R.NSWorkspace.sharedWorkspace().frontmostApplication()
R.enable_app_accessibility(front.processIdentifier() if front else None)
items = R.ocr_desktop(shots)
lines = [t for t, _ in items]
point = R.mouse_position()
target, secure, pid = R.element_at(point)
near = R.near_text(items, point, R.window_bounds_at(point))
ftext, fsecure, fpoint = R.focused_element()
full = app in R.FULL_TEXT_APPS
print(f"focused app : {app} | {R.clean_title(title)}")
print(f"visible     : {' | '.join(R.visible_windows())}")
print(f"under mouse : {target or '-'}{'  (password field: never captured)' if secure else ''}")
print(f"near text   : {R.redact(' / '.join(near))[:500] or '-'}")
print(f"typing in   : {ftext or '-'} at {tuple(int(v) for v in fpoint) if fpoint else '-'}")
if fpoint:
    print(f"near cursor : {R.redact(' / '.join(R.near_text(items, fpoint, R.window_bounds_at(fpoint))))[:300] or '-'}")
print(f"\nWHOLE SCREEN, by window ({len(lines)} lines read):")
for win in R.screen_by_window(items, R.screen_windows()):
    print(f"\n[{win['app']}] {win['title'][:70]}  ({len(win['lines'])} lines)")
    for l in win["lines"][:12]:
        print("   ", l[:110])
    if len(win["lines"]) > 12:
        print(f"    … {len(win['lines']) - 12} more")
for _, p in shots:
    p.unlink()
