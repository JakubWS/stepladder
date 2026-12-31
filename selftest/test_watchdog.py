"""supervisor.py (project root): the deterministic watchdog, and the PLAN block of the advisor it is allowed to apply.
Fake coder + fake agent CLI only; the real Claude / Gemini CLI is not covered here."""
import sys
import unittest
from unittest import mock

from helpers import TEMPLATE, flow, sh
from test_advisor import adv_project, clean

sys.path.insert(0, str(TEMPLATE / "tools"))

BLOCK = "PLAN-BEGIN\nACTION: REPLACE\nPATH:\nREASON: the step text is wrong\nCONTENT:\n## S01 Tokenizer\nGoal: x\nPLAN-END\n"
ADVICE = "ADVICE-BEGIN\nCLASS: HINT\nCAUSE: c\nFIX: f\nADVICE-END\n"


def watch(proj, *args, **env):
    import os
    return sh([sys.executable, str(proj / "supervisor.py"), "1", "--once", *args], proj, dict(os.environ, **env))


def filled(proj):
    for name in ("00-assumptions.md", "01-architecture.md"):
        (proj / "AGENT" / "spec" / name).write_text("# filled\n", encoding="utf-8")


class PlanBlock(unittest.TestCase):
    def setUp(self):
        from flowlib import advisor
        self.a = advisor

    def test_a_well_formed_block_is_kept_with_the_advice(self):
        plan = self.a.parse(BLOCK + ADVICE)["plan"]
        self.assertEqual(("REPLACE", "## S01 Tokenizer\nGoal: x\n"), (plan["action"], plan["content"]))

    def test_no_block_an_echoed_template_and_env_change_nothing(self):
        self.assertNotIn("plan", self.a.parse(ADVICE))
        self.assertIsNone(self.a.parse_plan(self.a.ROLE))
        self.assertNotIn("plan", self.a.parse(BLOCK + ADVICE.replace("HINT", "ENV")))

    def test_a_spec_change_needs_a_path_and_a_reason(self):
        self.assertIsNone(self.a.parse_plan(BLOCK.replace("REPLACE", "SPEC")))


