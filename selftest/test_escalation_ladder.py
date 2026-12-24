"""2.10.0: a blocker stops the run only after `escalation.attempts` editing escalations failed (field: the .NET WPF field project, Abacus.AI CLI).

- the ladder ends with N escalation attempts (advisor on: after the advice rounds; advisor off: the plan's last 'escalation' entry is repeated);
- an advisor diagnosis SPEC_DEFECT / ENV no longer stops at once when an escalation is left: the remaining local attempts are skipped;
- after ENV the escalation runs in a WIDE scope: code outside the step's Files is allowed (gates and the post-commit invariant agree),
  another step's tests are not (changed or deleted); after SPEC_DEFECT the scope stays strict and the hint says the frozen test is read-only;
- FLOW_WIDE_SCOPE is never inherited from the operator's shell.
Run: python -m unittest discover -s selftest -v
"""
import json
import os
import sys
import unittest

from helpers import FAKE_RUNNER, TEMPLATE, flow, sh
from mock_llm import MockLLM
from test_advisor import FAKE_AGENT, adv_project, calls, clean, events, stop_text

sys.path.insert(0, str(TEMPLATE / "tools"))
from flowlib import ladder  # noqa: E402

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"


def roles(proj):
    return [e["role"] for e in events(proj) if e["event"] == "attempt_start"]


def seen(proj):
    return (proj / "tmp" / "flow" / "agent-seen.txt").read_text(encoding="utf-8")


class LadderFinals(unittest.TestCase):
    def walk(self, lad, skip_after_advice=None):
        out = []
        while True:
            act, what = lad.next()
            if act == "end":
                return out
            out.append(what if act == "attempt" else "advise")
            if act == "advise" and what == skip_after_advice:
                self.assertTrue(lad.skip_to_final())

    def test_the_final_rung_runs_n_times(self):
        lad = ladder.Ladder(["worker"], rounds=1, per_round=1, final="escalation", finals=3)
        self.assertEqual(5, lad.planned())
        self.assertEqual(["worker", "advise", "worker", "escalation", "escalation", "escalation"], self.walk(lad))

    def test_skip_to_final_drops_the_local_attempts_and_the_advice_left(self):
        lad = ladder.Ladder(["worker"] * 3, rounds=3, per_round=1, final="escalation", finals=3)
        self.assertEqual(["worker"] * 3 + ["advise"] + ["escalation"] * 3, self.walk(lad, skip_after_advice=1))

    def test_without_a_final_rung_nothing_is_skipped(self):
        lad = ladder.Ladder(["worker"], rounds=2, per_round=1)
        lad.next()
        self.assertFalse(lad.skip_to_final())
        self.assertEqual(0, lad.left("escalation"))

    def test_left_respects_the_cap(self):
        lad = ladder.Ladder(["worker"] * 3, rounds=3, per_round=1, final="escalation", cap=4, finals=3)
        for _ in range(3):
            lad.next()
        lad.skip_to_final()
        self.assertEqual(1, lad.left("escalation"))


