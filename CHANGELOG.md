# Changelog

Versions are in `tools/flowlib/__init__.py`. `python install.py <project> --update-tools` refreshes the tools of an existing project;
manuals (`AGENT/*.md`) are kept unless you pass `--force` (back up your own edits first). `flow doctor` warns when the manuals are older than the tools.

## Unreleased

- `supervisor.py` in the project root (installed by `install.py`, also with `--update-tools`): a deterministic watchdog, `python supervisor.py MINUTES`. It restarts a dead or hung autopilot, runs `flow advise Sxx --hard` on a blocked step and, if the step is still blocked, applies the advisor's PLAN block (`amend` + `plan-approve`) and goes on. Running it is the user's approval of those plan changes.
- `supervisor.py` also repairs an approved plan that no longer lints: it asks the advisor CLI for PLAN blocks, applies all of them or none (the whole plan must lint), never lets a test lose cases or assertions, approves and starts. A stale stop that no model can fix is simply started again.
- `supervisor.py` is autonomous: it approves waiting plans (`--no-auto-approve` to turn off), runs `flow final`, and hands every situation no rule solves to the editing agent CLI (rescue session, checked by the machine, `--max-rescues` per 24 h).
- Advisor: an optional, strict `PLAN-BEGIN ... PLAN-END` block (REPLACE of the blocked step, or SPEC for one of its frozen tests).

## 1.0.2

