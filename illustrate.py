"""Small storyboard-style illustrations of a workflow step (SVG), drawn from what we know
about the step (app, kind of action, the control or item involved), not from the pixels.

    svg = step_svg(app="Outlook", kind="click", label="Reply all")

Kinds: read · click · notes · compare · write · (default) generic window
Colours come from CSS variables on the page (--ill-*), so they follow light/dark mode.
"""

from html import escape

W, H = 320, 200
APP_COLOURS = {"Outlook": "#0f6cbd", "Gmail": "#d93025", "Notion": "#37352f", "Chrome": "#5f6368",
               "Slack": "#4a154b", "Excel": "#107c41", "Xero": "#13b5ea", "Salesforce": "#0b5cab"}


def _window(app, body, colour=None):
    c = colour or APP_COLOURS.get(app, "#5f6368")
    return f"""<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{escape(app)}">
  <rect x="6" y="6" width="{W-12}" height="{H-12}" rx="12" class="ill-win"/>
  <rect x="6" y="6" width="{W-12}" height="30" rx="12" class="ill-bar"/><rect x="6" y="24" width="{W-12}" height="12" class="ill-bar"/>
  <circle cx="24" cy="21" r="4" class="ill-dot"/><circle cx="37" cy="21" r="4" class="ill-dot"/><circle cx="50" cy="21" r="4" class="ill-dot"/>
  <rect x="{W/2-44}" y="13" width="88" height="16" rx="8" fill="{c}"/>
  <text x="{W/2}" y="25" text-anchor="middle" class="ill-app">{escape(app)}</text>
  {body}
</svg>"""


def _lines(x, y, widths, gap=12, cls="ill-line"):
    return "".join(f'<rect x="{x}" y="{y + i*gap}" width="{w}" height="5" rx="2.5" class="{cls}"/>' for i, w in enumerate(widths))


def _cursor(x, y):
    return (f'<path d="M{x} {y} l0 20 l5 -5 l4 9 l4 -2 l-4 -9 l7 0 z" class="ill-cursor"/>')


def _pill(x, y, text, accent=False, w=None):
    w = w or 14 + 6.2 * len(text)
    cls = "ill-pill-on" if accent else "ill-pill"
    tcls = "ill-pill-on-t" if accent else "ill-pill-t"
    return (f'<rect x="{x}" y="{y}" width="{w}" height="20" rx="10" class="{cls}"/>'
            f'<text x="{x + w/2}" y="{y + 14}" text-anchor="middle" class="{tcls}">{escape(text)}</text>'), w


def read(app, label=None, note=None):
    body = f"""
  <rect x="26" y="50" width="200" height="132" rx="8" class="ill-card"/>
  <circle cx="44" cy="66" r="8" class="ill-avatar"/>{_lines(58, 61, [90])}{_lines(58, 71, [60], cls="ill-line-soft")}
  {_lines(38, 92, [170, 160, 176, 120, 150, 90], gap=11)}
  <rect x="38" y="160" width="74" height="16" rx="4" class="ill-chip"/><text x="75" y="172" text-anchor="middle" class="ill-small">{escape(label or "attachment")}</text>
  <g transform="translate(246 82)"><ellipse cx="24" cy="24" rx="26" ry="16" class="ill-eye"/><circle cx="24" cy="24" r="8" class="ill-accent"/></g>
  <text x="270" y="142" text-anchor="middle" class="ill-big">{escape(note or "")}</text>"""
    return _window(app, body)


def click(app, label="Button", note=None):
    p1, w1 = _pill(40, 58, "Reply")
    p2, w2 = _pill(40 + w1 + 8, 58, label, accent=True)
    p3, _ = _pill(40 + w1 + w2 + 16, 58, "Forward")
    cx = 40 + w1 + 8 + w2 / 2
    body = f"""
  <rect x="26" y="48" width="{W-52}" height="40" rx="8" class="ill-card"/>{p1}{p2}{p3}
  <ellipse cx="{cx}" cy="68" rx="{w2/2 + 12}" ry="19" class="ill-ring"/>
  {_cursor(cx + 6, 70)}
  <rect x="26" y="100" width="{W-52}" height="80" rx="8" class="ill-card"/>
  <rect x="40" y="114" width="6" height="14" class="ill-accent"/>{_lines(52, 118, [150], cls="ill-line-dark")}
  {_lines(40, 140, [220, 200, 140], gap=11, cls="ill-line-soft")}
  <text x="{W-40}" y="124" text-anchor="end" class="ill-small">{escape(note or "")}</text>"""
    return _window(app, body)


def notes(app, label="Item", note=None):
    items = ["", "", label, ""]
    rows = ""
    for i, t in enumerate(items):
        y = 78 + i * 24
        on = bool(t)
        rows += f'<rect x="44" y="{y}" width="10" height="10" rx="2" class="{"ill-accent" if on else "ill-box"}"/>'
        if on:
            rows += (f'<rect x="38" y="{y-7}" width="{W-90}" height="24" rx="6" class="ill-hl"/>'
                     f'<rect x="44" y="{y}" width="10" height="10" rx="2" class="ill-accent"/>'
                     f'<text x="62" y="{y+10}" class="ill-item">{escape(t)}</text>')
        else:
            rows += f'<rect x="62" y="{y+2}" width="{[150, 120, 0, 170][i]}" height="6" rx="3" class="ill-line"/>'
    body = f"""
  <rect x="26" y="48" width="{W-52}" height="136" rx="8" class="ill-card"/>
  <rect x="40" y="58" width="120" height="9" rx="4" class="ill-line-dark"/>
  {rows}{_cursor(W-88, 132)}
  <text x="{W-40}" y="176" text-anchor="end" class="ill-small">{escape(note or "")}</text>"""
    return _window(app, body)


