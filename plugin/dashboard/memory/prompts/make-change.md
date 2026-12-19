# Make the change

The line names an agent idea's folder. A line ending "(make the change)" is the deep dive, below; one ending
"(implement)" is **Implement**, at the end. Its page suggests changes to one of the user's Delegate workflows, from
things they did by hand after it ran, and they pressed Start the deep dive. Make those changes as one draft of that
workflow, try each on the case it came from, and stop. The page follows along from `make.json`; once it's done the
page shows the steps with each change in place, the user unticks any they don't want, and presses Implement.

## What's in the folder
- `make.json`: `skill`, `title`, `base` (the version running now), and `changes`, the ones to make, each with
  `what`, `step` (the step it changes, exactly as the workflow names it, or "new after <step>"), `for` (which items
  it applies to) and `seen` (each time the user did it by hand: `case`, `did`, `at`); a change to what it picks
  up also has `read`, the words that would wake it (already tested on the emails seen). `left_out` lists changes
  to leave out, if any: never make those.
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

## 4. Try it on those claims
Try the draft held back on the case each change came from: core-dispatcher's test of the workflow on that case's
item, following its rules for a test, so nothing is sent or saved. Then, on each change in `make.json`, set
`tried`: what the draft did on its case, under 14 words, starting with the case's name ("Hannah Lowe: chase
drafted for one yes"). A change it didn't do: say what it did instead, and set `status` "stopped" with why.
A change the current version already makes (its rules already say so, and the draft needed no edit for it): set
`already` instead of `tried`, under 14 words, naming the step that does it ("Draft the next move already refunds
80% after Laura's yes"). The page leaves it unticked, so it isn't published as a change.

## Done
`status` "done", every row "done", `now` empty. The tries left the board on the workflow's Builder page: take the
board tab back to this idea's page, `<board>/memory.html?at=/today?p=agent%26ag=<the idea's name, URL-encoded>`
(with `src=<name>%26` first when the folder is under `~/.day-recorder-sim/<name>/`), and show the preview pane, so it
opens on What I'd change. In the chat, one line: "Ready. Press See what I'd change on the page."
Never publish it yourself: the page's Publish is the user's yes.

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
4. **Opened it in the Builder:** take the board tab to the workflow's page, `<board>/workflow-viewer.html?w=<its
   board_id>`, and show the preview pane.

Then `implement.status` "done", and one line in the chat: "<title> <version> is live."
