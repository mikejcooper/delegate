# Approval card (spike, 14 Dec 2026)

A Mac popup for "a run needs your yes", tried on the Customer cases agent's Corvane decision. Not part of Delegate
yet: its home would be the menu-bar app (`plugin/mac/macos/DayRecorder.swift`).

```bash
./run.sh                      # corvane.json, up to 150s, tucks itself after 30s of your activity
./run.sh corvane.json 60 10   # shorter, to try the tuck
```

## What it does
- **Liquid Glass card, top left,** sliding in from the left edge (the older frosted look before macOS 26).
- **Shows the decision with the case's route:** workflow, kind of case and case name; the route's steps as dots,
  done ones ticked and the one waiting on you pulsing orange; the question; fact chips (due time, chased twice,
  renewal at risk); the draft it would send; the choices (Not now · Edit… · Send) and why it asks.
- **Never takes focus:** a non-activating panel that can't become key, in an app that can't become active
  (`.prohibited`). You keep typing; clicks still reach its buttons. No Return shortcut, so a keypress can't send.
- **Pushed back to a tab:** drag it left (it follows the pointer), swipe left with two fingers, or click « in its
  header. About 30 points stay on the edge: the waiting dot, a count, a chevron. Click, drag right or swipe right
  to bring it back.
- **Tucks itself after 30s, but only while you're active** (any input in the last 5s). Hovering pauses it, and
  while you're away it stays open. Each time it's brought back the 30s starts again.
- **✕ to close,** on hover over the card or the tab.
- **Talks back on stdout:** one line per change (`shown`, `tucked:pushed`, `tucked:auto`), then the choice
  (`send`, `edit`, `later`, `dismissed`) or `timeout`. That line is what a waiting run would get as its answer.

Tried: shown, auto-tuck, push back, back from the tab, **Edit…**, ✕ (an earlier version). Not yet: the two-finger
swipe's direction (guessed for natural scrolling), the ✕ on the tab.

## What we learned on the way
- `display notification` (osascript) shows a banner but can't take an answer; `display dialog` can, but takes the
  screen, and bringing it to the front needs a one-time System Events permission.
- `animator().setFrameOrigin` doesn't animate a window: the first card stayed off the screen's edge. Slides are
  driven frame by frame instead (ease-out-back).
- An `.accessory` app's panel that can become key took typing away; `.prohibited` + `canBecomeKey = false` +
  `acceptsFirstMouse` fixed it.
- Checks without seeing the screen: `CGWindowListCopyWindowInfo` for its frame, `NSWorkspace.frontmostApplication`
  for focus. Capturing it needs screen-recording permission.

## When it would fire (proposed, not decided)
Only when a run is stopped waiting on you, at one of three levels set by the step:
1. **The card:** a decision on a clock: a promised update due within the hour, a customer chasing again, a step that
   always asks (a date or update to a customer, a quote, a refund) due today, a window that closes today.
2. **The tab only, with a count:** needs you, no clock: a case new to it, a case that fits no kind or two, a case
   ready to close; one nudge for the 16:30 notes.
3. **Nothing:** chases, things it did on its own, the Wednesday rows: the morning list and the Inbox.

Rules: one card at a time (the most urgent; the tab counts the rest); one card per decision, and at most one more
30 minutes before it's due; never during Do Not Disturb, full screen or a screen share (straight to the tab).

Wiring: the waiting Inbox item gains a due time and a level; the menu-bar app watches them and shows the card or tab;
the click goes back as "answer wf-…: <choice>". Send can only finish through a Claude session, so until that hand-off
exists Send opens the item on the board with the yes ready.
