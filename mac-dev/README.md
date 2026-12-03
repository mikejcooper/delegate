# Day Recorder

Records how you work on your Mac, shrinks it to a short text digest on-device,
and asks Claude which repeated tasks are worth automating.

## Install (Delegate)

```bash
sh v2/install.sh          # installs Delegate and opens its setup window
sh v2/install.sh --plan   # shows what it would do; installs nothing
```

The dashboard's **Install on a Mac** button copies the same command.

Installs:

| What | Where |
|---|---|
| Menu-bar app (holds the permissions, runs the recorder) | `/Applications/Delegate.app` |
| Code, Python environment, settings, recordings, memory | `~/.delegate/` |
| Login item: start at login, restart after a crash, not after Quit | `~/Library/LaunchAgents/com.local.delegate.plist` |

The app also runs the dashboard at <http://127.0.0.1:8971/today> (`ai_tasks_page.py`; outside the
8766-8965 range Delegate's board takes its own port from). For Delegate's board it keeps two files up to date:

| File | Says |
|---|---|
| `~/.delegate/dashboard.json` | where the dashboard is: `{port, pid, started}` (gone when it stops) |
| `~/.delegate/state.json` | what the menu-bar icon shows: `{version, state, setup_done, audio, paused_until, updated}`, `state` = needs setup / not running / paused / recording |
| `~/.delegate/permissions.json` | each permission now, and a log of changes |

`/today?embed=1` is the dashboard as Delegate's Memory tab shows it: no title or page switcher of its own, and it
posts each page it moves to (`{memory: {path, title}}`) to the board around it. A routine's agent-idea page has
**Build it in Delegate**, which copies `delegate add workflow: <agent name>: <what it does>` for the Claude chat.

The setup window walks through each permission and moves on by itself. Remove with
`sh ~/.delegate/uninstall.sh` (keeps recordings) or `--all` (also deletes them and resets permissions).

Needs: macOS, Apple's Command Line Tools (`xcode-select --install`), and uv or
Python 3.9+. `--analyze` also needs the `claude` command.

The old v1 app (`install.sh`, `macos/DayRecorder.swift`, `~/.day-recorder`) is retired; its
data now lives in `~/.delegate`.

## Use

Ask your memory anything: `~/.delegate/ask "what did Sarah and I agree on the call?"`
(add `--stats` for steps, tokens and cost). It's a lean Claude agent (`ask.py`: Sonnet, only
Bash and Read, no MCP servers, skills or plugins) whose instructions are the memory guide,
`memory_template/AGENTS.md`. That guide is the only copy: memory folders link to it, so real and
simulated memory are searched the same way. A typical question takes 2-4 steps, ~12-25k tokens,
1-5 cents.

