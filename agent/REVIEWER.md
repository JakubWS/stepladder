# REVIEWER - checklist for the supervisor's OWN review of a finished step

An automated second-model review (`flow review`) is an extra pair of eyes. It is NOT proof: it gave false LGTM on decoy
tests and false findings on legal syntax. You read the diff yourself. Keep it cheap: a handful of commands, not whole files.

1. `git diff --stat HEAD` - only files from the step's Files list? Unlisted new files are suspicious.
2. `python AGENT/tools/flow.py gates <ID>` - must print `GATES: PASS`. Read the `RISK:` lines it lists.
3. Tests: do the assertions check the exact values from the spec? Does a test repeat the implementation formula on both sides?
   Verify 2-3 numbers independently (script against the source of truth). Compare with `git diff HEAD -- tests/` that no test was weakened.
4. Code: grep the risky patterns of the stack (swallowed errors, unseeded randomness, `!!`/unwrap, hard-coded constants, wrong-language texts, forbidden layer imports).
5. Spec conformity: key formulas/texts vs the reference. Every deviation -> `AGENT/DEVIATIONS.md` (function | reason | consequence).
6. UI steps: one screenshot or UI-tree dump taken AFTER the last change; if you cannot see images, use the accessibility/UI tree and mark visual quality "unverified" for the human.
7. `Kind: fix` steps (generated from a failed GUI scenario): the cheap way to make a click scenario pass is to special-case it. Look for the scenario's literal expected value hard-coded in the code, a condition on the test environment, a test that asserts the new constant instead of the behaviour, or a changed control id/text. The regression test must go through the same logic the UI handler uses.
8. Decide and log: ACCEPT (commit) / FIX (you change 1-10 lines yourself, say so in LOG) / REDO (write a smaller step, new session).

Review findings from a model are only trusted when they cite a real `file:line`; verify every finding before ordering a fix, reject false ones with a reason in LOG.
