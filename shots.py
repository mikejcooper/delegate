"""Screenshot storage: only the parts of the screen that changed, as AVIF, written and
read back instantly. No batch jobs.

Each kept screenshot is either
  a keyframe   shots/<id>.avif                the whole desktop (.webp for older ones)
  a patch      shots/<id>.patch.avif          only the 64 px tiles that changed since the
                                              previous kept screenshot, packed together
and always    shots/<id>.json                 {"key", "prev", "size", "tiles", "mark"}

Reading <id>: start from its keyframe and paste the patches back in order (at most
KEY_EVERY steps, a few milliseconds). A keyframe is written every KEY_EVERY frames, or
when most of the screen changed.
"""

import json
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

TILE = 64
KEY_EVERY = 20          # at most this many patches between keyframes
KEY_IF_CHANGED = 0.6    # ...or a keyframe when this share of tiles changed
TILE_CHANGED = 1.0      # mean pixel difference in a tile that counts as changed
PER_ROW = 25            # tiles per row in a packed patch image
FORMAT, EXT = "AVIF", "avif"   # "AVIF balanced": about half the size of WebP, still sharp when zoomed
QUALITY = 30                    # AVIF quality (balanced)
SPEED = 8                       # AVIF encoder speed: ~40 ms per screenshot


class ShotWriter:
    """Kept by the recorder: remembers recent screenshots to diff against. A new screenshot is
    compared with both the previous one and the last one of the same app (switching between
    full-screen apps changes the whole screen, but not much within each app), and stored as
    the changed tiles against whichever is closer."""

    MAX_APPS = 12

    def __init__(self, folder):
        self.dir = Path(folder)
        self.last = None   # (id, image, depth) of the previous kept screenshot
        self.by_app = {}   # app -> (id, image, depth) of its last kept screenshot

    def save(self, cap_id, img, mark=None, app=""):
        """Store `img` (RGB, unmarked) for capture `cap_id`. `mark`: (x, y) pixel of the click/cursor."""
        self.dir.mkdir(parents=True, exist_ok=True)
        meta = {"size": list(img.size), "mark": [round(v) for v in mark] if mark else None}
        n_all = -(-img.width // TILE) * -(-img.height // TILE)
        best = None  # (tiles, reference)
        for ref in {id(r): r for r in (self.by_app.get(app), self.last) if r}.values():
            if ref[1].size != img.size or ref[2] >= KEY_EVERY:
                continue
            tiles = changed_tiles(ref[1], img)
            if best is None or len(tiles) < len(best[0]):
                best = (tiles, ref)
        if best is not None:
            meta["changed"] = round(len(best[0]) / n_all, 3)
        if best is None or len(best[0]) > KEY_IF_CHANGED * n_all:  # keyframe
            img.save(self.dir / f"{cap_id}.{EXT}", FORMAT, quality=QUALITY, speed=SPEED)
            meta.update(key=cap_id, prev=None, tiles=[])
            depth = 0
        else:
            tiles, ref = best
            if tiles:
                pack(img, tiles).save(self.dir / f"{cap_id}.patch.{EXT}", FORMAT, quality=QUALITY, speed=SPEED)
            ref_meta = json.loads((self.dir / f"{ref[0]}.json").read_text())
            meta.update(key=ref_meta["key"], prev=ref[0], tiles=tiles)
            depth = ref[2] + 1
        (self.dir / f"{cap_id}.json").write_text(json.dumps(meta))
        self.last = (cap_id, img, depth)
        self.by_app.pop(app, None)
        self.by_app[app] = self.last
        while len(self.by_app) > self.MAX_APPS:
            self.by_app.pop(next(iter(self.by_app)))


def changed_tiles(a, b):
    """[x, y] of each TILE×TILE block that differs between two same-size images."""
    diff = ImageChops.difference(a, b).convert("L")
    cols, rows = -(-a.width // TILE), -(-a.height // TILE)
    means = diff.resize((cols, rows), Image.BOX)  # one pixel per tile = its mean difference
    return [[c * TILE, r * TILE] for r in range(rows) for c in range(cols) if means.getpixel((c, r)) > TILE_CHANGED]


def pack(img, tiles):
    rows = -(-len(tiles) // PER_ROW)
    strip = Image.new("RGB", (TILE * min(len(tiles), PER_ROW), TILE * rows))
    for i, (x, y) in enumerate(tiles):
        strip.paste(img.crop((x, y, x + TILE, y + TILE)), ((i % PER_ROW) * TILE, (i // PER_ROW) * TILE))
    return strip


def _file(folder, stem):
    """The stored file for `stem`, whichever format it was saved in (AVIF now, WebP before)."""
    for ext in ("avif", "webp"):
        f = Path(folder) / f"{stem}.{ext}"
        if f.exists():
            return f
    raise FileNotFoundError(f"{stem} in {folder}")


def exists(folder, cap_id):
    return (Path(folder) / f"{cap_id}.json").exists()


def read(folder, cap_id, cache=None, marked=True):
    """The screenshot of capture `cap_id` as a PIL image (with a red circle at the mark)."""
    folder = Path(folder)
    img = _read(folder, cap_id, cache if cache is not None else {})
    if marked:
        meta = json.loads((folder / f"{cap_id}.json").read_text())
        if meta.get("mark"):
            img = img.copy()
            x, y, r = meta["mark"][0], meta["mark"][1], 16
            ImageDraw.Draw(img).ellipse((x - r, y - r, x + r, y + r), outline=(255, 0, 0), width=4)
    return img


def _read(folder, cap_id, cache):
    if cap_id in cache:
        return cache[cap_id]
    meta = json.loads((folder / f"{cap_id}.json").read_text())
    if meta["key"] == cap_id:
        img = Image.open(_file(folder, f"{cap_id}")).convert("RGB")
    else:
        img = _read(folder, meta["prev"], cache).copy()
        if meta["tiles"]:
            strip = Image.open(_file(folder, f"{cap_id}.patch")).convert("RGB")
            for i, (x, y) in enumerate(meta["tiles"]):
                sx, sy = (i % PER_ROW) * TILE, (i // PER_ROW) * TILE
                img.paste(strip.crop((sx, sy, sx + TILE, sy + TILE)), (x, y))
    cache[cap_id] = img
    return img
