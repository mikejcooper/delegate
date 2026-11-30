"""Page: what could be done or prepared for you. One card per task with the AI's verdict,
what only you provided, what an AI could do, and the evidence (each line you produced,
marked already-on-screen or new, plus screenshots from the task).

    python tasks_page.py [YYYY-MM-DD]      → data/tasks.html   (one Sonnet call, ~$0.09)
"""

import datetime as dt
import html
import json
import re
import shutil
import sqlite3
import sys

import provenance as P
import shots
from describe import DATA_DIR, DB_PATH, ensure_columns
from workflows import claude

OUT = DATA_DIR / "tasks.html"
VIEW = DATA_DIR / ".tasks-view"
esc = html.escape

PROMPT = """Below are tasks one person did today, each with their steps (from screen captures) and the text \
they produced, marked by whether it was already on screen before. In chat apps (Claude, ChatGPT) lines \
may be the assistant's replies rather than theirs: ignore those.

For each task judge whether it needed knowledge or judgment NOT available on screen or in their tools \
(their own decisions, preferences, relationships, strategy, things only they know), or whether someone \
else or an AI could have done it from what was on screen alone.

Reply with ONLY a JSON array, one object per task, in the same order:
[{"task": "<task id as given>", "verdict": "Do it for me|Prepare it for me|Mine",
  "why": "one sentence", "only_you": ["what only they provided", ...],
  "ai_could": ["what an AI could do", ...]}]"""

VERDICT_STYLE = {"Do it for me": ("#0E6E5C", "#E3F1EC"), "Prepare it for me": ("#8A5A12", "#FBF0DC"), "Mine": ("#4A4F59", "#ECEDF0")}


