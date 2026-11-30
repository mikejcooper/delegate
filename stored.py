"""HTML page showing exactly what Day Recorder stored over the last N seconds of recording.

    sh dev.sh stored [seconds, default 60]   → data/stored.html

Every database row with all its fields, every screenshot file on disk (keyframe or
changed-tile patch, and its JSON), the screenshot rebuilt from them, and byte totals.
"""

import html
import json
import shutil
import sqlite3
import sys
from datetime import datetime

import shots
from describe import DATA_DIR, DB_PATH, ensure_columns

SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 60
SHOTS = DATA_DIR / "shots"
OUT = DATA_DIR / "stored.html"
VIEW = DATA_DIR / ".stored-view"
esc = html.escape

con = sqlite3.connect(DB_PATH)
con.row_factory = sqlite3.Row
ensure_columns(con)
end = con.execute("select max(ts) from events").fetchone()[0]
rows = con.execute("select * from events where ts > ? order by id", (end - SECONDS,)).fetchall()
cols = [c[1] for c in con.execute("pragma table_info(events)")]

shutil.rmtree(VIEW, ignore_errors=True)
VIEW.mkdir()
cache = {}


def kb(n):
    return f"{n / 1024:.1f} KB" if n >= 1024 else f"{n} B"


totals = {"database rows": 0, "layout text (in rows)": 0, "screenshot files": 0}
cards = []
for r in rows:
    row_bytes = sum(len(str(r[c]).encode()) for c in cols if r[c] is not None)
    layout_bytes = len((r["layout"] or "").encode())
    totals["database rows"] += row_bytes
    totals["layout text (in rows)"] += layout_bytes
    when = datetime.fromtimestamp(r["ts"]).strftime("%H:%M:%S.%f")[:-3]

    fields = []
    for c in cols:
        v = r[c]
        if v is None or v == "" or c in ("layout",):
            continue
        if c == "ts":
            v = f"{v} ({when})"
        fields.append(f"<tr><th>{esc(c)}</th><td>{esc(str(v))}</td></tr>")
    layout_html = ""
    if r["layout"]:
        wins = json.loads(r["layout"])
        layout_html = "".join(
            f'<details><summary>layout · {esc(w["app"])}{": " + esc(w["title"][:60]) if w["title"] else ""} '
            f'· {kb(len(w["text"].encode()))}</summary><pre>{esc(w["text"]) or "(not recorded: excluded app)"}</pre></details>'
            for w in wins)
        layout_html = f'<div class="layout"><div class="lbl">layout column: whole screen as text, per window · {kb(layout_bytes)}</div>{layout_html}</div>'

    shot_html = ""
    if shots.exists(SHOTS, r["id"]):
        files = sorted(SHOTS.glob(f"{r['id']}.*"))
        meta = json.loads((SHOTS / f"{r['id']}.json").read_text())
        fsize = sum(f.stat().st_size for f in files)
        totals["screenshot files"] += fsize
        rebuilt = VIEW / f"{r['id']}.webp"
        shots.read(SHOTS, r["id"], cache).save(rebuilt, "WEBP", quality=85)
        kind = "keyframe: the whole screen" if meta["key"] == r["id"] else \
            f"patch: {len(meta['tiles'])} changed 64 px tiles on top of #{meta['prev']}"
        file_list = "".join(f"<li><code>shots/{esc(f.name)}</code> · {kb(f.stat().st_size)}</li>" for f in files)
        stored_img = ""
        patch = next((SHOTS / f"{r['id']}.patch.{e}" for e in ("avif", "webp") if (SHOTS / f"{r['id']}.patch.{e}").exists()), None)
        if patch:
            shutil.copy(patch, VIEW / patch.name)
            stored_img = (f'<figure><img src=".stored-view/{patch.name}" class="patch" alt="changed tiles as stored">'
                          f'<figcaption>the patch file as stored: only the changed tiles, packed together</figcaption></figure>')
        meta_short = dict(meta)
        if len(meta_short.get("tiles", [])) > 6:
            meta_short["tiles"] = meta_short["tiles"][:6] + [f"… {len(meta['tiles']) - 6} more"]
        shot_html = f'''<div class="shot">
          <div class="lbl">screenshot files · {kb(fsize)} · {esc(kind)}</div>
          <ul class="files">{file_list}</ul>
          <pre class="meta">{esc(json.dumps(meta_short))}</pre>
          <div class="imgs"><figure><img src=".stored-view/{r["id"]}.webp" alt="rebuilt screenshot">
            <figcaption>rebuilt from the files above (red circle = stored click/cursor point)</figcaption></figure>{stored_img}</div>
        </div>'''
    elif r["kind"] == "capture":
        shot_html = '<div class="shot none">no screenshot kept for this capture (near-duplicate, mid-scroll, or a periodic check)</div>'

    cards.append(f'''<section class="row k-{esc(r["kind"])}">
      <div class="head"><span class="time">{when}</span><span class="kind">{esc(r["kind"])}</span>
        <span>{esc(r["trigger"] or "")}</span><span class="app">{esc(r["app"] or "")}</span>
        <span class="size">row {kb(row_bytes)}</span></div>
      <table class="fields">{"".join(fields)}</table>
      {layout_html}{shot_html}
    </section>''')

