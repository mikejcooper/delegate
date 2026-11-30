"""Build a local HTML page: each capture's screenshot next to what it becomes, plus the
whole compact bundle and the step log Claude wrote from it.
    sh dev.sh view [how many captures, default 40]"""

import html
import json
import shutil
import sqlite3
import sys
from datetime import datetime

from bundle import capture_payloads, compress_bundle
from describe import DATA_DIR, DB_PATH, ensure_columns
import shots

SHOTS = DATA_DIR / "shots"
VIEW_CACHE = DATA_DIR / ".view-cache"   # screenshots rebuilt for this page; replaced each time
shutil.rmtree(VIEW_CACHE, ignore_errors=True)
cache = {}

N = int(sys.argv[1]) if len(sys.argv) > 1 else 40
OUT = DATA_DIR / "view.html"
esc = html.escape

con = sqlite3.connect(DB_PATH)
con.row_factory = sqlite3.Row
ensure_columns(con)
rows = con.execute(
    "select * from (select * from events where kind='capture' and layout is not null order by id desc limit ?) "
    "order by id", (N,)
).fetchall()
simple = capture_payloads(rows)
bundle, per_capture = compress_bundle(rows)
simple_chars = sum(len(t) for _, t, _ in simple)
step = None
if rows:
    try:
        step = con.execute("select * from steps where last_id >= ? and first_id <= ? order by id desc limit 1",
                           (rows[0]["id"], rows[-1]["id"])).fetchone()
    except sqlite3.OperationalError:
        step = None

cards = []
for row, simple_text, info in simple:
    when = datetime.fromtimestamp(row["ts"]).strftime("%H:%M:%S")
    compact = per_capture.get(row["id"], "")
    if shots.exists(SHOTS, row["id"]):
        VIEW_CACHE.mkdir(exist_ok=True)
        shots.read(SHOTS, row["id"], cache).save(VIEW_CACHE / f"{row['id']}.webp", "WEBP", quality=80)
        kind = "keyframe" if json.loads((SHOTS / f"{row['id']}.json").read_text())["key"] == row["id"] else "changed tiles"
        stored = sum(f.stat().st_size for f in SHOTS.glob(f"{row['id']}.*"))
        img = (f'<a href=".view-cache/{row["id"]}.webp" target="_blank"><img src=".view-cache/{row["id"]}.webp" loading="lazy"></a>'
               f'<div class="label">stored as {kind}: {stored // 1024} KB</div>')
    else:
        old = next((f for f in (f"{row['id']}.webp", f"{row['id']}.jpg") if (SHOTS / f).exists()), None)
        img = (f'<a href="shots/{old}" target="_blank"><img src="shots/{old}" loading="lazy"></a>' if old else
               '<div class="noshot">no screenshot kept for this step<br><small>(only real actions are kept, not near-duplicates)</small></div>')
    fulls = "".join(
        f'<details><summary>full layout text: {esc(w["key"][:60])} ({len(w["full"]):,} chars)</summary>'
        f'<pre class="full">{esc(w["full"])}</pre></details>' for w in info["windows"] if w["full"])
    cards.append(f"""
<section class="card">
  <div class="meta">
    <span class="time">{when}</span><span class="trigger">{esc(row['trigger'] or '')}</span>
    {f'<span class="target">{esc(row["target"])}</span>' if row['target'] else ''}
    <span class="app">{esc(row['app'] or '')}{(' · ' + esc(row['title'][:80])) if row['title'] else ''}</span>
    <span class="size">{len(simple_text):,} → <b>{len(compact):,}</b> chars</span>
  </div>
  <div class="body">
    <div class="shot">{img}</div>
    <div class="data">
      <div class="label">Sent to the LLM for this step (compact)</div>
      <pre class="payload">{esc(compact)}</pre>
      <details><summary>before compacting ({len(simple_text):,} chars)</summary><pre class="full">{esc(simple_text)}</pre></details>
      {fulls}
    </div>
  </div>
</section>""")

step_html = ""
if step:
    step_html = f"""<section class="card wide"><div class="meta"><span class="time">Step log from Claude Haiku</span>
<span class="app">captures #{step['first_id']}–#{step['last_id']} · {step['input_tokens']:,} tokens in, {step['output_tokens']:,} out ·
${step['cost_usd']:.4f}</span></div><pre class="log">{esc(step['log'])}</pre></section>"""
else:
    step_html = '<p class="hint">No step log for these captures yet: run <code>sh dev.sh steps</code>.</p>'

