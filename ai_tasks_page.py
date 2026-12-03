"""AI Tasks section of the Surface page, plus the local server that serves Surface so its buttons
can save choices. Local only: it shows private screen content.

    python ai_tasks_page.py serve     → http://127.0.0.1:8971  (Surface, with AI Tasks; /today is the dashboard)

Delegate.app runs it at start (DAY_RECORDER_APP=1). It then writes ~/.delegate/dashboard.json
({"port", "pid", "started"}), so Delegate's board knows where to embed the dashboard, and removes it on exit.
The port is outside 8766-8965, the range an installed Delegate board picks its own port from.
"""

import html
import json
import os
import re
import signal
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ai_tasks as A

PORT = int(os.environ.get("DELEGATE_DASHBOARD_PORT") or 8971)
THUMBS = A.OUT / "thumbs"
THUMB_URL = "../features/ai-tasks/thumbs"   # relative to data/surface.html; the server maps it too
esc = html.escape
STATUS = {  # label, ink, background
    "suggested": ("Suggested", "#7A4B00", "#FFF1D6"),
    "watching": ("Watching", "#0B5E4E", "#DDF3EC"),
    "ready": ("Ready", "#1B4FB8", "#E2EBFF"),
    "dismissed": ("Dismissed", "#555B66", "#ECEDF0"),
    "rejected": ("Not offered", "#555B66", "#ECEDF0"),
    "done": ("Done", "#555B66", "#ECEDF0"),
}