class Watchdog(unittest.TestCase):
    def blocked(self):
        proj = adv_project(plan=("worker",), advisor={"rounds": 1})
        filled(proj)
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "config"], proj)
        flow(proj, "autopilot", env={"FAKE_NEEDS": "never", "FAKE_AGENT": "fail"})
        self.assertIn("PHASE: BLOCKED", flow(proj, "status").stdout)
        return proj

    def test_install_puts_the_watchdog_in_the_project_root(self):
        proj = adv_project()
        self.assertTrue((proj / "supervisor.py").is_file())
        self.assertIn("SIZES: OK", flow(proj, "sizes").stdout, "the file in the project root must pass the project's own size gate")

    def test_a_dry_run_changes_nothing(self):
        proj = self.blocked()
        r = watch(proj, "--dry-run")
        self.assertIn("DRY RUN: would run flow advise S01 --hard", r.stdout, r.stdout + r.stderr)
        self.assertIn("PHASE: BLOCKED", flow(proj, "status").stdout)

    def test_without_a_plan_block_it_gives_up_once_and_leaves_the_plan_alone(self):
        proj = self.blocked()
        before = (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8")
        r = watch(proj, FAKE_NEEDS="never", FAKE_AGENT="fail")
        self.assertIn("no PLAN block", r.stdout, r.stdout + r.stderr)
        self.assertEqual(before, (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8"))
        self.assertNotIn("run: flow advise", watch(proj).stdout)

    def test_a_plan_block_is_applied_approved_and_the_run_goes_on(self):
        proj = self.blocked()
        r = watch(proj, FAKE_NEEDS="never", FAKE_AGENT="fail", FAKE_ADVISOR="plan")
        self.assertIn("AMEND: OK", r.stdout, r.stdout + r.stderr)
        self.assertIn("PLAN: approved", r.stdout)
        self.assertIn("PLAN-FIXED", (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8"))
        flow(proj, "wait", "--timeout", "120")
        self.assertIn("- [x] S01", (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8"), r.stdout)
        self.assertTrue(clean(proj))

    def broken_plan(self):
        """An approved plan that does not lint (the approval is recorded after the damage, as in the field: a lint rule the plan never met)."""
        proj = adv_project()
        filled(proj)
        steps = proj / "AGENT" / "STEPS.md"
        steps.write_text(steps.read_text(encoding="utf-8").replace("Kind: code", "Kind: wrong"), encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "config"], proj)
        flow(proj, "plan-approve")
        self.assertIn("PHASE: PLANNING", flow(proj, "status").stdout)
        return proj

    def test_a_plan_that_does_not_lint_is_repaired_approved_and_started(self):
        proj = self.broken_plan()
        r = watch(proj)
        self.assertIn("applied REPLACE", r.stdout, r.stdout + r.stderr)
        self.assertIn("PLAN: approved", r.stdout)
        self.assertIn("START: OK", r.stdout)
        flow(proj, "wait", "--timeout", "120")
        self.assertIn("- [x] S01", (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8"), r.stdout)

    def test_a_repair_that_still_does_not_lint_is_not_kept(self):
        proj = self.broken_plan()
        before = sh(["git", "rev-parse", "HEAD"], proj).stdout
        r = watch(proj, FAKE_REPAIR="bad")
        self.assertIn("could not be solved", r.stdout, r.stdout + r.stderr)
        self.assertEqual(before, sh(["git", "rev-parse", "HEAD"], proj).stdout)
        self.assertTrue(clean(proj))
        self.assertNotIn("asking the advisor", watch(proj).stdout)

    def test_a_stale_stop_that_no_model_can_fix_is_simply_started_again(self):
        proj = adv_project()
        filled(proj)
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "config"], proj)
        (proj / "AGENT" / "AUTOPILOT_STOP.md").write_text("# Autopilot stopped\n\n- Step: S01\n- Reason: x\n\nNOT consulted for this stop: "
                                                          "this stop is not a blocker of the code or the tests\n", encoding="utf-8")
        r = watch(proj)
        self.assertIn("run: flow start", r.stdout, r.stdout + r.stderr)
        self.assertNotIn("flow advise", r.stdout)
        flow(proj, "wait", "--timeout", "120")

    def lost(self, **env):
        """A stop outside the next step: no rule covers it, only the rescue."""
        proj = adv_project()
        filled(proj)
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "config"], proj)
        (proj / "AGENT" / "AUTOPILOT_STOP.md").write_text("# Autopilot stopped\n\n- Step: proof\n- Reason: the window never opened\n", encoding="utf-8")
        return proj, watch(proj, **env)

    def test_a_situation_without_a_rule_goes_to_the_rescue_and_the_run_goes_on(self):
        proj, r = self.lost(FAKE_RESCUE="fix")
        self.assertIn("rescue: kept", r.stdout, r.stdout + r.stderr)
        self.assertIn("run: flow start", r.stdout)
        flow(proj, "wait", "--timeout", "120")
        self.assertTrue((proj / "src" / "rescued.py").is_file())

    def test_a_rescue_that_removes_a_test_is_thrown_away(self):
        proj, r = self.lost(FAKE_RESCUE="cheat")
        self.assertIn("thrown away", r.stdout, r.stdout + r.stderr)
        self.assertTrue((proj / "tests" / "test_base.py").is_file())
        self.assertNotIn("run: flow start", r.stdout)
        self.assertNotIn("rescue:", watch(proj).stdout, "parked: not asked again at once")

    def dirty(self, **env):
        proj = adv_project()
        filled(proj)
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "config"], proj)
        with open(proj / "tests" / "test_base.py", "a", encoding="utf-8") as f:
            f.write("# left over\n")
        (proj / "AGENT" / "AUTOPILOT_STOP.md").write_text("# Autopilot stopped\n\n- Step: S01\n- Reason: working tree not clean\n", encoding="utf-8")
        return proj, watch(proj, **env)

    def test_a_dirty_tree_goes_to_the_rescue_and_cleaning_it_without_a_commit_counts(self):
        proj, r = self.dirty(FAKE_RESCUE="restore")
        self.assertIn("rescue: kept", r.stdout, r.stdout + r.stderr)
        self.assertIn("run: flow start", r.stdout)
        flow(proj, "wait", "--timeout", "120")

    def test_a_rescue_that_does_nothing_commits_no_leftovers(self):
        proj, r = self.dirty()
        self.assertIn("it changed nothing", r.stdout, r.stdout + r.stderr)
        self.assertNotIn("run: flow start", r.stdout)
        self.assertFalse(clean(proj))

    def test_a_repaired_test_of_a_pending_step_leaves_the_tree_clean(self):
        from flowlib import planfix
        from flowlib.config import Cfg

        proj = adv_project()
        filled(proj)
        rel = "tests/test_later_spec.py"
        frozen = proj / "AGENT" / "spec-tests" / "S01" / rel
        frozen.parent.mkdir(parents=True)
        old = "def test_a():\n    assert 1 == len('a')\n"
        frozen.write_text(old, encoding="utf-8")
        (proj / rel).write_text("# as an earlier step left it\n", encoding="utf-8")
        steps = proj / "AGENT" / "STEPS.md"
        steps.write_text(steps.read_text(encoding="utf-8").replace("Kind: code", f"Kind: code\nSpec-tests: `{rel}`", 1), encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "config"], proj)
        block = {"action": "SPEC", "path": rel, "content": old + "    assert 2 == len('ab')\n", "reason": "the test needs a second assertion"}
        with mock.patch.object(planfix, "errors_of", lambda cfg: (None, [])):
            self.assertEqual([], planfix.apply_all(Cfg(proj), [block]))
        self.assertTrue(clean(proj), sh(["git", "status", "--porcelain"], proj).stdout)
        self.assertIn("len('ab')", frozen.read_text(encoding="utf-8"))
        self.assertIn("earlier step", (proj / rel).read_text(encoding="utf-8"))

    def test_a_weaker_test_is_refused(self):
        from flowlib import planfix

        class Cfg:
            profile = {"test_case_rx": r"def test_", "assert_rx": r"assert"}
            agent = None

        old = "def test_a():\n    assert 1\n    assert 2\n"
        with mock.patch.object(planfix.specs, "source", lambda cfg, step, rel: rel), mock.patch.object(planfix, "read_text_or", lambda p: old):
            self.assertTrue(planfix.weakens(Cfg(), None, "t.py", "def test_a():\n    assert 1\n"))
            self.assertEqual("", planfix.weakens(Cfg(), None, "t.py", old + "    assert 3\n"))

    def test_a_stop_asked_by_the_user_stays(self):
        proj = adv_project()
        filled(proj)
        (proj / "AGENT" / "STOP").write_text("", encoding="utf-8")
        r = watch(proj)
        self.assertIn("stopped on your request", r.stdout, r.stdout + r.stderr)
        self.assertNotIn("run: flow", r.stdout)


if __name__ == "__main__":
    unittest.main()
