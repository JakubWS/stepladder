# builder/ — from requirements to a finished project that the supervisor starts with one command

This directory is a "plan factory". A strong model (Sonnet, Fable or another one with shell and file access) takes **this template** and **your requirements** and builds a complete project from them: the installed `flow`, filled-in specifications, a skeleton with a green test, a plan of steps with reference tests and acceptance scripts, the configuration and a start file for the supervisor. Then you say one sentence to the supervisor and the work starts.

Files:

| File | What it is |
|---|---|
| `REQUIREMENTS.md` | requirements form — you fill it in |
| `PROMPT.md` | prompt for the building model (you do not edit it; you pass the variables in the message) |
| `README.md` | this file |

## How it works (overview)

```
 YOU                   BUILDING MODEL (subscription, once)         SUPERVISOR (remote: Qwen4 Max;   WORKER (local)
 ──                    ────────────────────────────────            one-card: local model            ───────────────────
                                                                    in the autopilot + operator)
 REQUIREMENTS.md ───►  A. understands, decides on the stack, DoD
                       B. install.py, flow.json, specifications,
                          skeleton + pattern (green test)
                       C. plan: steps, tests with computed
                          values, Spec-tests, Accept, Covers
                       D. loop: lint, budget, red-check, doctor,
                          adversarial plan review
                       E. flow ready --handoff  → READY: PASS
                          START_SUPERVISOR.md + commit
 ◄── final report
 YOU: ollama create, key, doctor --probe
 YOU: "Read AGENT/START_SUPERVISOR.md and start executing" ─►  resume, doctor, ready
                                                                    shows the plan, ASKS YOU
 YOU: "yes" / "approve through S05" ──────────────────────────────► flow plan-approve [--through]
                                                                    flow autopilot ─────────────────────► step by step, gates,
                                                                    (stops with a diagnosis)              commit per step
 YOU: flow watch / flow report / notifications ◄─────────────────── brief/digest only when needed
```

Division of labour: the building model (expensive, but one-off) does all the thinking — the plan, expected values, reference tests. The supervisor watches and reacts to stops. The worker only writes code in small steps, and machine gates decide whether a step is done.

## Step 1. Fill in the requirements

1. `cp builder/REQUIREMENTS.md ~/my-project-requirements.md` (a copy outside the template).
2. Fill in the `<<...>>` fields. Two sections matter most:
   - **3. Acceptance criteria** — each requirement with an "input → exact result" example.
   - **4. Examples and reference data** — the model computes the values in the tests from them. The more correct input/result pairs and edge cases you give, the less guessing. If you have an existing program or specification that gives reference results, put it in section 5 (source of truth).
3. Section 10 describes the target machine: the **supervisor mode** (`remote` — a remote model, e.g. Qwen4 Max, or `one-card` — a second local model on the same card with escalation to an agent CLI, Claude by default; `strata` — one local OpenAI-compatible engine for both roles; empty = `remote`), the model name in Ollama, the supervisor endpoint and the **name** of the variable holding the key (`remote` only), the supervisor model/escalation/push policy (`one-card` only), the context file of your CLI, the interpreter `python`/`python3`/`py`. Do not enter keys. You can change the mode after the project is built: `flow preset <mode>` (preview) and `--apply`.
4. Don't know? Leave it empty or write "default". The model records the assumption in `AGENT/spec/00-assumptions.md` (section "Assumptions made") and in the report — check them.

Hints: one requirement = one verifiable thing; "nice and fast" means nothing to a machine — give a number or an example. What you will judge only by eye (appearance, feel) goes in section 8 — it lands in the Definition of done as `(human)`, i.e. it is left to you.

## Step 2. Run the building model

Requirements for the model: access to a shell and the file system (e.g. Claude Code with Sonnet/Fable; another agent with similar permissions will also do), `git`, preferably the stack toolchain (without it some checks are skipped and it honestly reports that). Reasoning level: the highest you have — this is the only moment when plan quality costs subscription tokens, and it pays back later in fewer stops.

Send the model **one message** (substitute absolute paths):

```
Read /path/to/stepladder/builder/PROMPT.md in full and carry it out.
TEMPLATE_DIR=/path/to/stepladder
PROJECT_DIR=/path/to/new-project
REQUIREMENTS_FILE=/path/to/my-project-requirements.md
```

