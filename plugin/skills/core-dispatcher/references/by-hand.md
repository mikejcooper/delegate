# Front door: Changing items or settings by hand

Part of core-dispatcher (its SKILL.md says when to read this). Names in bold are sections of SKILL.md or of the
other files in this folder.

## Change items by hand
The user changes items or the **Run each item once** switch themselves, usually with a line the board's Inbox page copied. It runs nothing: it changes only the done list, the switch, and (for a delete) where the item's run traces are kept.
1. Take each workflow ID (`wf-` + 8 hex) or request ID (`dispatch-…`) from the request. None, for anything but the switch: ask for them and wait.
2. Make the change with `item_id.py` (it looks each item up; an ID with no done-list line comes back in `not_found`: say so):

   | Request | Command | What it means from then on |
   |---|---|---|
   | "skip wf-…" | `mark <wf>... --to skipped --run <run ID>` | linked by every trigger; runs again only when the user names its workflow ID |
   | "mark wf-… done" | `mark <wf>... --to done --run <run ID>` | linked, as handled |
   | "mark wf-… needs you" | `mark <wf>... --to needs --run <run ID>` | linked, shown as waiting on the user |
   | "mark wf-… not run" | `mark <wf>... --to notrun --run <run ID>` | run by the next trigger run that finds it, or by "run workflow … on wf-…" |
   | "delete wf-…" | `delete <wf>... --run <run ID>` | off the board; its run traces go to the traces folder's `.trash/`; a trigger that finds it again runs it as new |
   | "delete request dispatch-…" (a "Nothing new" row: its trigger kept nothing, or everything was already handled) | `delete-request <request ID>... --run <run ID>` | that request off the board (its trace to `.trash/`); no item or done list changes. A request that ran items is refused (`refused_ran_items`): say so, and that its items are deleted with "delete wf-…" |
   | "turn Run each item once on" / "off" | `setting --skip-done on` / `off` | on: items already handled are linked; off: they run again |
   | "turn Approve automatically on" / "off" | `setting --auto-approve on` / `off` | on: a real run's "Send it?" steps are answered yes; off: they wait on the Inbox as Needs you |
   | "turn Lean reads on" / "off" | `setting --lean-reads on` / `off` | on: a connection read reached by Chrome is done by a headless Haiku (SKILL.md, **Lean reads**), cheaper, the run still decides and writes; off (the default): the run reads the pages itself |

3. Say what changed, one line per item (or the switch's new value).

The switches are run settings, not items: changing one writes no step for an item and changes no done list.

## A case, by hand
A case workflow's case page and Cases tab copy one line per choice, `case <key> of workflow <name>: <what>` (with or
without "delegate"). Each is the user's choice for that one case, kept on it in the case file (decision 6): it never
edits the skill, and nothing outside changes, except what an approve runs. `<name>` finds the workflow as in **What to
run**; `<skill>` is its skill. Log one step on the request for each line, `{"type":"Case Changed","hand":true,
"wstep":null,"step":"case <key>","label":"<key>","result":"<what changed, in plain words>","status":"done"}`
(`Asked About` for an ask), then end it.

| `<what>` | Do |
|---|---|
| `at "<step>": handle it` (or `on its own`) / `ask me first` / `off` / `I'll do it` | `case_file.py set --skill <skill> --key <key> --step "<step>" --mode own\|ask\|off\|mine` (next to `paths.py`; a sub-step such as 2.1 by its own name). Its next run reads it; the runner holds a step set to ask for your yes and refuses any write at one that's off or yours. A step its kind always asks at starts on ask me first and can be switched for this case; an action under the skill's `## Always asks` still waits for your yes: say so when the switch reaches one |
| `at "<step>": note: <text>`, `note: <text>` | `set … --note "<text>"` (`--step` with it when given): kept for its next run, which follows it |
| `other way: <way>`, `usual path` | `set … --way "<way>"` (`--way path` for the usual one) |
| `kind: <kind>` | `set … --kind "<kind>"`: it starts again at that kind's first step |
| `close`, `reopen` | `set … --close` / `--reopen`: it drops off (or comes back to) the morning list |
| `approve` (or `answer wf-…: no` from the same card: **Answer a waiting run**) | `case_file.py waiting --skill <skill> --key <key>` gives the run it waits on you in; answer it yes exactly as **Answer a waiting run** (its line's reason: "approved on the case page"). `"wf": null`: say nothing waits on you for this case and why, and stop |
| `approve with changes: send the draft as written: «<text>»` (the case page, after you edit a draft in place; several: one per draft, joined by `;`) | as `approve`, with the draft at the waiting step replaced by `<text>` word for word before it goes: what you approved is what is sent. Log the change in the `Asked You` step's `result` |
| `undo its call` | `set … --way path`: the case goes back on its kind's usual path and its call is dropped; its next run follows the usual path |
| `use these switches for new <cases> of <kind>` | the switches you set on this case (its `modes`) become where each step's switch starts for every new case of that kind: core-architect's Change mode on `<skill>` (each step's `asks:` in `kinds/<kind>.md`), a draft the user publishes; this case keeps its own |
| `approve with changes: <text>` | as `approve`, with `<text>` as the reason: before running on, change the waiting step's `io.out` as it says (the message's words, an amount) and log the change in the `Asked You` step's `result`. A change that is a different action from the one waiting: say so and stop: nothing is sent |
| `approve and make it part of <kind>` | as `approve`; then, in the same chat, the skill change: core-architect's Change mode on `<skill>` with "make what case <key> did at <its step> part of the <kind> path", a draft the user publishes |
| `ask: <question>` | answer it from `case_file.py read` (that case, its history, its notes) and the runs its history names; change nothing |

A test (test mode on) writes nothing: `set` prints what it would have written. Several lines: one at a time, one line
each at the end.