first = datetime.fromtimestamp(rows[0]["ts"]).strftime("%H:%M") if rows else "-"
last = datetime.fromtimestamp(rows[-1]["ts"]).strftime("%H:%M") if rows else "-"
n_shots = sum(1 for r in rows if shots.exists(SHOTS, r["id"]) or (SHOTS / f"{r['id']}.jpg").exists())
page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Day Recorder captures</title>
<style>
:root {{ --bg:#f6f6f4; --card:#fff; --ink:#1d1d1b; --muted:#6b6b66; --line:#e3e2de; --code:#fafaf8; --accent:#c8322f; --ok:#2f7d4f }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#161615; --card:#1f1f1e; --ink:#ecebe7; --muted:#9a9993;
        --line:#33332f; --code:#191918; --ok:#6fcf97 }} }}
* {{ box-sizing:border-box }}
body {{ margin:0; background:var(--bg); color:var(--ink); font:14px/1.45 -apple-system, system-ui, sans-serif }}
header {{ padding:18px 24px; border-bottom:1px solid var(--line); position:sticky; top:0; background:var(--bg); z-index:2 }}
h1 {{ margin:0 0 4px; font-size:18px }} header p {{ margin:0; color:var(--muted) }} header b {{ color:var(--ok) }}
main {{ padding:16px 24px 60px; max-width:1500px; margin:0 auto }}
h2 {{ font-size:15px; margin:22px 0 10px }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; margin:0 0 16px; overflow:hidden }}
.meta {{ display:flex; flex-wrap:wrap; gap:6px 14px; align-items:baseline; padding:10px 14px; border-bottom:1px solid var(--line) }}
.time {{ font-variant-numeric:tabular-nums; font-weight:600 }} .trigger {{ color:var(--accent); font-weight:600 }}
.target {{ font-family:ui-monospace, Menlo, monospace; font-size:12px }} .app {{ color:var(--muted) }}
.size {{ margin-left:auto; color:var(--muted); font-size:12px }} .size b {{ color:var(--ok) }}
.body {{ display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:14px; padding:14px }}
@media (max-width:900px) {{ .body {{ grid-template-columns:1fr }} }}
.shot img {{ width:100%; border-radius:6px; border:1px solid var(--line); display:block; margin-bottom:8px }}
.noshot {{ height:160px; display:grid; place-items:center; text-align:center; color:var(--muted); border:1px dashed var(--line); border-radius:6px }}
.label {{ color:var(--muted); font-size:12px; margin:0 0 4px }}
pre {{ margin:0; padding:10px; background:var(--code); border:1px solid var(--line); border-radius:6px;
       font:11.5px/1.4 ui-monospace, Menlo, monospace; white-space:pre-wrap; word-break:break-word; overflow:auto; max-height:520px }}
pre.full {{ white-space:pre; max-height:420px; margin-top:6px }}
pre.log, pre.bundle {{ border:0; border-radius:0; max-height:none }}
details {{ margin-top:8px }} summary {{ cursor:pointer; color:var(--muted); font-size:12px }}
.hint {{ color:var(--muted) }} code {{ font-family:ui-monospace, Menlo, monospace }}
</style></head><body>
<header>
  <h1>Day Recorder: what your work turns into</h1>
  <p>{len(rows)} captures, {first}–{last} · {n_shots} with screenshots kept ·
     sent to the LLM: {simple_chars:,} → <b>{len(bundle):,} chars</b> (~{len(bundle) // 4:,} tokens;
     {simple_chars / max(1, len(bundle)):.1f}× smaller; as images ~{len(rows) * 1500:,} tokens)</p>
</header>
<main>
  <h2>1 · What Claude wrote from it</h2>
  {step_html}
  <h2>2 · The whole bundle as sent ({len(bundle):,} chars)</h2>
  <section class="card wide"><pre class="bundle">{esc(bundle)}</pre></section>
  <h2>3 · Capture by capture: screenshot → compact step</h2>
  {''.join(cards) or '<p>No captures yet.</p>'}
</main>
</body></html>"""
OUT.write_text(page)
print(f"{OUT}  ({len(rows)} captures: {simple_chars:,} → {len(bundle):,} chars)")
