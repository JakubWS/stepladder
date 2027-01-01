# REQUIREMENTS — requirements for the project builder

Fill in this file (a copy, not the original) and give its path to the building model as `REQUIREMENTS_FILE`. You write in Polish or English — whichever is more convenient.
Rule: **whatever you do not write here, the model will assume and record as an "assumption for veto"** — but every assumption is a risk that it will build something other than what you want. Section 4 (examples) and section 3 (acceptance criteria) give the most quality. Do not enter any keys or passwords here — only the NAMES of environment variables.
Fill in the `<<...>>` fields; fields marked "(optional)" may be removed.

## 1. Project
- Name: <<e.g. csvtool>>
- What it is (2–5 sentences): <<what it does, for whom, in what situation it is used>>
- Kind: <<library | CLI | HTTP service | desktop application | mobile application | game | scripts | other>>
- To be built from scratch or are we extending existing code? <<from scratch | existing code in: path/URL>>

## 2. Stack and platform
- Language/stack: <<e.g. Python 3.11 with no external dependencies | Node 20 | Kotlin/Gradle | Go 1.22 | "choose yourself, the simplest">>
- Allowed libraries (a closed list; "stdlib only" is a valid answer): <<...>>
- Forbidden libraries / solutions (optional): <<...>>
- Target system (where it has to run): <<Windows 11 | Ubuntu 24.04 | macOS | Android 14 | browser ...>>
- Python interpreter on the machine with the supervisor (used in `flow` commands and Accept scripts): <<python | python3 | py>>

## 3. Functional requirements and acceptance criteria
Each requirement = one sentence + a **criterion that can be checked**: "input → exact result" or "scenario → observable effect". Priority: M (must), S (should), C (could).
| ID | Pri | Requirement | Acceptance criterion (example with the exact result) |
|---|---|---|---|
| R1 | M | <<e.g. the program counts the rows of a CSV file without the header>> | <<`csvtool count data.csv` for a file with a header and 3 rows prints `3`, exit code 0>> |
| R2 | M | <<...>> | <<...>> |
| R3 | S | <<...>> | <<...>> |

## 4. Examples and reference data (THE MOST IMPORTANT SECTION)
The model does not invent values — it takes them from here or from the source of truth in section 5. Give as many examples as you have: correct inputs with exact results, edge cases (empty data, zero, very large, non-ASCII characters), erroneous cases together with the expected error message/code.
- <<example 1: input → result>>
- <<example 2: ...>>
- Files with examples (optional): <<paths to files with reference data>>

## 5. Source of truth
How do we know a result is correct? <<specification/standard/RFC/an existing program that gives reference results/spreadsheet/API documentation — path or URL; or "none: the model should describe the rules based on sections 3–4 and ask me about doubts">>

## 6. Out of scope
What we deliberately do NOT build: <<...>>

## 7. Non-functional requirements and constraints (optional)
- Performance (e.g. "1 million rows in < 5 s"): <<...>>
- Offline / network / privacy / licences / store limits / size: <<...>>
- Interface language and localisation (e.g. pl-PL, dates, numbers): <<...>>

## 8. User interface (optional; only if there is one)
- Screens/commands and their behaviour: <<...>>
- What I judge myself visually (these items go to the Definition of done as `(human)` — the machine will not check them): <<...>>
- **A Windows desktop application? Clickable paths to be checked by machine** (each becomes a click-test scenario at the end of the project: "I click X, type Y → I will see Z"; give the exact texts/values that should appear; if not applicable, write "not applicable"):
  1. <<e.g. "Start" with monitoring running → the status label shows "Running">>
  2. <<e.g. adding a server with an empty "Host" field → message "Host is required", the server does not appear in the list>>
  3. <<...>>

## 9. What "done" means
In your own words, how you will check at the end that the project is ready: <<e.g. "I run the commands from section 3 on my files and the results match; the whole thing works on Windows without installing anything except Python">>

## 10. Execution environment (the machine with the supervisor and the local model)
- **Supervisor mode (template switch)**: <<strata | remote | one-card>>
  - `strata` — one local OpenAI-compatible engine (e.g. Strata) holds one model for both the worker and the supervisor; the advisor and the escalation are the Claude CLI.
  - `remote` — the supervisor is a strong remote model (e.g. Qwen4 Max via API) or an agentic CLI: it plans, reviews according to risk, escalates and handles stops.
  - `one-card` — the supervisor is a second LOCAL model (by default `gpt-oss:20b`) on the same card as the worker; the autopilot swaps models on the card; after 3 failed attempts at a step it escalates to a cloud agent (by default the Claude CLI); review before every commit; stops are handled by a human or a cloud agent.
  Don't know? Leave empty = `remote` (I will record it as an assumption). The mode can be changed later in a finished project (`flow preset`).
- `one-card` only: supervisor model in Ollama: <<gpt-oss:20b | other>>; card and memory: <<e.g. RTX 3080 10 GB, 64 GB RAM>>; escalation — the agentic CLI and its command: <<claude (default) | other + flags>>; push after commits: <<never (default) | step | checkpoint | done>> and the remote repository name <<origin>> (credentials only in the environment/manager, never here)
- Worker model in Ollama (name after `ollama create`): <<qwen3-coder-32k>>
- Supervisor (`remote` only): CLI/model: <<e.g. Qwen CLI with Qwen4 Max>>; context files read by this CLI: <<AGENTS.md,QWEN.md | GEMINI.md | CLAUDE.md ...>>
- Supervisor API endpoint (`remote` only; for headless commands: plan/triage/review) — address and model name: <<base_url, model or "none">>; NAME of the environment variable with the key (not the key!): <<FLOW_SUPERVISOR_API_KEY>>
- Reviewer: <<none | the same model as the supervisor | an external CLI, e.g. `gemini -p`>> (optional; default: the same model, only for risky steps)
- Notification when the autopilot stops/finishes (optional): <<command, e.g. `notify-send` / webhook; or "none">>
- Sandbox for the worker's commands (optional): <<none | bwrap (Linux) | docker + an image with the stack tools>>
- Time limit of a single tool call in the supervisor CLI, in seconds (e.g. 120, 600; "don't know" = 120): <<...>> — `flow wait` blocks for as long as is set in `watch.wait_sec`; when it elapses it returns `TIMEOUT` (healthy) and the supervisor calls it again
- Windows desktop application — a machine with a desktop (only if there are clickable paths in section 8): does it run on a logged-in, unlocked, interactive desktop (not a service, not a locked screen)? <<yes | don't know>>; where the FlaUI libraries are (`FlaUI.Core.dll`, `FlaUI.UIA3.dll`, `Interop.UIAutomationClient.dll` in one directory): <<path | "not there yet" — I will install them following `tools/proof/README.md`>>; the command that builds the application before click tests: <<e.g. dotnet build -c Release>>; UI in WinForms/WPF/other: <<...>>
- Stack tools installed on this machine (versions): <<e.g. Python 3.11, git 2.43, node 20>>

## 11. Quality preferences (optional; write "default" if you have no opinion)
- Mutations (do the tests detect errors in the new code): <<default (by stack) | warn | require | disable>>
- Checkpoints (full verification every N steps): <<default 5>>
- Approving the plan in batches: <<yes, the first batch = the first vertical slice | I will approve everything at once>>
- What I should receive at the end besides the code (README, documentation, a launch script): <<...>>

## 12. Decisions and answers you already have (optional)
<<everything the model would ask about anyway: settled choices, naming preferences, things you dislike>>
