"""Robustness: single-instance autopilot + crash recovery, context overflow guard, flaky-test retry, think-block stripping,
Ollama /api/ps report. No real model needed.
"""
import json
import os
import subprocess
import sys
import unittest

from helpers import flow, make_project, sh
from mock_llm import MockLLM

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"


def dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def head(proj):
    return sh(["git", "rev-parse", "HEAD"], proj).stdout.strip()


class AutopilotInstance(unittest.TestCase):
    def test_second_autopilot_and_manual_worker_are_refused_while_one_runs(self):
        proj = make_project()
        lock = proj / "tmp" / "flow" / "autopilot.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        owner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)  # flow.py autopilot"])  # a live autopilot-like process
        self.addCleanup(lambda: (owner.kill(), owner.wait()))
        lock.write_text(json.dumps({"pid": owner.pid, "started": "now"}), encoding="utf-8")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(2, r.returncode, r.stdout + r.stderr)
        self.assertIn("ALREADY RUNNING", r.stdout)
        self.assertFalse((proj / "src" / "tok.py").exists())
        self.assertFalse((proj / "AGENT" / "AUTOPILOT_STOP.md").exists(), "a refused start must not write a STOP report")
        r = flow(proj, "run", "S01")
        self.assertEqual(2, r.returncode, r.stdout + r.stderr)
        self.assertIn("autopilot is running", r.stdout)
        self.assertTrue(lock.exists(), "the live owner's lock must survive")

    def test_a_pid_reused_by_an_unrelated_process_does_not_block_the_autopilot(self):
        proj = make_project()
        lock = proj / "tmp" / "flow" / "autopilot.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        stranger = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # alive, but not a flow process
        self.addCleanup(lambda: (stranger.kill(), stranger.wait()))
        lock.write_text(json.dumps({"pid": stranger.pid, "started": "before the reboot"}), encoding="utf-8")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIsNone(stranger.poll(), "the stranger must not be touched")

    def test_stale_lock_is_taken_over_and_released_at_the_end(self):
        proj = make_project()
        lock = proj / "tmp" / "flow" / "autopilot.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({"pid": dead_pid(), "started": "long ago"}), encoding="utf-8")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertFalse(lock.exists())


