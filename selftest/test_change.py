"""`flow change FILE` (change.py): a change request after the project is finished becomes NEW plan steps - planned by a stronger model, validated by
the machine in a sandbox copy, applied and committed only when everything holds, approved by the human, run by the autopilot.

Everything runs against the fake agent CLI (fake_agent.py, FAKE_PLANNER) and a fake coder (fake_runner_change.py). NOT covered here (todo.md B7): the
real Gemini CLI writing files in its approval mode, the quality of real plans, heavy stacks (.NET / npm) in the sandbox copy, Windows.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fixtures_change import FINISHED_PLAN, REQUEST, files as planned_files
from fixtures_tok import TEST, TOK
from helpers import HERE, PLAN, TEMPLATE, flow, make_project, sh

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"
sys.path.insert(0, str(TEMPLATE / "tools"))

FAKE_AGENT = HERE / "fake_agent.py"
FAKE_CODER = HERE / "fake_runner_change.py"
MODELS = ["m-strong", "m-weak"]
ASSUMPTIONS = "# Assumptions\nA small Python tokenizer library.\n"
ASSUMPTIONS_DOD = ASSUMPTIONS + "\n## Definition of done\n- D1: the tokenizer splits arithmetic strings\n"


def esc(**over):
    base = {"enabled": True, "backend": "agent_cli", "timeout_sec": 60, "quota_wait_sec": 0, "quota_retries": 0,
            "cmd": [sys.executable, str(FAKE_AGENT), "--model", "{model}", "{prompt}"], "models": list(MODELS)}
    base.update(over)
    return base


def finished(request=REQUEST, tracked=True, escalation=None, change=None, dod=False, plan=FINISHED_PLAN, broken_baseline=False):
    """A FINISHED project: S01 done, AGENT/DONE written, the request file at the root (committed with the project unless tracked=False)."""
    if dod:
        plan = plan.replace("Kind: code\n", "Kind: code\nCovers: D1\n", 1)
    cfg = {"escalation": esc(**(escalation or {})), "change": dict({"rounds": 3}, **(change or {})),
           "autopilot": {"runner_cmd": [sys.executable, str(FAKE_CODER)], "attempt_plan": ["worker"], "auto_split": False, "review": False,
                         "red_check": True}}
    proj = make_project(plan=plan, flow_cfg=cfg)
    for rel, text in {"src/tok.py": TOK, "tests/test_tok.py": TEST, "AGENT/spec/00-assumptions.md": ASSUMPTIONS_DOD if dod else ASSUMPTIONS,
                      "AGENT/spec/01-architecture.md": "# Architecture\nOne module per concern under src/.\n", "AGENT/DONE": "done\n",
                      "tests/test_broken.py": ("import unittest\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(1, 2)\n"
                                               if broken_baseline else "")}.items():
        if text:
            (proj / rel).write_text(text, encoding="utf-8")
    if request is not None and tracked:
        (proj / "CHANGES.md").write_text(request, encoding="utf-8")
    sh(["git", "add", "-A"], proj)
    r = sh(["git", "commit", "-q", "-m", "finished"], proj)
    assert r.returncode == 0, r.stdout + r.stderr
    if request is not None and not tracked:
        (proj / "CHANGES.md").write_text(request, encoding="utf-8")
    return proj


def change(proj, *args, planner="good", env=None):
    return flow(proj, "change", "CHANGES.md", *args, env=dict({"FAKE_PLANNER": planner}, **(env or {})))


def head(proj):
    return sh(["git", "rev-parse", "HEAD"], proj).stdout.strip()


def porcelain(proj):
    return sh(["git", "status", "--porcelain"], proj).stdout.strip()


def calls(proj, kind="planner"):
    p = proj / "tmp" / "flow" / "agent-calls.jsonl"
    rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []
    return [r for r in rows if r["kind"] == kind]


def text(proj, rel):
    return (proj / rel).read_text(encoding="utf-8")


def findings(proj, n=1):
    return text(proj, f"tmp/flow/change/findings-{n}.md")


class Untouched:
    """After a refusal or a failed plan the project must be EXACTLY as it was."""

    def assertUntouched(self, proj, before):
        self.assertEqual(before, head(proj), "no commit")
        self.assertEqual("", porcelain(proj), "the tree is clean (the request file included)")
        self.assertNotIn("S02", text(proj, "AGENT/STEPS.md"))
        self.assertTrue((proj / "AGENT" / "DONE").exists(), "the project is still finished")
        self.assertFalse((proj / "src" / "count.py").exists(), "the reference solution never enters the project")


class PlannedAndApplied(unittest.TestCase, Untouched):
    def test_a_valid_plan_is_validated_applied_and_committed_and_the_project_is_open_again(self):
        proj = finished()
        before = head(proj)
        r = change(proj)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        for w in ("S02: red-check ok (the frozen tests fail before the step)", "S02: gates ok (every gate of the autopilot passes with the reference, full regression included)",
                  "CHANGE: OK 001 'Count the numbers'", "The plan is NOT approved"):
            self.assertIn(w, r.stdout)
        steps = text(proj, "AGENT/STEPS.md")
        self.assertIn("- [x] S01 Tokenizer\n- [ ] S02 Count numbers", steps)
        self.assertIn("## S02 Count numbers", steps)
        self.assertEqual(text(proj, "AGENT/spec-tests/S02/tests/test_spec_count.py"), planned_files()["spec-tests/S02/tests/test_spec_count.py"])
        self.assertFalse((proj / "AGENT" / "DONE").exists(), "the project is open again")
        self.assertFalse((proj / "src" / "count.py").exists(), "the reference solution is a proof, it does not enter the project")
        self.assertTrue((proj / "tmp" / "flow" / "change" / "out" / "solution" / "S02" / "src" / "count.py").is_file(), "...it stays in tmp/ for the human")
        self.assertNotEqual(before, head(proj))
        self.assertEqual("", porcelain(proj), "everything is committed: `flow start` finds a clean tree")
        msg = sh(["git", "log", "-1", "--format=%B"], proj).stdout
        self.assertIn("plan: change request 001 count-the-numbers (S02)", msg)
        self.assertNotIn("Co-Authored", msg)
        self.assertNotIn("Claude", msg)

    def test_the_record_keeps_the_request_the_steps_what_was_checked_and_the_planners_questions(self):
        proj = finished()
        self.assertEqual(0, change(proj).returncode)
        rec = text(proj, "AGENT/CHANGES/001-count-the-numbers.md")
        for w in ("The tokenizer is done. We now need a function", "| S02 | code | Count numbers | src/count.py | 1 |", "NOT approved", "red-check ok", "gates ok",
                  "should negative numbers count?", "in 1 round(s)", "m-strong"):
            self.assertIn(w, rec)
        self.assertIn("CHANGE REQUEST 001 (Count the numbers): steps S02", text(proj, "AGENT/DEVIATIONS.md"))
        self.assertIn("S02", sh(["git", "show", "--stat", "--format=", "HEAD"], proj).stdout)

    def test_the_plan_is_not_approved_so_status_asks_for_a_review_and_the_autopilot_refuses(self):
        proj = finished()
        self.assertEqual(0, change(proj).returncode)
        self.assertIn("PHASE: PLAN_REVIEW", flow(proj, "status").stdout)
        r = flow(proj, "autopilot")
        self.assertNotEqual(0, r.returncode)
        self.assertIn("plan not approved", r.stdout + r.stderr)
        self.assertFalse((proj / "src" / "count.py").exists())

    def test_after_the_approval_the_autopilot_implements_the_new_step_with_the_frozen_tests(self):
        proj = finished()
        self.assertEqual(0, change(proj).returncode)
        self.assertEqual(0, flow(proj, "plan-approve").returncode)
        r = flow(proj, "autopilot")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("red-check ok", r.stdout, "the autopilot's own red-check agrees with the sandbox")
        self.assertIn("- [x] S02 Count numbers", text(proj, "AGENT/STEPS.md"))
        self.assertTrue((proj / "src" / "count.py").exists())
        self.assertEqual(text(proj, "tests/test_spec_count.py"), planned_files()["spec-tests/S02/tests/test_spec_count.py"], "the FROZEN test, byte for byte")
        self.assertEqual("", porcelain(proj))

    def test_an_untracked_request_file_is_committed_with_the_plan(self):
        proj = finished(tracked=False)
        self.assertIn("?? CHANGES.md", porcelain(proj))
        self.assertEqual(0, change(proj).returncode)
        self.assertEqual("CHANGES.md", sh(["git", "ls-files", "CHANGES.md"], proj).stdout.strip())
        self.assertEqual("", porcelain(proj))

    def test_a_failure_while_applying_puts_the_tree_back_exactly_as_it_was(self):
        proj = finished(tracked=False)
        (proj / "AGENT" / "CHANGES").write_text("a file where the records directory should be\n", encoding="utf-8")  # makes the record impossible
        sh(["git", "add", "AGENT/CHANGES"], proj)
        sh(["git", "commit", "-qm", "obstacle"], proj)
        before = head(proj)
        r = change(proj)
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("could not apply the plan", r.stdout)
        self.assertIn("restored", r.stdout)
        self.assertEqual(before, head(proj))
        self.assertNotIn("S02", text(proj, "AGENT/STEPS.md"))
        self.assertFalse((proj / "AGENT" / "spec-tests" / "S02").exists())
        self.assertTrue((proj / "AGENT" / "DONE").exists())
        self.assertEqual("?? CHANGES.md", porcelain(proj), "only the (untracked) request is left, intact")
        self.assertEqual(REQUEST, text(proj, "CHANGES.md"))

    def test_a_new_definition_of_done_item_is_appended_and_the_plan_still_lints(self):
        proj = finished(dod=True)
        self.assertEqual(0, flow(proj, "lint").returncode, flow(proj, "lint").stdout)
        r = change(proj, planner="dod")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        doc = text(proj, "AGENT/spec/00-assumptions.md")
        self.assertIn("- D1: the tokenizer splits arithmetic strings\n- D2: count_numbers counts numeric tokens", doc)
        self.assertIn("Covers: D2", text(proj, "AGENT/STEPS.md"))
        self.assertEqual(0, flow(proj, "lint").returncode, flow(proj, "lint").stdout)

    def test_a_dod_id_that_already_exists_is_a_finding(self):
        proj = finished(dod=True)
        r = change(proj, planner="dod_clash", env={})
        self.assertEqual(0, r.returncode, "the planner repairs it in round 2: " + r.stdout)
        self.assertIn("already exist in the Definition of done; continue with D2", findings(proj, 1))


class Switches(unittest.TestCase, Untouched):
    def test_start_with_change_only_plans_it_never_starts_the_autopilot(self):
        proj = finished()
        r = flow(proj, "start", "--change", "CHANGES.md", env={"FAKE_PLANNER": "good"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("CHANGE: OK 001", r.stdout)
        self.assertNotIn("START: OK", r.stdout)
        self.assertFalse((proj / "tmp" / "flow" / "autopilot.out").exists(), "no autopilot process was spawned")
        self.assertFalse((proj / "src" / "count.py").exists())

    def test_autopilot_with_change_only_plans_it_never_runs_the_loop(self):
        proj = finished()
        flow(proj, "plan-approve")
        r = flow(proj, "autopilot", "--change", "CHANGES.md", env={"FAKE_PLANNER": "good"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("CHANGE: OK 001", r.stdout)
        self.assertFalse((proj / "src" / "count.py").exists(), "the new step was planned, not run")
        self.assertIn("- [ ] S02", text(proj, "AGENT/STEPS.md"))

    def test_dry_run_plans_and_validates_but_changes_nothing(self):
        proj = finished()
        before = head(proj)
        r = change(proj, "--dry-run")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("DRY RUN", r.stdout)
        self.assertIn("S02 [code] Count numbers", r.stdout)
        self.assertEqual(before, head(proj))
        self.assertEqual("", porcelain(proj))
        self.assertNotIn("S02", text(proj, "AGENT/STEPS.md"))
        self.assertTrue((proj / "AGENT" / "DONE").exists())
        self.assertTrue((proj / "tmp" / "flow" / "change" / "out" / "STEPS.new.md").is_file(), "the result is there to be read")
        self.assertFalse((proj / "AGENT" / "CHANGES").exists())


class TheMachineSendsFindingsBack(unittest.TestCase, Untouched):
    """Each wrong planner variant fails in round 1 with a specific finding that reaches the planner, and is repaired in round 2."""

    def repaired(self, planner, finding, proj=None):
        proj = proj or finished()
        r = change(proj, planner=planner)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("round 1/3: 1 finding(s) from the machine", r.stdout)
        self.assertIn("validated in round 2", r.stdout)
        self.assertIn(finding, findings(proj, 1))
        self.assertIn(finding, text(proj, "tmp/flow/change/pack.md"), "the findings are in the pack of the next round")
        self.assertIn("FINDINGS of the machine", text(proj, "tmp/flow/change/pack.md"))
        self.assertEqual(2, len(calls(proj)), "exactly two planner sessions")
        self.assertIn("in 2 round(s)", text(proj, "AGENT/CHANGES/001-count-the-numbers.md"))
        return proj

    def test_wrong_step_ids_and_the_leftovers_of_the_first_round_are_not_applied(self):
        proj = self.repaired("bad_ids", "step ids must be exactly S02 in this order (found: S05)")
        self.assertFalse((proj / "AGENT" / "spec-tests" / "S05").exists(), "the S05 files of round 1 stayed in out/ but never reached the project")
        self.assertTrue((proj / "tmp" / "flow" / "change" / "out" / "spec-tests" / "S05").exists())
        self.assertNotIn("S05", text(proj, "AGENT/STEPS.md"))
        self.assertIn("ignored (not part of the plan)", text(proj, "AGENT/CHANGES/001-count-the-numbers.md"))

    def test_a_missing_reference_file(self):
        self.repaired("no_solution", "out/solution/S02/src/count.py is missing")

    def test_a_test_that_asserts_something_impossible_does_not_pass_with_the_reference(self):
        self.repaired("wrong_value", "the autopilot's gates FAIL with the reference solution")

    def test_a_test_the_autopilots_own_gates_would_reject_is_caught_before_the_unattended_run(self):
        """Found by the e2e test: the planner's tests passed in the sandbox but the autopilot rejected them (assertion density: >= 2 per test)."""
        proj = self.repaired("thin_test", "has 3 assertions for 3 tests (the runner gate needs >= 2 per test)")
        self.assertIn("Count numbers", text(proj, "AGENT/STEPS.md"))

    def test_a_vacuous_test_that_passes_before_the_step(self):
        self.repaired("vacuous", "red-check FAILED")

    def test_a_change_that_breaks_the_old_suite_is_caught_by_the_regression_run(self):
        proj = self.repaired("regress", "S02: regression: with the reference of this step the WHOLE suite")
        self.assertIn("test_tok", findings(proj, 1), "the finding names the old test that broke")
        self.assertEqual(TOK, text(proj, "src/tok.py"), "the tokenizer stayed as it was")

    def test_every_round_keeps_its_own_planner_log(self):
        proj = self.repaired("no_solution", "out/solution/S02/src/count.py is missing")
        logs = sorted(p.name for p in (proj / "tmp" / "flow" / "change").glob("planner-*.log"))
        self.assertEqual(["planner-1.log", "planner-2.log"], logs)

    def test_the_findings_do_not_stop_at_the_first_round_and_the_run_ends_after_the_last(self):
        proj = finished(change={"rounds": 2})
        before = head(proj)
        r = change(proj, planner="always_bad")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("CHANGE: FAIL", r.stdout)
        self.assertIn("NOTHING was changed in the project", r.stdout)
        self.assertEqual(2, len(calls(proj)))
        self.assertTrue((proj / "tmp" / "flow" / "change" / "findings-2.md").is_file())
        self.assertUntouched(proj, before)

    def test_a_planner_that_changes_nothing_in_response_is_told_so(self):
        proj = finished(change={"rounds": 2})
        before = head(proj)
        r = change(proj, planner="nothing_on_retry")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("you changed nothing", findings(proj, 2))
        self.assertIn("step ids must be exactly S02", findings(proj, 2), "the old finding still stands")
        self.assertUntouched(proj, before)

    def test_a_planner_that_writes_no_files_is_a_finding_not_a_crash(self):
        proj = finished(change={"rounds": 1})
        before = head(proj)
        r = change(proj, planner="garbage")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("wrote no STEPS.new.md", findings(proj, 1))
        self.assertUntouched(proj, before)


