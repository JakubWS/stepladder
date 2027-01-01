# Stepladder

A template for building any kind of software: an **architect** (a strong cloud model) plans, a **local worker model** (32k window) writes code in small steps, and the `flow` scripts (Python, stdlib only, Windows/Linux/macOS) decide whether a step is done. The supervisor (reviews, hints) and escalation (Claude CLI) are configured with a single `--preset` switch. Full recipe: [STEPLADDER.md](STEPLADDER.md) (large, ~100 KB: read it in sections).

## Shortest path: one prompt

1. Fill in [REQUIREMENTS_TEMPLATE.md](REQUIREMENTS_TEMPLATE.md) (what the application should do, interface, data, release, acceptance).
2. Copy [plan_promtpt.template.md](plan_promtpt.template.md), substitute `<katalog>` and `<plik>` with the requirements, and give it to a strong model (Sonnet/Fable...).
3. The model reads [agent/ARCHITECT_GUIDE.md](agent/ARCHITECT_GUIDE.md), installs the flow, builds the plan, the reference tests and `init.ps1`, and **stops after `INIT: PASS`** with a summary of the plan. You approve the plan (`flow plan-approve`), then `flow start`.

Variant with a ready-made builder (prompt + requirements + process description): [builder/README.md](builder/README.md).

## Quick start (manual)

```bash
python install.py /path/to/project --stack python --project Name [--preset remote|one-card|strata]
# stack profiles: python, python-unittest, node, gradle, maven, dotnet, go, rust, c, c-make, php, ruby, bats, custom
cd /path/to/project
# edit AGENT/flow.json (address and model of the worker/supervisor); keys only in environment variables:
export FLOW_SUPERVISOR_API_KEY=...        # Windows: setx / $env:
python AGENT/tools/flow.py doctor --probe # checks the engine, models, advisor
python AGENT/tools/flow.py status         # what to do now
```

With `remote` and `one-card` the worker runs in Ollama (`ollama create qwen3-coder-32k -f AGENT/Modelfile.qwen`, once); with `strata` it runs in a local OpenAI-compatible engine (no Ollama).

Requirements: Python >= 3.8, git, stack tools (pytest, dotnet, JDK, go, cargo, cmake...), a worker engine (Ollama or an OpenAI-compatible engine). Supervisor: an agentic CLI with a shell (interactive mode) and/or an OpenAI-compatible API endpoint (headless mode). Claude CLI is optional; in `one-card` and `strata` it is the escalation.

## Unattended run: `supervisor.py`

`install.py` puts `supervisor.py` in the project root. It is the user's tool for a run nobody watches: a deterministic watchdog (no model of its own) that reads `flow status` every few minutes and reacts.

```bash
python supervisor.py 5            # look at the project every 5 minutes
python supervisor.py 5 --dry-run  # only say what it would do
```

It restarts a dead or hung autopilot, approves a waiting plan, repairs a plan that no longer lints, runs `flow advise Sxx --hard` on a blocked step, applies the advisor's plan change, runs `flow final`, and hands whatever no rule solves to the editing agent CLI (a *rescue* session whose work is checked by the machine). **Running it is your approval of its plan changes**; it never pushes or releases, and a stop you asked for stays stopped. Full description, options and limits: section 27 of [STEPLADDER.md](STEPLADDER.md).

## Contents

| Path | Role |
|---|---|
| `install.py` | installation in a project (`--update-tools` refreshes only the tools; it also overwrites `AGENT/tools`, so keep your own settings in `flow.json`) |
| `supervisor.py` | unattended watchdog over the autopilot, copied to the project root (see above) |
| `tools/flow.py`, `tools/flowlib/` | CLI and modules (check, lint, gates, worker, autopilot, review, advisor, publish, journal, final, doctor...) |
| `tools/profiles/*.json` | stack profiles — a new stack = a new JSON file |
| `tools/presets/*.json` | presets (`remote`, `one-card`, `strata`) — overlays on `AGENT/flow.json` |
| `tools/templates/init.ps1` | the `init.ps1` template that `install.py` copies to the project root |
| `agent/` | `AGENT/` templates: manuals (SUPERVISOR, PLANNER, REVIEWER, **ARCHITECT_GUIDE**), worker protocol (START, RULES, HINTS), state, spec, `flow.json`, `Modelfile.qwen` |
| `REQUIREMENTS_TEMPLATE.md` | requirements template for the architect |
| `plan_promtpt.template.md` | ready-made one-shot prompt (see above) |
| `builder/` | project builder: prompt + requirements + process description |
| `selftest/` | tests: core, CLI e2e, autopilot with a mock worker, mock LLM server, presets, advisor, `init.ps1`, journal, publishing; how to run: `todo.md` section B |
| `CHANGELOG.md` | changes between versions (what to refresh in existing projects) |
| `todo.md` | what is UNVERIFIED and still to be done on the target machine |

