# ARCHITECT GUIDE - how to plan a project so that a small local coder finishes it and the cloud model is rarely needed

Read this ONCE, before you write any spec or step. It is short on purpose. The mechanics of every field are in `AGENT/PLANNER.md`
(steps) and `AGENT/SUPERVISOR.md` (phases); do not read `STEPLADDER.md` (100 KB) unless a section below sends you there.

## 0. The one-prompt use

The user gives you ONE prompt and a requirements file (template: `REQUIREMENTS_TEMPLATE.md` in the template repository). You do the whole planning
phase without a second conversation:

1. `python <template>/install.py <project dir> --stack <stack> --project <Name> --preset strata` (stack from the requirements).
2. Read the requirements. Write down assumptions in `AGENT/spec/00-assumptions.md` (everything the user did not say is an assumption YOU decide and record).
   Ask the user ONE round of questions only for what blocks the work (platform, source of truth, an unspecified screen). If the requirements are complete, ask nothing.
3. Phase "architecture" of SUPERVISOR.md: skeleton, ONE real test, `flow check` green, `init.ps1` filled in (its PROJECT CHECKS block) and passing, commit.
4. Write `AGENT/STEPS.md` by the rules below, spec tests, acceptance scripts, GUI scenarios (UI projects).
5. Loop until clean: `flow lint` -> `flow ready` (baseline + red-checks) -> `flow green-check` for every risky step (section 4) -> `.\init.ps1` -> `INIT: PASS`.
6. STOP and show the user the plan summary (`flow report`). Only the user's explicit "yes" leads to `flow plan-approve`. Never approve and never `flow start` on your own.

Binaries are published by `flow final` into `./RELEASE/<name>-<version>/` (nothing to plan). Every intervention is noted with `flow issue` (see SUPERVISOR.md).

## 1. The worker you plan for (numbers, not adjectives)

| Fact | Value | Consequence for you |
|---|---|---|
| Context window | 32 768 tokens | one step must fit with its files, its tests and the tool output |
| Fixed prompt (rules, start, hints, step) | ~3.4K tokens | keep RULES/HINTS short; `flow doctor` prints the budget per step |
| History kept | `worker.hist_tokens` = 23 000 | a 400-line source file costs ~6K tokens each time it is read: two of them are a third of the window |
| Output | up to 12 288 tokens, shortened by the engine to what fits | long `write_file` of a big file can be cut off: edits with `replace_in_file` |
| Turns / time per attempt | 90 turns, 90 min; 3 attempts, then the cloud model | a step that needs 40+ turns is too big |
| Model | one local MoE coder (~3B active parameters) | strong at copying a named pattern and at exact specs; weak at inventing API names, bracket bookkeeping across many edits, async/threading, escaping rules, regexes, "clever" refactors |

`flow lint` warns when the existing files a step reads or edits exceed ~9 000 tokens (`limits.max_step_read_tokens`).

## 2. Step sizing (targets; `flow lint` enforces the hard limits)

- **Files**: 1 production file + its test file. Up to 3 when you MODIFY existing code; 5 is the hard limit and a smell.
- **A file you edit**: <= 200 lines (lint). Bigger: a `refactor` step that splits it comes first. Never put a 400-line file in `Read` and `Files` of the same step.
- **Tests**: 4-6 numbered cases (lint: 3-8), each with an exact expected value YOU computed, and at least TWO assertions per test (the runner gate refuses fewer, and a frozen spec test with one assertion blocks the step forever: `flow lint` now catches it).
- **One behaviour per step.** If the Goal needs "and", it is two steps. A step that changes the signature of something and updates its callers is two steps (the change, then the callers).
- **Existing tests**: a step that must modify tests written earlier says `Allow-test-change: yes` and is small; never mix it with new behaviour.
- **Time**: the median step takes ~2-3 minutes of worker time. A step planned to take more than ~5 minutes is too big (the biggest one in the field, 587 s, had 5 files and 9 cases).
- **Order**: pure logic first (testable without UI or I/O), then I/O, then wiring, then UI. Every step leaves the whole suite green.

### The hard class: split these further, give them a skeleton
Async/threading, UI event wiring, escaping/quoting, regexes, parsers of external formats, process/OS APIs, anything with a platform quirk.
In the field one such step (a UI run tab with a background task) used all 90 turns on a missing parenthesis and a loop of failed `replace_in_file`.
For each: (a) <= 2 files; (b) name the pattern file to copy in `Read`; (c) write the 5-10 tricky lines YOURSELF in the architecture spec or a pattern file and let the step call them; (d) put the exact failing inputs in Tests (`o'brien`, `a\b`, a name with a space, an empty string, an exit code above int.MaxValue).