class AdviceOnBlockade(unittest.TestCase):
    """2.11.0: the coder's BLOKADA asks the advisor at once; `advisor.final_advice` gives the first escalation fresh advice."""

    def test_final_advice_comes_right_before_the_first_escalation(self):
        lad = ladder.Ladder(["worker"], rounds=1, per_round=1, final="escalation", finals=3, final_advice=True)
        self.assertEqual(["worker", "advise", "worker", "advise", "escalation", "escalation", "escalation"], LadderFinals.walk(self, lad))

    def test_no_extra_advice_after_a_diagnosis_skip(self):
        lad = ladder.Ladder(["worker"] * 3, rounds=1, per_round=1, final="escalation", finals=2, final_advice=True)
        self.assertEqual(["worker"] * 3 + ["advise", "escalation", "escalation"], LadderFinals.walk(self, lad, skip_after_advice=1))

    def test_a_blockade_asks_at_once_then_advice_leads_the_escalation(self):
        proj = adv_project(plan=("worker", "worker", "worker", "escalation"), advisor={"rounds": 1, "final_advice": True},
                           escalation={"attempts": 3})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint", "FAKE_NEEDS": "never", "FAKE_BLOCKED": "1", "FAKE_AGENT": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("ended in BLOKADA: asking the advisor now", r.stdout)
        self.assertEqual(["worker", "worker", "escalation"], roles(proj), "1 blocked attempt, 1 advised attempt, then the escalation")
        self.assertEqual(["advisor", "advisor", "edit"], [c["kind"] for c in calls(proj)])
        self.assertIn("SUPERVISOR ADVICE (round 2/2", seen(proj), "the escalation is led by the second advice")

    def test_an_unavailable_final_advice_does_not_stop_the_escalation(self):
        code = ("import pathlib, subprocess, sys\n"
                "p = pathlib.Path('tmp/flow/adv-calls'); n = int(p.read_text()) if p.exists() else 0; p.write_text(str(n + 1))\n"
                f"if n == 0: sys.exit(subprocess.run([sys.executable, {str(FAKE_AGENT)!r}] + sys.argv[1:]).returncode)\n"
                "print('429 RESOURCE_EXHAUSTED: quota per day exceeded'); sys.exit(1)\n")
        proj = adv_project(plan=("worker", "escalation"), advisor={"rounds": 1, "final_advice": True,
                                                                     "cmd": [sys.executable, "-c", code, "{prompt}"]},
                           escalation={"attempts": 1, "models": []})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint", "FAKE_NEEDS": "never", "FAKE_AGENT": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("the advice before the escalation is unavailable", r.stdout)
        self.assertEqual(["worker", "worker", "escalation"], roles(proj))

    def test_on_blocked_can_be_switched_off(self):
        proj = adv_project(plan=("worker", "worker", "escalation"), advisor={"rounds": 1, "on_blocked": False})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint", "FAKE_NEEDS": "never", "FAKE_BLOCKED": "1", "FAKE_AGENT": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["worker", "worker", "worker", "escalation"], roles(proj))


class AttemptsValue(unittest.TestCase):
    def test_odd_values_are_clamped_or_count_as_one(self):
        from flowlib import autopilot

        class C:
            def __init__(self, v):
                self.v = v

            def get(self, key, default=None):
                return self.v

        got = [autopilot.esc_attempts(C(v)) for v in (3, "3", 0, -4, 99, None, "many", float("inf"), [])]
        self.assertEqual([3, 3, 1, 1, 10, 1, 1, 1, 1], got)


