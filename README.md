# Day Recorder

Records how you work on your Mac, shrinks it to a short text digest on-device,
and asks Claude which repeated tasks are worth automating.

## Install

```bash
sh install.sh          # shows what it installs and records; installs nothing
sh install.sh --yes    # installs
```

Through Claude Code: ask it to "run install.sh". It shows you the plan first,
then runs it with `--yes` once you agree.

Installs:

| What | Where |
|---|---|
| Menu-bar app (holds the permissions, runs the recorder) | `~/Applications/Day Recorder.app` |
| Code, Python environment, settings, recordings | `~/.day-recorder/` |
| Login item: start at login, restart after a crash, not after Quit | `~/Library/LaunchAgents/com.local.dayrecorder.plist` |

Then allow **Screen Recording, Accessibility and Input Monitoring** for Day
Recorder (the menu shows what's missing and opens the right page), and choose
**Restart Day Recorder** from the menu.

Needs: macOS, Apple's Command Line Tools (`xcode-select --install`), and uv or
Python 3.9+. Describing screens and `--analyze` also need the `claude` command.

## Use

- Menu-bar icon: ● recording, ⏸ paused, ⚠ needs permissions.
- **Pause recording** any time. It also pauses after 2 minutes away.
- **Describe screens with Claude** (off by default): screenshots wait in
  `~/.day-recorder/data/pending` and every 10 minutes are sent to Claude Haiku
  in one batch via your Claude Code login, then deleted.
- End of day:
  ```bash
  ~/.day-recorder/digest            # builds data/digest-YYYY-MM-DD.md: read it
  ~/.day-recorder/digest --analyze  # sends only that digest to Claude for automation ideas
  ```

## What it records

On each **click**, **typing pause** (1.5s, or every 40 keys), **scroll stop**,
**paste / save / enter** and **window switch**, plus a check every 30s for other
changes, it screenshots **every display** and keeps:

- the control clicked, via Accessibility, e.g. `button "Approve"`
- text near the click or cursor (600×400 area), and text newly shown anywhere
- focused app, window title, browser URL (no query strings), other visible windows
- what triggered it

Also: key **counts** and shortcuts (cmd+c, cmd+v…), never which keys; clipboard
copies as a length only; idle and pause times.

Never: password fields; the apps in `EXCLUDE_APPS` in `recorder.py` (password
managers, Messages, WhatsApp, Signal), apart from their name. Emails and long
numbers are masked. Screenshots are deleted once read, or once described.

## Files

| File | Job |
|---|---|
| `macos/DayRecorder.swift` | Menu-bar app: asks for the permissions, runs and restarts `recorder.py`, pause/describe switches |
| `recorder.py` | Watches input and windows, captures, turns screens into text |
| `describe.py` | Sends waiting screenshots to Claude in batches; logs cost in the `usage` table |
| `digest.py` | Builds the daily digest; `--analyze` asks Claude for automation ideas |
| `install.sh` / `uninstall.sh` | Install / remove (`--delete-data` also deletes recordings) |

For development, run the recorder directly from a terminal that has the
permissions: `uv run recorder.py -v` (data goes to `./data`).

Rebuilding the app (when `DayRecorder.swift` changes) means approving the
permissions again: it is signed ad hoc, so macOS sees a new app.
