"""Turn a screenshot into a hand-drawn sketch: pencil boxes around blocks of content,
wavy scribbles for lines of text, rough lines for panel dividers, and the action as a red
loop with a handwritten label. Shows the shape of what happened, not the words.

    python sketch.py <screenshot> <out> [--mark x,y] [--label "Reply all"]
"""

import argparse
import math
import random

from PIL import Image, ImageDraw, ImageFont

import recorder as R

OUT_WIDTH = 1400                 # sketches are drawn at this width
PAPER = (252, 251, 247)
PENCIL = (92, 96, 104)
PENCIL_LIGHT = (160, 164, 170)
PENCIL_FAINT = (196, 199, 204)   # content away from the action
MAX_DIVIDERS = 5
RED = (206, 60, 44)
HAND_FONTS = ["/System/Library/Fonts/Noteworthy.ttc", "/System/Library/Fonts/MarkerFelt.ttc",
              "/System/Library/Fonts/Supplemental/Chalkboard.ttc"]


def hand_font(size):
    for path in HAND_FONTS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def rough_line(draw, p0, p1, rnd, color=PENCIL, width=2, wobble=1.6):
    """A slightly wobbly pencil line, drawn twice for a sketchy feel."""
    for pass_ in range(2):
        n = max(2, int(math.dist(p0, p1) / 18))
        pts = []
        for i in range(n + 1):
            t = i / n
            x = p0[0] + (p1[0] - p0[0]) * t + rnd.uniform(-wobble, wobble)
            y = p0[1] + (p1[1] - p0[1]) * t + rnd.uniform(-wobble, wobble)
            pts.append((x, y))
        draw.line(pts, fill=color, width=width if pass_ == 0 else max(1, width - 1), joint="curve")


def rough_rect(draw, box, rnd, color=PENCIL_LIGHT, width=2):
    x0, y0, x1, y1 = box
    o = lambda: rnd.uniform(-3, 3)  # corners overshoot a little, like a quick sketch
    rough_line(draw, (x0 + o(), y0 + o()), (x1 + o(), y0 + o()), rnd, color, width)
    rough_line(draw, (x1 + o(), y0 + o()), (x1 + o(), y1 + o()), rnd, color, width)
    rough_line(draw, (x1 + o(), y1 + o()), (x0 + o(), y1 + o()), rnd, color, width)
    rough_line(draw, (x0 + o(), y1 + o()), (x0 + o(), y0 + o()), rnd, color, width)


def scribble(draw, x0, x1, y, height, rnd, color=PENCIL, width=2):
    """A wavy pencil stroke standing in for a line of text."""
    amp = max(1.5, height * 0.18)
    step = max(6, height * 0.9)
    pts, x = [], x0
    phase = rnd.uniform(0, math.pi)
    while x <= x1:
        pts.append((x, y + math.sin(x / step * math.pi + phase) * amp + rnd.uniform(-0.6, 0.6)))
        x += step / 3
    if len(pts) >= 2:
        draw.line(pts, fill=color, width=width, joint="curve")


def text_lines(img):
    """Lines read on screen, in image pixels: [(x0, y0, x1, y1)]."""
    tmp = "/tmp/claude-sketch-ocr.png"
    img.save(tmp)
    w, h = img.size
    return [(nx * w, (1 - ny - nh) * h, (nx + nw) * w, (1 - ny) * h)
            for _, (nx, ny, nw, nh) in R.ocr_with_boxes(tmp)]


def blocks_of(lines):
    """Group lines into blocks: lines close together vertically that overlap horizontally."""
    blocks = []
    for ln in sorted(lines, key=lambda b: (b[1], b[0])):
        lh = ln[3] - ln[1]
        for b in blocks:
            bx0, by0, bx1, by1 = b["box"]
            overlap = min(bx1, ln[2]) - max(bx0, ln[0])
            if overlap > -lh and 0 <= ln[1] - by1 < lh * 1.6:
                b["box"] = (min(bx0, ln[0]), by0, max(bx1, ln[2]), max(by1, ln[3]))
                b["lines"].append(ln)
                break
        else:
            blocks.append({"box": ln, "lines": [ln]})
    return blocks


