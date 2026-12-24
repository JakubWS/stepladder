"""2.10.2: in PHASE BLOCKED `flow status` and `flow resume` print the ways out with the real step id and the latest advice file
(why -> ask the advisor for a hint -> let the agent CLI apply it -> gates/commit or discard -> start), and say when the stop was a request.
Run: python -m unittest discover -s selftest -v
"""
import unittest

from helpers import flow, sh
from test_advisor import adv_project as _adv
from test_phase3 import READY_PLAN, SPEC


def adv_project(**kw):
    """The advisor project with the spec filled in: otherwise `flow status` stays in PHASE REQUIREMENTS."""
    proj = _adv(project_plan=READY_PLAN, **kw)
    (proj / "AGENT" / "spec" / "00-assumptions.md").write_text(SPEC, encoding="utf-8")
    (proj / "AGENT" / "spec" / "01-architecture.md").write_text("# Architecture\n\nOne module.\n", encoding="utf-8")
    sh(["git", "add", "-A"], proj)
    sh(["git", "commit", "-q", "-m", "spec"], proj)
    return proj


class UnblockHints(unittest.TestCase):
    def test_a_blocked_step_gets_concrete_commands(self):
        proj = adv_project(advisor={"rounds": 1})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint", "FAKE_NEEDS": "never"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        for cmd in ("status", "resume"):
            out = flow(proj, cmd).stdout
            self.assertIn("PHASE: BLOCKED", out)
            self.assertIn("UNBLOCK (S01):", out, cmd)
            self.assertIn("flow.py advise S01 --note", out, cmd)
            self.assertIn("flow.py triage S01", out, cmd)
            self.assertIn("amend --spec S01 PATH --reason", out, cmd)
            self.assertIn("flow.py run S01 --role escalation --note tmp/flow/S01-advice-1.md   (latest advice)", out, cmd)
            self.assertIn("flow.py gates S01", out, cmd)
            self.assertNotIn("stopped on request", out, cmd)

    def test_a_stop_on_request_says_how_to_continue(self):
        proj = adv_project()
        (proj / "AGENT" / "STOP").write_text("", encoding="utf-8")
        flow(proj, "autopilot")
        out = flow(proj, "status").stdout
        self.assertIn("PHASE: BLOCKED", out)
        self.assertIn("stopped on request: delete the file AGENT/STOP", out)

    def test_no_hints_outside_a_blockade(self):
        proj = adv_project()
        self.assertNotIn("UNBLOCK", flow(proj, "status").stdout)

    def test_without_an_agent_cli_the_apply_step_says_so(self):
        proj = adv_project(advisor={"mode": "off"}, escalation={"enabled": False, "backend": ""})
        flow(proj, "autopilot", env={"FAKE_NEEDS": "never"})
        out = flow(proj, "status").stdout
        self.assertIn("UNBLOCK (S01):", out)
        self.assertIn("2. hint:       not available", out)
        self.assertIn("apply it:   not available", out)

    def test_a_stop_that_is_not_about_a_step_points_to_the_report(self):
        proj = adv_project()
        (proj / "AGENT" / "AUTOPILOT_STOP.md").write_text("# Autopilot stopped\n\n- Step: main\n- Reason: branch changed\n", encoding="utf-8")
        out = flow(proj, "status").stdout
        self.assertIn("UNBLOCK (main):", out)
        self.assertIn("fix the cause named in AGENT/AUTOPILOT_STOP.md, then: python AGENT/tools/flow.py start", out)
        self.assertNotIn("advise main", out)

    def test_the_newest_advice_wins_numerically(self):
        proj = adv_project(advisor={"rounds": 1})
        flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint", "FAKE_NEEDS": "never"})
        for n in (2, 10, 9):
            (proj / "tmp" / "flow" / f"S01-advice-{n}.md").write_text("x", encoding="utf-8")
        self.assertIn("--note tmp/flow/S01-advice-10.md", flow(proj, "status").stdout)

    def test_hints_never_break_status(self):
        import sys
        from helpers import TEMPLATE
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib import config, gitx, state
        proj = adv_project()
        (proj / "AGENT" / "AUTOPILOT_STOP.md").write_text("- Step: S01\n", encoding="utf-8")
        old = gitx.is_repo

        def boom(root):
            raise FileNotFoundError("git")
        gitx.is_repo = boom
        try:
            self.assertEqual(["UNBLOCK: (hints unavailable: FileNotFoundError)"], state.unblock_lines(config.Cfg(str(proj))))
        finally:
            gitx.is_repo = old


if __name__ == "__main__":
    unittest.main()
