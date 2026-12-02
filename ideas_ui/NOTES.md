# Jobs flow: design notes (parked)

Moved from today.html when the Jobs tab was removed (2026-12-01). The mock-ups are ideas_ui/step1-4.html (was jobs_ui/), served at /today/ideas/<name>.html (the old /today/jobs/<name>.html still works). Jobs are now called agent ideas, and paths threads.

JOBS (parked UI, 2026-12-01). A static copy of the Claude Design mock-ups, served from ideas_ui/step1-4.html at
/today/ideas/. Nothing here reads real data yet; it is stored so it can be rebuilt into the app later.

The flow: every job Claude could take on goes through four steps, shown as a stepper at the top. The stepper
panel only summarises the current step (and what the next one will do); each step's detail sits under the
stepper; the job's process map is always below, as a permanent object.

  1 Observe and outline   map built from recorded cases only (create_process_maps.py)
  2 Investigate           Claude searches the systems seen in the cases, read-only, for what they didn't show
  3 Ask you               rounds of ✓ Correct / ✗ Incorrect (+ correction) checks, by category; user can add
                          context, which becomes checks in the next round; "Apply N changes to the map"
  4 Run it                shadow mode first (Claude drafts, you send), then live, with check-ins

Assumptions and the behaviour we want:
- The map is the shared object. Only step 3 changes it, and only when the user applies the changes. Step 2's
  findings are input to step 3's checks, never written to the map directly.
- The map shows what was observed (solid) plus likely edges (dashed): places a case probably goes that no case
  showed. A likely edge must quote a line from a case (code drops it otherwise), max 5 per map, and has no steps,
  so Claude never acts on one. If a live case goes that way, Claude stops and asks.
- Wherever cases split most, code adds "a cause not on this list → Claude asks you".
- Coverage is computed, not judged: side routes seen in only one case / number of cases (Good-Turing style).
  Escalations: 6 of 7 seen once → "early days". MFA: 0 of 14 → "seen enough".
- What to investigate comes from the pattern agent (identify_agent_ideas.py): it notes resources seen in the thread links (reference docs,
  systems, people), picked from a code-extracted list so it can't invent one, each with what it might answer.
  Each map gap points at one ("look_in"). Leave out tools used only to type or browse, and customer contacts.
- Investigation is read-only. It reuses ai_tasks' FETCH_PROMPT once live tools are on (USE_LIVE_TOOLS = False
  today). discover.py, times and costs in the mock are placeholders.
- Off the map at run time: Claude looks in the user's memory for similar earlier cases (who and where),
  proposes one next action and waits. Memory tells who/where, not what's allowed. The answer becomes a seen
  edge next time the map runs.
- Known pipeline issue found on the way: create_process_maps.py caps input at 60,000 chars and drops whole cases past
  it, so the escalations map was built from 1 of 7 cases. Give each case a share of the budget instead.
- Prompt changes per agent are drafted in the "Prompt changes, by agent" artboard of the design file
  (claude.ai/artifact/UvET5aEix4Pb6sYzEu53T1).
