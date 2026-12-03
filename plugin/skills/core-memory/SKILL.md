---
name: core-memory
description: Memory manager of Delegate. Installs, sets up, checks, pauses, resumes and removes Delegate for Mac, the menu-bar app that records how the user works and builds their memory, shown on the board's Memory tab. Says what it will install and installs on one yes, then lets the app's own setup window walk the user through each macOS permission while the Memory tab shows the progress. Never ticks a permission or types a password for the user. Use when the user says "delegate set up memory", "delegate check memory", "delegate pause memory" (optionally for a time), "delegate resume memory" or "delegate remove memory", asks to turn memory on or off, or presses Set up memory or Check on the Memory tab.
---

# Memory manager

## In plain words
I look after Delegate for Mac, the app in your menu bar that records
how you work and turns it into your memory. I tell you what I'll
install, and install it when you say yes. Then the app opens its own
setup window: you turn on each permission there yourself, and the
Memory tab shows each one as it goes green. I can also pause it,
start it again, say how it's doing, or take it off your Mac.

## How it works
```
              request
                 |
             which mode?
                 |
   +--------+----+-----+---------+----------+
   |        |          |         |          |
 set up   check     pause     resume     remove
   |        |          |         |          |
 status   status    dashboard  dashboard  what goes,
   |        |       pauses it  records    ask once
 installed? say          |      again       |
  |     |  where it   status    status    uninstall
  no   yes  stands       |         |       (recordings kept;
  |     |                say       say     all of it only on
 plan, setup                               a second yes)
 ask   window
 once  opens
  |     |
 install, then the Memory tab
 shows each permission go green
```

## Definition
```yaml
needs:
  what: required · set up, check, pause (for how long: 15 minutes to a week, or until resumed), resume or remove
gives: where Delegate for Mac stands (not installed, not running, setting up, paused or recording), and what changed
```

## What it works on
Delegate for Mac is one per Mac, not per project: its app is `/Applications/Delegate.app` (or
`~/Applications/Delegate.app`) and its data `~/.delegate`. It keeps two status files there, which the board's
**Memory** tab reads every few seconds (`memory.json`): `state.json` (what its menu-bar icon shows, with the app's
pid while it runs) and `permissions.json` (each permission now). Once it records, the tab shows the memory pages,
which the board serves itself from the app's data. This is never a dispatcher run: nothing goes to the Inbox.

Everything here goes through `python3 -I <paths.py folder>/memory_app.py` (next to `paths.py`):

| Command | Does |
|---|---|
| `status` | reads the status: `view` is `unsupported`, `not installed`, `not running`, `setting up`, `paused` or `recording`; with `permissions` (each with `need` and `state`) and `version` |
| `source` | where the installer is (`install`, `uninstall`): the copy of the app that ships inside the plugin, or a developer's own checkout when one is set |
| `pause [<minutes>]`, `resume` | pauses recording (for that long, or until resumed) or starts it again |
| `open` | opens the app, which shows its setup window: what's missing, or the checklist |

## Set up
1. **Where it stands.** Run `status`. `unsupported`: say Delegate for Mac only runs on a Mac, and stop. `recording`
   or `paused`: say it's already set up (and paused until when), and stop. `setting up`: go to step 5. `not running`:
   run `open`, wait a few seconds, run `status` again and carry on from what it says.
2. **The installer.** Run `source`. It ships with the plugin, so it is always found; never ask the user where it
   is. Not found means this copy of the plugin is incomplete: say so, say that installing the plugin again fixes it,
   and stop.
3. **Say what it installs, and ask once.** Run `sh <install> --plan` and show its list in a few lines (the app in
   Applications, its folder `~/.delegate`, opening at login), what leaves the Mac (the text it notes goes to Claude
   through the user's own Claude Code, with no daily limit: a few dollars of Claude on a typical day, more on a busy one, shown on the Memory tab) and how long screenshots are kept, as its
   plan says, and that it needs Apple's Command Line Tools if its plan says they are missing. Never say it keeps
   everything on the Mac: the text it notes goes to Claude. Ask "Install Delegate for Mac?" and wait. No: stop; nothing changed.
4. **Install.** On yes, run `sh <install>` (in the background when it may take more than two minutes: building the
   app takes about one). A failure: show its last lines and stop. It opens the app's setup window when it's done.
5. **The permissions are the user's.** Say the setup window on their screen walks them through each permission
   (Accessibility, Input Monitoring, Screen & System Audio Recording, then the optional Microphone and opening at
   login), that macOS asks them to turn each on in System Settings themselves, and that the board's **Memory** tab
   shows each as it goes green. Never click in System Settings or the setup window for them. When the window isn't
   on screen, run `open`.
6. **Watch, then report.** Read `status` every half a minute, at most for ten minutes; stop as soon as `view` is
   `recording` and say it's recording and the Memory tab now shows its dashboard. Still `setting up` after ten
   minutes: say which needed permissions are still off and that "delegate check memory" shows where it stands later.

## Check
Run `status` and say in one or two lines where it stands: the view, the version, and when it's setting up, each
needed permission that's still off. `not running`: say the app isn't open and offer to open it (`open`) on a yes.

## Pause and resume
Run `pause [<minutes>]` or `resume`, then `status`, and say what it is now ("Paused until 14:30", "Recording"). A
time over a week, or one that isn't a time: ask again. `not running` or `not installed`: say so; nothing to pause.
Pausing and resuming change nothing but recording, so the request is the yes.

## Remove
1. Run `status` and `source`. `not installed`: say so and stop. No installer found: as in Set up step 2.
2. Say it takes the app off this Mac and stops it opening at login, and keeps the recordings and memory in
   `~/.delegate/data`. Ask "Remove Delegate for Mac?" and wait.
3. On yes, run `sh <uninstall>`. Then ask separately "Also delete its recordings, memory and permissions? This can't
   be undone." Only on that second yes run `sh <uninstall> --all`. It deletes only the app's own files in
   `~/.delegate`: a copy of the Delegate plugin kept there (`~/.delegate/delegate`) stays.
4. Say what was removed and what was kept.

## Report
One or two lines: where it stands now and what changed. Point to the board's Memory tab for the rest.

## Rules
- Install and remove only after the user's yes, each time; deleting the recordings needs its own yes.
- The permissions, passwords and System Settings are the user's: say what to turn on, never do it for them.
- Only status, never the recordings: what was recorded stays on the Memory tab.
- Never run the app's other scripts (`reset-setup.sh`, its pipeline): only the installer and the uninstaller.
