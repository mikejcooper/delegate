"""Print the layout text of every window on screen now. Saves nothing. Run: sh dev.sh layout"""
import tempfile
from pathlib import Path

import recorder as R

shots = R.capture_desktop(Path(tempfile.mkdtemp()))
items = R.ocr_desktop(shots)
for win in R.screen_layout(items, R.screen_windows()):
    print(f"┌── {win['app']}: {win['title'][:60]}  ({len(win['text'])} chars)")
    print(win["text"])
    print("└" + "─" * 60)
for _, p in shots:
    p.unlink()