def compare(app, label="4 options", note=None):
    cards = ""
    for i in range(4):
        x, y = 28 + (i % 2) * 64, 52 + (i // 2) * 64
        cards += (f'<rect x="{x}" y="{y}" width="56" height="56" rx="7" class="ill-card"/>'
                  f'<text x="{x+28}" y="{y+30}" text-anchor="middle" class="ill-price">£</text>'
                  f'{_lines(x+12, y+40, [32], cls="ill-line-soft")}')
    links = "".join(f'<path d="M{200} {72+i*22} h8" class="ill-link"/>{_lines(214, 70 + i*22, [70])}' for i in range(4))
    body = f"""
  {cards}
  <path d="M164 116 C 176 116, 178 116, 188 116" class="ill-arrow"/><path d="M184 110 l7 6 l-7 6" class="ill-arrow"/>
  <rect x="194" y="52" width="{W-220}" height="120" rx="8" class="ill-card ill-card-on"/>
  {links}
  <text x="{W/2}" y="190" text-anchor="middle" class="ill-small">{escape(label)}{(" · " + escape(note)) if note else ""}</text>"""
    return _window(app, body)


def write(app, label=None, note=None):
    body = f"""
  <rect x="26" y="48" width="{W-52}" height="136" rx="8" class="ill-card"/>
  {_lines(40, 60, [60], cls="ill-line-soft")}
  {_lines(40, 80, [230, 210, 120], gap=12, cls="ill-line-dark")}
  {_lines(40, 124, [200, 90], gap=12, cls="ill-line-dark")}
  <rect x="134" y="134" width="3" height="12" class="ill-accent"/>
  <g transform="translate(236 118) rotate(35)"><rect x="0" y="0" width="12" height="46" rx="3" class="ill-pen"/><path d="M0 46 l6 12 l6 -12 z" class="ill-pen-tip"/></g>
  {_lines(40, 160, [180], cls="ill-line-soft")}
  <text x="{W-40}" y="176" text-anchor="end" class="ill-big">{escape(note or "")}</text>"""
    return _window(app, body)


KINDS = {"read": read, "click": click, "notes": notes, "compare": compare, "write": write}


def step_svg(app, kind, label=None, note=None):
    return KINDS.get(kind, read)(app, label=label, note=note)


CSS = """
.ill svg { width: 100%; height: auto; display: block }
.ill-win { fill: var(--ill-win); stroke: var(--line); stroke-width: 1.5 }
.ill-bar { fill: var(--ill-bar) }
.ill-dot { fill: var(--ill-dot) }
.ill-app { font: 600 10.5px -apple-system, system-ui, sans-serif; fill: #fff }
.ill-card { fill: var(--ill-card); stroke: var(--line); stroke-width: 1.2 }
.ill-card-on { stroke: var(--accent); stroke-width: 2 }
.ill-line { fill: var(--ill-line) } .ill-line-soft { fill: var(--ill-line-soft) } .ill-line-dark { fill: var(--ill-line-dark) }
.ill-avatar { fill: var(--ill-line) }
.ill-chip { fill: var(--chip); stroke: var(--line) }
.ill-small { font: 10.5px -apple-system, system-ui, sans-serif; fill: var(--muted) }
.ill-big { font: 700 15px -apple-system, system-ui, sans-serif; fill: var(--accent) }
.ill-eye { fill: none; stroke: var(--accent); stroke-width: 3 }
.ill-accent { fill: var(--accent) }
.ill-pill { fill: var(--chip); stroke: var(--line) } .ill-pill-t { font: 600 10px -apple-system, system-ui, sans-serif; fill: var(--muted) }
.ill-pill-on { fill: var(--accent) } .ill-pill-on-t { font: 700 10px -apple-system, system-ui, sans-serif; fill: #fff }
.ill-ring { fill: none; stroke: var(--accent); stroke-width: 2.5; stroke-dasharray: 5 3 }
.ill-cursor { fill: var(--ink); stroke: var(--ill-win); stroke-width: 1.2 }
.ill-box { fill: none; stroke: var(--ill-line); stroke-width: 1.5 }
.ill-hl { fill: var(--accent-soft) }
.ill-item { font: 700 11.5px -apple-system, system-ui, sans-serif; fill: var(--accent) }
.ill-price { font: 700 18px -apple-system, system-ui, sans-serif; fill: var(--good) }
.ill-arrow { fill: none; stroke: var(--accent); stroke-width: 2.5; stroke-linecap: round; stroke-linejoin: round }
.ill-link { stroke: var(--accent); stroke-width: 3; stroke-linecap: round }
.ill-pen { fill: var(--ill-line-dark) } .ill-pen-tip { fill: var(--accent) }
"""