The model works on its own; it may ask one round of blocking questions — answer if it asks.

What the model **will not do** (forbidden in the prompt): it will not push anything to git (it commits only in `PROJECT_DIR`), will not use or print keys, will not run the worker or the autopilot, **will not approve the plan** (that is your decision), will not install tools in the system, will not change the template.

## Step 3. Collect the result

The model ends with a report (in Polish if you wrote in Polish): the verdict `READY: PASS`, what was built, the Definition of done table (D-id → steps), assumptions for your veto, open items for you, **the list of skipped checks** and the exact commands for the target machine. Look in particular at:

- `AGENT/spec/00-assumptions.md` — assumptions and the Definition of done (this is your contract with the project);
- `AGENT/START_SUPERVISOR.md` — a snapshot of the plan and the builder's notes (proposed approval batches, hard steps);
- `python AGENT/tools/flow.py report` — a report in the same form in which you will see it during the work.

If you do not want something: fix the requirements or send the model a correction (`flow amend` lets you change the plan in a controlled way, with lint and invalidation of the approval of changed steps); after changing the plan regenerate the start file: `flow ready --handoff`, commit, `flow ready`.

## Step 4. Prepare the target machine (once)

From the project directory:

```
ollama create qwen3-coder-32k -f AGENT/Modelfile.qwen      # name as in flow.json → worker.model
export FLOW_SUPERVISOR_API_KEY=...                         # remote mode: supervisor key (Windows: setx / $env:)
ollama pull gpt-oss:20b                                    # one-card mode: supervisor model (+ Claude CLI in PATH)
python AGENT/tools/flow.py bench --model gpt-oss:20b       # one-card mode: reviewer test on this card (decision whether the model stays)
python AGENT/tools/flow.py doctor --probe                  # all FAILs fixed; see also section 3.1 of the document (Ollama tuning)
```

`doctor --probe` makes a live probe of the worker (does it answer with tool calls, how many tok/s) and of the supervisor. Go on only with a green `doctor`.

**Windows desktop applications only** (the project has `AGENT/scenarios/*.json` scenarios): the last stage is a clickable proof. Once per machine, on a logged-in and unlocked desktop:

```
# FlaUI: three DLLs in one directory, path in AGENT/flow.json → "proof": {"flaui_dir": "C:\\tools\\flaui"}   (details: AGENT/tools/proof/README.md)
python AGENT/tools/flow.py doctor                          # the "proof driver" line must be OK
python AGENT/tools/flow.py proof --selfcheck               # PROOF: SELFCHECK PASS (demo app: the correct scenario passes, the wrong one fails and leaves the UI tree)
```

The PowerShell driver was not run where the template was created: if `--selfcheck` does not pass, it is a defect to fix in `tools/proof/flaui_driver.ps1`, not a problem with your application. During click tests do not touch the mouse or keyboard and do not lock the screen.

## Step 5. Start the supervisor

> `one-card` mode: the supervisor (a local model) works INSIDE the autopilot and does not hold a conversation, so you give the same sentence to whoever operates the run — you or a cloud agent (e.g. Claude Code): after `flow plan-approve` it runs `flow start`, waits with `flow wait` and on a stop reads `flow brief`. You can also run `flow autopilot` yourself in a terminal.

In the project directory run the supervisor CLI (the one whose context file name you gave in section 10 — `AGENTS.md`/`QWEN.md` etc. point it to `START_SUPERVISOR.md`) and say exactly:

> **Read AGENT/START_SUPERVISOR.md and start executing**

The supervisor then: reads the file, runs `flow resume` and `flow manual`, `flow doctor --probe`, `flow ready` (repeats the base build and red-checks on your machine — the building model may not have had the toolchain), shows you a summary of the plan (`flow report`) and **asks for approval**.

Answer:
- "yes" → `flow plan-approve` (the whole plan), or
- "approve through S05" → `flow plan-approve --through S05` (the first batch; you approve the rest after looking at the result — sensible the first time a new project is run), or
- comments → the supervisor changes the plan with `flow amend` and asks again.

After approval the supervisor runs `flow start` (the autopilot in the background, detached from it) and waits with `flow wait`, which blocks and returns one verdict: `DONE`, `STOPPED` (with a reason), `CRASHED`, `DIED` (the process disappeared, e.g. `kill -9`/out of memory/restart), `STALLED` (alive, but nothing changes) or `TIMEOUT` (healthy, keep waiting). The autopilot itself does: worker → gates → (review when risky) → commit per step; it rolls back a failure and retries with a note; it ends with `AUTOPILOT: DONE` or stops with `AGENT/AUTOPILOT_STOP.md` (diagnosis + recommended action).