class PlannerOutputAndTree(unittest.TestCase, Untouched):
    def test_files_printed_on_stdout_are_stored_and_used(self):
        proj = finished()
        r = change(proj, planner="stdout")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("the planner printed 4 file(s)", r.stdout)
        self.assertIn("## S02 Count numbers", text(proj, "AGENT/STEPS.md"))
        self.assertEqual(1, len(calls(proj)))

    def test_a_planner_that_edits_the_project_is_reverted_and_what_it_wrote_is_kept(self):
        proj = finished()
        r = change(proj, planner="edit_tree")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("the planner changed project files although it was told to write only in", r.stdout)
        self.assertIn("tree restored", r.stdout)
        self.assertFalse((proj / "src" / "evil.py").exists())
        self.assertTrue((proj / "tmp" / "flow" / "change" / "planner-wrote" / "files" / "src" / "evil.py").is_file())
        self.assertEqual("", porcelain(proj))
        self.assertNotIn("evil", sh(["git", "show", "--stat", "--format=", "HEAD"], proj).stdout)

    def test_an_untracked_request_survives_the_revert_of_a_planner_that_edited_the_tree(self):
        proj = finished(tracked=False)
        r = change(proj, planner="edit_tree")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual("CHANGES.md", sh(["git", "ls-files", "CHANGES.md"], proj).stdout.strip())
        self.assertEqual(REQUEST, text(proj, "CHANGES.md"))

    def test_the_sandbox_has_no_credentials_in_its_environment(self):
        proj = finished()
        r = change(proj, planner="env_probe", env={"FLOW_PROBE_TOKEN": "do-not-leak"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("validated in round 1", r.stdout, "the probe test passed in round 1: the token was not visible in the sandbox")


class ForeignContent(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "symlinks")
    def test_a_symlink_in_the_planners_output_never_copies_foreign_content_into_the_project(self):
        secret = Path(tempfile.mkdtemp(prefix="secret_")) / "key.txt"
        secret.write_text("TOP-SECRET-CONTENT\n", encoding="utf-8")
        proj = finished()
        r = change(proj, planner="symlink", env={"FAKE_SYMLINK_TARGET": str(secret)})
        self.assertEqual(0, r.returncode, "the planner repairs it in round 2: " + r.stdout)
        self.assertIn("is a symlink or points outside out/", findings(proj, 1))
        self.assertEqual(1, sh(["git", "grep", "-q", "TOP-SECRET-CONTENT"], proj).returncode, "nothing of it is in the project")
        self.assertNotIn("TOP-SECRET-CONTENT", text(proj, "AGENT/spec-tests/S02/tests/test_spec_count.py"))
        self.assertEqual("TOP-SECRET-CONTENT\n", secret.read_text(encoding="utf-8"), "and the file itself was not written through the link")


class ModelChain(unittest.TestCase, Untouched):
    def test_a_planner_quota_that_runs_out_moves_on_to_the_next_model_by_itself(self):
        proj = finished()
        r = change(proj, env={"FAKE_EXHAUSTED_MODELS": "m-strong"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["m-strong", "m-weak"], [c["model"] for c in calls(proj)])
        self.assertIn("falling back to m-weak", r.stdout)
        self.assertIn("m-weak", text(proj, "AGENT/CHANGES/001-count-the-numbers.md"))

    def test_every_model_out_of_quota_stops_with_nothing_changed(self):
        proj = finished()
        before = head(proj)
        r = change(proj, env={"FAKE_EXHAUSTED_MODELS": "m-strong,m-weak"})
        self.assertEqual(3, r.returncode, r.stdout + r.stderr)
        self.assertIn("CHANGE: STOPPED", r.stdout)
        self.assertIn("quota exhausted on every model", r.stdout)
        self.assertUntouched(proj, before)


class Refusals(unittest.TestCase, Untouched):
    """Nothing the planner could be paid for is asked when the project is not ready: no planner call, exit 2, nothing changed."""

    def refused(self, proj, why, *args):
        before = head(proj)
        r = change(proj, *args)
        self.assertEqual(2, r.returncode, r.stdout + r.stderr)
        self.assertIn("CHANGE: FAIL", r.stdout)
        self.assertIn(why, r.stdout)
        self.assertEqual([], calls(proj), "the planner was not asked")
        self.assertEqual(before, head(proj))

    def test_a_missing_request_file(self):
        proj = finished(request=None)
        self.refused(proj, "the request file does not exist")

    def test_an_empty_request(self):
        self.refused(finished(request="# todo\n"), "almost) empty")

    def test_no_agent_cli_configured(self):
        self.refused(finished(escalation={"backend": "off"}), "no agent CLI configured")

    def test_an_agent_cli_that_is_not_installed(self):
        self.refused(finished(escalation={"cmd": ["no-such-agent-cli", "{prompt}"]}), "'no-such-agent-cli' is not in PATH")

    def test_a_dirty_tree(self):
        proj = finished()
        (proj / "src" / "wip.py").write_text("x = 1\n", encoding="utf-8")
        self.refused(proj, "the working tree is not clean")
        self.assertIn("src/wip.py", flow(proj, "change", "CHANGES.md").stdout)

    def test_a_red_baseline(self):
        proj = finished(broken_baseline=True)
        self.refused(proj, "not green on the project as it is")

    def test_a_running_autopilot(self):
        proj = finished()
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)  # flow.py autopilot"])  # a live process that looks like the autopilot
        self.addCleanup(lambda: (other.kill(), other.wait()))
        lock = proj / "tmp" / "flow" / "autopilot.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({"pid": other.pid, "run_id": "x"}), encoding="utf-8")
        self.refused(proj, "the autopilot is running")

    def test_steps_that_are_still_open(self):
        self.refused(finished(plan=PLAN), "1 step(s) are still open (S01)")

    def test_a_plan_that_does_not_lint(self):
        proj = finished()
        p = proj / "AGENT" / "STEPS.md"
        p.write_text(p.read_text(encoding="utf-8").replace("Kind: code", "Kind: nonsense"), encoding="utf-8")
        sh(["git", "commit", "-qam", "broken plan"], proj)
        self.refused(proj, "the existing plan does not lint")


class Doctor(unittest.TestCase):
    def test_doctor_says_whether_change_can_run(self):
        out = flow(finished(), "doctor").stdout
        self.assertRegex(out, r"OK\s+change planner")
        out = flow(finished(escalation={"backend": "off"}), "doctor").stdout
        self.assertRegex(out, r"OK\s+change planner: not configured - `flow change` is unavailable \(optional\)", "nothing configured is not a defect (the remote preset)")
        out = flow(finished(escalation={"cmd": ["no-such-agent-cli", "{prompt}"]}), "doctor").stdout
        self.assertRegex(out, r"WARN\s+change planner")
        self.assertIn("`flow change` cannot run: the agent CLI 'no-such-agent-cli' is not in PATH", out)


class Units(unittest.TestCase):
    def setUp(self):
        from flowlib import change as C
        from flowlib.config import Cfg
        from flowlib.steps import Steps
        self.C, self.Cfg, self.Steps = C, Cfg, Steps

    def staged(self, mapping):
        d = Path(tempfile.mkdtemp(prefix="staged_"))
        for rel, body in mapping.items():
            p = d / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")
        return self.C.staged(d)

    def structure(self, mapping, **cfg_over):
        proj = finished()
        cfg = self.Cfg(proj)
        cfg.data["change"].update(cfg_over)
        return self.C.check_structure(cfg, self.staged(mapping), self.Steps.load(cfg.steps_file))[0]

    def test_parse_blocks_splits_files_trims_and_drops_a_fence_around_a_block(self):
        got = self.C.parse_blocks("noise\n=== FILE: a/b.py ===\nx = 1\n\n=== FILE: `c.md` ===\n```\ntext\n```\n\n")
        self.assertEqual({"a/b.py": "x = 1\n", "c.md": "text\n"}, got)

    def test_new_ids_continue_after_the_highest_with_the_width_of_the_plan(self):
        S = self.Steps("# S\n\n- [x] S09 a\n- [x] S10 b\n\n---\n\n## S09 a\nKind: doc\n\n## S10 b\nKind: doc\n")
        self.assertEqual(["S11", "S12"], self.C.new_ids(S, 2))
        S = self.Steps("# S\n\n- [x] S099 a\n\n---\n\n## S099 a\nKind: doc\n")
        self.assertEqual(["S100"], self.C.new_ids(S, 1))

    def test_a_planner_may_only_name_safe_project_paths(self):
        ok = self.C.safe_rel
        self.assertTrue(ok("src/a.py"))
        for bad in ("/etc/passwd", "../x.py", "src/../../x", "C:\\x.py", "AGENT/STEPS.md", "tmp/flow/x", ".git/config", ""):
            self.assertFalse(ok(bad), bad)

    def test_a_structure_without_findings(self):
        self.assertEqual([], self.structure(planned_files()))

    def test_a_declared_spec_test_must_exist(self):
        m = planned_files()
        del m["spec-tests/S02/tests/test_spec_count.py"]
        self.assertIn("Spec-tests lists tests/test_spec_count.py but out/spec-tests/S02/tests/test_spec_count.py does not exist", "\n".join(self.structure(m)))

    def test_what_the_plan_does_not_use_is_ignored_not_applied_and_said(self):
        m = planned_files()
        m["spec-tests/S02/tests/other.py"] = "x = 1\n"          # a test the step does not list
        m["spec-tests/S09/tests/old.py"] = "x = 1\n"            # a step id of an earlier round
        m["solution/S09/src/old.py"] = "x = 1\n"
        m["solution/S02/src/other.py"] = "x = 1\n"              # a file the step may not write
        m["acceptance/unused.py"] = "x = 1\n"                   # a script no step runs
        self.assertEqual([], self.structure(m), "stale files are not findings: a planner that fixes in place rarely deletes")
        proj = finished()
        cfg = self.Cfg(proj)
        st = self.staged(m)
        steps = self.Steps.load(cfg.steps_file)
        _, new, secs = self.C.check_structure(cfg, st, steps)
        ignored = "\n".join(self.C.prune(st, secs, new))
        for w in ("out/spec-tests/S09/", "out/solution/S09/", "out/spec-tests/S02/tests/other.py", "out/solution/S02/src/other.py", "out/acceptance/unused.py"):
            self.assertIn(w, ignored)
        self.assertEqual({"S02": {"tests/test_spec_count.py"}}, {k: set(v) for k, v in st["spec"].items()})
        self.assertEqual({"S02": {"src/count.py"}}, {k: set(v) for k, v in st["solution"].items()})
        self.assertEqual({}, st["accept"])

    def test_a_reference_outside_the_project_is_rejected(self):
        m = planned_files()
        m["solution/S02/AGENT/tools/flow.py"] = "x = 1\n"
        self.assertIn("unsafe reference path AGENT/tools/flow.py", "\n".join(self.structure(m)))

    def test_a_code_step_needs_independent_tests_unless_the_project_opts_out(self):
        m = planned_files()
        m["STEPS.new.md"] = m["STEPS.new.md"].replace("Spec-tests: `tests/test_spec_count.py`\n", "")
        del m["spec-tests/S02/tests/test_spec_count.py"]
        self.assertIn("needs Spec-tests or an Accept script", "\n".join(self.structure(m)))
        self.assertNotIn("needs Spec-tests", "\n".join(self.structure(m, require_independent_tests=False)))

    def test_an_accept_script_that_was_not_delivered_is_a_finding(self):
        m = planned_files()
        m["STEPS.new.md"] = m["STEPS.new.md"].replace("Command:", "Accept: `python AGENT/acceptance/count_e2e.py`\nCommand:")
        self.assertIn("AGENT/acceptance/count_e2e.py but out/acceptance/count_e2e.py does not exist", "\n".join(self.structure(m)))

    def test_too_many_new_steps_for_one_request(self):
        m = planned_files()
        m["STEPS.new.md"] += "\n" + m["STEPS.new.md"].replace("S02", "S03")
        self.assertIn("2 new steps: at most 1 per change request", "\n".join(self.structure(m, max_new_steps=1)))

    def test_dod_lines_must_be_dod_lines(self):
        m = planned_files()
        m["dod.add.md"] = "just some text\n"
        self.assertIn("dod.add.md: lines must look like", "\n".join(self.structure(m)))

    def test_the_pack_carries_the_request_the_next_ids_and_the_limits_and_asks_for_no_project_change(self):
        proj = finished()
        cfg = self.Cfg(proj)
        pack = self.C.build_pack(cfg, REQUEST, self.Steps.load(cfg.steps_file), 1, 3, "")
        for w in ("# Change request pack (round 1 of 3)", "We now need a function `count_numbers(s)`", "New step ids start at S02 (then S03, S04",
                  "write ONLY inside `tmp/flow/change/out/`", "AGENT/PLANNER.md", "max 5 files per step", "- [x] S01 Tokenizer"):
            self.assertIn(w, pack)
        self.assertNotIn("FINDINGS", pack)
        self.assertIn("FINDINGS of the machine", self.C.build_pack(cfg, REQUEST, self.Steps.load(cfg.steps_file), 2, 3, "1. something is wrong"))


if __name__ == "__main__":
    unittest.main()