class BlockerEscalation(unittest.TestCase):
    def test_env_goes_to_n_escalations_before_the_stop(self):
        proj = adv_project(plan=("worker", "escalation"), escalation={"attempts": 3})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "env", "FAKE_AGENT": "fail", "FAKE_NEEDS": "never"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["worker", "escalation", "escalation", "escalation"], roles(proj))
        self.assertEqual(["advisor", "edit", "edit", "edit"], [c["kind"] for c in calls(proj)])
        self.assertIn("(3 of them by the escalation agent)", stop_text(proj))
        self.assertIn("files outside the step allowed", r.stdout)
        self.assertTrue(clean(proj))

    def test_a_wide_fix_after_env_passes_and_is_committed(self):
        proj = adv_project(plan=("worker", "escalation"), escalation={"attempts": 3})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "env", "FAKE_AGENT": "wide", "FAKE_NEEDS": "never"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertTrue((proj / "src" / "helper_util.py").is_file())
        self.assertNotIn("invariant violated", r.stdout)
        task = seen(proj)
        self.assertIn("WIDER SCOPE", task)
        self.assertIn("SUPERVISOR DIAGNOSIS: ENV", task)

    def test_the_same_fix_without_a_diagnosis_is_out_of_scope(self):
        proj = adv_project(plan=("worker", "escalation"), advisor={"rounds": 1})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint", "FAKE_AGENT": "wide", "FAKE_NEEDS": "never", "FLOW_WIDE_SCOPE": "1"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("file outside the step's Files list: src/helper_util.py", (proj / "tmp" / "flow" / "S01-gates.txt").read_text(encoding="utf-8"))
        self.assertNotIn("WIDER SCOPE", seen(proj), "FLOW_WIDE_SCOPE from the shell must not widen the task")

    def test_wide_scope_never_lets_the_agent_delete_another_steps_test(self):
        proj = adv_project(plan=("worker", "escalation"), escalation={"attempts": 2})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "env", "FAKE_AGENT": "wide_test", "FAKE_NEEDS": "never"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("test file outside the step's Files changed or deleted", (proj / "tmp" / "flow" / "S01-gates.txt").read_text(encoding="utf-8"))
        self.assertTrue((proj / "tests" / "test_base.py").is_file())
        self.assertIn("(2 of them by the escalation agent)", stop_text(proj))

    def test_a_staged_rename_of_another_steps_test_is_caught(self):
        proj = adv_project(plan=("worker", "escalation"), escalation={"attempts": 1})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "env", "FAKE_AGENT": "wide_move", "FAKE_NEEDS": "never"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("Files changed or deleted (not allowed even in wide scope): tests/test_base.py",
                      (proj / "tmp" / "flow" / "S01-gates.txt").read_text(encoding="utf-8"))
        self.assertTrue((proj / "tests" / "test_base.py").is_file())

    def test_no_auto_split_after_a_diagnosis(self):
        m = MockLLM(handler=lambda body, n, fl: {"content": "no sections"})  # a supervisor that WOULD be asked to split
        try:
            proj = adv_project(plan=("worker", "escalation"), escalation={"attempts": 1}, autopilot={"auto_split": True})
            p = proj / "AGENT" / "flow.json"
            cfg = json.loads(p.read_text(encoding="utf-8"))
            cfg["supervisor"] = {"backend": "openai", "base_url": m.url, "model": "mock", "api_key_env": ""}
            p.write_text(json.dumps(cfg), encoding="utf-8")
            sh(["git", "commit", "-qam", "supervisor endpoint"], proj)
            r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "env", "FAKE_AGENT": "fail", "FAKE_NEEDS": "never"})
            self.assertEqual(1, r.returncode, r.stdout + r.stderr)
            self.assertIn("after the advisor diagnosed ENV (no auto-split)", stop_text(proj))
            asked = [json.dumps(b) for _, b in m.requests]
            self.assertFalse([a for a in asked if "smaller steps" in a], "the supervisor must not be asked to split the step")
        finally:
            m.close()

    def test_spec_defect_escalates_in_the_strict_scope_with_an_honest_hint(self):
        proj = adv_project(plan=("worker", "escalation"), escalation={"attempts": 2})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "spec", "FAKE_AGENT": "fail", "FAKE_NEEDS": "never"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["worker", "escalation", "escalation"], roles(proj))
        task = seen(proj)
        self.assertIn("SUPERVISOR DIAGNOSIS: SPEC_DEFECT", task)
        self.assertIn("READ-ONLY", task)
        self.assertNotIn("WIDER SCOPE", task)

    def test_without_an_escalation_a_diagnosis_still_stops_at_once(self):
        proj = adv_project(plan=("worker", "worker"))
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "env", "FAKE_NEEDS": "never"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertNotIn("escalation", roles(proj))
        self.assertIn("ENV (diagnosed by the advisor)", stop_text(proj))

    def test_advisor_off_repeats_the_last_escalation_entry(self):
        proj = adv_project(plan=("worker", "escalation"), runner=FAKE_RUNNER, advisor={"mode": "off"}, escalation={"attempts": 3})
        r = flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["worker", "escalation", "escalation", "escalation"], roles(proj))

    def test_a_bad_attempts_value_counts_as_one(self):
        proj = adv_project(plan=("worker", "escalation"), runner=FAKE_RUNNER, advisor={"mode": "off"}, escalation={"attempts": "many"})
        r = flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["worker", "escalation"], roles(proj))


if __name__ == "__main__":
    unittest.main()
