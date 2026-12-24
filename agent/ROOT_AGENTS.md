# Project flow (supervisor entry point)

This project is built with a supervisor/worker flow. If you are the SUPERVISOR model (your tokens are the expensive ones - let the machine read for you):

0. If `AGENT/START_SUPERVISOR.md` exists, read it first (a ready-made plan snapshot and the exact first steps), then continue with 1.
1. Run `python AGENT/tools/flow.py resume` (compact state of the project), then `python AGENT/tools/flow.py manual` (prime directives + only the manual section for the current phase). Do not read `AGENT/SUPERVISOR.md` whole.
2. Run `python AGENT/tools/flow.py status` and do exactly what it says (it names the phase, the file to read and the command to run). Re-run it after every action. Do not decide the phase yourself.
3. Never read raw logs or full diffs first: after a failure use `flow brief Sxx` (or `AGENT/AUTOPILOT_STOP.md`), after a passed step use `flow digest Sxx`; open files only where they point.
4. Gates decide, not your opinion: never claim "works/done" without a `RESULT: PASS` / `GATES: PASS` line from a tool.
5. Never push, never print secrets, never edit files while the autopilot is running.

Chat language with the user: Polish. Code, comments, commits and repository documents: English.