## Presets

| | `remote` (default) | `one-card` | `strata` |
|---|---|---|---|
| worker | local coder in Ollama | local coder in Ollama | model in an OpenAI-compatible engine |
| supervisor | remote model (e.g. Qwen4 Max) or agentic CLI | a second local model (`gpt-oss:20b`) on the same card | the same model as the worker |
| escalation | off by default (`escalation.enabled: false`) | Claude CLI (4th attempt) | Claude CLI |
| model swap on the card | no | yes (`gpu.swap`, in the background) | no (one engine, one model) |

Selection: `install.py --preset`, section 10 of the builder requirements, or later `flow preset` (list), `flow preset <mode>` (preview), `flow preset <mode> --apply` (write; then commit). A preset changes only the supervisor settings, `gpu`, `escalation`, `reviewer` and part of `autopilot`. Details and trade-offs: sections 4.0, 21 and 26 of the document.

Step flow: preflight → worker attempts with a cumulative note `tmp/flow/Sxx-hint.md` after each failure → after 3 failures escalation (Claude CLI) → independent gates → supervisor review → commit → optional push (`autopilot.push`, default `never`) → next step.

## `flow` commands

- **state and diagnostics:** `status` · `doctor [--probe]` · `stats` · `watch` · `report` · `replay` · `bench` · `preset`
- **plan:** `lint` · `plan` · `plan-accept` · `plan-approve [--through Sxx]` · `amend` · `ready [--handoff]` · `split` · `red-check` · `green-check`
- **work:** `start` · `wait` · `stop` · `run` · `step` · `autopilot` · `commit` · `check` · `gates` · `static` · `mutate` · `sizes` · `budget` · `review` · `triage` · `proof`
- **supervisor sessions:** `resume` · `manual` · `brief` · `digest`
- **blockers and recovery:** `advise` · `recover` · `discard`
- **change after completion:** `change`
- **journal and release:** `issue` · `issues` · `final` · `publish` · `release --i-understand`

Description and output contracts: sections 7, 8, 18 of the document; `flow <command> --help`.

## Mechanisms

- **Saving supervisor tokens.** The supervisor does not read raw logs or diffs: `flow brief` (failure), `flow digest` (step finished), `flow resume` + `flow manual` (new session). Model-based review/triage only where the rules do not decide; `flow stats` shows usage per role, `supervisor.budget_tokens` is a hard safety limit (section 14).
- **Quality and mechanical supervision (2.1).** Gates: static analysis, mutations, the planner's reference tests (the worker does not change them), requirement coverage (`Covers:` ↔ D1, D2...), invariants after the commit. Autopilot: single-instance lock, recovery after a crash, circuit breakers (`SPEC SUSPECT`).
- **Plan checked before start (2.9).** `flow lint` rejects frozen reference tests with fewer than 2 assertions per test (such a step would block forever) and warns when a step reads/edits too many tokens (`limits.max_step_read_tokens`). `flow green-check Sxx --solution DIR` proves that the tests can be satisfied.
- **`init.ps1` (2.8).** In the root of every project: one PowerShell command checks git (clean tree, no tracked files missing from disk), `doctor --probe`, `ready` and the project's own checks (the PROJECT CHECKS block is filled in by the architect). The result is `INIT: PASS|FAIL`; `.\init.ps1 -Start` starts a run. `flow ready` without it ends in FAIL. It never approves the plan.
- **Blocker advisor (2.5).** A blocker (the same error after error, `SPEC SUSPECT`, a red red-check) does not end the run without a second opinion: `flow start` asks a stronger model (Claude by default), receives the package `tmp/flow/Sxx-blocker.md` and answers with `ADVICE` (HINT / SPEC_DEFECT / ENV); up to 3 rounds. `escalation.models` is a chain of models from the strongest; when the daily limit of one runs out, the session moves to the next. Manually: `flow advise Sxx`. The package contains code fragments and goes to the cloud of the CLI vendor.
- **Problem journal (2.9).** One file `tmp/flow/flow-issues.md` (outside git, secrets stripped): attempts, stops, state-changing commands, manual entries (`flow issue "text"`). `flow issues` summarizes, `--export FILE` writes a copy for analysing the run and updating the template. The trend metrics `same_fp_steps`, `time_factor` only record (`breakers.advisory`).
- **Release (2.9).** Binaries ALWAYS go to `./RELEASE/<name>-<version>/` (version from the `VERSION` file): `flow publish [--dry-run]`, and `flow final` does it by itself after a green gate. The previous release is kept when publishing fails. No publish command in the stack = SKIP.
- **Change after completion (2.6).** Describe the change in a file (`CHANGES.md`: what to change, what not to touch, how you will recognise success) → `flow change CHANGES.md` → the planner CLI (`change.cmd`, else the escalation CLI) lays out the steps, tests and reference solution, the machine checks them in a copy of the project (red-check, gates, regression; up to 3 rounds) → you read → `flow plan-approve` → `flow start`. Nothing reaches the project without passing validation; the plan is not approved for you (section 24).
- **Lessons from field work (2.4).** Full trace of a failed attempt (`tmp/flow/Sxx-attemptN-work/`), `flow recover` / `flow discard`; `flow amend --spec` for unsatisfiable tests; from a compiler message the runner itself appends type declarations and missing `using`/`import`; `DELIVERABLE MISSING`; provider limits (503/429 — retry, daily limit — `LLM_DOWN` with a diagnosis). Verdict for each item: section 22.
- **Windows desktop applications.** The last stage is a clickable proof (`flow proof`, FlaUI; section 11.1, `tools/proof/README.md`); the scenarios are written by the planner. The PowerShell driver is unverified without Windows (`flow proof --selfcheck`).