def mask(s):
    s = re.sub(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@[A-Za-z0-9.-]+\.\w+", r"\1…@…", s or "")
    return re.sub(r"\b\d{7,}\b", lambda m: "•" * 4 + m.group()[-2:], s)


def thumbs_for(task_id, spec):
    """Three screenshots from the latest instance (falls back to the candidate's capture ranges)."""
    import shots
    from describe import DATA_DIR
    ids = [int(x) for x in re.findall(r"#(\d+)", spec.get("latest_instance", ""))]
    if not ids:
        ids = [a for a, b in spec["candidate"].get("captures", [])]
    found, cache = [], {}
    for i in ids:
        for j in range(i, i + 6):            # nearest kept screenshot at or after the id
            if shots.exists(DATA_DIR / "shots", j):
                found.append(j)
                break
    THUMBS.mkdir(parents=True, exist_ok=True)
    out = []
    for i in list(dict.fromkeys(found))[:3]:
        f = THUMBS / f"{i}.webp"
        if not f.exists():
            try:
                shots.read(DATA_DIR / "shots", i, cache).convert("RGB").resize((720, 466)).save(f, "WEBP", quality=72)
            except Exception:
                continue
        out.append(i)
    return out


def card(task_id, spec, st):
    """Compact by default: status, title, the next action, buttons. Everything else under Details."""
    status = st.get("status", "suggested")
    label, ink, bg = STATUS.get(status, STATUS["suggested"])
    c = spec.get("candidate", {})
    na = spec.get("next_action") or {   # older specs
        "offer": spec.get("offer", ""), "ai_does": spec.get("ai_steps", []), "you_keep": spec.get("they_keep", []),
        "dry_run": spec.get("dry_run", "")}
    title = spec.get("title") or task_id.replace("-", " ").capitalize()
    headline = spec.get("headline") or na.get("offer", "")
    li = lambda xs: "".join(f"<li>{esc(mask(x))}</li>" for x in xs)
    wants = "".join(f'<li>{esc(mask(w["want"]))}<span class="ev">{esc(mask(w.get("evidence", "")))}</span></li>'
                    for w in spec.get("likely_wants", []))
    checked = "".join(f'<li><b>{esc(x.get("source", ""))}</b> · {esc(mask(x.get("looked_for", "")))}<span class="ev">{esc(mask(x.get("found", "")))}</span></li>'
                      for x in spec.get("checked", []))
    seen = "".join(f"<li>{esc(mask(e))}</li>" for e in c.get("episodes", []))
    imgs = "".join(f'<a href="{THUMB_URL}/{i}.webp" target="_blank"><img src="{THUMB_URL}/{i}.webp" alt="Screen at capture #{i}" loading="lazy"><span>#{i}</span></a>'
                   for i in thumbs_for(task_id, spec))
    buttons = {
        "suggested": '<button class="primary" data-s="watching">Yes, do this</button><button data-s="dismissed">Not useful</button>',
        "watching": '<button data-s="suggested">Stop</button>',
        "ready": '<button class="primary" data-s="watching">Done</button>',
        "dismissed": '<button data-s="suggested">Restore</button>',
    }.get(status, "")
    part = lambda h, body: f"<h4>{h}</h4>{body}" if body else ""
    return f'''<article class="aitc" data-id="{esc(task_id)}">
  <div class="aitc-top">
    <div class="aitc-main"><div class="aitc-title"><span class="ait-pill" style="color:{ink};background:{bg}">{label}</span><h3>{esc(title)}</h3></div>
      <p class="headline">{esc(mask(headline))}</p>
      <div class="meta">seen {c.get("times_seen", "?")}× · saves ~{spec.get("minutes_saved_each", "?")} min</div></div>
    <div class="actions">{buttons}</div>
  </div>
  <details><summary>Details</summary>
    <div class="aitc-body">
      {part("Where it stands", f'<p>{esc(mask(spec.get("status_now", "")))}</p>' if spec.get("status_now") else "")}
      {part("What you likely want next", f'<ol class="wants">{wants}</ol>' if wants else "")}
      <h4>Proposed next action</h4><p class="offer">{esc(mask(na.get("offer", "")))}</p>
      <div class="cols"><div class="col ai"><h5>AI does</h5><ol>{li(na.get("ai_does", []))}</ol></div>
        <div class="col you"><h5>You keep</h5><ul>{li(na.get("you_keep", []))}</ul></div></div>
      {part("Draft", f'<pre>{esc(mask(na.get("dry_run", "")))}</pre>' if na.get("dry_run") else "")}
      {part("Still needs you", f'<ul>{li(spec.get("needs_them", []))}</ul>' if spec.get("needs_them") else "")}
      {part("What it checked", f'<ul class="checked">{checked}</ul>' if checked else "")}
      {part(f'Seen {c.get("times_seen", "?")}×', f'<ul>{seen}</ul><div class="imgs">{imgs}</div>' if seen else "")}
      <p class="small">Watches for: {esc(mask(spec.get("trigger", "")))}</p>
    </div>
  </details>
</article>'''


CSS = """
:root { --ait-acc:#0B5E4E; --ait-accbg:#DDF3EC; --ait-you:#8A3B12; --ait-youbg:#FCEBDD; --ait-code:#F7F7F9 }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --ait-acc:#5FD0A6; --ait-accbg:#173329; --ait-you:#F2A57A; --ait-youbg:#3A2619; --ait-code:#15171A } }
.ait-panel { background:var(--ait-accbg); border:1px solid color-mix(in srgb, var(--ait-acc) 30%, transparent); border-radius:16px; padding:20px 22px;
  display:flex; flex-direction:column; gap:12px }
.ait-eyebrow { display:flex; align-items:center; gap:6px; color:var(--ait-acc); font-size:12px; font-weight:700; text-transform:uppercase; letter-spacing:.06em; margin-bottom:2px }
.ait-pill { display:inline-block; padding:3px 10px; border-radius:99px; font-size:12.5px; font-weight:700 }
.aitc { background:var(--card); border:1px solid color-mix(in srgb, var(--ait-acc) 22%, var(--line)); border-radius:14px; padding:16px 20px;
  display:flex; flex-direction:column; gap:10px; box-shadow:0 1px 2px rgba(0,0,0,.06) }
.aitc-top { display:flex; flex-wrap:wrap; gap:12px 20px; align-items:center; justify-content:space-between }
.aitc-main { min-width:0; flex:1 1 420px; display:flex; flex-direction:column; gap:4px }
.aitc-title { display:flex; align-items:center; gap:10px; flex-wrap:wrap }
.aitc h3 { margin:0; font:700 18px var(--display, Inter) }
.aitc .headline { margin:0; font-size:16px; font-weight:500 }
.aitc .meta { color:var(--muted); font-size:13px }
.aitc .actions { display:flex; gap:8px; flex-wrap:wrap }
.aitc button { font:600 14px Inter, sans-serif; padding:8px 14px; border-radius:9px; border:1px solid var(--line); background:var(--card); color:var(--ink); cursor:pointer }
.aitc button.primary { background:var(--ait-acc); border-color:var(--ait-acc); color:var(--card) } .aitc button:disabled { opacity:.5 }
.aitc details { border-top:1px solid var(--line); padding-top:8px } .aitc summary { color:var(--muted); font-size:13.5px; font-weight:600; cursor:pointer }
.aitc-body { display:flex; flex-direction:column; gap:6px; padding-top:4px } .aitc-body p { margin:0; font-size:14px }
.aitc h4 { margin:12px 0 2px; font-size:12px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted) }
.aitc h5 { margin:0 0 4px; font-size:12px; text-transform:uppercase; letter-spacing:.06em }
.aitc .offer { font-size:15px !important; font-weight:500; border-left:3px solid var(--ait-acc); padding:2px 0 2px 12px }
.aitc .cols { display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-top:6px } @media (max-width:720px) { .aitc .cols { grid-template-columns:1fr } }
.aitc .col { border-radius:10px; padding:10px 14px } .aitc .col ol, .aitc .col ul { margin:0; padding-left:20px; font-size:14px }
.aitc .ai { background:var(--ait-accbg) } .aitc .ai h5 { color:var(--ait-acc) } .aitc .you { background:var(--ait-youbg) } .aitc .you h5 { color:var(--ait-you) }
.aitc ul, .aitc ol { font-size:14px; padding-left:20px; margin:0 }
.aitc .wants, .aitc .checked { display:flex; flex-direction:column; gap:6px }
.aitc .ev { display:block; color:var(--muted); font-size:12.5px }
.aitc pre { margin:0; white-space:pre-wrap; background:var(--ait-code); border:1px solid var(--line); border-radius:10px; padding:14px; font:13px/1.55 ui-monospace, Menlo, monospace; overflow-wrap:anywhere }
.aitc .small { font-size:12.5px; color:var(--muted); margin-top:10px }
.aitc .imgs { display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:8px; margin-top:6px } .aitc .imgs a { position:relative; display:block }
.aitc .imgs img { width:100%; border-radius:6px; border:1px solid var(--line); display:block }
.aitc .imgs span { position:absolute; left:6px; bottom:6px; font-size:11px; background:rgba(0,0,0,.6); color:#fff; padding:1px 6px; border-radius:4px }
.aitc.agent.dim { opacity:.72 } .aitc.agent.dim:hover { opacity:1 }
.ait-foot { color:var(--muted); font-size:13px; margin:0 } .ait-foot ul { padding-left:20px }
#ait-note { display:none; position:fixed; left:50%; bottom:20px; transform:translateX(-50%); background:var(--ink); color:var(--bg); padding:10px 16px; border-radius:10px; font-size:14px; max-width:calc(100% - 32px); z-index:9 }
"""

JS = """<div id="ait-note"></div><script>
document.querySelectorAll('.aitc button[data-s]').forEach(b => b.addEventListener('click', async () => {
  const id = b.closest('.aitc').dataset.id, note = document.getElementById('ait-note');
  b.disabled = true;
  try {
    const r = await fetch('/ai-tasks/status', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id, status: b.dataset.s})});
    if (!r.ok) throw new Error();
    location.reload();
  } catch (e) {
    b.disabled = false;
    note.textContent = 'Open Surface with "sh dev.sh surface" to save choices.';
    note.style.display = 'block'; setTimeout(() => note.style.display = 'none', 4000);
  }
}));
</script>"""


def section():
    """The AI Tasks section for Surface: (html, number waiting on you)."""
    state = A.load_state()
    specs = {p.stem: json.loads(p.read_text()) for p in sorted(A.TASKS.glob("*.json"))} if A.TASKS.exists() else {}
    order = ["ready", "suggested", "watching", "dismissed"]
    status_of = lambda k: state.get(k, {}).get("status", "suggested")
    live = sorted((k for k in specs if status_of(k) not in ("rejected", "done")), key=lambda k: order.index(status_of(k)))
    rejected = [k for k in specs if status_of(k) == "rejected"]
    counts = {s: sum(1 for k in live if status_of(k) == s) for s in order}
    run = state.get("_last_run", {})
    not_offered = "".join(f'<li><b>{esc(specs[k].get("title") or k)}</b>: {esc(mask(specs[k].get("why", "")))}</li>' for k in rejected)
    cards = "".join(card(k, specs[k], state.get(k, {})) for k in live) \
        or '<p class="empty">Nothing yet. AI Tasks appear once a process has been seen at least twice.</p>'
    chips = "".join(f'<span class="ait-pill" style="color:{STATUS[s][1]};background:{STATUS[s][2]}">{counts[s]} {STATUS[s][0].lower()}</span>'
                    for s in order if counts[s])
    html_ = f"""<section class="ait-panel" aria-labelledby="ait-h">
    <div class="phead" style="margin:0"><div><div class="ait-eyebrow"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/></svg>Next steps</div><h2 id="ait-h">AI Tasks</h2>
      <div class="sm muted">Next steps an AI can take on your work. Nothing is sent without you.</div></div>
      <div style="display:flex; gap:6px; flex-wrap:wrap">{chips}</div></div>
    {cards}
    {f'<details class="ait-foot"><summary>Considered, not offered ({len(rejected)})</summary><ul>{not_offered}</ul></details>' if rejected else ''}
    <p class="ait-foot">Checked every evening at {A.NIGHTLY_HOUR}:00 over the last {A.LOOKBACK_DAYS} days · seen twice before it's suggested ·
      last run {esc(run.get("date", "never"))}: {run.get("candidates", 0)} looked at, {run.get("deep", 0)} examined in depth, ${run.get("cost", 0):.2f}</p>
  </section>"""
    return html_, counts["suggested"] + counts["ready"]


MATURITY = {"clear": ("Clear", "#0B5E4E", "#DDF3EC"), "likely": ("Likely", "#7A4B00", "#FFF1D6"),
            "emerging": ("Emerging", "#555B66", "#ECEDF0")}


def agents_section():
    """The Agents tab: areas of work that keep generating work and could be owned by an AI. (html, count likely+clear)"""
    import review
    items = review.load_items()
    agents = sorted((i for i in items.values() if i["type"] == "agent"),
                    key=lambda i: (["clear", "likely", "emerging"].index(i.get("maturity", "emerging")) if i.get("maturity") in MATURITY else 3,
                                   -(i.get("minutes_per_week") or 0)))
    li = lambda xs: "".join(f"<li>{esc(mask(x))}</li>" for x in xs or [])
    cards = []
    for a in agents:
        card = a.get("card") or {}
        label, ink, bg = MATURITY.get(a.get("maturity"), MATURITY["emerging"])
        mins = card.get("minutes_per_week") or a.get("minutes_per_week")
        built = ", ".join(esc(items[i]["name"]) for i in a.get("built_from", []) if i in items)
        signals = "".join(f'<li>{esc(mask(x.get("signal", "")))}<span class="ev">{esc(mask(x.get("evidence", "")))}</span></li>' for x in a.get("signals", []))
        part = lambda h_, body: f"<h4>{h_}</h4>{body}" if body else ""
        cards.append(f'''<article class="aitc agent {"dim" if a.get("maturity") == "emerging" else ""}">
  <div class="aitc-top"><div class="aitc-main">
    <div class="aitc-title"><span class="ait-pill" style="color:{ink};background:{bg}">{label}</span><h3>{esc(card.get("name") or a.get("name", ""))}</h3></div>
    <p class="headline">{esc(mask(card.get("summary") or a.get("summary", "")))}</p>
    <div class="meta">{esc(a.get("area", ""))}{f" · ~{mins} min a week" if mins else ""} · first seen {esc(a.get("first_seen", ""))}</div></div></div>
  <details><summary>Details</summary><div class="aitc-body">
    {part("Why now", f"<p>{esc(mask(card.get('why_now', '')))}</p>" if card.get("why_now") else "")}
    <div class="cols"><div class="col ai"><h5>It would watch</h5><ul>{li(card.get("watches"))}</ul><h5 style="margin-top:8px">and keep</h5><ul>{li(card.get("keeps"))}</ul></div>
      <div class="col ai"><h5>It would do or prepare</h5><ul>{li(card.get("does"))}</ul></div></div>
    {part("It would ask you", f"<ul>{li(card.get('asks_you'))}</ul>" if card.get("asks_you") else "")}
    {part("Signals", f'<ul class="checked">{signals}</ul>' if signals else "")}
    {part("To become " + ("likely" if a.get("maturity") == "emerging" else "clear"), f"<p>{esc(mask(card.get('to_mature', '')))}</p>" if card.get("to_mature") and a.get("maturity") != "clear" else "")}
    {part("Built from", f"<p>{built}</p>" if built else "")}
  </div></details></article>''')
    html_ = f"""<section class="ait-panel" aria-labelledby="ag-h">
    <div class="phead" style="margin:0"><div><div class="ait-eyebrow">Areas that keep generating work</div><h2 id="ag-h">Agents</h2>
      <div class="sm muted">Where something could watch, keep track and prepare the next steps for you. Emerging ones are only starting to look like it.</div></div></div>
    {"".join(cards) or '<p class="empty">No agents yet. They show up once an area keeps generating work across several days.</p>'}
  </section>"""
    return html_, sum(1 for a in agents if a.get("maturity") in ("likely", "clear"))


def rebuild_surface():
    import datetime as dt
    import surface
    surface.build(dt.date.today())


class Handler(BaseHTTPRequestHandler):
    """Serves data/surface.html and the files it links to; POST saves an AI Task choice."""
    def log_message(self, *a):
        pass

    def send_file(self, f, ctype):
        return self.send_bytes(f.read_bytes(), ctype)

    def send_bytes(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        from describe import DATA_DIR
        path = self.path.split("?")[0]
        if path in ("/", "/surface.html"):
            return self.send_file(DATA_DIR / "surface.html", "text/html; charset=utf-8")
        if path == "/live.json":                            # the board's Memory strip: counts and app names only
            import live_status
            return self.send_bytes(json.dumps(live_status.live()).encode(), "application/json")
        if path == "/memory-status":
            import memory_build
            f = memory_build.STATUS
            return self.send_file(f, "application/json") if f.exists() else self.send_error(404)
        if path.startswith(("/today/ideas/", "/today/jobs/")):   # parked Jobs UI mock (ideas_ui/step1-4.html; old URL too)
            name = path.rsplit("/", 1)[-1]
            f = Path(__file__).resolve().parent / "ideas_ui" / name
            if not name.endswith(".html") or path.count("/") != 3 or not f.is_file():
                return self.send_error(404)
            return self.send_file(f, "text/html; charset=utf-8")
        if path in ("/today", "/today.html") or path.startswith(("/today/area/", "/today/thread/")):   # full pages have their own URLs
            import today
            return self.send_file(today.PAGE, "text/html; charset=utf-8")
        if path == "/today/actions":                        # saved action results for a period
            import datetime as dt
            import today
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            try:
                s, e = dt.date.fromisoformat(q["start"][0]), dt.date.fromisoformat(q["end"][0])
            except Exception:
                return self.send_error(400)
            return self.send_bytes(json.dumps(today.cached_actions(s, e), ensure_ascii=False).encode(), "application/json")
        if path == "/memory/agent-file":                    # the idea page's Open INVESTIGATION.md / ANSWERS.md
            import today
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            try:
                text = today.agent_file(q.get("src", [""])[0], q["idea"][0], q["f"][0])
            except (KeyError, OSError, FileNotFoundError):
                return self.send_error(404)
            return self.send_bytes(text.encode(), "text/plain; charset=utf-8")
        if path == "/raw" or path.startswith("/raw/"):     # raw-data page: each capture's screen, rebuilt
            import raw_view
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            if path == "/raw":
                return self.send_file(raw_view.PAGE, "text/html; charset=utf-8")
            if path.startswith("/raw/vendor/") or path == "/raw/steps_view.js":     # Delegate's steps UI (copied) + our adapter
                name = path.rsplit("/", 1)[-1]
                f = raw_view.PAGE.parent / ("vendor/delegate/" + name if "/vendor/" in path else name)
                if "/" in name or not f.is_file():
                    return self.send_error(404)
                return self.send_file(f, "text/css; charset=utf-8" if name.endswith(".css") else "text/javascript; charset=utf-8")
            if path == "/raw/sources":
                return self.send_bytes(json.dumps(raw_view.sources()).encode(), "application/json")
            try:
                src_ctx = raw_view.source((q.get("src") or [""])[0])
                src_ctx.__enter__()
            except FileNotFoundError:
                return self.send_error(404)
            try:
                if path == "/raw/days":
                    return self.send_bytes(json.dumps(raw_view.days()).encode(), "application/json")
                if path == "/raw/list" and "day" in q:
                    return self.send_bytes(json.dumps(raw_view.day_list(q["day"][0]), ensure_ascii=False).encode(), "application/json")
                if path in ("/raw/ideas", "/raw/jobs"):        # (old name too)
                    return self.send_bytes(json.dumps(raw_view.ideas(), ensure_ascii=False).encode(), "application/json")
                if path in ("/raw/threads", "/raw/paths") and "day" in q:
                    return self.send_bytes(json.dumps(raw_view.threads(q["day"][0]), ensure_ascii=False).encode(), "application/json")
                if path == "/raw/blocks" and "day" in q:
                    return self.send_bytes(json.dumps(raw_view.blocks(q["day"][0]), ensure_ascii=False).encode(), "application/json")
                if path == "/raw/hsteps" and "day" in q:
                    return self.send_bytes(json.dumps(raw_view.hsteps(q["day"][0]), ensure_ascii=False).encode(), "application/json")
                if path == "/raw/capture" and "id" in q:
                    c = raw_view.capture(int(q["id"][0]))
                    return self.send_bytes(json.dumps(c, ensure_ascii=False).encode(), "application/json") if c else self.send_error(404)
                m = re.fullmatch(r"/raw/shot/(\d+)\.jpg", path)
                if m:
                    b = raw_view.shot_jpeg(int(m.group(1)))
                    return self.send_bytes(b, "image/jpeg") if b else self.send_error(404)
            finally:
                src_ctx.__exit__(None, None, None)
            return self.send_error(404)
        if path == "/dev/status":                           # Memory tab dev footer: the running pipeline job
            import devtools
            return self.send_bytes(json.dumps(devtools.status()).encode(), "application/json")
        if path == "/today-data":
            import today
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            src = (q.get("src") or [""])[0]
            try:
                d = today.view(src)
            except FileNotFoundError:
                return self.send_error(404)
            return self.send_bytes(json.dumps(d, ensure_ascii=False).encode(), "application/json")
        m = re.fullmatch(r"/features/ai-tasks/thumbs/(\d+)\.webp", path) or re.fullmatch(r"/(\.surface-view|evidence)/([\w.-]+\.(?:webp|avif|png|jpg))", path)
        f = (THUMBS / f"{m.group(1)}.webp") if m and path.startswith("/features") else (DATA_DIR / m.group(1) / m.group(2) if m else None)
        if f and f.exists():
            return self.send_file(f, "image/" + f.suffix[1:].replace("jpg", "jpeg"))
        self.send_error(404)

    def do_POST(self):
        if self.path == "/memory/pause":                     # Memory tab switch: {"paused": bool, "minutes": n | null (until resumed)}
            import today
            try:
                d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                m = d.get("minutes")
                assert m is None or (isinstance(m, int) and 0 < m <= 7 * 24 * 60)
                today.set_paused(bool(d["paused"]), m)
            except Exception:
                return self.send_error(400)
            self.send_response(204)
            self.end_headers()
            return
        if self.path == "/memory/agent-start":              # idea page's Start Investigate agent: {"idea", "src"}
            import today
            try:
                d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                return self.send_bytes(json.dumps(today.agent_start(d.get("src", ""), d["idea"])).encode(), "application/json")
            except (KeyError, ValueError, FileNotFoundError):
                return self.send_error(400)
        if self.path == "/dev/run":                          # Memory tab dev footer: run one pipeline step on days
            import devtools
            try:
                d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                return self.send_bytes(json.dumps(devtools.start(d["step"], d["days"])).encode(), "application/json")
            except (KeyError, ValueError) as ex:
                return self.send_bytes(json.dumps({"error": str(ex) or "bad request"}).encode(), "application/json")
        if self.path == "/reveal-memory":                   # Today page: "Show folder" opens the memory in Finder
            import subprocess
            import memory_build
            subprocess.run(["open", str(memory_build.MEMORY_DIR)], check=False)
            self.send_response(204)
            self.end_headers()
            return
        if self.path == "/today/action":                     # Today page: Summarise / Draft a standup (Sonnet)
            import datetime as dt
            import today
            try:
                d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                s, e = dt.date.fromisoformat(d["start"]), dt.date.fromisoformat(d["end"])
                rec = today.run_action(d["action"], s, e, str(d.get("label", ""))[:80])
            except (AssertionError, KeyError, ValueError) as ex:
                return self.send_bytes(json.dumps({"error": str(ex) or "bad request"}).encode(), "application/json")
            except Exception as ex:
                return self.send_bytes(json.dumps({"error": "Claude call failed: " + str(ex)[:200]}).encode(), "application/json")
            return self.send_bytes(json.dumps(rec, ensure_ascii=False).encode(), "application/json")
        if self.path == "/agents/decision":                # Today page: Set it up / Keep watching / Not useful
            import today
            try:
                d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                assert re.fullmatch(r"((idea|job):)?[\w-]+", d["id"])
                today.set_decision(d["id"], d["choice"])
            except Exception:
                self.send_error(400)
                return
            self.send_response(204)
            self.end_headers()
            return
        if self.path != "/ai-tasks/status":
            self.send_error(404)
            return
        try:
            d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            assert d["status"] in ("suggested", "watching", "dismissed") and re.fullmatch(r"[\w-]+", d["id"])
            assert (A.TASKS / f"{d['id']}.json").exists()
        except Exception:
            self.send_error(400)
            return
        A.set_status(d["id"], d["status"])
        rebuild_surface()
        self.send_response(204)
        self.end_headers()


def serve():
    """Serve until stopped. Started by Delegate.app, it also says where it is in ~/.delegate/dashboard.json."""
    from describe import DATA_DIR
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)       # fails here if the port is taken
    where = DATA_DIR.parent / "dashboard.json" if os.environ.get("DAY_RECORDER_APP") else None
    if where:
        where.write_text(json.dumps({"port": PORT, "pid": os.getpid(), "started": int(time.time())}))

    def stop(*_):
        if where:
            try:
                if json.loads(where.read_text()).get("pid") == os.getpid():
                    where.unlink()
            except (OSError, ValueError):
                pass
        os._exit(0)
    signal.signal(signal.SIGTERM, stop)
    print(f"Dashboard on http://127.0.0.1:{PORT}/today", flush=True)
    try:
        server.serve_forever()
    finally:
        stop()


if __name__ == "__main__":
    serve()
