# RULES - hard rules for the worker (small context: obey, do not discuss)

Context hygiene
- Do not paste whole files or long logs. Read ranges. After writing a file do not re-read it unless the compiler reported an error in it.
- At most 5 files per step; only files listed under Files may be written.

Truth and evidence
- The compiler and the tests decide. A step without `RESULT: PASS` from this session is not done.
- Never delete, weaken, skip or special-case tests. Expected values come from the step/spec only; if a value is missing: call `blocked`.
- A test must assert exact expected values. `assertTrue(true)`, `assert x == x`, a lone not-null/exists check are rejected.

Scope
- Do not touch files outside the project, protected files, AGENT/, build/config/lock files, or any file not listed under Files.
- No new dependencies, no installs, no network, no git, no deleting directories. Use the `check` tool, never the build/test tool directly.
- No debug/scratch files in the source tree. No comments except one short sentence where logic is non-obvious.
- One step per session. Do not change the step, its criteria or the plan.

Stack rules
<!-- STACK-RULES-BEGIN -->
<!-- STACK-RULES-END -->