## Step 6. During the work

| You want | Do |
|---|---|
| to see what is happening | `python AGENT/tools/flow.py watch` (run state, step, attempt, the worker's last action, tok/s, % of context, log tail) |
| to know for sure how it ended | `python AGENT/tools/flow.py wait` — one verdict and an exit code (0 DONE, 1 STOPPED, 3 CRASHED/DIED, 4 STALLED, 5 TIMEOUT); the supervisor uses this |
| a report from facts | `python AGENT/tools/flow.py report` (evidence for each step, requirement coverage, unverified items, blockers, usage) |
| a notification about a stop/end | `autopilot.on_stop_cmd` / `on_done_cmd` in `flow.json` |
| to stop the autopilot | `flow stop` (after the current attempt) or `flow stop --kill` (immediately; also kills the worker) |
| after a power/process failure | run the autopilot again — it will roll back the interrupted attempt by itself (`RECOVERY: ...`) |
| to add/change a step | the supervisor: `flow amend --add/--replace/--drop`; a changed step requires approval again |

Typical stops and what they mean: `SPEC SUSPECT` (the same test, the same values, three attempts: the test or the requirement is probably wrong — the supervisor compares it with the source of truth and fixes it, informing you), `circuit breaker` (the problem is in the plan or the model, not in a single step), `context overflow` (the step reads too much — to be split), `invariant violated` (the commit touched something outside the step). Each has instructions in `AGENT/AUTOPILOT_STOP.md`; the supervisor has a table of reactions in its manual.

At the end: `flow final` (full build, regression, e2e, D coverage) and a report. The `(human)` items of the Definition of done are judged by you — the report lists them as not verified by machine. Nothing is pushed to a remote repository without your explicit consent (`flow release --i-understand`).

## Troubleshooting

| Symptom | Cause and action |
|---|---|
| `READY: FAIL ... plan lint` | the building model did not finish the validation loop; send it the result of `flow lint` and ask for a fix, not for weakening the plan |
| `FAIL red-check ... already PASS` | an acceptance or reference test checks nothing (passes before implementation) — to be rewritten |
| `FAIL handoff ... stale` | the plan was changed after the start file was generated: `flow ready --handoff`, commit |
| `WARN independent verification` | a step with logic without Accept/Spec-tests — add one or consciously leave it (trivial steps) |
| `FAIL git: uncommitted changes` | commit in `PROJECT_DIR` |
| the building model finished without `READY: PASS` | ask it to finish; if it lacks a toolchain, run `flow ready` yourself (full) |
| the worker often fails on one type of step | see `flow stats`; usually the step is too coarse or a pattern is missing in `Read` — fix the plan, not the worker |
| the supervisor reads whole logs/diffs | remind it: "use `flow brief` / `flow digest`" (the manual requires it) |
| `PROOF: ERROR` / stop with `step=proof` (desktop applications) | this is the environment, not the product: `flow doctor`, `flow proof --selfcheck`, unlocked desktop, `proof.flaui_dir`; then `flow start` (the supervisor knows the procedure: `flow manual gui-proof`) |
| `PROOF SUSPECT` | the scenario or the scope of the fix step is wrong (wrong AutomationId/expected value, cause outside the step files) — the supervisor decides, not the worker |

## What this process does NOT guarantee

- The quality of the requirements determines the quality of the result: the machine checks conformance with tests derived from your examples — it will not check whether the examples are good.
- The `(human)` items (appearance, feel, stores, licences) are left to you. The clickable proof (desktop applications) checks only what is written in the scenarios, and only behaviour, not appearance; the FlaUI driver is unverified without Windows.
- The whole mechanism was verified on mock models (604 tests, Windows 11, 14 skipped); a real run with Qwen3-Coder and Qwen4 Max is to be confirmed on your machine — see `todo.md`, section B2, the item about the builder. Note where the building model made mistakes; that is input for fixes to `PROMPT.md`.
- `PROMPT.md` is plain text: you may adapt it to your working style, but keep the prohibitions from section 1 (secrets, push, plan approval, running the worker).