def main():
    day = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today()
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    ensure_columns(con)
    d0 = dt.datetime.combine(day, dt.time()).timestamp()
    furn = P.furniture(con, d0, d0 + 86400)
    steplines = []
    for (log,) in con.execute("select log from steps where first_id in (select id from events where ts >= ? and ts < ?)",
                              (d0, d0 + 86400)):
        steplines += [l.strip() for l in log.splitlines() if "|" in l]

    def lines_for(a, b):
        out = []
        for l in steplines:
            m = re.search(r"#(\d+)(?:\s*[-–]\s*#?(\d+))?", l)
            if m:
                x, y = int(m.group(1)), int(m.group(2) or m.group(1))
                if x <= b and y >= a and l not in out:
                    out.append(l)
        return out

    tasks = []
    for r in con.execute("select name, data from workflows where day=?", (day.isoformat(),)):
        w = json.loads(r["data"])
        for run in w.get("runs", []):
            if not run.get("first"):
                continue
            a, b = int(run["first"]), int(run["last"])
            if b - a < 5:
                continue
            res = P.analyse(con, a, b, w.get("apps", []), furn)
            tasks.append({"id": f"T{len(tasks) + 1}", "name": r["name"], "apps": w.get("apps", []),
                          "when": f'{run.get("start")}–{run.get("end")}', "a": a, "b": b, "res": res,
                          "steps": lines_for(a, b)})
    if not tasks:
        sys.exit("No tasks for that day: run the workflow analysis first (sh dev.sh surface --analyze).")

    blocks = []
    for t in tasks:
        produced = "\n".join(f'  {"ON SCREEN BEFORE" if f or cov > .6 else "NEW"} | {line[:120]}'
                             for line, f, cov, n in t["res"]["produced"][:15])
        blocks.append(f"### {t['id']}: {t['name']} ({t['when']})\nSteps:\n" + "\n".join("  " + l for l in t["steps"][:25])
                      + f"\nText they produced ({t['res']['phrase_prov']:.0%} of phrases already on screen):\n"
                      + (produced or "  (none detected)"))
    text, tin, tout, cost = claude("sonnet", PROMPT, "\n\n".join(blocks))
    verdicts = {v["task"]: v for v in json.loads(text[text.find("["): text.rfind("]") + 1])}

    shutil.rmtree(VIEW, ignore_errors=True)
    VIEW.mkdir(parents=True)
    cache, cards = {}, []
    order = {"Do it for me": 0, "Prepare it for me": 1, "Mine": 2}
    tasks.sort(key=lambda t: (order.get(verdicts.get(t["id"], {}).get("verdict"), 3), t["a"]))
    for t in tasks:
        v = verdicts.get(t["id"], {})
        verdict = v.get("verdict", "–")
        ink, bg = VERDICT_STYLE.get(verdict, ("#4A4F59", "#ECEDF0"))
        res = t["res"]
        lines = "".join(
            f'<li class="{"on" if (f or cov > .6) else "new"}"><span class="tag">{"on screen before" if (f or cov > .6) else "new"}</span>'
            f'<span class="txt">{esc(line[:160])}</span></li>' for line, f, cov, n in res["produced"][:12])
        ids = [i for i in range(t["a"], t["b"] + 1) if shots.exists(DATA_DIR / "shots", i)]
        pick = ids[:: max(1, len(ids) // 3)][:3] if ids else []
        imgs = ""
        for i in pick:
            try:
                shots.read(DATA_DIR / "shots", i, cache).convert("RGB").resize((720, 466)).save(VIEW / f"{i}.webp", "WEBP", quality=75)
                imgs += f'<a href=".tasks-view/{i}.webp" target="_blank"><img src=".tasks-view/{i}.webp" alt="Capture #{i}" loading="lazy"></a>'
            except Exception:
                pass
        only = "".join(f"<li>{esc(x)}</li>" for x in v.get("only_you", []))
        ai = "".join(f"<li>{esc(x)}</li>" for x in v.get("ai_could", []))
        pct = res["phrase_prov"]
        cards.append(f'''<article class="card">
          <div class="top"><span class="verdict" style="color:{ink};background:{bg}">{esc(verdict)}</span>
            <h2>{esc(t["name"])}</h2><span class="meta">{esc(t["when"])} · {" → ".join(esc(a) for a in t["apps"])}</span></div>
          <p class="why">{esc(v.get("why", ""))}</p>
          <div class="cols">
            <div class="col you"><h3>Only you provided</h3><ul>{only}</ul></div>
            <div class="col ai"><h3>An AI could</h3><ul>{ai}</ul></div>
          </div>
          <details><summary>Evidence: {pct:.0%} of what you wrote was already on screen · {res["words"]} words checked</summary>
            <div class="meter"><span style="width:{pct * 100:.0f}%"></span></div>
            <ul class="lines">{lines or '<li class="muted">No typed or pasted text detected in this task.</li>'}</ul>
            <div class="imgs">{imgs}</div>
          </details>
        </article>''')
    counts = {k: sum(1 for t in tasks if verdicts.get(t["id"], {}).get("verdict") == k) for k in order}
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Could Be Done For You</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Space+Grotesk:wght@500;700&display=swap">
<style>
:root {{ --bg:#F4F5F7; --card:#fff; --ink:#16181C; --muted:#5B606B; --line:#E2E4E9; --new:#9F2A1A; --newbg:#FBE9E6; --on:#0E6E5C; --onbg:#E3F1EC }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ --bg:#121416; --card:#1B1E22; --ink:#E9EBEE; --muted:#9BA1AB;
  --line:#2C3036; --new:#F08A7A; --newbg:#3A2420; --on:#5FD0A6; --onbg:#173329; color-scheme:dark }} }}
* {{ box-sizing:border-box }} body {{ margin:0; background:var(--bg); color:var(--ink); font:15px/1.5 Inter, system-ui, sans-serif }}
main {{ max-width:1100px; margin:0 auto; padding:32px max(16px,32px) 60px; display:flex; flex-direction:column; gap:16px }}
h1 {{ margin:0; font:700 32px/1.15 "Space Grotesk", Inter, sans-serif }} .sub {{ color:var(--muted); margin:4px 0 0; max-width:70ch }}
.counts {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:6px }} .counts span {{ padding:4px 12px; border-radius:99px; font-size:13px; font-weight:600 }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px; display:flex; flex-direction:column; gap:10px }}
.top {{ display:flex; flex-wrap:wrap; align-items:center; gap:6px 12px }} .top h2 {{ margin:0; font:700 18px "Space Grotesk", Inter, sans-serif }}
.verdict {{ padding:3px 10px; border-radius:99px; font-size:12.5px; font-weight:700 }} .meta {{ color:var(--muted); font-size:13px }}
.why {{ margin:0 }}
.cols {{ display:grid; grid-template-columns:1fr 1fr; gap:12px }} @media (max-width:760px) {{ .cols {{ grid-template-columns:1fr }} }}
.col {{ border-radius:10px; padding:10px 14px }} .col h3 {{ margin:0 0 4px; font-size:13px; text-transform:uppercase; letter-spacing:.05em }}
.col ul {{ margin:0; padding-left:18px; font-size:14px }} .you {{ background:var(--newbg) }} .you h3 {{ color:var(--new) }} .ai {{ background:var(--onbg) }} .ai h3 {{ color:var(--on) }}
details summary {{ cursor:pointer; font-size:14px; font-weight:600; color:var(--muted) }}
.meter {{ height:8px; border-radius:99px; background:var(--newbg); margin:10px 0; overflow:hidden }} .meter span {{ display:block; height:100%; background:var(--on) }}
.lines {{ list-style:none; padding:0; margin:0; display:flex; flex-direction:column; gap:4px; font-size:13px }}
.lines li {{ display:grid; grid-template-columns:120px 1fr; gap:10px; align-items:baseline }}
.tag {{ font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.04em }} .lines .new .tag {{ color:var(--new) }} .lines .on .tag {{ color:var(--on) }}
.txt {{ font-family:ui-monospace, Menlo, monospace; font-size:12.5px; word-break:break-word }}
.imgs {{ display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:8px; margin-top:10px }} .imgs img {{ width:100%; border-radius:6px; border:1px solid var(--line); display:block }}
.muted {{ color:var(--muted) }}
</style></head><body><main>
<div><h1>Could be done for you</h1>
<p class="sub">{day:%A %d %B}: each task you did, judged on whether it needed anything that wasn't already on your screen.
"Only you provided" is what came from your head; everything else could be prepared or done for you.</p>
<div class="counts">{"".join(f'<span style="color:{VERDICT_STYLE[k][0]};background:{VERDICT_STYLE[k][1]}">{counts[k]} × {k}</span>' for k in order)}</div></div>
{"".join(cards)}
<p class="muted" style="font-size:13px">{len(tasks)} tasks · one Sonnet call: {tin:,} tokens in, {tout:,} out, ${cost:.3f}</p>
</main></body></html>"""
    OUT.write_text(page)
    print(f"{OUT}  · {len(tasks)} tasks · ${cost:.3f}")


if __name__ == "__main__":
    main()