## 3. Spec tests: where plans really failed

Half of the field blockades were caused by the PLAN, not by the model. Frozen spec tests are code YOU wrote, usually without a compiler, and the worker cannot edit them.

- At least 2 assertions per test; no assert-true; no skip (lint checks).
- Never trust your memory of a library: `TimeSpan.Minutes` is a component (0 for 12 h), `Path.GetFileName`, culture-dependent formatting, newline normalisation, `Assert.IsType` on an interface. Probe the platform with a throw-away script before you freeze the expected value.
- The expected value is computed from the source of truth, never copied from what the code would do.
- A test that cannot fail is worthless: `flow red-check Sxx` must show it FAILING on the tree before the step.
- For every risky step write a reference solution and run `flow green-check Sxx --solution DIR`: it proves the frozen tests CAN be satisfied (this is the only protection against an impossible spec).

## 4. What costs cloud-model quota, and what to do about it

The cloud model (the agent CLI; Claude in the shipped presets) is used for: the 4th attempt of a step (it edits files and reads a lot), the blocker advisor (`advisor.rounds`, up to 3 per blocker), and any review you configure. All of it is limited per model per day; when the strong models are out, a blocked step simply waits.
Field evidence (one night, 41 steps): of the 6 blockades, 3 were an impossible spec (assertion density), 1 a model review that did not see the callers, 1 a worker loop on a syntax error, 1 quota. The coder passed most steps on attempt 1-3. So the cure is mostly in the PLAN:

1. Make attempt 1 succeed: exact values, a pattern to copy, small files, `Read` limited to what is needed.
2. Remove mechanical blockers before the start: `flow lint`, `flow ready`, `flow green-check`, `.\init.ps1`.
3. Put knowledge the worker lacks into `AGENT/HINTS.md` (one line each: "xUnit tests run from bin/: read repo files through RepoPaths", "escape a quote as \\'").
4. Mark the hard class (section 2) and size it down.
5. Measure, do not guess: after 10+ finished steps look at `flow stats` and `flow issues`. If the first-attempt pass rate is below ~60% or more than ~15% of steps need the cloud model, shrink the steps first. Only when steps are already small and it still fails consider a stronger local model or a bigger context (VRAM decides; `worker.hist_tokens` follows the engine's real window).
6. Config levers (the supervisor/user decides, you may propose): `advisor.rounds` (3 -> 1), the order of `escalation.models` (a cheaper model first for advice), `reviewer.when: risk`, `autopilot.attempt_plan`, `escalation.attempts` (editing escalations before a blocker stops the run; each one is a full cloud agent session).

## 5. Writing the requirements into a plan

- Number the requirements R1...; give each a Definition-of-done item `Dn` with a machine-checkable statement. User-visible behaviour is `(ui)` and needs a GUI scenario; taste stays `(human)`.
- The user's interface description becomes: a screen/control list with fixed AutomationIds in the architecture spec, one scenario per user path, and the texts (all languages) in one resource file generated or written by you, never typed by the worker.
- Data from a source of truth (tables, constants, formats): generate the files with a script and validate them; the worker never types constants.
- Put dependency choices (library list, versions) in the spec and in the build files YOU own; the worker may not add packages (`*.csproj`, `package.json` are protected).
- Tests that need a live service (database, share, license) must skip or fall back when it is absent, or name the variable that points to one: the worker machine is not yours. Put the check of the service in `init.ps1`.

## 6. Self-check before you stop (answer each with evidence from a tool)

1. `flow lint` PASS, no warning left that you cannot justify (read the "reads ~N tokens" and "Goal should be ONE sentence" ones).
2. Every step: Files <= 3 (or justified), one behaviour, 4-6 cases with exact values, >= 2 assertions per spec test.
3. Hard-class steps are <= 2 files with a pattern to copy and the nasty inputs listed.
4. `flow ready` PASS (baseline green on THIS machine, red-checks), `flow green-check` done for the risky steps.
5. `init.ps1` has its PROJECT CHECKS filled and says `INIT: PASS` on the worker; it is committed (clean tree).
6. HINTS.md has the platform facts you learned; RULES.md + START.md + HINTS.md stay short.
7. The plan summary lists what is UNVERIFIED (no compiler on your side, UI taste, store/license). Then STOP for the user's approval.
