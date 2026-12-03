#!/bin/sh
# Quick loop for working on the recorder (v1, ~/.day-recorder). Edit the .py files in plugin/mac, then:
#   sh dev.sh reload        restart the recorder with your changes (no rebuild, permissions kept)
#   sh dev.sh log           follow the live log (Ctrl-C to stop)
#   sh dev.sh events [n]    the latest n events (default 25) as a table
#   sh dev.sh speech [n]    the latest n spoken lines: who, where from (tab / window), how we know
#   sh dev.sh inspect       what it would store for the screen right now (saves nothing)
#   sh dev.sh shots on|off  keep screenshots of real actions (default on; deleted after 21 days unless evidence)
#   sh dev.sh surface [--analyze]  weekly Surface page from your data (--analyze finds workflows first)
#   sh dev.sh cleanup [d]   delete screenshots older than d days (default 21), except workflow evidence
#   sh dev.sh view [n]      HTML page: last n captures, screenshot next to the text sent to an LLM
#   sh dev.sh steps [n]     send the last n captures to Claude Haiku as one bundle; show its step log + cost
#   sh dev.sh pause|resume  same as the menu
#   sh dev.sh digest        build today's digest
#   sh dev.sh link          point the installed app at this folder (done once after install.sh)
# Only changes to macos/*.swift need `sh install.sh --yes` (permissions are kept: local signing certificate).
SRC=$(cd "$(dirname "$0")/../plugin/mac" && pwd)   # the app's code (this folder is only its dev tools)
BASE="$HOME/.day-recorder"
PY="$BASE/.venv/bin/python"
export DAY_RECORDER_DATA="$BASE/data"

case "$1" in
  reload)
    python3 -c "import ast,sys; [ast.parse(open(f).read(), f) for f in sys.argv[1:]]" \
      "$SRC/recorder.py" "$SRC/describe.py" "$SRC/digest.py" || { echo "Syntax error: not reloaded."; exit 1; }
    pkill -TERM -f "$BASE/app/recorder.py" && echo "Recorder restarting with your changes (about 5s)…"
    sleep 6; tail -4 "$BASE/logs/recorder.log" ;;
  log) tail -f "$BASE/logs/recorder.log" ;;
  events)
    sqlite3 -header -column "$BASE/data/events.db" "select strftime('%H:%M:%S', ts, 'unixepoch', 'localtime') as time, kind,
      substr(app,1,16) as app, substr(coalesce(title,''),1,28) as window, coalesce(trigger, detail, '') as trigger,
      substr(coalesce(target,''),1,32) as clicked, substr(replace(coalesce(near_text,''), char(10), ' '),1,60) as near_text
      from events order by id desc limit ${2:-25}" ;;
  speech)   # the latest n spoken lines (default 30): who, how we know where from, tab / window, text
    sqlite3 -header -column "$BASE/data/events.db" "select strftime('%H:%M:%S', ts, 'unixepoch', 'localtime') as time,
      substr(app,1,14) as app, target as who, how, substr(coalesce(title,''),1,40) as source,
      substr(coalesce(url,''),1,44) as url, substr(detail,1,70) as text
      from events where kind='speech' order by ts desc limit ${2:-30}" ;;
  inspect) "$PY" "$SRC/inspect_screen.py" ;;
  layout) "$PY" "$SRC/layout.py" ;;
  view) "$PY" "$SRC/view.py" "${2:-40}" && open "$BASE/data/view.html" ;;
  steps) set -a; . "$BASE/env"; set +a; "$PY" "$SRC/steps.py" "${2:-40}" && "$PY" "$SRC/view.py" "${2:-40}" >/dev/null && open "$BASE/data/view.html" ;;
  shots)  # screenshots of real actions are kept (for showing workflows) unless switched off
    if [ "$2" = "off" ]; then touch "$BASE/data/no-screenshots"; echo "screenshots: not kept"
    else rm -f "$BASE/data/no-screenshots"; echo "screenshots: kept in $BASE/data/shots, cleaned up weekly"; fi
    du -sh "$BASE/data/shots" 2>/dev/null ;;
  cleanup) "$PY" "$SRC/cleanup.py" "${2:-21}" ;;
  stored) "$PY" "$SRC/stored.py" "${2:-60}" && open "$BASE/data/stored.html" ;;
  workflows) set -a; . "$BASE/env"; set +a; "$PY" "$SRC/workflows.py" ${2:-} ;;
  surface)  # Surface, served locally so the AI Tasks buttons can save
    shift; set -a; . "$BASE/env"; set +a
    (cd "$SRC" && DAY_RECORDER_DATA="$BASE/data" "$PY" surface.py "$@") || exit 1
    if ! curl -s -o /dev/null http://127.0.0.1:8971/; then
      (cd "$SRC" && DAY_RECORDER_DATA="$BASE/data" nohup "$PY" ai_tasks_page.py serve >"$BASE/logs/surface-server.log" 2>&1 &)
      sleep 1
    fi
    open http://127.0.0.1:8971/ ;;
  screen)   # the whole screen as stored for the latest capture (or capture id $2)
    "$PY" - "$BASE/data/events.db" "${2:-}" <<'PYEOF'
import json, sqlite3, sys
con = sqlite3.connect(sys.argv[1])
q = "select id, datetime(ts,'unixepoch','localtime'), trigger, app, screen from events where screen is not null"
row = con.execute(q + (" and id=?" if sys.argv[2] else " order by id desc limit 1"), ((int(sys.argv[2]),) if sys.argv[2] else ())).fetchone()
print(f"capture {row[0]} at {row[1]}: {row[2]} in {row[3]}")
for w in json.loads(row[4]):
    ch = "new window" if w.get("new_window") else f"+{len(w.get('added', []))} lines, -{w.get('removed', 0)}"
    print(f"\n[{w['app']}] {w['title'][:70]}  ({len(w['lines'])} lines; {ch})")
    for l in w.get("added", [])[:8]:
        print("   +", l[:110])
PYEOF
    ;;
  ai-tasks)  # "ai-tasks run": run tonight's AI Tasks check now, then open Surface
    set -a; . "$BASE/env"; set +a
    (cd "$SRC" && DAY_RECORDER_DATA="$BASE/data" "$PY" ai_tasks.py run) && "$0" surface ;;
  pause) touch "$BASE/data/paused"; echo paused ;;
  resume) rm -f "$BASE/data/paused"; echo resumed ;;
  digest) shift; "$BASE/digest" "$@" ;;
  link) for f in *.py; do ln -sf "$SRC/$f" "$BASE/app/$f"; done; echo linked ;;
  *) sed -n '2,10p' "$0" ;;
esac