## Custom stack

Copy `tools/profiles/custom.json`, set `test_cmd`, `results` (`junit` | `regex` | `go_json` | `exit_only`), the `test_case_rx`/`assert_rx` patterns, protected files and notes on the dialect. Put the file in the project's `AGENT/profiles/` (it overrides the built-in ones) and set `"stack"` in `flow.json`. Individual overrides without a new profile: `profile_overrides` in `flow.json`.

## Notes

- Keys/tokens only in environment variables; the tools never print or save them. The output of `git push` is silenced.
- By default nothing in this template pushes: `flow release --i-understand` is the only way, and the autopilot pushes only after an explicit `autopilot.push` (`step|checkpoint|done`; never `--force`). The worker never pushes.
- **What is verified:** the full test suite (604 tests, 14 skipped) passes on Windows 11 on mocks: without real worker models and without a .NET compiler (last release-history run on Linux: 521/521 in 2.9.1). The real Strata engine and Gemini CLI were verified by the user on their own projects, but the Gemini model names in the presets, `dotnet publish`, `init.ps1` and `Pin-Vulnerable*` in PowerShell remain UNVERIFIED; first-attempt success rate and the share of escalations to the cloud were not measured (after 10+ steps: `flow stats`, `flow issues`). On the target machine start with `todo.md` section B.

## Version history

Full list and instructions for refreshing existing projects: [CHANGELOG.md](CHANGELOG.md).

| Version | What |
|---|---|
| unreleased | `supervisor.py`, the unattended watchdog; optional PLAN block of the advisor |
| 1.0.2 | `strata` and `one-card`: advisor and escalation are the Claude CLI |
| 1.0.1 | first public release |

Pre-release history (the private project `project_flow_template`):

| Version | What |
|---|---|
| 2.9.1 | architect guide, requirements template, one-shot prompt; lint warning about a step that is too costly to read |
| 2.9.0 | problem journal, advisory circuit breakers, assertion gate for reference tests, publishing to `RELEASE/` |
| 2.8.0 | `init.ps1` in the project root |
| 2.7.x | `strata` preset (one OpenAI-compatible engine); 2.7.1: fixes after the first live run |
| 2.6.1 | fixes from an external static review (`selftest/test_review.py`) |
| 2.6 | `flow change` |
| 2.5 | blocker advisor, model chain |
| 2.4 | lessons from field work |
| 2.3 | `remote` / `one-card` presets |

## License and origin

Stepladder is released under the [MIT License](LICENSE). It evolved from a private project called `project_flow_template`; the history of that project is summarised in [CHANGELOG.md](CHANGELOG.md). Every Markdown document exists in English (this name) and in Polish (suffix `_pl`).

Third-party tools are not bundled: the GUI proof driver expects FlaUI (MIT) libraries that you install yourself (see `tools/proof/README.md`).