first = datetime.fromtimestamp(rows[0]["ts"]).strftime("%H:%M:%S") if rows else "-"
last = datetime.fromtimestamp(end).strftime("%H:%M:%S") if end else "-"
kinds = {}
for r in rows:
    kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
total = totals["database rows"] + totals["screenshot files"]
summary = "".join(f"<div><b>{kb(v)}</b><span>{esc(k)}</span></div>" for k, v in totals.items())
kinds_html = " · ".join(f"{v} {esc(k)}" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1]))

page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Stored Data Inspector</title>
<style>
:root {{ --bg:#f5f5f2; --card:#fff; --ink:#1c1c1a; --muted:#66655f; --line:#e2e1dc; --code:#f8f8f5; --accent:#b8462f; --cap:#2f6f8f; --sw:#7a5a1f }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ --bg:#151514; --card:#1e1e1c; --ink:#ecebe6; --muted:#9b9a94;
  --line:#34332f; --code:#191918; --accent:#e0775f; --cap:#79b8d6; --sw:#d9b15f; color-scheme: dark }} }}
* {{ box-sizing:border-box }}
body {{ margin:0; background:var(--bg); color:var(--ink); font:14px/1.5 -apple-system, system-ui, sans-serif }}
.wrap {{ max-width:1100px; margin:0 auto; padding:28px 16px 60px }}
h1 {{ font-size:22px; margin:0 0 4px }} .sub {{ color:var(--muted); margin:0 }}
.sum {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:8px; margin:18px 0 6px }}
.sum div {{ background:var(--card); border:1px solid var(--line); border-radius:8px; padding:10px 12px }}
.sum b {{ display:block; font-size:20px; font-variant-numeric:tabular-nums }} .sum span {{ color:var(--muted); font-size:12.5px }}
.row {{ background:var(--card); border:1px solid var(--line); border-radius:10px; margin-top:10px; overflow:hidden }}
.head {{ display:flex; flex-wrap:wrap; gap:6px 14px; align-items:baseline; padding:9px 12px; border-bottom:1px solid var(--line); background:var(--code) }}
.time {{ font-variant-numeric:tabular-nums; font-weight:600 }} .kind {{ font-weight:700; color:var(--accent) }}
.k-capture .kind {{ color:var(--cap) }} .k-switch .kind {{ color:var(--sw) }}
.app {{ color:var(--muted) }} .size {{ margin-left:auto; color:var(--muted); font-size:12px }}
table.fields {{ border-collapse:collapse; width:100%; font-size:12.5px }}
.fields th {{ text-align:left; width:110px; color:var(--muted); font-weight:500; padding:4px 12px; vertical-align:top; font-family:ui-monospace, Menlo, monospace }}
.fields td {{ padding:4px 12px 4px 0; font-family:ui-monospace, Menlo, monospace; white-space:pre-wrap; word-break:break-word }}
.layout, .shot {{ padding:8px 12px 12px; border-top:1px solid var(--line) }}
.lbl {{ font-size:12px; color:var(--muted); margin-bottom:4px; font-weight:600 }}
details {{ margin:4px 0 }} summary {{ cursor:pointer; font-size:12.5px }}
pre {{ margin:6px 0 0; padding:8px 10px; background:var(--code); border:1px solid var(--line); border-radius:6px; font:11px/1.35 ui-monospace, Menlo, monospace; overflow:auto; max-height:360px }}
pre.meta {{ max-height:none; white-space:pre-wrap; word-break:break-all }}
ul.files {{ margin:2px 0 0; padding-left:18px; font-size:12.5px }}
.imgs {{ display:grid; grid-template-columns:2fr 1fr; gap:10px; margin-top:8px }}
@media (max-width:760px) {{ .imgs {{ grid-template-columns:1fr }} }}
figure {{ margin:0 }} figure img {{ width:100%; border:1px solid var(--line); border-radius:6px; display:block; background:#fff }}
img.patch {{ width:auto; max-width:100% }}
figcaption {{ font-size:11.5px; color:var(--muted); margin-top:3px }}
.shot.none {{ color:var(--muted); font-size:12.5px }}
</style></head><body><div class="wrap">
<h1>What Day Recorder stored · {first}–{last}</h1>
<p class="sub">The last {int(SECONDS)} seconds of recording: {len(rows)} database rows ({kinds_html}). Everything below is exactly what's on disk.</p>
<div class="sum">{summary}<div><b>{kb(total)}</b><span>total for these {int(SECONDS)} seconds</span></div></div>
{''.join(cards) or '<p>Nothing recorded in this period.</p>'}
</div></body></html>"""
OUT.write_text(page)
print(f"{OUT}  ({len(rows)} rows, {kb(total)})")