- **Presets `strata` and `one-card`: the advisor and the escalation are now the Claude CLI** (`claude`, Sonnet 5.6, effort medium) instead of the Gemini CLI. The advisor runs with `--permission-mode plan`, the escalation with `--permission-mode acceptEdits` (edits only; add `--allowedTools` in your project's `escalation.cmd` to let it build and test). The prompt goes on stdin. No model chain by default.
- Claude plan limit messages ("You've hit your session limit", "usage limit reached") are treated as an exhausted provider limit, not as a failed attempt. VERIFIED on sample texts only.
- An existing project keeps its `AGENT/flow.json`; switch with `flow preset strata --apply` (or `one-card`).

## 1.0.1 - first public release

Stepladder is the public, MIT-licensed form of a tool that evolved from a private project named `project_flow_template`. That project was developed and field-tested on two real builds (a PowerShell/.NET tool and a .NET 10 WPF application) before this release; its history, numbered 2.x, is kept below unchanged in substance, with project names replaced by neutral descriptions.

- Renamed to **Stepladder**; the reference document `project_flow_template.md` is now `STEPLADDER.md`.
- Added `LICENSE` (MIT) and `LICENSE_pl.md` (a non-binding Polish translation). Version numbering restarts at 1.0.1 for the public repository.
- Every Markdown document now exists in English and in Polish (`*_pl.md`); the Polish copies are not installed into projects.
- Removed the private field reports (`flow-issues.md` samples) and the legacy v1 PowerShell tooling.

## Pre-release history (private project `project_flow_template`, versions 2.x)

## 2.12.0

**`flow advise [Sxx] --hard` (aliases `--advise-hard`, `--autofix`): the whole blockade procedure in one command** (field: after a stop the human still had to chain advise, run --role escalation, gates, commit and start by hand, and once ran the escalation for the wrong step). The command runs in the foreground for the next pending step (a different `Sxx` is refused) and ends when that step is committed; the human only runs `flow start` afterwards.
- Work left in the tree (a manual escalation, a killed attempt) is judged by the same gates as an attempt: PASS -> committed as the step (`LOG.md` says `autopilot-hard`), FAIL -> discarded (a copy stays in `tmp/flow/discarded-hard-Sxx-*`).
- Then the ladder runs for THIS step only (`--once`): advice at once, coder attempts, final advice, escalations, gates, review, commit. For that run every breaker is advisory, `advisor.on_blocked` and `advisor.final_advice` are on, `advisor.required` is off (a missing advisor never stops the ladder) and `escalation.attempts` is at least 5. `flow.json` is not changed.
- `flow start --hard` / `flow autopilot --hard` apply the same profile to the whole run. `flow status` / `flow resume` print `ALL AT ONCE: flow advise Sxx --hard` in the UNBLOCK block. `selftest/test_hard.py` (20).
- **Fix: `breakers.advisory` now covers all four breakers.** `escalation_streak` and `avg_attempts` returned their reason directly and ignored the list, so a project that listed them as advisory (as the field project did) still stopped between steps ("2.3 attempts per step ..., limit 2.0"). Both now go through the same note-only path as `same_fp_steps` and `time_factor`.
- The leftovers in the tree are judged exactly like an attempt: approval and dependency checks, the frozen spec tests are installed first, the same gates, checkpoint e2e, the same review, the post-commit invariants. A failed judgement keeps a COMPLETE copy (patch and verbatim files, untracked ones too) and refuses to roll back when the copy cannot be made; a live manual `flow run` stops the command without touching the tree. - After a finished `--hard` step the breakers are acknowledged (a plain `flow start` does not trip on the same trend again). "Committed" is read from git (`HEAD:AGENT/STEPS.md`), not from the tick in the working tree: a rejected commit (a hook) is reported as `HARD FAILED ... NOT committed`. Changes in protected paths (`AGENT/`: a hand edit of flow.json or STEPS.md, a half-done commit) are neither judged nor discarded: the command stops and names them. The judgement runs like an attempt (no "carried over" paths), as a manual escalation by default (so `reviewer.when: risk` reviews it), and `step_requires` and `AGENT/STOP` are honoured. `apply_hard` tolerates `null` sections and adds an `escalation` rung to a plan without one. A trend breaker's journal note is keyed on the step that moved it, not on the running mean.
- `HARD PARTIAL` (committed, but the run stopped afterwards) and `HARD SPLIT` (the step was replaced by smaller ones) are reported as their own outcomes.

## 2.11.0

**The advice comes when the coder gives up, and the escalation starts with fresh advice** (field: the .NET WPF field project - the user wanted "blockade -> advice -> Qwen; fails again -> advice + escalation" without doing it by hand).
- `advisor.on_blocked` (default true): a worker attempt that ends in BLOKADA (the coder called `blocked`) asks the advisor at once; the other local attempts of that phase are skipped (before: the advice came only after all of them).
- `advisor.final_advice` (default false): one more advice round right before the first editing escalation; it leads that attempt (the hint shows "round N/N"). Not asked again when a SPEC_DEFECT/ENV diagnosis already sent the step to the escalation.
- Example (the field project): `advisor.rounds: 1`, `advisor.final_advice: true`, `escalation.attempts: 3` -> worker (BLOKADA) -> advice -> worker -> advice -> 3 escalations -> stop.
- When the advice before the escalation is unavailable (quota, credits, CLI down) the escalation still runs with the notes (a WARN in the log); only a regular advice round stops the run resumably. The advisor is told "the local coder gave up" for a BLOKADA and what is suspected after a SPEC SUSPECT. New keys in `STEPLADDER.md` section 23.4.
- **`autopilot.vacuous_red_check`** (default `"stop"`): field S11 stopped at the preflight red-check because an earlier step had already written the behaviour, so the frozen spec tests passed before the step. With `"run"` (any case) and at least one finished step, a red-check that ONLY says "already PASS before implementation" (matched on the exact problem prefixes) logs a WARN (+ journal note) and the step runs anyway - its own tests and all gates decide; after it passes a `RISK:` line and a journal entry ask for `flow digest Sxx`. `flow ready` (and so `init.ps1`) reports it as WARN instead of FAIL. Before the first finished step it stays a FAIL (then it can only be a planner error), and a broken or wrongly failing test always stops. `flow red-check` and the `flow change` sandbox stay strict. `selftest/test_vacuous_run.py` (6).
- `selftest/test_escalation_ladder.py` +5 (mutation-checked); `fake_runner_advice.py` has `FAKE_BLOCKED=1`.

## 2.10.2

**`flow status` / `flow resume` say how to get out of a blockade.** In PHASE BLOCKED they print an `UNBLOCK (Sxx):` block with the real step id: why (`triage`, `brief`, the Advisor section of the stop report), ask for a hint (`advise Sxx --note "..."`, what to do per class), let the agent CLI apply it (`run Sxx --role escalation --note <latest tmp/flow/Sxx-advice-N.md>`, then `gates` -> `commit` + `start`, or `discard --yes`), or simply `start` (a fresh ladder). A stop on request says to delete AGENT/STOP; a dirty tree points to `recover` / `discard` first; without an agent CLI (or an effective advisor) the apply (hint) line says it is not available; a stop that is not about a step (or about a finished one) only says to fix the cause and `start`; the block never breaks `flow status` (an error, e.g. git missing from PATH, becomes one line). `selftest/test_unblock_status.py` (7, mutation-checked).

## 2.10.1

**`flow ready` (and so `init.ps1`) broke a project in progress** (field: the .NET WPF field project, after 7 finished steps): it red-checked FINISHED steps too, reported their spec tests as vacuous (of course they pass: the step is implemented) and then deleted the committed spec-test files, because the check removed whatever it had "installed". Now `flow ready` skips finished steps, and a red-check snapshots the spec-test paths first and restores them exactly (a file that existed gets its bytes back, only a file the check created is removed). `selftest/test_red_check_done.py` (2, mutation-checked).

## 2.10.0

**Field: the .NET WPF field project (.NET 10 WPF on a Windows worker, coder `qwen4-35b-a3b-compact` on Strata, blockers handled by the Abacus.AI CLI with Claude Sonnet 5.5 instead of Gemini).** What the run showed and what changed:
- **A blocker stopped the run although a cloud agent could have fixed it.** S01 failed on the repo-wide size gate (two skeleton files over 200 lines, outside the step); the advisor said `ENV` and the autopilot stopped at once, the editing escalation never ran. Now a `SPEC_DEFECT`/`ENV` diagnosis skips the local attempts left and goes to the editing escalation; `escalation.attempts` (new, default 1, 1..10, a bad value counts as 1) says how many escalation attempts end the ladder - also on the flat ladder (advisor off: the plan's last `escalation` entry is repeated). The run stops only when they fail too; the stop reason says how many were escalations. Without an escalation in the plan the old behaviour stays (stop at the diagnosis).
- **Wide scope after `ENV`:** that escalation may change code outside the step's `Files` (no file-count limit); hard-protected/protected paths, Touch-not, the spec tests and the secret scan still apply, and any test file outside the step (changed or deleted) is a gate failure. The post-commit invariant accepts the same set. The agent's task file says so (`FLOW_WIDE_SCOPE=1`, set by the autopilot only for that attempt, never inherited from the shell). After `SPEC_DEFECT` the scope stays strict and the hint tells the agent the frozen test is read-only and to stop quickly when no code change can satisfy it.
- **No auto-split after a diagnosis:** when the escalations after a `SPEC_DEFECT`/`ENV` diagnosis fail, the step is not split (smaller steps would meet the same blocker and spend the escalations again); the stop reason names the diagnosis.
- **Renames are judged as delete + add** (`git diff --no-renames` in `gitx.changed_files` and the post-commit invariant): a staged `git mv` of another step's test to a non-test path can no longer hide the removal.
- **Plan approval looked stale after a Windows checkout:** `plan_hash`, the digest of the Accept scripts/spec tests and the digest of the GUI scenarios now normalize CRLF to LF. A project approved under 2.9.1 on a CRLF checkout may need one `flow plan-approve` after the upgrade.
- **Strata requests hit the 32K ceiling** (prompt 19-21K + reasoning 9-12K): the worker's history budget is capped at `context - (max_tokens + 1024)`; an answer cut at the output limit (`finish_reason` `length`/`max_tokens`) is discarded - its tool calls never run - the history is trimmed harder for 2 turns and the coder is told to call one tool and write big files in pieces. `worker.reasoning_effort` (e.g. `medium`) is sent to OpenAI-compatible engines; an engine that answers HTTP 400 to it is asked again without it and remembered (only when that retry succeeds).
- **Abacus.AI CLI** (`abacusai --model CLAUDE_V5_5_SONNET --permission-mode plan|accept-edits --print`, prompt on stdin): "insufficient/out of credits" is an exhausted provider limit, not a coder failure. `flow doctor` no longer warns "escalation.models is not set" when the model is fixed in `escalation.cmd` (`-m`/`--model`).
- `selftest/test_escalation_ladder.py` (15) and `selftest/test_field_crlf_effort.py` (12); every new test was mutation-checked. `mock_llm.py` returns `finish_reason`; `fake_agent.py` has `wide` / `wide_test` / `wide_move`. NOT changed: the model review (`review.py`) is not told about the wide scope (a MUST finding on a legitimately widened file could block an ENV fix when a review runs); `escalation.attempts` defaults to 1 (the presets do not change it). UNVERIFIED: the real Abacus CLI in the escalation role on the worker, Python 3.12 on Windows.

## 2.9.1

**An architect guide and a one-prompt start** (question: are the steps too big, is the coder too weak, is the 32K context too small, why does the cloud quota run out?). Evidence is the one field report (`flow-issues.md`): of 6 blockades 3 were an impossible frozen spec, 1 a model review without the callers, 1 a worker loop on a syntax error in a UI/threading step, 1 quota; the coder passed most steps on attempt 1-3, the biggest step (5 files, 9 cases) took 587 s. So the first lever is the plan, not the model. NOT measured here: first-attempt pass rate and escalation share of the real run (`flow stats` / the journal on the worker will say).
- **`agent/ARCHITECT_GUIDE.md`** (copied to every project as `AGENT/ARCHITECT_GUIDE.md`): the one-prompt procedure, the worker's numbers (32K window, ~3.4K fixed prompt, 23K history, 90 turns, ~3B-active MoE), step sizing targets (1 production + 1 test file, <= 3 files when modifying, <= 200-line files, 4-6 cases, one behaviour per step, the "hard class" split further with a skeleton), how frozen spec tests failed in the field, what costs cloud quota and the config levers, requirements -> plan, a 7-point self-check. SUPERVISOR.md (Planning) and PLANNER.md point to it.
- **`REQUIREMENTS_TEMPLATE.md`** (repository root): what the user fills in (purpose, platform, numbered functional requirements with examples, interface, data, constraints, out of scope, release name, acceptance).
- **`flow lint` warns on context cost:** the existing files a step reads or edits above `limits.max_step_read_tokens` (default 9000 tokens, chars/3) -> "split the step". Warning, not an error.

## 2.9.0

**Field report `flow-issues.md` (the PowerShell/.NET field project, one night on the worker: 6 blockades and 2 breaker stops, each ended by a supervisor intervention).** Analysis of the report and what changed:
- **One journal for the whole run: `tmp/flow/flow-issues.md`** (new `flowlib/journal.py`, `flow issue "text" [--kind --step --cause --fix]`, `flow issues [--path|--export FILE|--tail N]`). Append-only, written by the flow itself, gitignored (never dirties the tree, a rollback does not touch it): every failed and passed attempt (role, class, turns, seconds, fingerprint), every STOP with its machine-built brief (AUTOPILOT_STOP.md is overwritten at each stop, the journal keeps them all), model holds, every changing supervisor command with its exit code (recover, amend, commit, plan-approve, preset --apply, start, stop, final, publish...), init.ps1 failures and the supervisor's own notes (cause / fix / lesson). Credentials in URLs are redacted. The manual makes a note after each intervention a duty. Hand the file back with the project; it is the basis for the next template version.
- **Blockades 1, 2 and 4 (S30, S31, S33): a frozen spec test that cannot pass the runner gate.** The gate wants >= `gates.min_asserts_per_test` (2) assertions per test, no assert-true decoy and no skipped test; the spec tests (written by the planner, read-only for the worker) had one assertion in some tests, so the worker was blocked on a correct implementation. `flow lint` now applies the same rule to every frozen spec test (an ERROR with the counts); PLANNER.md says so.
- **Breaker stops 5 and 7 were false alarms after a passed, committed step** (`same error fingerprint failed attempts in 3 steps` that all passed in the end; `S40 took 4.2x the median` for the biggest step). `breakers.advisory` (default `same_fp_steps`, `time_factor`): those two now only write a NOTE to the journal (once per distinct reason) and the run goes on; `escalation_streak` and `avg_attempts` still stop. `"advisory": []` restores the old behaviour.
- **Blockade 3 (S32): a model review blocked a green step with five MUSTs that the callers already handled** (it sees one file). The review prompt now says that a claim depending on code it was not shown is at most ADVICE. NOT changed: `reviewer.blocking` stays as the project sets it (the supervisor of that run set it to false and audited asynchronously with its own `Review-Pending.ps1`; worth folding into the template once it has proven itself, see todo).
- **Gemini model chain** of the `strata` and `one-card` presets taken from the field: `gemini-3.1-pro-preview`, `gemini-3.8-flash`, `gemini-2.5-pro`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite` (the old 2.5 chain kept returning "quota exhausted until 22:59" and the run stopped polling models the account no longer had). UNVERIFIED here: the names come from the report; check them with `gemini` on the machine and edit `escalation.models`.
- Not changed, noted: the S38 worker burned 90 turns on a missing parenthesis and a loop of failing `replace_in_file` (a smaller write-the-whole-file fallback after N failed replaces is a candidate); an auto-mode gate of the supervisor's CLI refused `flow amend --spec` without the user's explicit consent (expected, documented in SUPERVISOR.md).
- **Binaries are ALWAYS published to `./RELEASE/<name>-<version>/`** (`flow publish [--dry-run]`, `flowlib/publish.py`; `flow final` runs it after a passing gate, never after a failed one; `release.publish_dir/publish_cmd/publish_project/publish_on_final/publish_timeout_sec`). The root folder must be `RELEASE` (a pattern that leaves it is refused), a second publish of the same version replaces the folder, a stack without a publish command is SKIPPED, not an error; dotnet publishes the single `WinExe/Exe` project outside `tests/` (`dotnet publish <project> -c Release -o <dir>`). `RELEASE/` and `flow-issues.md` are added to `.gitignore` by `install.py`. UNVERIFIED: a real `dotnet publish` (no .NET on the build machine; the command is only checked with `--dry-run`).
- `selftest/test_journal.py` (32 tests; mutation-checked: the advisory breakers, the "no publish after a failed final" guard; publish never raises, keeps the previous release when a new one fails, refuses a linked RELEASE). The suite is 519.

## 2.8.0

**`init.ps1`: one command that verifies everything before the plan approval and before `flow start`.** Field report (the PowerShell/.NET field project on the worker): the start failed three times in a row for reasons no step could have prevented (an unclean tree, 24 tracked test files missing from the copy, a freshly published NuGet advisory turned into an error by `TreatWarningsAsErrors`, a test that needs the author's SQL Server) and each one was found by trial and error after `start`.
- **`tools/templates/init.ps1`** (PowerShell 5.1/7, ASCII only): layout, python, git (repository, identity, remote, base commit), tracked files missing from the working tree, clean tree (WARN while planning, FAIL with `-Start`), `flow doctor --probe`, `flow ready` (lint + baseline build/tests + red-checks), a PROJECT CHECKS block the architect fills, `flow status`. `INIT: PASS|FAIL`, exit code 1 on a FAIL; `-Start` runs `flow start` after a pass; `-SkipProbe` (refused together with `-Start`). Git queries read stdout only and check exit codes; the clean flag in the marker is taken after `ready` (the baseline may touch the tree). It never approves the plan, never pushes, handles no secrets. On a pass it writes `tmp/flow/init-ok.json` (HEAD + clean flag).
- **The architect always adds it** (SUPERVISOR.md phase architecture step 3, phase plan review; PLANNER.md): `install.py` copies it to the project root (kept unless `--force`, also created by `--update-tools`), `flow ready` FAILS without it, `flow lint` and `flow doctor` WARN (`flow doctor` also says whether it passed for the current commit), `flow plan-approve` warns when it has not. The handoff (`START_SUPERVISOR.md`) names it as step 2.
- `flowlib/initcheck.py`; `selftest/test_init.py`. UNVERIFIED: the script was never run in PowerShell (no pwsh on the build machine); the Python side is tested, the script is checked for ASCII and structure only.

## 2.7.1

**`strata` after the first live run** (the engine measured from the machine that runs the flow: `flow doctor --probe`, `flow bench` 8/8 with 0/4 false alarms, one real step in 1:30). Four fixes, one decision:
- **Generous, explicit output limits** (`strata.json`): `worker.max_tokens` 12288 (the OpenAI body fell back to a silent 4096, less than the 6000 the same coder had on Ollama) and `supervisor.max_tokens` 16384 (it was 8192; one
  review of a 4-line file used 6260 reasoning tokens). The user's priority is quality over budget for unattended runs: a limit that is too small cuts a long answer off and the turn is lost. The engine must SHORTEN a
  `max_tokens` that does not fit the window (Strata does: measured with 40000; a llama.cpp-like server answers HTTP 400: lower both values there). `leave` removes `worker.max_tokens` again.
- **Reasoning stays at the engine default**, measured: an absent `reasoning_effort` equals `high` (the top level of this model family); `low` halved the review time at ~1 missed seed in 24, `none` missed 2 of 8 every time.
  Nothing is sent, so there is no new key. See `STEPLADDER.md` section 26.2a.
- **`detect` no longer names the address.** `strata` is recognised by "both roles on `openai`, the supervisor on the SAME base_url and model as the coder, `gpu.swap: off`" (new `same_as` condition). Before, an engine
  reached through a tunnel on another port or at a LAN address was reported as `remote` by `flow doctor`, and the handoff and a later `flow preset` acted on the wrong setup. Two different models or two different engines are
  still not `strata`; two EMPTY addresses are not "the same engine". `leave` gives the coder back whatever the address was.
- **"No key" is `""`, not `null`** (`strata` and `one-card`): `null` DELETES the key and brought the built-in `FLOW_SUPERVISOR_API_KEY` back, so every `flow doctor` warned about a variable nobody needs.
- `flow preset --help` lists `strata`.
- `selftest/test_presets.py` 36 tests (was 31; the suite is 476): the limits, the empty key and a silent doctor, recognition at three addresses, the two "not strata" cases, giving the coder back from another address. Every
  fix was mutation-checked (8 mutations, all caught).
- Measured and NOT changed (see `todo.md` B9): the engine reuses no prompt through `/v1/chat/completions` (`cache_n` 0 in 57 requests, 1 slot); prefill is ~0.74 ms per token up to 31K, so every coder turn re-reads its history.
  That costs time, not quality. Strata documents `--conversation-cache-mib` for "agents taking turns"; it is an engine run-config option, not something the flow can set.

## 2.7.0

**A third setup: `strata` - one local OpenAI-compatible engine, one model, both roles.** The user switched a real machine from Ollama (coder + a second model as supervisor, swapped on the card) to the Strata engine
(`http://127.0.0.1:8080/v1`, `qwen4-35b-a3b-compact`, a 32K preset, ~9 of 10 GB VRAM, ~56-61 tok/s) with ONE resident model. `flow preset strata --apply` / `install.py --preset strata` (`tools/presets/strata.json`):
- **The two layers stay** (coder -> supervisor -> Gemini): `worker` and `supervisor` remain separate roles with their own blocks and fresh contexts, `reviewer.mode = supervisor` reviews every step, `advisor.required`,
  the Gemini escalation and the attempt plan are the one-card ones, key for key (a test keeps them equal). Only the WEIGHTS are shared, so `gpu.swap` is `off` and nothing is swapped or reloaded. Honest cost: the review is
  done by the coder's own model, weaker than an independent one - Gemini is the independent layer. Point `supervisor.model` at another model later and nothing else changes.
- **A preset may now own the coder's endpoint** (`worker.backend/base_url/model`, nothing else of `worker`) and say how to give it back: `"leave"` overlay, applied by `flow preset <other>` when the project matches
  the preset it leaves (the preview shows `worker.base_url: ...:8080/v1 -> ...:11434`). Switching strata -> remote / one-card is lossless (tested against installing the target directly).
- `presets.detect` picks the MOST SPECIFIC match (a strata project also satisfies the two loose conditions of `remote`); the `max_tokens` key is reset by the other presets.
- **The OpenAI request keeps the coder's budget:** `max_tokens` falls back to `num_predict` (the worker block says `num_predict: 6000`; the OpenAI body wanted `max_tokens` and silently capped the coder at 4096).
- The handoff (`START_SUPERVISOR.md`), `flow doctor` (preset line lists the available presets) and `install.py` know the third setup. `selftest/test_presets.py` 31 tests (was 21; the suite is 471): the invariants for three presets, the
  layers, lossless switching both ways, specificity, the `flow doctor --probe` of one engine serving both roles, `max_tokens`.
- NOT in the template, to check on the machine: how the engine treats two kinds of requests in turn (see `STEPLADDER.md` section 26: sessions and caches), the real context window (the template cannot read it
  from an OpenAI endpoint; `worker.hist_tokens` assumes 32K). A project that has its OWN `AGENT/tools/presets/strata.json` keeps it until `install.py --update-tools` overwrites it with this one: diff them first.

## 2.6.1

**Fixes from an external static review of 2.6.0** (`review_hydrogen.md`). Every claim was checked against the code first; the confirmed ones were fixed with a regression test that fails on the old code
(each test was mutation-checked: break the fix, the test goes red). `selftest/test_review.py`, 48 tests; the suite is 461.

Confirmed and fixed:
- **2.1 A restarted run no longer overwrites the evidence of the earlier one.** Attempt numbers continue (`state.last_attempt`: the highest number in `tmp/flow/Sxx-attemptN.*` and `attempts.jsonl`), so `Sxx-attempt1..N`
  of the first run stay, the advisor's "newest attempt" is really the newest, and `flow advise` (which already counted from the rows) agrees with the files. `gitx.save_work` clears `files/` of its destination first.
  The advice of `flow advise` is marked as tried only AFTER an attempt really ran with it: a dead worker endpoint (the attempt halts) no longer uses it up. **Behaviour change:** after a restart the first
  attempt is attempt N+1, so `FLOW_ATTEMPT` (temperature / seed nudge of the worker) and the file names continue too.
- **2.2 Manual `flow run` on a step with Spec-tests ended in `GATE: no test file was created or changed`:** the session baseline was taken after the frozen tests had been copied in, so they counted as "already
  modified before the session". The session now starts first (`worker.py`).
- **2.3 `flow amend --add` / `flow change` wrote `S100` before `S99`** (a string sort): the plan then failed its own lint. Numeric order (`amend.id_order`).
- **2.4 The GUI fix step generated for `contains` / `matches` did not lint** (no word the lint accepts as an expected result): `contains '...'` / `matches '...'` now count (a bare "contains a loop" still does not).
- **2.5 Several `flow check` commands in one step:** the gate counted the executed tests of the LAST command only ("only 2 tests were executed, need at least 5"); they are added up per distinct command. The mutation
  gate held the mutants against the FIRST `--filter` only; it now runs all of them (a mutant is killed by any).
- **2.6 CLI that reads stdin:** `llm._cli_stdin` now goes through `proc.run(input_text=...)`: `gemini` resolves to `gemini.cmd` on Windows, the process TREE is killed on a timeout (exit 124), it runs in the project
  directory (`_cwd`), the agent session passes the project env. A `{prompt}` left in the command of a `prompt_via: arg` preset is dropped (with its `-p` flag) instead of being sent as text. On Windows a prompt in the
  ARGUMENTS of a `.cmd` / `.bat` wrapper (cmd.exe: 8191 characters, acts on `& | < > ^ %` and quotes) is refused with the remedy (`prompt_via: "stdin"`) instead of being cut or interpreted - code text could otherwise be executed.
- **2.7 Windows paths in logs:** `C:\Users\jan\proj\src\Foo.cs(12,5)` (MSBuild), `D:/work/app/src/index.ts:7` are found whole (spaces allowed after a drive); the path is made relative to the project case-insensitively
  for a Windows root and must lie INSIDE it (no `..`, no sibling directory, no symlink out of the project: a window of a foreign file never reaches a prompt). The type lookup of the worker's `check` feedback also sees
  new, not yet tracked files.
- **2.8 `py` / `py -3` and quoted interpreter / script paths** (`"C:\Program Files\...\python.exe"`, a project under `C:\Users\First Last`) are recognised as a flow call by the gates, `red-check`, `green-check` and the
  lint (one shared `util.FLOW_RX`); `py -3 -m pytest` is caught as a direct tool call.
- **2.9 `flow bench --model qwen3:14b` with the one-card preset:** `think: "medium"` is a gpt-oss level, other models answer HTTP 400. The bench drops it for a non-gpt-oss model, and `llm.chat` repeats a request
  rejected for `think` without it (warns once).
- **2.10 (the valid half):** `flow wait` could call a long agent session STALLED: `stall_sec` now covers `escalation.timeout_sec` and `advisor.timeout_sec`, and every launch of an agent session writes
  `tmp/flow/agent-activity.json`.
- **2.11 `flow change`:** a request in a NEW untracked folder was reported as dirt (`?? changes/`; now `-uall`); two scenario files with the same id from different rounds were both applied (newest wins, the other is
  reported).
- **Windows (done without Windows, tested with a faked platform):** every child gets `CREATE_NO_WINDOW` (a console child of the detached autopilot opened a visible window over the GUI under test; also `git`);
  `proc.cmdline` is remembered for 30 s on Windows (a PowerShell per `flow wait` poll for hours) and forgotten at once for a dead pid; `flow start` says when the break-away from the host's job object was refused (the
  autopilot then dies with the host session); `git -c core.longpaths=true`; the `flow change` / `green-check` sandbox puts itself (and its `src/`) first on `PYTHONPATH` (a `pip install -e` of the original project was
  imported instead of the copy).
- **DX:** auto-split works with a CLI supervisor (it asked for a `base_url`); a dead endpoint closes the `attempt_start` of the event log (`attempt_end`, status `LLM_DOWN`; no attempt row, so the breakers do not
  count it); `flow doctor` says `OK ... not configured (optional)` for `change planner` when no agent CLI is set up at all (the `remote` preset), WARN only when a configured CLI is missing; stale test counts in the docs;
  `install.py` lists `php|ruby|bats`.

Checked and NOT a defect (the review was wrong or only partly right):
- 2.10 "a timeout (exit 124) skips the provider-limit check": a timeout WITHOUT a result is judged like any failure (`bad = ... or not produced(...)`); only the missing sign of life / `stall_sec` was real.
- `.cmd` wrapper with `prompt_via: arg` and a SHORT instruction (the agent / advisor / planner tasks, which point to a file) works as before; only long or cmd.exe-hostile arguments are refused.

Not done (judged not safely doable or checkable without Windows; they stay on the list for the target machine, `todo.md`): a Win32 Job Object with `KILL_ON_JOB_CLOSE` (orphan of a task-manager kill), `pid_alive` via
`WaitForSingleObject` instead of exit code 259, DPI awareness / `$script:Win` after a splash window / `Console.OutputEncoding` / DLL version choice in `flaui_driver.ps1`, `autocrlf` and the SHA check of the tree restore,
`node_modules` / `obj` in the sandbox, `dotnet` class-name filters, `php` `.bat`, `run_command` isolation on Windows, the KV-cache effect of `trim`, `Spec-tests` of a split step, `python` hard-coded in the printed hints
(`state.py`, `ready.py`, `waiter.py`).

## 2.6.0

**Changes after the project is finished: `flow change FILE`.** Corrections after "done" are the norm, and the way in was a human writing steps by hand. Now the entry point is a FILE that says what should change.
`flow change CHANGES.md` (or the switch `flow start --change CHANGES.md` / `flow autopilot --change CHANGES.md`, which ONLY plans and never starts the loop) sends it to a stronger model - the same agent CLI and model chain as the
advisor, `escalation.cmd` (the planner must be able to write files; `advisor.cmd` may be read-only, so it is not used) - that drafts NEW steps, their FROZEN tests and a REFERENCE solution. Nothing it produces is trusted
(`change.py`, `selftest/test_change.py`, 50 tests, mutation-checked):

- **Before anything is asked** (and paid for): the request file exists and says something, the autopilot is not running, an agent CLI is configured and in PATH, the project is a git repo with a CLEAN tree (the request file may be
  untracked), the existing plan lints and has NO open steps (the sandbox replays only the new steps, so it cannot hold the code of unfinished ones: finish them or `flow amend`), the baseline build/tests are GREEN (`--no-baseline` skips it). Refusals exit 2 and call nobody.
- **Rounds** (`change.rounds`, 3): the planner writes `tmp/flow/change/out/` (`STEPS.new.md`, `spec-tests/Sxx/...`, `solution/Sxx/...`, `acceptance/`, `dod.add.md`, `NOTES.md`; a CLI that cannot write files may print `=== FILE: path ===`
  blocks instead). The machine checks, and sends findings back (the pack of the next round carries them; the planner fixes in place):
  1. **structure**: only NEW steps with exactly the next ids; every declared Spec-test present, every Files entry has a reference version, no unsafe paths, a code step has independent tests, Definition-of-done ids continue and do not collide;
  2. **`flow lint`** of the whole plan (sizes, cases with values, Covers / DoD traceability);
  3. **a sandbox copy of the project with a git repo of its own** replays the steps as the autopilot will run them: per step the **red-check** (the frozen tests / Accept scripts must FAIL before it), then the reference files and the
     frozen tests are laid over the copy and **`flow gates Sxx`** runs - EVERY gate of the autopilot (Files list, sizes, static analysis, the Command lines, assertion density and guard tokens, acceptance, mutation if on, and the
     FULL regression: the old suite plus the earlier new tests) - and the step is committed for the next one. A change that breaks old behaviour nobody planned for, a test that cannot pass, a test that cannot fail, a test the
     autopilot's own gates would reject: all found HERE, not in the middle of an unattended run. The first version of this check ran only the `Command:` lines and let through a plan the autopilot then rejected (found by the
     end-to-end test); it now runs the real gates.
  Leftovers of an earlier round in `out/` (a step id that no longer exists, a test the step stopped listing, a reference file the step may not write, an Accept script nobody runs) are IGNORED and said so: never applied, never
  laid over the sandbox. A planner that changes nothing in answer to the findings is told so. A planner that edits the PROJECT is reverted (its work is kept in `tmp/flow/change/planner-wrote/`); a symlink in `out/` that points elsewhere is a finding (it would copy foreign content - a key, a config - into the project).