def dividers(img):
    """Long straight vertical / horizontal edges in the screenshot: panel and window splits."""
    g = img.convert("L").resize((img.width // 4, img.height // 4))
    w, h = g.size
    px = g.load()
    found = []
    for x in range(2, w - 2):
        if sum(1 for y in range(h) if abs(px[x, y] - px[x - 1, y]) > 18) > 0.55 * h:
            found.append(("v", x * 4))
    for y in range(2, h - 2):
        if sum(1 for x in range(w) if abs(px[x, y] - px[x, y - 1]) > 18) > 0.55 * w:
            found.append(("h", y * 4))
    merged = []
    for kind, pos in found:
        if merged and merged[-1][0] == kind and pos - merged[-1][1] < 60:
            continue
        merged.append((kind, pos))
    verticals = [d for d in merged if d[0] == "v"][:MAX_DIVIDERS]
    horizontals = [d for d in merged if d[0] == "h"][:2]   # usually just toolbars
    return verticals + horizontals


def hand_loop(draw, cx, cy, r, rnd):
    """A quick hand-drawn circle: a bit more than one loop, slightly oval."""
    pts = []
    start = rnd.uniform(0, 2 * math.pi)
    for i in range(46):
        a = start + i / 40 * 2 * math.pi
        rr = r * (1 + 0.08 * math.sin(a * 2)) + rnd.uniform(-1, 1)
        pts.append((cx + rr * 1.15 * math.cos(a), cy + rr * 0.9 * math.sin(a)))
    draw.line(pts, fill=RED, width=7, joint="curve")


def sketch(img, mark=None, label=None, seed=7):
    img = img.convert("RGB")
    s = OUT_WIDTH / img.width
    img = img.resize((OUT_WIDTH, round(img.height * s)))
    mark = (mark[0] * s, mark[1] * s) if mark else None
    w, h = img.size
    rnd = random.Random(seed)
    out = Image.new("RGB", (w, h), PAPER)
    draw = ImageDraw.Draw(out)

    rough_rect(draw, (6, 6, w - 6, h - 6), rnd, PENCIL_LIGHT, 2)      # the screen
    for kind, pos in dividers(img):                                      # panel splits
        if kind == "v":
            rough_line(draw, (pos, 10), (pos, h - 10), rnd, PENCIL_LIGHT, 2, wobble=2)
        else:
            rough_line(draw, (10, pos), (w - 10, pos), rnd, PENCIL_LIGHT, 2, wobble=2)

    lines = [l for l in text_lines(img) if l[3] - l[1] >= 6]               # skip tiny text
    blocks = blocks_of(lines)

    def near(box):  # the block the action happened in (or right next to it)
        if not mark:
            return True
        x0, y0, x1, y1 = box
        return x0 - 60 <= mark[0] <= x1 + 60 and y0 - 60 <= mark[1] <= y1 + 60

    for b in blocks:
        x0, y0, x1, y1 = b["box"]
        focus = near(b["box"])
        if len(b["lines"]) >= 3:                                         # a box around real blocks
            rough_rect(draw, (x0 - 8, y0 - 6, x1 + 8, y1 + 6), rnd,
                       PENCIL if focus else PENCIL_FAINT, 3 if focus else 2)
        for (lx0, ly0, lx1, ly1) in b["lines"]:
            lh = ly1 - ly0
            scribble(draw, lx0, lx1, (ly0 + ly1) / 2, lh, rnd,
                     PENCIL if focus else PENCIL_LIGHT, (3 if lh > 15 else 2) + (1 if focus else 0))

    if mark:
        x, y = mark
        hand_loop(draw, x, y, 34, rnd)
        if label:
            font = hand_font(48)
            tw = draw.textlength(label, font=font)
            right = x + 40 + tw < w - 10
            tx = x + 56 if right else x - 56 - tw
            ty = max(8, y - 92)
            rough_line(draw, (x + (30 if right else -30), y - 24), (tx + (0 if right else tw), ty + 48), rnd, RED, 4, 1)
            draw.text((tx, ty), label, fill=RED, font=font)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--mark")
    ap.add_argument("--label")
    a = ap.parse_args()
    mark = tuple(float(v) for v in a.mark.split(",")) if a.mark else None
    sketch(Image.open(a.src), mark, a.label).save(a.out, quality=85)