- Menu-bar icon: ● recording, ⏸ paused, ⚠ needs permissions.
- **Pause…** any time, for 15 minutes up to "until I resume" (1 hour by default). It also pauses after 2 minutes away.
- Nothing is sent anywhere by the app: screenshots are only read as text on this Mac.
- End of day:
  ```bash
  ~/.delegate/digest            # builds data/digest-YYYY-MM-DD.md: read it
  ~/.delegate/digest --analyze  # sends only that digest to Claude for automation ideas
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

**Audio** (one switch: the menu's **Record audio**): every app that plays or records
sound gets its own recording: a YouTube or Loom video, a Loom you record, a Zoom /
Meet / Teams call, music. In `~/.delegate/data/audio/<time>_<app>/`:
`out.caf` = what that app played (only that app), `mic.caf` = your microphone while
that app used it, `meta.json` = which of those it used (its `kind`: call = both,
recording = mic, playback = sound; devices only), times, devices. What kind of audio it
*was* is decided later from what happened (`audio_kind.py`): **call** (both sides
speaking in turn, or a call app / site with the other side speaking), **dictation** (only
you, and your words show up on screen right after, or a dictation app such as Vowen),
**recording** (only you, not typed out), **playback** (only the app: a video, a podcast)
or **sound** (no speech). It's stored with its reason on `audio_start` / `audio_end`
(`kind`, `kind_reason`, `devices`), and decides who the app's lines are: `them` on a
call, else `audio`. `python audio_kind.py` shows every session's kind
(`--reclassify` stores them). It follows the mic the app chose; switching headphones starts `out-2.caf` /
`mic-2.caf`. Sessions end 15s after the app goes quiet; ones under 2s, silent tracks,
system sounds, Siri/dictation, Messages, WhatsApp and Signal aren't kept. Keeps
recording while you're away from the keyboard, stops on Pause.

When a session ends it's **turned into text on this Mac** (Apple's speech recognition,
macOS 26) as `transcript.json`, and **the audio is deleted**. Mic lines that only echo
the other side (laptop speakers) are dropped. In the events table: `audio_start`, one
`speech` event per line at the time it was said (`target` = you / them / audio,
`detail` = the text), `audio_end`. If text fails, the audio is kept and retried.
`python audio.py` lists sessions and their text.

**Where each line came from.** Sound is grouped by the app responsible for it (Chrome's
helpers -> Chrome, Safari's / Outlook's WebKit -> that app). While an app makes sound, the app
writes `data/audio-now.json` and the recorder logs `audio_context` samples (`audio_context.py`):
the app's windows or, for browsers, the tab playing sound and the tab using the mic, read from the
tab bar through Accessibility (works for background tabs and windows behind others). Each
`speech` event then gets that tab / window as `title` / `url`, `target` = you / them (the mic tab)
/ audio (any other tab) / unknown, and `how` = tab-flag (the tab bar said so), call-site (mic
tab chosen by its title, as Chrome doesn't mark it), front-🔊, window-guess (the one window on
another desktop, which Accessibility can't read), app-window, ambiguous or app-only. Tab marks are
read every 2s on their own thread and treated as time ranges (Chrome marks ~2.5s late), so lines
are judged at their midpoint. Every event has `title_norm` (`titles.py`: no 🔊, counters, tab notes) for grouping.
URLs keep YouTube's `v=`, no other query strings. `python audio_context.py` shows what it sees now. Check people you call are fine with
being recorded.

**Heard and seen, joined or kept apart.** Each spoken line is paired with the screen at that time
(`audio_pairing.py`): **with** (part of the work for a clear reason: its window was in front, you were
talking on the call, dictating or recording), **only** (nothing on screen) or **maybe** (playing in the
background while something else was in front). Step notes see the words of *with* lines only; other audio
is a one-line "also playing" note, so a background video never leaks into a work block. `audio_steps.py`
then cuts each call / video / dictation into topics (Haiku, every ~2 minutes) and decides the *maybe*
ones (part of the work, or alongside), quoting its evidence. Block-making (`review.py`) reads those topics: *with*
topics are written into the block with the screen work; *alongside* ones never are. Each block's
`audio` column links what was heard (part of it / heard alongside, with `speech #first-#last`);
a call with nothing on screen becomes a block of its own. Per day, `memory/days/<date>.audio.md`
lists each call / video with its topics and blocks. Transcripts are built on demand, not stored
twice: `search.py --transcript <date> <HH:MM>` (`--contents`, `--from/--to`), `--speech a-b`,
and `search.py "words" --audio`. `python sim/audio_cases.py` writes a simulated day with eight
cases (call + doc, debugging on a call, all-hands while emailing, silent call about the screen,
video behind code, watching a video, call away from the screen, tutorial while coding).

Never: password fields; the apps in `EXCLUDE_APPS` in `recorder.py` (password
managers, Messages, WhatsApp, Signal), apart from their name. Emails and long
numbers are masked. Screenshots are deleted once read, or once described.

## Files

| File | Job |
|---|---|
| `macos/DayRecorder.swift` | Menu-bar app: asks for the permissions, runs and restarts `recorder.py`, pause/describe switches |
| `macos/AudioRecorder.swift` | Records audio: each app's sound (process tap) and the mic it uses; then text, then deletes it |
| `macos/Transcriber.swift` | Speech to text on this Mac (SpeechAnalyzer) |
| `recorder.py` | Watches input and windows, captures, turns screens into text |
| `audio.py` | Turns recorded audio into `audio_start` / `speech` / `audio_end` events, each line tied to its tab / window (`python audio.py` lists them) |
| `audio_context.py` | While apps make sound: which window / tab it comes from (`audio_context` events) |
| `titles.py` | Title clean-up (`title_norm`) and browser tab status words |
| `describe.py` | Sends waiting screenshots to Claude in batches; logs cost in the `usage` table |
| `digest.py` | Builds the daily digest; `--analyze` asks Claude for automation ideas |
| `install.sh` / `uninstall.sh` | Install / remove (`--delete-data` also deletes recordings) |

For development, run the recorder directly from a terminal that has the
permissions: `uv run recorder.py -v` (data goes to `./data`).

Rebuilding the app (when `macos/*.swift` changes) keeps its permissions: install.sh
signs it with a local certificate ("Day Recorder Local Signing" in the login keychain,
made on first install), so macOS sees the same app. Without that certificate it's
signed ad hoc and the permissions have to be allowed again after each rebuild.