- **Applied only when everything holds**: the steps are appended to `AGENT/STEPS.md`, the frozen tests go to `AGENT/spec-tests/Sxx/`, `AGENT/CHANGES/NNN-slug.md` records the request, the steps, what the machine checked and the
  planner's assumptions / risks / questions, `AGENT/DEVIATIONS.md` gets a line, `AGENT/DONE` is removed (the project is open again) and everything is committed together with the request file. Any failure while applying puts the
  tree back EXACTLY as it was (an untracked request file included). The reference solution is a PROOF and never enters the project (it stays in `tmp/flow/change/out/solution/`).
- **Approval stays with the human**: the plan is NOT approved (`flow status` -> `PLAN_REVIEW`, the autopilot refuses with "plan not approved"). You read the steps and the NOTES, then `flow plan-approve`, then `flow start`.
- All planner sessions go through the model chain: a model whose quota ran out is skipped and the next one takes over; every model out -> `CHANGE: STOPPED` (exit 3), nothing changed.
- New: command `flow change FILE [--rounds N] [--dry-run] [--keep] [--no-baseline]` (exit 0 planned, 1 not validated / not applied, 2 refused, 3 provider limit), switches `start --change` / `autopilot --change`, config
  `change.{rounds,timeout_sec,max_new_steps,max_request_chars,require_independent_tests,cmd}`. The reference solution runs on this machine like any generated code, in a COPY with the credentials dropped from the environment -
  this is NOT an OS sandbox. The request and code excerpts go to the CLI's cloud provider.
