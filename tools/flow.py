#!/usr/bin/env python3
"""flow - one CLI for the whole supervisor/worker flow.   Usage: python AGENT/tools/flow.py <command> [options]

Contracts (other tools and the autopilot parse these): last line of `check` = 'RESULT: PASS|FAIL ...';
`sizes` = 'SIZES: OK|FAIL n'; `gates` = 'GATES: PASS|FAIL'; `lint` = 'LINT: PASS|FAIL ...'; `run` = 'RUNNER: <STATUS> ...'
(exit 0 PASS, 1 FAIL/STUCK, 3 BLOKADA, 4 LLM_DOWN); `step` = 'NEXT STEP: Sxx' | 'ALL STEPS DONE'; `commit` = 'STEP: COMMITTED ...';
`wait` = 'WAIT: DONE|STOPPED|NONE|CRASHED|DIED|STALLED|TIMEOUT|EVENT|ERROR ...' (exit 0,1,2,3,3,4,5,6,7); `start` = 'START: OK|FAIL|ALREADY RUNNING ...';
`proof` = 'PROOF: PASS|FAIL|ERROR ...' (exit 0, 1, 2);
`advise` = 'ADVISE: HINT|SPEC_DEFECT|ENV|NO ADVICE|UNAVAILABLE ...' (exit 0 hint, 1 defect/env diagnosed, 2 unavailable, 3 provider limit);
`change` = 'CHANGE: OK|FAIL|STOPPED|DRY RUN ...' (exit 0 planned, 1 the planner's output did not validate or could not be applied, 2 refused before asking, 3 provider limit).
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def build_parser():
    ap = argparse.ArgumentParser(prog="flow", description=__doc__.split("\n")[0])
    ap.add_argument("--root", help="project root (default: two levels above this script)")
    from flowlib import __version__
    ap.add_argument("--version", action="version", version=f"flow {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def cmd(name, help_, **kw):
        p = sub.add_parser(name, help=help_)
        return p

    cmd("status", "where are we and what to do next (phase pointer)")
    p = cmd("doctor", "diagnose environment, models, config, plan")
    p.add_argument("--probe", action="store_true", help="also send a live tool-call probe to the worker/supervisor models")
    cmd("stats", "attempt statistics, calibration advice and model token usage")
    p = cmd("recover", "list / restore the complete files an earlier (rolled back) attempt of a step wrote")
    p.add_argument("id")
    p.add_argument("--attempt", type=int, default=None)
    p.add_argument("--only", nargs="+", default=None, metavar="PATH")
    p.add_argument("--apply", action="store_true", help="copy the files into the tree (default: preview)")
    p.add_argument("--force", action="store_true", help="overwrite files that have other uncommitted changes")
    p = cmd("discard", "throw away an interrupted / unwanted dirty tree (a full copy is kept); needs --yes")
    p.add_argument("--yes", action="store_true")
    p = cmd("green-check", "prove a step's spec tests can be satisfied: run them against a reference solution in a sandbox copy")
    p.add_argument("id")
    p.add_argument("--solution", required=True, metavar="DIR", help="reference files laid out relative to the project root")
    p.add_argument("--keep", action="store_true", help="keep the sandbox (to look at it)")
    p.add_argument("--timeout", type=int, default=900)
    p = cmd("preset", "supervisor setup: list presets, preview a switch (remote | one-card | strata), --apply to write AGENT/flow.json")
    p.add_argument("name", nargs="?")
    p.add_argument("--apply", action="store_true", help="write the change (default: preview only)")
    p = cmd("advise", "ask the blocker advisor (a stronger model, the agent CLI) about a blocked step; a HINT leads the next attempt of that step")
    p.add_argument("id", nargs="?", default=None, help="the step (with --hard: optional, default = the next pending step)")
    p.add_argument("--note", default="", help="what you observed (added to the blocker pack as evidence)")
    p.add_argument("--hard", "--advise-hard", "--autofix", action="store_true", dest="hard",
                   help="do the whole blockade procedure yourself, in the foreground: judge leftovers in the tree with the gates (PASS = commit, FAIL = discard), "
                        "then advice -> coder -> final advice -> escalations (>= 5) -> gates -> review -> commit of THIS step; afterwards only `flow start`")
    p = cmd("change", "turn a change-request file into NEW plan steps (a stronger model plans, the machine validates in a sandbox copy); you approve, then `flow start`")
    p.add_argument("file", metavar="FILE", help="what you want changed: what, where, what must stay as it is, how you will recognise success")
    p.add_argument("--rounds", type=int, default=None, help="planner <-> machine rounds (default change.rounds = 3)")
    p.add_argument("--dry-run", action="store_true", dest="dry_run", help="plan and validate only; the result stays in tmp/flow/change/out/")
    p.add_argument("--keep", action="store_true", help="keep the sandbox copy (to look at it)")
    p.add_argument("--no-baseline", action="store_true", dest="no_baseline", help="do not require a green build/test run before planning")
    p = cmd("brief", "bounded failure brief of a step (instead of reading logs)")
    p.add_argument("id", nargs="?")
    p.add_argument("--max-chars", type=int, default=3500, dest="max_chars")
    p = cmd("digest", "bounded review packet of a finished step (instead of reading diffs)")
    p.add_argument("id", nargs="?")
    p.add_argument("--max-chars", type=int, default=3000, dest="max_chars")
    p = cmd("start", "start the autopilot detached; returns when it is confirmed running (or already ended)")
    p.add_argument("--change", metavar="FILE", default=None, help="do NOT start: plan the change request in FILE into new steps (= `flow change FILE`), then approve and start")
    p.add_argument("--once", action="store_true")
    p.add_argument("--max-attempts", type=int, default=None, dest="max_attempts")
    p.add_argument("--startup-timeout", type=int, default=60, dest="startup_timeout")
    p.add_argument("--hard", "--advise-hard", action="store_true", dest="hard", help="finish a blocked step on its own: judge leftovers in the tree with the gates (PASS = commit, FAIL = discard), every breaker advisory, advice at once, >= 5 escalations (this run only)")
    p = cmd("wait", "block until the autopilot ends, breaks or hangs (one compact result, distinct exit code per outcome)")
    p.add_argument("--timeout", type=int, default=None, help="seconds to block (default watch.wait_sec = 300); on timeout exit 5 = still healthy")
    p.add_argument("--poll", type=float, default=None)
    p.add_argument("--on", default="", help="also return on events: step (a step was committed), fail (an attempt failed), attempt (any attempt ended), proof (a GUI proof round ended)")
    p.add_argument("--since", type=int, default=None, help="event sequence number already seen (printed as SEQ:)")
    p = cmd("stop", "stop the autopilot: graceful (AGENT/STOP) or --kill (SIGTERM, then SIGKILL, worker included)")
    p.add_argument("--kill", action="store_true")
    p.add_argument("--force", action="store_true", help="with --kill: kill even if the process cannot be verified as the autopilot")
    p = cmd("watch", "live view of an unattended run (step, attempt, worker speed, context use, log tail)")
    p.add_argument("--once", action="store_true")
    p.add_argument("--interval", type=int, default=15)
    p = cmd("report", "deterministic progress report for the user (facts and evidence only)")
    p.add_argument("--write", action="store_true", help="also save it as AGENT/REPORT.md")
    cmd("resume", "handoff packet for a fresh supervisor session")
    p = cmd("manual", "print only the relevant section(s) of SUPERVISOR.md")
    p.add_argument("topic", nargs="?")
    p = cmd("replay", "timeline of the last worker session of a step")
    p.add_argument("id", nargs="?")
    p = cmd("check", "build + tests (the single verification gate)")
    p.add_argument("--filter", default="")
    p.add_argument("--build", action="store_true")
    p.add_argument("--release", action="store_true")
    cmd("sizes", "file/function limits and forbidden patterns")
    p = cmd("static", "static-analysis gate (linter / syntax check from the stack profile)")
    p.add_argument("--all", action="store_true", help="check every tracked source file, not only changed ones")
    cmd("lint", "mechanical plan lint of AGENT/STEPS.md")
    p = cmd("mutate", "mutation gate: do the step's tests notice bugs in the new code?")
    p.add_argument("id", nargs="?")
    p.add_argument("--max", type=int, default=None, help="max mutants (default mutation.max_mutants)")
    p = cmd("step", "print next (or given) step")
    p.add_argument("id", nargs="?")
    p = cmd("budget", "prompt size of a step for the 32k worker")
    p.add_argument("id", nargs="?")
    p = cmd("gates", "all post-step gates (static, sizes, tests, guard, acceptance, regression)")
    p.add_argument("id", nargs="?")
    p.add_argument("--since", default="HEAD")
    p.add_argument("--build", action="store_true")
    p.add_argument("--release", action="store_true")
    p = cmd("red-check", "acceptance commands of a step must FAIL before implementation")
    p.add_argument("id", nargs="?")
    p = cmd("run", "one worker session on one step (or --task file)")
    p.add_argument("id", nargs="?")
    p.add_argument("--steps")
    p.add_argument("--task")
    p.add_argument("--allow", default="")
    p.add_argument("--note")
    p.add_argument("--role", default="worker", choices=["worker", "escalation"])
    p = cmd("autopilot", "unattended loop over all steps")
    p.add_argument("--hard", "--advise-hard", action="store_true", dest="hard", help="finish a blocked step on its own: judge leftovers in the tree with the gates (PASS = commit, FAIL = discard), every breaker advisory, advice at once, >= 5 escalations (this run only)")
    p.add_argument("--change", metavar="FILE", default=None, help="do NOT run the loop: plan the change request in FILE into new steps (= `flow change FILE`)")
    p.add_argument("--once", action="store_true")
    p.add_argument("--max-attempts", type=int, default=None)
    p = cmd("commit", "tick a step, update LOG/STATE, git commit")
    p.add_argument("id")
    p.add_argument("--who", default="supervisor")
    p.add_argument("--note", default="")
    p = cmd("publish", "build the binaries and publish them to ./RELEASE/<name>-<version>/ (flow final does it too)")
    p.add_argument("--dry-run", action="store_true", help="print the command and the folder, run nothing")
    p = cmd("issue", "add a note (cause / fix / lesson) to the flow-issues journal tmp/flow/flow-issues.md")
    p.add_argument("text")
    p.add_argument("--kind", default="NOTE")
    p.add_argument("--step", default="")
    p.add_argument("--cause", default="")
    p.add_argument("--fix", default="")
    p = cmd("issues", "summary of the flow-issues journal (one file with every problem of the run)")
    p.add_argument("--path", action="store_true", help="print the path of the journal")
    p.add_argument("--export", metavar="FILE", help="copy the journal to FILE (send it back with the project)")
    p.add_argument("--tail", type=int, default=12)
    p = cmd("review", "second-model review of the changed files")
    p.add_argument("id", nargs="?")
    p.add_argument("--since", default="HEAD")
    p = cmd("triage", "classify the last failure of a step and print the note")
    p.add_argument("id", nargs="?")
    cmd("plan", "draft AGENT/STEPS.draft.md with the supervisor model")
    cmd("plan-accept", "promote a lint-clean draft to AGENT/STEPS.md")
    p = cmd("plan-approve", "record the user's approval of the current plan")
    p.add_argument("--through", default=None, help="approve only the steps up to this one (the rest stays unapproved)")
    p = cmd("amend", "change the plan in a controlled way (add / replace / drop a step; lint + re-approval)")
    p.add_argument("--add", metavar="FILE")
    p.add_argument("--replace", nargs=2, metavar=("Sxx", "FILE"))
    p.add_argument("--drop", metavar="Sxx")
    p.add_argument("--spec", nargs=2, metavar=("Sxx", "PATH"), help="amend a FROZEN spec test of a step (both copies, justified, committed on its own)")
    p.add_argument("--from", dest="from_file", metavar="FILE", help="with --spec: the new content (default: the copy in the tree, which you edited)")
    p.add_argument("--reason", default="", help="with --spec: why the assertion is impossible or wrong (evidence); recorded in AGENT/DEVIATIONS.md")
    p.add_argument("--no-commit", action="store_true", dest="no_commit")
    p = cmd("ready", "is the freshly built project ready for the supervisor? (builder checklist)")
    p.add_argument("--handoff", action="store_true", help="(re)write AGENT/START_SUPERVISOR.md instead of checking")
    p.add_argument("--notes-file", dest="notes_file", help="with --handoff: text for the BUILDER-NOTES block")
    p.add_argument("--no-red", action="store_true", dest="no_red", help="skip the red-check of Accept scripts / spec tests")
    p.add_argument("--no-baseline", action="store_true", dest="no_baseline", help="skip the baseline build+tests")
    p = cmd("split", "split a step into smaller ones with the supervisor model")
    p.add_argument("id")
    p = cmd("proof", "GUI proof of done: run the click-test scenarios (AGENT/scenarios) through the UI-automation driver (FlaUI)")
    p.add_argument("--scenario", help="run only this scenario (diagnosis; does not count as the proof)")
    p.add_argument("--fix", action="store_true", help="on failure, turn each failed scenario into an approved fix step")
    p.add_argument("--validate", action="store_true", help="only lint the scenario files")
    p.add_argument("--status", action="store_true", help="is there a fresh PASS for the current commit?")
    p.add_argument("--selfcheck", action="store_true", help="run the demo app + demo scenarios through the driver (checks FlaUI and the desktop session)")
    p = cmd("bench", "measure a model as the local supervisor reviewer: seeded defects + correct decoys through the real review prompt")
    p.add_argument("--model", action="append", help="model to test (repeatable); default: the configured supervisor model")
    cmd("final", "product-level gate after the last step")
    p = cmd("release", "version bump + full check + commit + push (explicit consent only)")
    p.add_argument("--i-understand", action="store_true", dest="i_understand")
    return ap


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    if args.root:
        os.environ["FLOW_ROOT"] = args.root
    from flowlib import llm
    from flowlib.config import Cfg
    cfg = Cfg()
    llm.set_usage_log(cfg.tmp / "llm-usage.jsonl")
    from flowlib import journal
    try:
        rc = dispatch(cfg, args)
    except SystemExit as e:
        journal.command(cfg, args, e.code if e.code is not None else 0)
        raise
    except BaseException as e:  # a crash or Ctrl-C of a changing command is exactly what the journal is for
        journal.command(cfg, args, f"{type(e).__name__}")
        raise
    journal.command(cfg, args, rc)
    return rc


def dispatch(cfg, a):
    c = a.cmd
    if c == "status":
        from flowlib.state import status_main
        return status_main(cfg, a)
    if c == "doctor":
        from flowlib.doctor import doctor_main
        return doctor_main(cfg, a)
    if c in ("brief", "digest", "resume", "manual"):
        from flowlib import brief
        return getattr(brief, c + "_main")(cfg, a)
    if c == "change" or (c in ("start", "autopilot") and getattr(a, "change", None)):  # the switch only PLANS: the loop never starts on the same command
        from flowlib.change import change_main
        return change_main(cfg, a)
    if c in ("start", "wait", "stop"):
        from flowlib import waiter
        return getattr(waiter, c + "_main")(cfg, a)
    if c == "watch":
        from flowlib.watch import watch_main
        return watch_main(cfg, a)
    if c == "report":
        from flowlib.report import report_main
        return report_main(cfg, a)
    if c == "publish":
        from flowlib.publish import publish_main
        return publish_main(cfg, a)
    if c == "issue":
        from flowlib.journal import issue_main
        return issue_main(cfg, a)
    if c == "issues":
        from flowlib.journal import issues_main
        return issues_main(cfg, a)
    if c == "advise":
        from flowlib.advisor import advise_main
        return advise_main(cfg, a)
    if c == "amend":
        from flowlib.amend import amend_main
        return amend_main(cfg, a)
    if c == "ready":
        from flowlib import ready
        return (ready.handoff_main if a.handoff else ready.ready_main)(cfg, a)
    if c == "replay":
        from flowlib.state import replay_main
        return replay_main(cfg, a)
    if c == "stats":
        from flowlib.state import stats_main
        return stats_main(cfg, a)
    if c == "check":
        from flowlib.check import check_main
        return check_main(cfg, a)
    if c == "mutate":
        from flowlib.mutate import mutate_main
        return mutate_main(cfg, a)
    if c == "static":
        from flowlib import gitx, static
        files = gitx.git(cfg.root, "ls-files").stdout.splitlines() if a.all else gitx.changed_files(cfg.root)
        st, lines = static.run_static(cfg, files, all_files=a.all)
        print("\n".join(lines))
        print(f"STATIC: {st.upper()}")
        return 1 if st == "fail" else 0
    if c == "sizes":
        from flowlib.sizes import sizes_main
        return sizes_main(cfg, a)
    if c == "lint":
        from flowlib.lint import run_lint
        return run_lint(cfg)[0]
    if c in ("step", "budget", "red-check", "commit", "plan-approve"):
        return small_commands(cfg, a)
    if c == "gates":
        from flowlib.gates import gates_main
        return gates_main(cfg, a)
    if c == "run":
        from flowlib.worker import worker_main
        return worker_main(cfg, a)
    if c == "recover":
        from flowlib.recover import recover_main
        return recover_main(cfg, a)
    if c == "green-check":
        from flowlib.greencheck import green_check_main
        return green_check_main(cfg, a)
    if c == "discard":
        from flowlib.recover import discard_main
        return discard_main(cfg, a)
    if c == "preset":
        from flowlib.presets import preset_main
        return preset_main(cfg, a)
    if c == "autopilot":
        from flowlib.autopilot import autopilot_main
        return autopilot_main(cfg, a)
    if c == "review":
        from flowlib.review import review_main
        return review_main(cfg, a)
    if c == "triage":
        from flowlib.triage import triage_main
        return triage_main(cfg, a)
    if c in ("plan", "plan-accept", "split"):
        return supervisor_commands(cfg, a)
    if c == "proof":
        from flowlib.proof import proof_main
        return proof_main(cfg, a)
    if c == "bench":
        from flowlib.bench import bench_main
        return bench_main(cfg, a)
    if c == "final":
        from flowlib.final import final_main
        return final_main(cfg, a)
    if c == "release":
        from flowlib.release import release_main
        return release_main(cfg, a)
    return 2


def small_commands(cfg, a):
    from flowlib import gates, state
    from flowlib.steps import Steps
    from flowlib.util import est_tokens
    steps = Steps.load(cfg.steps_file)
    if a.cmd == "plan-approve":
        if a.through and a.through not in steps.order:
            print(f"PLAN: FAIL unknown step {a.through}")
            return 1
        from flowlib import initcheck
        init_lvl, init_detail = initcheck.status(cfg)  # BEFORE the approval commit below moves HEAD
        state.approve_plan(cfg, steps, a.through)
        from flowlib import gitx
        if gitx.has_head(cfg.root):
            gitx.commit_paths(cfg.root, ["AGENT/PLAN_APPROVED"], "plan: approved by the user")
        print("PLAN: approved" + (f" through {a.through}" if a.through else "") + " (hash recorded in AGENT/PLAN_APPROVED)")
        if init_lvl != "OK":
            print(f"PLAN: WARN init.ps1: {init_detail}")
        return 0
    sid = getattr(a, "id", None) or steps.next_id()
    if not sid:
        print("ALL STEPS DONE")
        return 0
    step = steps.get(sid)
    if not step:
        print(f"NO SUCH STEP: {sid}")
        return 1
    if a.cmd == "step":
        print(f"NEXT STEP: {sid}" if not a.id else f"STEP: {sid}")
        print(step.raw)
        return 0
    if a.cmd == "budget":
        from flowlib.worker import step_prompt, system_prompt
        sys_t, usr_t = system_prompt(cfg, "worker"), step_prompt(cfg, step, "")
        ctx = int(cfg.get("worker.num_ctx"))
        print(f"BUDGET {sid}: system ~{est_tokens(sys_t)} + step ~{est_tokens(usr_t)} tokens of {ctx} "
              f"(history budget {cfg.get('worker.hist_tokens')})")
        return 0
    if a.cmd == "red-check":
        ok, msg = gates.red_check(cfg, step)
        print(msg)
        return 0 if ok else 1
    ok, msg = state.commit_step(cfg, sid, a.who, a.note)
    print(msg)
    return 0 if ok else 1


def supervisor_commands(cfg, a):
    from flowlib import llm, supervisor
    try:
        if a.cmd == "plan":
            return supervisor.plan(cfg)
        if a.cmd == "plan-accept":
            return supervisor.plan_accept(cfg)
        ok = supervisor.split_step(cfg, a.id, "(manual split request)")
        print("SPLIT: OK (review the new steps, then plan-approve)" if ok else "SPLIT: FAIL (see lint errors / supervisor config)")
        return 0 if ok else 1
    except llm.LLMError as e:
        print(f"SUPERVISOR: FAIL {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
