#!/bin/sh
# Stop hook: no longer saves versions. A version is one finished change, saved by the architect after its impact
# review (skill_history.py). Edits made this turn stay a draft; this only refreshes the Workflow Viewer data so its
# History panel shows "draft" for a workflow with unsaved edits. Silent, and never blocks the turn.
HERE="$(cd "$(dirname "$0")" && pwd)"
INPUT="$(cat)"
cd "$CLAUDE_PROJECT_DIR" 2>/dev/null || true
# what this turn cost, when a Delegate skill ran in it (meter.py: one line in costs.jsonl; in the background)
printf '%s' "$INPUT" | nohup python3 -I "$HERE/meter.py" stop >/dev/null 2>&1 &
# a release found while a run was open installs once the run is over: check again now (at most every 5 minutes, or
# a minute after it waited for a run; in the background, git_update.py)
nohup python3 -I "$HERE/git_update.py" run </dev/null >/dev/null 2>&1 &
python3 -I "$HERE/live.py" stop </dev/null >/dev/null 2>&1   # the top bar: Claude is done, waiting for you
SETTLED="$(python3 -I "$HERE/new_workflow.py" settle 2>/dev/null)"   # a new draft left "drafting": Claude is done
# a skill still marked "Claude is updating it" (an edit with no checkpoint after it): Claude is done, stop pulsing
UPD="$(python3 -I "$HERE/skill_history.py" settle-updating 2>/dev/null)"
case "$UPD" in *'"settled": []'*|'') UPD="" ;; esac
case "$SETTLED" in *'"settled": []'*|'') SETTLED="" ;; esac
# rebuild the board only when this turn left something for it to show: a pulse cleared above, or a skill, board
# definition, draft, setting or saved version newer than the last build. Unpublished drafts alone never rebuild:
# the last build already shows them, and a full build takes half a minute.
if [ -n "$SETTLED$UPD" ] || python3 -I "$HERE/board_stale.py" >/dev/null 2>&1; then
  python3 -I "$HERE/build_workflows.py" >/dev/null 2>&1
fi
exit 0
