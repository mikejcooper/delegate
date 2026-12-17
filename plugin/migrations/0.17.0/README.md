# 0.17.0: a workflow is a readable skill folder

A case workflow's logic now lives in its skill folder, in plain markdown: `kinds/<kind>.md` (one per kind of case:
how to spot it, its default path with each step's `asks: no | if new | always`, its decisions, rules and an example)
and `knowledge.md` (what its cases taught it). The board reads its kinds from those files.

- **Your own files (on your yes):** a case workflow whose kinds are still in its board file gets them written out as
  `kinds/*.md` and an empty `knowledge.md`, its SKILL.md gains `## Files` and `## Always asks`, and its board file
  keeps only each kind's evidence (`found`). Until then it works as before, from the board file.
- **Always asks:** a step marked `asks: always`, or listed under `## Always asks`, waits for your yes on the Inbox
  whatever "Approve automatically" says. That switch is for testing; it never covers these.
- **Real runs read the published version:** a draft open on the board is only for tests and tries. A run is stamped
  with the version it read; each case and each test keeps it.
- **Publishing moves open cases** to the new version, and flags any whose kind or step is gone.