- NOT verified (todo.md B7): the real Gemini CLI WRITING files in its approval mode, the quality of real plans, heavy stacks (.NET, npm: the sandbox is a full copy and a full build), Windows.

## 2.5.0

**A blocker no longer ends the run without a second opinion.** Field report of a real run: "a blocker appeared and everything died - there was no escalation to Gemini at all". Reading the code found why:
an `escalation` attempt was silently turned into a LOCAL attempt when `escalation.enabled` was false (the default and the `remote` preset) or the agent CLI was not in PATH (one log line, no state), and the
blockers that stop most runs - the red-check / red baseline in the preflight, SPEC SUSPECT, the last failed attempt - raised a `Halt` without anybody being asked. Fixed, with tests
(`selftest/test_advisor.py`, 58 tests, mutation-checked):

- **Blocker advisor** (`advisor.py`, `ladder.py`): at a blocker a STRONGER model (the escalation's agent CLI: Gemini) is asked for advice - automatically under `flow start`, by hand with `flow advise Sxx [--note ...]`.
  The runner builds a bounded, deterministic **blocker pack** (`tmp/flow/Sxx-blocker.md`: the step, the contract files to read, the machine-built brief, the first errors of every attempt, where the coder's saved files are,
  what EARLIER advice led to); the advisor answers with one `ADVICE-BEGIN ... ADVICE-END` block (`CLASS` HINT | SPEC_DEFECT | ENV, `CAUSE` with file:line, `FIX`, `DO-NOT`, `AMEND`). It is read-only by contract and by guard
  (a changed tree is reverted and kept under `tmp/flow/Sxx-advisor-wrote-N/`). **HINT**: the advice leads the coder's next prompt (`tmp/flow/Sxx-hint.md`, never the standing `AGENT/HINTS.md`) and the small model applies it
  himself; the gates judge as always. **SPEC_DEFECT** (a frozen test is wrong) and **ENV**: no coder can fix it, so the run stops WITH the diagnosis and the exact next command (the proposed `flow amend --spec`), instead of
  burning attempts. Every blocker is recorded: `tmp/flow/blockers.jsonl`, run events (`advice_request`, `advice`, `blocker_resolved`), the run state (`blocker`), and an `## Advisor` section in `AGENT/AUTOPILOT_STOP.md`.
- **The ladder** (`autopilot.attempt_plan` + `advisor.*`): the attempts of the plan before its first `escalation` entry, then `advisor.rounds` (3) x [advice + `advisor.worker_attempts` (1) attempts], each round seeing what
  the previous advice led to, then the editing escalation as the last rung. A SPEC SUSPECT asks for advice at once instead of stopping (the advisor decides: wrong test -> SPEC_DEFECT stop; right test -> the coder goes on and the
  heuristic is cleared). The red-check / baseline / static blockers of the preflight are DIAGNOSED (the same blocker after a restart is not asked again: the advice is shown again) and still stop the run - they change the
  contract or the environment, a human decision.
- **No silent degradation any more**: the first lines of every run say `ADVISOR: ON|OFF - <why>` (also `flow start`, `flow doctor`); a plan entry `escalation` that cannot run as one is announced (log + `escalation_downgraded`
  event); every stop report says whether the advisor was asked and, if not, WHY. `advisor.required: true` (set by the `one-card` preset) makes `flow start` / the autopilot REFUSE to start when the advisor is not effective,
  so a run cannot silently lose its second opinion.
- **Model chain** (`escalation.models`, strongest first; shared by the advisor and the editing escalation): a model whose daily quota is exhausted is put on HOLD until the reset the CLI announced (`reset after 13h 2m`; else
  `escalation.exhausted_hold_sec`, 1 h) and the session goes on with the next model by itself; a persistent 503/429 and an unknown model name also hand over. Holds live in `tmp/flow/agent-models.json`, so later sessions skip a dead
  model at once and use the strong one again when its hold has expired. Only when EVERY model is out does the session end as `LLM_DOWN` (a resumable stop that names them). `{model}` in `escalation.cmd` is replaced, else
  `-m <model>` (`escalation.model_flag`) is inserted. The model names in the `one-card` preset are an EXAMPLE: list the models of your plan.
- New config: `advisor.{mode,required,rounds,worker_attempts,cmd,timeout_sec,max_chars,preflight}`, `escalation.{models,model_flag,exhausted_hold_sec,transient_hold_sec}`; new command `flow advise`; `flow doctor` checks
  (`advisor`, `agent models`, an `escalation` entry in the plan that would run locally). `selftest/test_fieldreport.py::ProviderLimits` no longer depends on a real Ollama.
- NOT verified (todo.md B6): the real Gemini CLI - `-m`, `--approval-mode`, whether a read-only mode exists, quota/"model not found" wording, model names - and real runs. Blocker packs contain project code: they go to the CLI's cloud provider.

## 2.4.0

**Lessons of a real run** (`worflow_issues.md`: a .NET/WPF project, ~70 steps, a local Qwen3-coder worker, Gemini CLI as the escalation, an older flow). Every tooling bug of that report was
re-checked against this code; nearly all were still present. They share five root causes, fixed here. Each fix has a regression test (`selftest/test_fieldreport.py`, mutation-checked).

Evidence of an attempt was lossy -> **complete work is saved before every rollback**
- Every failed attempt is saved whole in `tmp/flow/Sxx-attemptN-work/`: `work.patch` (a REAL `git apply`-able patch: new files, deletions, binary-safe), `files/<rel>` (verbatim copies) and `MANIFEST.txt`.
  The old `Sxx-attemptN.diff` stays as a clipped human summary (new files cut at 200 lines, `... (N more lines)`) - it is NOT a recovery source any more (a field run recovered files from it and got
  empty or truncated sources three times). The escalation task file and `flow brief` point at the saved files.
- `flow recover Sxx [--attempt N] [--only PATH ...] [--apply] [--force]` restores them (preview by default; never overwrites other uncommitted work without `--force`; never touches AGENT/ or .git/).
  `flow discard [--yes]` throws away an interrupted / unwanted dirty tree (a copy is kept in `tmp/flow/discarded-*`) - the "adopt or discard" command the report asked for. A run that dies
  from an endpoint / quota failure also saves what the worker had written.

Wrong signals -> **breaker fingerprint, guard tokens, filters**
- The circuit breaker fingerprint skips the runner's own boilerplate (`verification failed repeatedly`, `RUNNER: STUCK ...`); without it EVERY stuck step shared one fingerprint and unrelated
  failures tripped "the same error fingerprint failed in N steps". No concrete error line = no fingerprint.
- A Guard token is the TEXT the code must produce, e.g. `"sensors":`; C# can only spell the quotes as `\"` (or `""` in a verbatim string), so the token could never be found and a correct step failed
  every attempt on the guard alone. The gate now also looks at the unescaped literal views of the source (`testgate.literal_views`). The worker prompt says "guard tokens must appear literally (quote escapes are fine)".
- `gates.flaky_retries` is a real count (the retry loop was capped at one retry in two places). A red check that finds zero tests for a filter naming a file the step is about to create (path, stem,
  qualified class name or `FullyQualifiedName~X`) is the correct red state. `lint` judges the size of existing TRACKED source only (the half-written output of an interrupted attempt blocked the restart);
  the ignored-source invariant skips generated output (`obj`, `bin`, `node_modules`, `target`, ... + `invariants.generated_dirs`).

Spec tests that cannot pass -> **`flow amend --spec`, `flow green-check`**
- `flow amend --spec Sxx PATH [--from FILE] --reason "..."` amends BOTH copies of a frozen spec test (the byte-compared `AGENT/spec-tests/Sxx/...` and the tree copy), records the reason in
  `AGENT/DEVIATIONS.md`, commits, and revokes the plan approval (the spec tests are part of the approval hash). A reason (a sentence) is mandatory.
- `flow green-check Sxx --solution DIR` proves up front that the spec tests CAN be satisfied: the project is copied to a sandbox, the reference files of DIR are laid over it, the FROZEN spec tests are
  installed, the step's `flow check` commands run there. Nothing in the real tree is touched. (Real cases: a library that normalises newlines, `Assert.IsType<T>` on an interface, a guard that cannot be spelled.)

Hallucinated APIs dominated the worker's failures -> **facts instead of prose**
- `context.inject` (the mechanical "read the definition" a supervisor did by hand) now knows: a missing type (CS0246/CS0234, Java `cannot find symbol`, Kotlin, Python `NameError`) -> where it is declared
  and the `using` / `import` / `from ... import` to add; a misused type (wrong constructor CS7036/CS1729/CS1501, invented member CS1061/CS0117, `AttributeError`) -> the type's real public surface;
  plus the stack profile's `output_hints` (error signature -> remedy; dotnet ships six: relative repo paths from the test `bin/` folder, CS8618, CS0111, xUnit2013/2000, test namespaces in product code).
- The same facts reach the worker IN THE TURN where the error appears (appended to the failed `check` result, not repeated within three checks; `worker.inject_context`, `worker.inject_chars`) and the next
  attempt's note (the note bound grew from 1750 to 2100 characters, so the facts are not cut).
- A deterministic `DELIVERABLE MISSING:` line leads the next note when a file listed under Files was never created (the cause behind "zero tests executed" when a worker wrote only the spec copies and src).
- `RISK:` for stub admissions in comments (`simplified ... we'll assume`, `for now`, `placeholder`, `not implemented`): a worker that fills a hard part with a plausible stub says so in a comment.
- Worker prompt, `agent/START.md` (rules 11-13) and the dotnet profile rules: read a type's definition before using it (never guess signatures, namespaces, usings), file operations on files outside Files are
  blocked (`rm`, `del`, `mv`, `git rm` ... - a worker once spent ten turns deleting a supervisor's document to make `git status` look clean), finish as soon as check and sizes pass.
- `autopilot.retry_from: "previous"` (opt-in; default `"clean"` = unchanged behaviour): between two LOCAL worker attempts the files of the failed one stay in the tree and the note says so, so the next attempt repairs
  them in place instead of regenerating everything (a rolled-back worker given "change only that line" rewrote the whole file and invented new APIs). Never before an escalation and never after the last attempt.
  **Unmeasured**: enable it as an experiment and compare `flow stats` (todo.md B4).

Supervising -> **manual runs are visible, supervisor-owned dirt is not blamed**
- A manual `flow run` writes `tmp/flow/worker-session.json`; `flow wait` reports its end as `WAIT: WORKER_DONE` (exit 8; a still-running one is a healthy TIMEOUT, a vanished one DIED) instead of the previous
  autopilot run's stale verdict.
- The session records which paths were already dirty when it started; `flow gates Sxx` (and the worker's own `finish`) do not judge such paths while they are unchanged ("not judged (already modified before the
  worker session started)"), so uncommitted docs / HINTS.md of the supervisor no longer trip the changed-files gate. A path the worker touched, or one nobody listed before, is still judged.
- The autopilot start (`proc.spawn_detached`) first tries `CREATE_BREAKAWAY_FROM_JOB` on Windows (falling back to the old flags when the job refuses it): a session restart that closes the host's job object is the
  suspected cause of `RUN: DIED`. **Hypothesis, not verified** (Linux only here).

Cloud escalation (Gemini CLI) -> **provider limits are not work failures**
- `agentcli.run` recognises 503 "high demand" / per-minute 429 (retry after the provider's own "retry in Ns", `escalation.quota_retries` 2, `escalation.quota_wait_sec` 75) and an exhausted daily quota
  (no retry). A limit that does not clear ends the session as `LLM_DOWN`: the autopilot saves the partial work, rolls back and halts with the diagnosis as the last line instead of burning the last attempt.
- The `one-card` preset notes that a free-tier quota can be tiny. The flags of the installed Gemini CLI remain the user's to verify (a field run used `--approval-mode yolo --skip-trust` on v0.72.0; the preset keeps the safer `auto_edit`).

Other
- The dotnet profile `worker_rules` were extended (how a record is constructed, culture, test namespaces in product code).
- Tests: `selftest/test_fieldreport.py` (59 tests: saved work + recover/discard, fingerprints and the breaker, guard literals, flaky count, new-file filters, stub risk, lint/ignored-source, `amend --spec`, `green-check`,
  worker sessions and `flow wait`, pre-existing dirt, file operations, `retry_from`, context injection and profile hints in the turn, deliverables, provider limits, job breakaway on a mocked Windows) and fake workers/agents
  (`fake_runner_keep.py`, new `fake_agent.py` modes). `test_onecard`: the task file points at `-work/files/`.
- **NOT verified (needs the target machine)**: the real Gemini CLI (flags, the wording of its quota messages), real compiler output through the new context injection, Windows (job breakaway), `retry_from` effect on
  success rates, `green-check` on a real dotnet project.

## 2.3.0

**Presets: one switch between the remote-supervisor setup (`remote`, the default = 2.2 behaviour) and a local supervisor on the same card (`one-card`).**
- `install.py --preset remote|one-card` (default `remote`, announced in the output; an existing `AGENT/flow.json` is never rewritten unless `--force`), `flow preset` (list + current setup),
  `flow preset <name>` (PREVIEW of every changed key; writes nothing), `flow preset <name> --apply` (refused while the autopilot runs; commit afterwards), `OK preset: ...` in `flow doctor`,
  `Supervisor setup:` line in the handoff (`START_SUPERVISOR.md`; explains the local supervisor in `one-card`). Presets live in `tools/presets/*.json` (they travel with the tools):
  an overlay on `flow.json` (dicts merge, `null` deletes a key, the rest is replaced) limited to `supervisor`, `gpu`, `escalation`, `reviewer` and six `autopilot` keys; both presets cover the same keys,
  so switching in either direction leaves nothing behind and never touches project keys (stack, worker, writable, checkpoints, `runner_cmd`, `on_stop_cmd`, ...). `custom` = matches neither (e.g. a CPU supervisor, on purpose).
- The architect (`builder/`) gets the choice as a field: `REQUIREMENTS.md` section 10, field "Tryb nadzorcy"; `PROMPT.md` installs with the matching `--preset` and adapts the configuration and the machine-preparation list.
- Defaults in code stay neutral (`gpu.swap` off, no agent escalation): a project without the `one-card` preset behaves exactly as in 2.2. The shipped `agent/flow.json` is the `remote` setup.

`one-card`: one card, two local models, the supervisor on a local model (design and trade-offs: sections 4.0 and 21 of `STEPLADDER.md`)
- **Residency manager** (`tools/flowlib/gpu.py`, `gpu.swap: on`): worker and supervisor are different models of ONE Ollama server and cannot sit in 10 GB of VRAM together, so the
  autopilot (the conductor) puts the right model on the card for each phase instead of leaving it to Ollama's implicit eviction in the middle of a request. `ensure` = unload our other
  models (`keep_alive: 0`), wait until they are gone, pre-load the role's model with EXACTLY the options of its later requests (otherwise Ollama reloads on a different `num_ctx`);
  `prefetch` = the same in a thread, started when a CPU-bound phase begins (the next step's baseline check, the gates of a step that will be reviewed, a cloud agent working), so the load
  time hides behind work that does not need the card. Models that are not ours are left alone; a failed swap is logged and never stops the run. Log: `tmp/flow/gpu-swaps.jsonl`;
  `flow doctor` measures a swap per role (`probe swap`) and warns about two models on one server with swapping off. Two Ollama servers (or `supervisor.num_gpu: 0`, a CPU-resident
  supervisor) mean no swapping at all.
- **Hints**: per step a cumulative `tmp/flow/Sxx-hint.md` is passed to every retry (the newest failure in full, each earlier attempt as one line; bounded); per-attempt raw notes
  `Sxx-attemptN.note.md` stay for `flow brief`. `AGENT/HINTS.md` remains the standing project-wide file.
- **Escalation to an external agent CLI** (`escalation.backend: "agent_cli"`, `cmd` with `{prompt}` / `{task_file}`; preset: `gemini --approval-mode auto_edit -p`): the CLI edits the tree
  itself from a task file (`tmp/flow/Sxx-escalation-task.md`: rules, step, hints, evidence paths). The autopilot undoes a commit the agent made (HEAD guard), `PASS` only means "the CLI
  finished" - the independent gates and the review decide. A missing binary falls back to the local worker with a WARN; `flow doctor` checks the binary and warns about
  yolo/bypass flags. The supervisor model loads while the cloud agent works.
- **Review hardened for a weaker local reviewer**: a `[MUST]` needs a concrete input or condition; one retry with a stricter prompt; new verdict `UNCLEAR` (answer in neither LGTM nor
  the finding format; non-blocking, visible as `REVIEW: UNCLEAR`), never a silent LGTM.
- **`flow bench [--model M ...]`**: the real review prompt over 8 files with a seeded defect and 4 correct decoys; prints `BENCH: model=... caught=a/8 false_alarms=c/4 unclear=n avg_sec=... load_sec=...`
  and a comparison table. A floor test and a way to compare candidates on your card, not proof of real-world review quality.
- **`autopilot.push`** `never|step|checkpoint|done` (+ `push_remote`): opt-in push by the autopilot (never forced, no terminal prompts, 120 s limit, credentials redacted from logs,
  a failure is a WARN and the run goes on). Default `never`; `flow release --i-understand` is unchanged.
- **The `one-card` preset** (`tools/presets/one-card.json`): coder `qwen3-coder-32k`; supervisor `gpt-oss:20b` (different vendor/family than the coder, so errors are less correlated; `qwen3:14b` as fallback - same
  family as the coder); attempts `worker, worker, worker, escalation`; `auto_split` off; `spec_suspect_attempts` 4 (the cloud agent gets its attempt); review before every commit.
  `DEFAULTS` stay neutral (`gpu.swap` off), so projects without the preset behave as in 2.2 (`remote`).
- Consequence to know: there is no long-lived agentic supervisor on the GPU. A halt goes to the human / a cloud agent through `flow brief` and `AUTOPILOT_STOP.md`; the commit stays mechanical
  (`Sxx: title`), the local model is only used for hints, review, triage and planning calls.
- Fix: `util.clip(text, n, 0)` returned the head, a marker AND the whole text (also affected `proofix.py`); now head only + marker.
- Tests: `selftest/test_presets.py` (21: same keys in both presets, lossless switching both ways, project keys survive, default install = 2.2 setup, preview writes nothing, refused while the
  autopilot runs, doctor/handoff name the setup) and `selftest/test_onecard.py` (34) on a stateful Ollama mock (`mock_ollama.py`: knows what is resident, logs loads / unloads / evictions / implicit loads), a fake agent CLI
  (`fake_agent.py`) and a failing-then-passing worker (`fake_runner_seq.py`).
- **NOT verified (needs the target machine)**: real Ollama load times and GPU share after a swap, the `think` field for `gpt-oss`, the real review quality of `gpt-oss:20b` (run `flow bench`),
  the real Gemini CLI (flag names `--approval-mode auto_edit -p` are from memory; headless behaviour), Windows, `num_gpu: 0` coexistence, push to a real remote with credentials.

## 2.2.0

GUI proof of done (Windows desktop applications; FlaUI)
- New last phase `flow proof`: the planner writes click-test scenarios (`AGENT/scenarios/Pxx-*.json`: closed verb set, AutomationId targets, expectations, `steps:` = the plan
  steps that built the behaviour); after the last step the autopilot builds (`proof.prepare`), starts the application through a UI-automation driver and runs every scenario.
- Three outcomes with different consequences: PASS; FAIL (the application misbehaves) -> a **fix step** (`Kind: fix`, generated from the facts, linted, auto-approved, committed)
  for the responsible plan steps -> worker -> gates -> the proof reruns ALL scenarios, until it passes; ERROR (no desktop session, driver/FlaUI missing, build output missing)
  stops the run and never creates fix steps.
- Loop limits with a diagnosis instead of an endless spin: `proof.max_fix_steps`, **PROOF SUSPECT** (same failure after `proof.suspect_after` fix steps: the scenario or the fix scope is wrong).
- `flow final` requires a fresh PASS of all scenarios for the current commit; `(ui)` Definition-of-done items must be covered by a scenario; scenario files are part of the plan approval hash;
  lint checks scenarios (an expectation, real steps, every AutomationId mentioned by some plan step).
- Driver: `tools/proof/flaui_driver.ps1` (FlaUI UIA3, UIA patterns instead of mouse moves, polling waits, UI-tree dump as text evidence, kills the app tree) + demo app and
  `flow proof --selfcheck`; any program can be a driver (`proof.driver`). **The PowerShell driver is untested: it needs the Windows verification of `tools/proof/README.md`.**
- Driver hardening after an independent review (still unrun on Windows): only windows of the application's own process tree satisfy `expect_window` / `in` / start-up (a foreign window with the same title cannot give a false PASS); an application that dies mid-scenario is `app_exited`, not `not_found`; the driver has its own deadline before the orchestrator's (`timeout` + UI-tree evidence; the orchestrator passes the effective `timeout_sec`); a scenario the driver cannot execute (unknown key, a regex .NET rejects, unknown control type) is ERROR `driver`, never a fix step; `probe` reports FAIL when FlaUI cannot load (doctor no longer shows a false green); DLLs are looked up separately (NuGet cache works); regex `matches` is case-sensitive like Python; transient UIA errors inside `expect` polls are retried; orphaned child processes are killed by creation-time-checked PID; MSVCRT argument quoting.
- `flow doctor` checks the driver; `flow status` shows `PROOF:`; `flow wait --on proof`; events `proof_start` / `proof_end`; a killed autopilot takes the driver and the application with it.

## 2.1.0

Supervisor token economy
- `flow brief` / `digest` / `resume` / `manual`: bounded packets instead of reading logs, diffs and the whole manual. AUTOPILOT_STOP.md embeds the brief.
- Review policy `reviewer.when = risk|always|never` (risk signals from the diff: size, removed lines, many files, escalation, RISK lines, retries).
- Selective LLM triage (`autopilot.llm_triage = auto|always|never`): deterministic classes get a canned note, no model call.
- Token meter (`tmp/flow/llm-usage.jsonl`, `flow stats`), `supervisor.budget_tokens`. Constant system prompts (cache-friendly planning).
- Strict test-case lint (`limits.strict_cases`): every case needs a concrete input and expected value.

Robustness
- Single-instance autopilot lock + crash recovery (`tmp/flow/attempt-state.json`); `flow run` refuses to run beside a live autopilot.
- Context-overflow guard using the real `prompt_eval_count`; Ollama `/api/ps` report in `doctor` (GPU share, loaded context); tok/s in `doctor --probe`.
- Flaky-test retry (`gates.flaky_retries`, `RISK: flaky`, `tmp/flow/flaky.log`). `<think>` blocks are stripped from model output.

Quality gates
- Static-analysis gate (`static_cmd` in stack profiles, `flow static`), mutation gate (`mutation.*`, `flow mutate`, per-stack default).
- Requirements traceability: DoD items `- D1: ...` (`(human)` for user-accepted ones), `Covers:` in steps, lint error for uncovered items, coverage in `flow final`.
- Spec tests: planner-written tests in `AGENT/spec-tests/<Sxx>/` (`Spec-tests:` field), read-only for the worker, hash-checked, red-checked.

Mechanical supervision
- Post-commit invariants (commit touches only the step's files; STEPS.md only ticked; plan approval still valid; branch unchanged; no ignored source files).
- Circuit breakers (`breakers.*`), SPEC SUSPECT detection (same failing assertion with the same values across attempts), context injection into retry notes
  (definitions of unknown symbols, typo suggestions, code at reported lines).
- `flow plan-approve --through Sxx` (batch approval; approval hash covers step text, spec tests and Accept scripts).
- **Watcher for the supervisor**: `flow start` (detached, confirmed start), `flow wait` (blocks; one verdict `DONE|STOPPED|CRASHED|DIED|STALLED|TIMEOUT|EVENT|NONE|ERROR` with distinct exit codes), `flow stop [--kill]`. Run state `tmp/flow/run-state.json` + event log `events.jsonl`; a terminal state on every exit path (done, STOP report, uncaught exception -> exit 3, SIGTERM/SIGHUP/Ctrl-C); `DIED` inferred from the process table for SIGKILL/OOM/reboot; `STALLED` with monotonic confirmation; every answer of start/wait/stop (and the `RUN:` line of status/resume/watch) carries local `HH:MM:SS` timestamps (`at=`, `started=`, `ended=`, `last_activity=`, `event_at=`); worker dies with a killed autopilot (Linux) or is reaped on the next start after identity verification; zombies count as dead; a reused pid is not a lock owner.
- `autopilot.on_stop_cmd` / `on_done_cmd` notifications (also for crashed/died/stalled); `flow watch`; `flow report`; `flow amend`.
- Reproducibility: model digest / template version / config hash per attempt, seed + temperature variation on retries, `flow --version`, `AGENT/.flow-version`.
- Optional `worker.sandbox = bwrap|docker` for the worker's `run_command`.
- `flow ready` (+ `--handoff`): builder checklist and generated `AGENT/START_SUPERVISOR.md`.
- `builder/` (PROMPT.md, REQUIREMENTS.md, README.md): a prompt for a strong model that turns requirements + this template into a ready-to-run project; the supervisor then starts with "read AGENT/START_SUPERVISOR.md and start executing".

Manuals to refresh in existing projects (`install.py --force` after backing up local edits): SUPERVISOR.md, PLANNER.md, START.md, ROOT_AGENTS.md, spec/00-assumptions.md.

## 2.0.0

Pure-Python stdlib CLI `flow`, stack profiles as JSON, supervisor / local worker / reviewer roles, machine gates, autopilot.
