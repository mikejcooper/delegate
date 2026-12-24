# Make the change

The line names an agent idea's folder. A line ending "(make the change)" is **Draft N changes** on the workflow's
purple Suggested update strip: the user ticked the changes they want (and may have added a note), and pressed it.
Make those changes as one draft of that workflow, read it against earlier runs, and stop: about a minute. The
workflow's page then shows the draft with its bar, Draft › Publish (Connect between only when a change needs an
account that isn't connected), and its Publish is the user's yes. A line ending "(implement)" is the older
Implement button, at the end.

## What's in the folder
- `make.json`: `skill`, `title`, `base` (the version running now), and `changes`, the ones to make, each with
  `what`, `step` (the step it changes, exactly as the workflow names it, or "new after <step>"), `for` (which items
  it applies to) and `seen` (each time the user did it by hand: `case`, `did`, `at`); a change to what it picks
  up also has `read`, the words that would wake it (already tested on the emails seen). `left_out` lists changes
  to leave out, if any: never make those. `note`, when there is one: what the user typed in "Anything Claude should
  know?". It overrides the finder's wording wherever they differ.
- `agent.json`: the idea, and under `improves` the workflow's `skill_file`, its runs folder and the
  `memory_search` command.

## Keep the page current
`make.json` holds a `plan` of four rows, the four steps below in order. As you go, write the file back (to a `.tmp`
file, then move it into place):
- `status`: "running" from the start; "done" at the end; "stopped" with `why` if you can't go on.
- each row's `st`: "now" while on it, then "done"; its `d`: one short line of what it did ("The 5 times, across
  Marcus, Hannah, Ella and Elena").
- `now`: what you're doing this minute, under 10 words.
- `updated`: the time.

## 1. Read what you did
Read the skill file, and the moments in `seen`: the memory search on each case's name and time is enough to word
each change in the workflow's own terms (who, which system, what gets written). A change that needs a fact the
work doesn't show (an address, an account) and the search can't find: ask in this chat, all such questions in one
question-tool call. Never guess one.

## 2. Write the changes into the steps
Invoke the core-architect skill and make all the changes as **one draft** in its Change mode, through its
recipes (Change a step, Add a step): each change in the step `step` names, its note in plain words. A change
with `read` changes its trigger: what its get and keep take in, and the `read` words added to its `watch filter`
line (comma-separated), so a new email like the one in `seen` wakes it. Never publish,
and change nothing the list doesn't ask for. Write the draft's version to `make.json` `version` (the next
one after `base`, "v3").

## 3. Check it still fits together
The architect's own checks on the draft (its quick build). Fix what they find in the same draft; anything you
can't fix goes in the row's `d` and in `why`, with `status` "stopped".

## 4. Read it against earlier runs
No tries: read, don't run. For each change, go through the workflow's earlier runs it would touch (the runs folder
in `agent.json`) and the cases in `seen`, and judge from the draft what it would have done on each. On each change
in `make.json`, set `read`: one line under 14 words, starting with the case's name ("Hannah Lowe: would draft the
chase for your yes"). A change the current version already makes (its rules already say so, and the draft needed
no edit for it): set `already` instead, naming the step that does it, and take it back out of the draft. Then the
draft's examples on its page are Claude's read of those runs, so write the draft's `examples` (core-architect rule
29) from them: one per change, its `gets` the run's item, its `ok` what the draft would now do.

## Done
`status` "done", every row "done", `now` empty. Record the change as made in the idea's folder (core-architect's
`made.py`, as its Change mode says for a change from an agent idea), so the strip doesn't offer it again. Take the
board tab to the workflow's page, `<board>/workflow-viewer.html?w=<its board_id>`, and show the preview pane: it
opens on the draft, each changed step marked. In the chat, one line: "Draft <version> is on the board: Publish
there when it looks right." Never publish it yourself: the bar's Publish is the user's yes.

# Implement

A line ending "(implement)" comes from What I'd change's **Implement** button, once the steps above are done. The
user has looked at the changes, unticked any they don't want, and pressed it: that is their yes to publish.
`make.json` now has `implement`: `off` (the changes they unticked, by their `what`), a `plan` of rows and `status`
"starting". Keep it current the same way as above (`implement.status` "running", then "done", or "stopped" with
`why`; each row's `st` and `d`; `implement.now`; `implement.updated`). Never redo the deep dive.

1. **Took out the ones you unticked** (only when `off` lists any): invoke the core-architect skill and take those
   changes out of the draft in its Change mode, nothing else.
2. **Checked it against earlier runs:** the architect's Publish mode, Validate: its checks and its review against
   earlier runs. When it asks for approval (something will no longer happen), ask in this chat as it says.
3. **Published:** its save, with a note in plain words naming the changes. Then record each change as made in the
   idea's folder (the architect's `made.py`, as it says for a change from an agent idea).
4. **Opened it on the Build page:** take the board tab to the workflow's page, `<board>/workflow-viewer.html?w=<its
   board_id>`, and show the preview pane.

Then `implement.status` "done", and one line in the chat: "<title> <version> is live."
