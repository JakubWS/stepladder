"""2.11.0 (field: the .NET WPF field project S11 - an earlier step had already written the behaviour, so the step's frozen spec tests passed before
it started and the run stopped at the preflight red-check). `autopilot.vacuous_red_check = "run"`: when the red-check ONLY says the tests
already pass, the step runs anyway (WARN + journal note) and the gates decide; `flow ready` reports it as WARN, not FAIL. Default "stop".
Run: python -m unittest discover -s selftest -v
"""
import sys
import unittest

from fixtures_tok import TOK
from helpers import FAKE_RUNNER, flow, sh
from test_supervision import spec_project

DONE_S00 = """- [x] S00 Notes
- [ ] S01 Tokenizer"""


def early_project(mode, done=True):
    ap = {"runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker"], "auto_split": False, "review": False,
          "red_check": True, "vacuous_red_check": mode}
    proj = spec_project(autopilot=ap, advisor={"mode": "off"})
    if done:  # an earlier, finished step: only then can "an earlier step implemented it" be true
        p = proj / "AGENT" / "STEPS.md"
        text = p.read_text(encoding="utf-8").replace("- [ ] S01 Tokenizer", DONE_S00, 1)
        text += ("\n## S00 Notes\nKind: code\nGoal: notes.\nFiles: `src/notes.py` (new), `tests/test_notes.py` (new)\nTests:\n"
                 "1. f(\"a\") == \"a\"\n2. f(\"b\") == \"b\"\n3. f(\"\") == \"\"\nSuccess: PASS, tests >= 3\n"
                 "Command: `flow check --filter tests/test_notes.py`\nGuard: `f(\"a\")`\n")
        p.write_text(text, encoding="utf-8")
    (proj / "src" / "tok.py").write_text(TOK + "\n# written early by another step\n", encoding="utf-8")
    sh(["git", "add", "-A"], proj)
    sh(["git", "commit", "-q", "-m", "an earlier step wrote the tokenizer"], proj)
    flow(proj, "plan-approve")
    return proj


class VacuousRedCheck(unittest.TestCase):
    def test_run_lets_the_step_go_on_and_the_gates_decide(self):
        proj = early_project("run")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "spec"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("an earlier step implemented it; the step runs anyway", r.stdout)
        self.assertIn("PASS: S01", r.stdout)
        self.assertIn("RISK: S01 passed after a vacuous red-check", r.stdout)

    def test_run_still_stops_before_any_step_is_done(self):
        proj = early_project("run", done=False)
        r = flow(proj, "autopilot", env={"FAKE_MODE": "spec"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertNotIn("the step runs anyway", r.stdout)
        self.assertIn("FAIL red-check", flow(proj, "ready").stdout)

    def test_the_value_is_case_insensitive(self):
        proj = early_project(" Run ")
        self.assertEqual(0, flow(proj, "autopilot", env={"FAKE_MODE": "spec"}).returncode)

    def test_stop_keeps_the_old_blocker(self):
        proj = early_project("stop")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "spec"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("already PASS before implementation", (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8"))

    def test_ready_warns_instead_of_failing(self):
        out = flow(early_project("run"), "ready").stdout
        self.assertIn("already pass before the step (an earlier step implemented it; it runs anyway): S01", out)
        self.assertNotIn("FAIL red-check", out)
        self.assertNotIn("OK red-check", out)
        self.assertIn("FAIL red-check", flow(early_project("stop"), "ready").stdout)

    def test_a_broken_test_still_stops_even_with_run(self):
        from helpers import TEMPLATE
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib import gates
        self.assertTrue(gates.only_vacuous("red-check: spec tests already PASS before implementation (S01): they check nothing new"))
        self.assertFalse(gates.only_vacuous("red-check: spec tests already PASS before implementation (S01): x; "
                                            "spec tests fail for the wrong reason (S01): ImportError"))
        self.assertFalse(gates.only_vacuous("red-check: OK"))
        self.assertFalse(gates.only_vacuous("red-check: spec tests fail for the wrong reason (S01): spec tests already PASS before implementation"))


if __name__ == "__main__":
    unittest.main()
