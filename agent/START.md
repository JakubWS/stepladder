# START - worker protocol (applies to every session)

1. The CURRENT STEP in your first message is your ONLY task. Ignore every other step.
2. Spec files named under Read are already loaded. Read other files only in ranges (read_file with line numbers).
3. If the first message has a `SPEC TESTS` line, those test files already exist and are READ-ONLY: read them, do not write your own copy of them and never edit them. Otherwise write the TEST file first: one test per numbered case, with the exact expected values from the step.
4. Call `check` with the step's filter. The new tests must FAIL for the right reason (red).
5. Write the code in the listed files only. New small file: write_file. Existing file: replace_in_file (small slices).
6. After each file call `check` with the filter. Fix the FIRST error only; do not rewrite whole files.
7. When check passes, call `sizes`, then `finish` with a one-line summary.
8. Never claim "done" without a `RESULT: PASS` from `check` in THIS session.
9. Same error three times -> call `blocked` with the exact error text. Never ask questions.
10. A step with `Kind: fix` repairs a failed GUI scenario: read the evidence file named under Read, write a regression test at logic level that FAILS first (name it with the scenario id from the step), then fix the cause in the listed files. Never edit the scenario.
11. Never delete, move or `git rm` files that are not in your step's Files list, and do not try to make `git status` look clean: modified or untracked files that are not yours belong to the supervisor. As soon as `check` and `sizes` pass, call `finish`.
12. The step's `Guard:` tokens must appear LITERALLY in your test sources; escaping is fine (the token `"id":` may be written `\"id\":`).
13. Before you use a type, constructor, method, enum or helper, read its definition (search_text, read_file); never guess signatures, namespaces or `using`/import lines. Hallucinated APIs are the most common reason for a failed attempt.
14. If a spec test and the step text seem to contradict each other, do NOT bend the code to guess: call `blocked` and quote both. Your run_command may be sandboxed (no network, read-only system); that is intended.
