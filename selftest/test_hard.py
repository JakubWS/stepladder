"""2.12.0 `flow start --hard` / `flow autopilot --hard` (alias --advise-hard): finish a blocked step on its own. Work left in the tree (a
manual escalation, a killed attempt) is judged by the gates: PASS -> committed as the next step, FAIL -> discarded (copy kept), then the
ladder runs; for this run only every breaker is advisory, advice comes at once, escalations >= 5. flow.json stays untouched.
Run: python -m unittest discover -s selftest -v
"""
import json
import sys
import unittest

import shutil

from fixtures_tok import TOK
from helpers import FAKE_RUNNER, TEMPLATE, flow, sh
from test_supervision import spec_project

sys.path.insert(0, str(TEMPLATE / "tools"))


def project():
    ap = {"runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker"], "auto_split": False, "review": False}
    proj = spec_project(autopilot=ap, advisor={"mode": "off"})
    flow(proj, "plan-approve")
    return proj


class HardSwitch(unittest.TestCase):
    def test_without_the_switch_leftovers_stop_the_run(self):
        proj = project()
        (proj / "junk.txt").write_text("x", encoding="utf-8")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "spec"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("working tree not clean", r.stdout)

    def test_hard_discards_leftovers_that_fail_the_gates_and_goes_on(self):
        proj = project()
        (proj / "junk.txt").write_text("x", encoding="utf-8")
        r = flow(proj, "autopilot", "--hard", env={"FAKE_MODE": "spec"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("HARD: S01: gates failed, the leftovers are discarded", r.stdout)
        self.assertFalse((proj / "junk.txt").exists())
        kept = list((proj / "tmp" / "flow").glob("discarded-hard-S01-*/files/junk.txt"))
        self.assertEqual(1, len(kept), "the copy must hold the untracked file itself, not only its name")
        self.assertEqual("x", kept[0].read_text(encoding="utf-8"))
        self.assertIn("PASS: S01", r.stdout)

    def test_hard_commits_leftovers_that_pass_the_gates(self):
        proj = project()
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")  # like a manual escalation: the work stays uncommitted
        self.assertFalse((proj / "tests" / "test_spec_tok.py").exists())  # --hard must install the frozen spec tests itself
        r = flow(proj, "advise", "--hard", env={"FAKE_MODE": "spec"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("HARD: S01: gates PASS -> STEP: COMMITTED S01", r.stdout)
        self.assertIn("ADVISE: HARD DONE S01", r.stdout)
        self.assertIn("end (--once): S01 was closed from the work left in the tree", r.stdout)  # it must not go on to the next step
        self.assertIn("autopilot-hard", (proj / "AGENT" / "LOG.md").read_text(encoding="utf-8"))
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())

    def test_advise_hard_runs_the_whole_ladder_for_one_step_and_stops(self):
        proj = project()
        r = flow(proj, "advise", "S01", "--autofix", env={"FAKE_MODE": "spec"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("ADVISE: HARD DONE S01", r.stdout)
        self.assertIn("S01: ", sh(["git", "log", "-1", "--format=%s"], proj).stdout)

    def test_advise_hard_refuses_a_step_that_is_not_next(self):
        proj = project()
        r = flow(proj, "advise", "S09", "--hard")
        self.assertEqual(2, r.returncode, r.stdout)
        self.assertIn("is not the next pending step", r.stdout)

    def test_advise_without_hard_still_wants_a_step(self):
        r = flow(project(), "advise")
        self.assertEqual(2, r.returncode)
        self.assertIn("give the step", r.stdout)

    def test_the_alias_and_flow_json_untouched(self):
        proj = project()
        before = (proj / "AGENT" / "flow.json").read_text(encoding="utf-8")
        self.assertEqual(0, flow(proj, "autopilot", "--advise-hard", "--once", env={"FAKE_MODE": "spec"}).returncode)
        self.assertEqual(before, (proj / "AGENT" / "flow.json").read_text(encoding="utf-8"))

    def test_a_manual_run_still_alive_is_not_touched(self):
        import subprocess
        proj = project()
        (proj / "junk.txt").write_text("x", encoding="utf-8")
        (proj / "tmp" / "flow").mkdir(parents=True, exist_ok=True)
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "flow.py"])  # looks like a manual `flow run`
        try:
            (proj / "tmp" / "flow" / "worker-session.json").write_text(
                json.dumps({"pid": child.pid, "step": "S01", "role": "escalation", "started": "now"}), encoding="utf-8")
            r = flow(proj, "advise", "--hard", env={"FAKE_MODE": "spec"})
        finally:
            child.kill()
            child.wait()
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertIn("a manual `flow run` of S01 is still running", r.stdout)
        self.assertTrue((proj / "junk.txt").exists(), "a worker may still be writing: nothing may be rolled back")

    def test_the_leftovers_of_a_killed_attempt_are_judged_not_rolled_back(self):
        import json
        proj = project()
        head = sh(["git", "rev-parse", "HEAD"], proj).stdout.strip()
        (proj / "tmp" / "flow").mkdir(parents=True, exist_ok=True)
        (proj / "tmp" / "flow" / "attempt-state.json").write_text(json.dumps({"step": "S01", "attempt": 1, "base": head, "t": "x"}), encoding="utf-8")
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
        r = flow(proj, "advise", "--hard", env={"FAKE_MODE": "spec"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("will judge it with the gates", r.stdout)
        self.assertIn("gates PASS -> STEP: COMMITTED S01", r.stdout)

    def test_start_hard_passes_the_switch_to_the_run(self):
        proj = project()
        (proj / "junk.txt").write_text("x", encoding="utf-8")
        flow(proj, "start", "--hard", "--once", env={"FAKE_MODE": "spec"})
        r = flow(proj, "wait", "--timeout", "60")
        self.assertIn("HARD: S01", (proj / "tmp" / "flow" / "autopilot.log").read_text(encoding="utf-8")
                      if (proj / "tmp" / "flow" / "autopilot.log").exists() else r.stdout + (proj / "tmp" / "flow" / "autopilot.out").read_text(encoding="utf-8"))

    def test_start_hard_drops_advisor_required_in_the_parent_too(self):
        ap = {"runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker"], "auto_split": False, "review": False}
        proj = spec_project(autopilot=ap, advisor={"mode": "auto", "required": True})
        self.assertIn("advisor.required is set", flow(proj, "start", "--once", env={"FAKE_MODE": "spec"}).stdout)
        r = flow(proj, "start", "--hard", "--once", env={"FAKE_MODE": "spec"})
        self.assertNotIn("advisor.required is set", r.stdout)
        flow(proj, "wait", "--timeout", "60")

    def test_a_hand_edit_in_a_protected_path_is_neither_judged_nor_discarded(self):
        proj = project()
        cfgp = proj / "AGENT" / "flow.json"
        edited = cfgp.read_text(encoding="utf-8") + "\n"
        cfgp.write_text(edited, encoding="utf-8")
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
        r = flow(proj, "advise", "--hard", env={"FAKE_MODE": "spec"})
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertIn("protected paths (AGENT/flow.json", r.stdout)
        self.assertEqual(edited, cfgp.read_text(encoding="utf-8"), "the human's edit must survive")
        self.assertTrue((proj / "src" / "tok.py").exists())

    def test_a_failed_commit_is_not_reported_as_done(self):
        proj = project()
        hook = proj / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
        r = flow(proj, "advise", "--hard", env={"FAKE_MODE": "spec"})
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertNotIn("HARD DONE", r.stdout)
        self.assertNotIn("HARD PARTIAL", r.stdout)
        self.assertIn("NOT committed", r.stdout)

    def test_a_finished_hard_step_acknowledges_the_trend_breakers(self):
        from flowlib import breakers
        from flowlib.config import Cfg
        proj = project()
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
        self.assertEqual(0, flow(proj, "advise", "--hard", env={"FAKE_MODE": "spec"}).returncode)
        cfg = Cfg(proj)
        self.assertEqual(len(breakers.read_attempts(cfg)), json.loads((cfg.tmp / "breaker-ack.json").read_text(encoding="utf-8"))["n"]
                         if (cfg.tmp / "breaker-ack.json").exists() else -1)

    def test_apply_hard_survives_null_sections_and_adds_the_escalation_rung(self):
        from flowlib import autopilot
        from flowlib.config import Cfg
        cfg = Cfg(project())
        cfg.data["breakers"] = None
        cfg.data["autopilot"]["attempt_plan"] = ["worker", "worker"]
        autopilot.apply_hard(cfg)
        self.assertEqual(["worker", "worker", "escalation"], cfg.get("autopilot.attempt_plan"))
        self.assertEqual(sorted(autopilot.HARD_BREAKERS), sorted(cfg.get("breakers.advisory")))

    def test_apply_hard_sets_the_run_profile(self):
        from flowlib import autopilot
        from flowlib.config import Cfg
        proj = project()
        cfg = Cfg(proj)
        cfg.data["escalation"]["attempts"] = 2
        autopilot.apply_hard(cfg)
        self.assertEqual(sorted(autopilot.HARD_BREAKERS), sorted(cfg.get("breakers.advisory")))
        self.assertEqual(5, cfg.get("escalation.attempts"))
        self.assertTrue(cfg.get("advisor.on_blocked") and cfg.get("advisor.final_advice"))
        cfg.data["escalation"]["attempts"] = 8
        autopilot.apply_hard(cfg)
        self.assertEqual(8, cfg.get("escalation.attempts"))



class AdvisoryTrendBreakers(unittest.TestCase):
    """2.12.0: `breakers.advisory` must cover ALL four breakers (escalation_streak and avg_attempts used to stop the run whatever it said)."""

    def _cfg(self, proj, breakers):
        from flowlib.config import Cfg
        cfg = Cfg(proj)
        cfg.data["breakers"] = breakers
        return cfg

    def _rows(self, cfg, roles):
        from flowlib import state
        for i, role in enumerate(roles, 1):
            state.record_attempt(cfg, f"S{i:02d}", 1, role, "PASS", 3, 10.0, "", "")

    def test_avg_attempts_and_escalation_streak_honour_advisory(self):
        from flowlib import breakers
        proj = project()
        cfg = self._cfg(proj, {"min_steps": 2, "avg_attempts": 0.5, "escalation_streak": 2, "advisory": []})
        self._rows(cfg, ["escalation", "escalation", "escalation"])
        self.assertIsNotNone(breakers.evaluate(cfg), "with advisory [] the trend breakers stop")
        cfg.data["breakers"]["advisory"] = ["avg_attempts", "escalation_streak"]
        self.assertIsNone(breakers.evaluate(cfg))
        cfg.data["breakers"]["advisory"] = ["avg_attempts"]
        self.assertIn("escalation model", breakers.evaluate(cfg) or "", "only the listed breakers are advisory")
        cfg.data["breakers"]["advisory"] = ["escalation_streak"]
        self.assertIn("attempts per step", breakers.evaluate(cfg) or "")

    def test_a_moving_mean_does_not_write_a_note_per_evaluation(self):
        from flowlib import breakers, state
        proj = project()
        cfg = self._cfg(proj, {"min_steps": 2, "avg_attempts": 0.5, "escalation_streak": 0, "advisory": ["avg_attempts"]})
        self._rows(cfg, ["worker", "worker", "worker"])
        count = lambda: (proj / "tmp" / "flow" / "flow-issues.md").read_text(encoding="utf-8").count("avg_attempts (advisory")
        for _ in range(3):
            self.assertIsNone(breakers.evaluate(cfg))
        self.assertEqual(1, count())
        state.record_attempt(cfg, "S03", 2, "worker", "FAIL", 3, 10.0, "x", "")  # the mean moves (reason text changes), the last step is the same
        self.assertIsNone(breakers.evaluate(cfg))
        self.assertEqual(1, count(), "same step, only the mean moved: no second note")
        state.record_attempt(cfg, "S09", 1, "worker", "PASS", 3, 10.0, "", "")  # a new finished step: a new note
        self.assertIsNone(breakers.evaluate(cfg))
        self.assertEqual(2, count())

    def test_adopt_judges_with_the_autopilot_environment_and_restores_it(self):
        import os
        from flowlib import autopilot
        from flowlib.config import Cfg
        proj = project()
        (proj / "junk.txt").write_text("x", encoding="utf-8")
        seen = []
        real = autopilot.gates.verify_step
        autopilot.gates.verify_step = lambda *a, **k: (seen.append(os.environ.get("FLOW_UNDER_AUTOPILOT")), (False, "x"))[1]
        os.environ.pop("FLOW_UNDER_AUTOPILOT", None)
        try:
            autopilot.Autopilot(Cfg(proj), once=True, hard=True).adopt()
        finally:
            autopilot.gates.verify_step = real
        self.assertEqual(["1"], seen, "like an attempt: nothing is carried over from a manual session baseline")
        self.assertNotIn("FLOW_UNDER_AUTOPILOT", os.environ)


if __name__ == "__main__":
    unittest.main()