class CrashRecovery(unittest.TestCase):
    def _crashed_project(self, base=None):
        proj = make_project()
        tmp = proj / "tmp" / "flow"
        tmp.mkdir(parents=True, exist_ok=True)
        (tmp / "autopilot.lock").write_text(json.dumps({"pid": dead_pid(), "started": "x"}), encoding="utf-8")
        (tmp / "attempt-state.json").write_text(json.dumps({"step": "S01", "attempt": 2, "base": base or head(proj), "t": "x"}), encoding="utf-8")
        (proj / "src" / "half_done.py").write_text("x = 1\n", encoding="utf-8")  # what the killed worker left behind
        return proj

    def test_interrupted_attempt_is_rolled_back_and_the_run_continues(self):
        proj = self._crashed_project()
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("RECOVERY: rolling back the interrupted attempt 2 of S01", r.stdout)
        self.assertFalse((proj / "src" / "half_done.py").exists())
        self.assertIn("- [x] S01", (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8"))
        self.assertFalse((proj / "tmp" / "flow" / "attempt-state.json").exists())

    def test_dirty_tree_without_state_file_is_still_never_touched(self):
        proj = make_project()
        (proj / "my_notes.txt").write_text("human work\n", encoding="utf-8")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(1, r.returncode)
        self.assertEqual("human work\n", (proj / "my_notes.txt").read_text(encoding="utf-8"))

    def test_moved_head_with_dirty_tree_stops_instead_of_guessing(self):
        proj = self._crashed_project(base="0" * 40)
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("HEAD moved", (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8"))
        self.assertTrue((proj / "src" / "half_done.py").exists(), "unattributable work must not be deleted")

    def test_state_file_is_cleared_after_normal_runs(self):
        proj = make_project()
        flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        self.assertFalse((proj / "tmp" / "flow" / "attempt-state.json").exists())


class Flaky(unittest.TestCase):
    def test_flaky_step_test_is_retried_once_and_flagged(self):
        proj = make_project()
        r = flow(proj, "autopilot", env={"FAKE_MODE": "flaky"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        log = (proj / "tmp" / "flow" / "flaky.log").read_text(encoding="utf-8")
        self.assertIn("S01 flow check --filter tests/test_tok.py", log)
        self.assertIn("RISK: flaky", (proj / "tmp" / "flow" / "S01-gates.txt").read_text(encoding="utf-8"))
        self.assertIn("ATTENTION: 1 RISK", flow(proj, "digest", "S01").stdout)

    def test_genuinely_failing_tests_are_not_rescued_by_the_retry(self):
        proj = make_project(flow_cfg={"gates": {"flaky_retries": 1}})
        r = flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        self.assertEqual(1, r.returncode)
        self.assertFalse((proj / "tmp" / "flow" / "flaky.log").exists())

    def test_retryable_only_for_real_test_failures(self):
        proj = make_project()
        sys.path.insert(0, str(proj / "AGENT" / "tools"))
        try:
            from flowlib import gates
            self.assertTrue(gates.retryable("RESULT: FAIL stack=x exit=1 tests=3 failures=1 skipped=0"))
            self.assertFalse(gates.retryable("RESULT: FAIL stack=x zero tests executed"))
            self.assertFalse(gates.retryable("RESULT: FAIL stack=x build/setup failed exit=1 tests=0 failures=0 skipped=0"))
        finally:
            sys.path.remove(str(proj / "AGENT" / "tools"))
            for k in [k for k in sys.modules if k == "flowlib" or k.startswith("flowlib.")]:
                del sys.modules[k]


class ContextGuard(unittest.TestCase):
    def setUp(self):
        self.mocks = []

    def tearDown(self):
        for m in self.mocks:
            m.close()

    def test_near_full_prompt_is_reported_then_the_attempt_ends_with_a_clear_class(self):
        m = MockLLM(handler=lambda body, n, fl: {"calls": [("read_file", {"path": "AGENT/START.md", "start_line": n})], "usage": (31000, 10)})
        self.mocks.append(m)
        proj = make_project(flow_cfg={"worker": {"backend": "ollama", "base_url": m.url, "model": "mock", "llm_fail_limit": 1}})
        r = flow(proj, "run", "S01")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("context nearly full", r.stdout)
        self.assertIn("context overflow", r.stdout)
        self.assertEqual(2, len(m.requests), "must stop right after the second near-full turn")
        sys.path.insert(0, str(proj / "AGENT" / "tools"))
        try:
            from flowlib import triage
            self.assertEqual("context", triage.classify("FAIL context overflow: prompt 31000 tokens of 32768"))
        finally:
            sys.path.remove(str(proj / "AGENT" / "tools"))
            for k in [k for k in sys.modules if k == "flowlib" or k.startswith("flowlib.")]:
                del sys.modules[k]

    def test_estimate_is_calibrated_from_real_counts(self):
        # real prompt 2x the char estimate -> the history budget shrinks, the step is not aborted
        m = MockLLM(script=[{"calls": [("read_file", {"path": "AGENT/START.md"})], "usage": (9000, 10)},
                            {"calls": [("blocked", {"reason": "done"})], "usage": (9000, 10)}])
        self.mocks.append(m)
        proj = make_project(flow_cfg={"worker": {"backend": "ollama", "base_url": m.url, "model": "mock", "llm_fail_limit": 1}})
        r = flow(proj, "run", "S01")
        self.assertEqual(3, r.returncode, r.stdout + r.stderr)
        self.assertNotIn("context overflow", r.stdout)


class ThinkAndPs(unittest.TestCase):
    def setUp(self):
        self.mocks = []

    def tearDown(self):
        for m in self.mocks:
            m.close()

    def test_reasoning_blocks_do_not_break_review_or_plan_parsing(self):
        m = MockLLM(handler=lambda body, n, fl: {"content": "<think>\nLet me look... [MUST] x:1 | fake | fake\n</think>\nLGTM"})
        self.mocks.append(m)
        proj = make_project(flow_cfg={"supervisor": {"backend": "openai", "base_url": m.url, "model": "mock", "api_key_env": ""},
                                      "reviewer": {"mode": "supervisor", "blocking": True}})
        from fixtures_tok import TEST, TOK
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
        (proj / "tests" / "test_tok.py").write_text(TEST, encoding="utf-8")
        r = flow(proj, "review", "S01")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("REVIEW: LGTM", r.stdout)

    def test_strip_think_unit(self):
        proj = make_project()
        sys.path.insert(0, str(proj / "AGENT" / "tools"))
        try:
            from flowlib.llm import strip_think
            self.assertEqual("OK", strip_think("<think>a\nb</think>\nOK"))
            self.assertEqual("OK", strip_think("reasoning without opening tag</think>OK"))
            self.assertEqual("plain", strip_think("plain"))
        finally:
            sys.path.remove(str(proj / "AGENT" / "tools"))
            for k in [k for k in sys.modules if k == "flowlib" or k.startswith("flowlib.")]:
                del sys.modules[k]

    def test_doctor_reports_gpu_share_context_and_warns_on_truncation(self):
        ps = [{"name": "mock", "size": 1000, "size_vram": 600, "context_length": 4096}]
        m = MockLLM(ps=ps, script=[{"calls": [("echo", {"text": "hello"})], "usage": (40, 20)}])
        self.mocks.append(m)
        proj = make_project(flow_cfg={"worker": {"backend": "ollama", "base_url": m.url, "model": "mock"}})
        out = flow(proj, "doctor", "--probe").stdout
        self.assertIn("WARN worker context: 60% on GPU; Ollama loaded context_length=4096 < worker.num_ctx=32768", out)
        self.assertIn("tok/s", out)
        ps[0]["context_length"] = 32768
        out = flow(proj, "doctor").stdout
        self.assertIn("OK worker loaded: 60% on GPU, context_length=32768", out)


if __name__ == "__main__":
    unittest.main()
