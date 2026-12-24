"""Mechanical supervision: SPEC SUSPECT, post-commit invariants, circuit breakers, context injection, spec tests,
partial plan approval (--through) and notifications."""
import json
import os
import sys
import unittest
from pathlib import Path

from fixtures_tok import TEST, TOK
from helpers import FAKE_RUNNER, HERE, flow, make_project, sh
from mock_llm import MockLLM

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"
FAKE_MULTI = HERE / "fake_multi.py"
AP = {"runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker", "worker", "worker"],
      "auto_split": False, "review": False, "red_check": False}


class FlowlibIn:
    def __init__(self, proj):
        self.path = str(proj / "AGENT" / "tools")

    def __enter__(self):
        sys.path.insert(0, self.path)
        return self

    def __exit__(self, *a):
        sys.path.remove(self.path)
        for k in [k for k in sys.modules if k == "flowlib" or k.startswith("flowlib.")]:
            del sys.modules[k]


def multi_plan(n):
    idx, body = [], []
    for i in range(1, n + 1):
        sid, low = f"S{i:02d}", f"s{i:02d}"
        idx.append(f"- [ ] {sid} Step {i}")
        body.append(f"""## {sid} Step {i}
Kind: code
Goal: add one to the input number.
Files: `src/mod_{low}.py` (new), `tests/test_mod_{low}.py` (new)
Tests:
1. f(1) == 2
2. f(5) == 6
3. f(100) == 101
Success: PASS, tests >= 3
Command: `flow check --filter tests/test_mod_{low}.py`
Guard: `101`
""")
    return "# STEPS\n\n" + "\n".join(idx) + "\n\n---\n\n" + "\n".join(body)


def multi_project(n, **cfg):
    ap = dict(AP, runner_cmd=[sys.executable, str(FAKE_MULTI)], attempt_plan=["worker", "worker"])
    ap.update(cfg.pop("autopilot", {}))
    return make_project(plan=multi_plan(n), flow_cfg=dict({"autopilot": ap}, **cfg))


class SpecSuspect(unittest.TestCase):
    def test_same_assertion_with_same_values_stops_the_autopilot_with_a_clear_diagnosis(self):
        proj = make_project()
        r = flow(proj, "autopilot", env={"FAKE_MODE": "suspect"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        stop = (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8")
        self.assertIn("SPEC SUSPECT", stop)
        self.assertIn("comparing 3 with 5", stop)
        self.assertEqual(3, r.stdout.count("FAIL: S01 attempt"))
        self.assertIn("SPEC SUSPECT", "\n".join(flow(proj, "brief", "S01").stdout.splitlines()) + stop)

    def test_pair_extraction_for_common_frameworks(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib.suspect import pair_from, suspect
            cases = {
                "FAIL: test_a (tests.t.T)\nAssertionError: 5 != 3": {"5", "3"},
                "E   assert 3 == 5": {"3", "5"},
                "Expected values to be strictly equal:\n\n3 !== 5\n": {"3", "5"},
                "--- FAIL: TestAdd\n    got 3, want 5": {"3", "5"},
                "assertion `left == right` failed\n  left: 3\n right: 5": {"3", "5"},
                "expected: <5> but was: <3>": {"5", "3"},
            }
            for text, vals in cases.items():
                p = pair_from(text)
                self.assertIsNotNone(p, text)
                self.assertEqual(vals, set(p[0]), text)
            self.assertIsNone(pair_from("RESULT: FAIL zero tests executed"))
            same = "FAIL: test_a\nAssertionError: 5 != 3"
            self.assertIsNotNone(suspect([same, same, same]))
            self.assertIsNone(suspect([same, "FAIL: test_a\nAssertionError: 5 != 4", same]), "a changing actual value is progress")
            self.assertIsNone(suspect([same]), "one report proves nothing")


class Invariants(unittest.TestCase):
    def test_ignored_source_files_stop_the_run_after_the_commit(self):
        proj = make_project()
        with open(proj / ".gitignore", "a", encoding="utf-8") as f:
            f.write("src/dep_*.py\n")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "ignore deps"], proj)
        r = flow(proj, "autopilot", env={"FAKE_MODE": "ignored"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("invariant violated", (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8"))
        self.assertIn("src/dep_hidden.py", (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8"))

    def test_clean_commit_has_no_problems_and_a_tampered_commit_has_three(self):
        proj = make_project()
        self.assertEqual(0, flow(proj, "autopilot", env={"FAKE_MODE": "pass"}).returncode)
        with FlowlibIn(proj):
            from flowlib import gitx, invariants
            from flowlib.config import Cfg
            from flowlib.steps import Steps
            cfg = Cfg(proj)
            step = Steps.load(cfg.steps_file).get("S01")
            branch = gitx.git(proj, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
            self.assertEqual([], invariants.check_commit(cfg, step, branch))
            self.assertTrue(any("branch changed" in p for p in invariants.check_commit(cfg, step, "elsewhere")))
            p = proj / "AGENT" / "STEPS.md"
            p.write_text(p.read_text(encoding="utf-8").replace("tokenize arithmetic strings.", "tokenize something else."), encoding="utf-8")
            (proj / "src" / "other.py").write_text("x = 1\n", encoding="utf-8")
            sh(["git", "add", "-A"], proj)
            sh(["git", "commit", "-q", "-m", "tamper"], proj)
            problems = "\n".join(invariants.check_commit(cfg, step, branch))
            self.assertIn("outside the step: src/other.py", problems)
            self.assertIn("more than ticking the step's checkbox", problems)
            self.assertIn("plan approval no longer matches", problems)


class Breakers(unittest.TestCase):
    def _cfg(self, proj, breakers=None):
        from flowlib.config import Cfg
        cfg = Cfg(proj)
        if breakers is not None:
            cfg.data["breakers"] = breakers
        return cfg

    def _record(self, cfg, step, n, role, status, sec=10, fp=""):
        from flowlib import state
        state.record_attempt(cfg, step, n, role, status, 5, sec, "" if status == "PASS" else "other", "", extra={"fp": fp})

    def test_escalation_streak_average_fingerprint_and_time_rules(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import breakers
            cfg = self._cfg(proj, {"min_steps": 2})
            for i, s in enumerate(("S01", "S02")):
                self._record(cfg, s, 1, "worker", "FAIL")
                self._record(cfg, s, 2, "escalation", "FAIL")
                self._record(cfg, s, 3, "escalation", "PASS")
            self.assertIn("escalation model", breakers.evaluate(cfg))
            breakers.acknowledge(cfg)
            self.assertIsNone(breakers.evaluate(cfg), "acknowledged history must not trip again")
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import breakers
            cfg = self._cfg(proj, {"min_steps": 2, "avg_attempts": 1.5})
            for s in ("S01", "S02"):
                self._record(cfg, s, 1, "worker", "FAIL")
                self._record(cfg, s, 2, "worker", "PASS")
            self.assertIn("attempts per step on average", breakers.evaluate(cfg))
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import breakers
            cfg = self._cfg(proj, {"same_fp_steps": 3, "advisory": []})
            for s in ("S01", "S02", "S03"):
                self._record(cfg, s, 1, "worker", "FAIL", fp="abc")
            self.assertIn("same error fingerprint", breakers.evaluate(cfg))
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import breakers
            cfg = self._cfg(proj, {"min_steps": 2, "advisory": []})
            for s, sec in (("S01", 20), ("S02", 25), ("S03", 22), ("S04", 400)):
                self._record(cfg, s, 1, "worker", "PASS", sec=sec)
            self.assertIn("x the median", breakers.evaluate(cfg))
            cfg = self._cfg(proj, {"enabled": False})
            self.assertIsNone(breakers.evaluate(cfg))

    def test_autopilot_halts_when_every_step_needs_a_retry(self):
        proj = multi_project(3, breakers={"min_steps": 2, "avg_attempts": 1.5}, autopilot={})
        r = flow(proj, "autopilot", env={"FAKE_FAIL_FIRST": "1"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        stop = (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8")
        self.assertIn("circuit breaker", stop)
        steps = (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8")
        self.assertIn("- [x] S02", steps)
        self.assertIn("- [ ] S03", steps, "the breaker must stop BEFORE the next step")
        r = flow(proj, "autopilot", env={"FAKE_FAIL_FIRST": "0"})
        self.assertEqual(0, r.returncode, "after a trip the history is acknowledged and the run can continue\n" + r.stdout)


class ContextInjection(unittest.TestCase):
    def test_definitions_typos_and_code_windows_are_looked_up(self):
        proj = make_project()
        (proj / "src" / "util.py").write_text("def normalize(text):\n    return text.strip()\n\n\ndef tokenize(s):\n    return s.split()\n", encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "util"], proj)
        with FlowlibIn(proj):
            from flowlib import context
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            out = context.inject(cfg, None, "NameError: name 'normalize' is not defined\n  File \"src/util.py\", line 5, in tokenize")
            self.assertIn("`normalize` is defined at:", out)
            self.assertIn("src/util.py:1", out)
            self.assertIn("def normalize(text):", out)
            self.assertIn("Code at the reported lines", out)
            out = context.inject(cfg, None, "AttributeError: module 'src.util' has no attribute 'tokenise'")
            self.assertIn("not defined anywhere", out)
            self.assertIn("tokenize (src/util.py:5)", out)
            self.assertEqual(["foo"], context.symbols("error CS0103: The name 'foo' does not exist"))
            self.assertEqual(["bar"], context.symbols("e: Unresolved reference: bar"))
            self.assertEqual(["baz"], context.symbols("./x.go:3:1: undefined: baz"))

    def test_notes_carry_the_context(self):
        proj = make_project()
        (proj / "src" / "util.py").write_text("def normalize(text):\n    return text\n", encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "util"], proj)
        with FlowlibIn(proj):
            from flowlib import triage
            from flowlib.config import Cfg
            from flowlib.steps import Steps
            cfg = Cfg(proj)
            note = triage.make_note(cfg, Steps.load(cfg.steps_file).get("S01"), "NameError: name 'normalize' is not defined", "compile")
            self.assertIn("CONTEXT (looked up by the runner)", note)
            self.assertIn("src/util.py:1", note)


SPEC_PLAN = """# STEPS

- [ ] S01 Tokenizer

---

## S01 Tokenizer
Kind: code
Goal: tokenize arithmetic strings.
Files: `src/tok.py` (new)
Spec-tests: `tests/test_spec_tok.py`
Tests:
1. tokenize("a+b") == ["a", "+", "b"]
2. tokenize("12 * 3") == ["12", "*", "3"]
3. tokenize("") == []
Success: PASS, tests >= 3
Command: `flow check --filter tests/test_spec_tok.py`
Guard: `"12 * 3"`
"""


def spec_project(**cfg):
    proj = make_project(plan=SPEC_PLAN, flow_cfg=dict(cfg) or None)
    src = proj / "AGENT" / "spec-tests" / "S01" / "tests"
    src.mkdir(parents=True)
    (src / "test_spec_tok.py").write_text(TEST, encoding="utf-8")
    sh(["git", "add", "-A"], proj)
    sh(["git", "commit", "-q", "-m", "spec tests"], proj)
    assert flow(proj, "plan-approve").returncode == 0
    return proj


class SpecTests(unittest.TestCase):
    def test_lint_requires_the_source_and_forbids_overlap_with_files(self):
        proj = make_project(plan=SPEC_PLAN)
        r = flow(proj, "lint")
        self.assertEqual(1, r.returncode)
        self.assertIn("spec test source missing: AGENT/spec-tests/S01/tests/test_spec_tok.py", r.stdout)
        proj = spec_project()
        self.assertEqual(0, flow(proj, "lint").returncode)
        p = proj / "AGENT" / "STEPS.md"
        p.write_text(p.read_text(encoding="utf-8").replace("`src/tok.py` (new)", "`src/tok.py` (new), `tests/test_spec_tok.py`"), encoding="utf-8")
        self.assertIn("in both Files and Spec-tests", flow(proj, "lint").stdout)

    def test_red_check_wants_failing_spec_tests_and_leaves_the_tree_clean(self):
        proj = spec_project()
        r = flow(proj, "red-check", "S01")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("spec tests fail before implementation", r.stdout)
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "impl"], proj)
        r = flow(proj, "red-check", "S01")
        self.assertEqual(1, r.returncode)
        self.assertIn("already PASS", r.stdout)

    def test_autopilot_installs_runs_and_commits_the_spec_tests(self):
        proj = spec_project(autopilot=dict(AP, red_check=True))
        r = flow(proj, "autopilot", env={"FAKE_MODE": "spec"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertTrue((proj / "tests" / "test_spec_tok.py").exists())
        self.assertIn("tests/test_spec_tok.py", sh(["git", "show", "--stat", "--format=", "HEAD~1"], proj).stdout + sh(["git", "show", "--stat", "--format=", "HEAD"], proj).stdout)
        self.assertIn("red-check ok", r.stdout)

    def test_a_worker_that_edits_a_spec_test_is_rejected(self):
        proj = spec_project()
        r = flow(proj, "autopilot", env={"FAKE_MODE": "spec_tamper"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("spec test modified or missing", (proj / "tmp" / "flow" / "S01-gates.txt").read_text(encoding="utf-8"))

    def test_worker_policy_makes_spec_tests_read_only(self):
        m = MockLLM(script=[{"calls": [("write_file", {"path": "tests/test_spec_tok.py", "content": "x = 1\n"})]},
                            {"calls": [("blocked", {"reason": "done"})]}])
        try:
            proj = spec_project(worker={"backend": "ollama", "base_url": m.url, "model": "mock", "llm_fail_limit": 1})
            r = flow(proj, "run", "S01")
            self.assertEqual(3, r.returncode, r.stdout + r.stderr)
            self.assertIn("read-only", m.last_tool_result(1))
            self.assertIn("SPEC TESTS", m.requests[0][1]["messages"][1]["content"])
            self.assertEqual(TEST, (proj / "tests" / "test_spec_tok.py").read_text(encoding="utf-8"))
        finally:
            m.close()

    def test_changing_a_spec_test_after_approval_invalidates_the_approval(self):
        proj = spec_project()
        p = proj / "AGENT" / "spec-tests" / "S01" / "tests" / "test_spec_tok.py"
        p.write_text(TEST + "\n# edited\n", encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "edit spec test"], proj)
        r = flow(proj, "autopilot", env={"FAKE_MODE": "spec"})
        self.assertEqual(1, r.returncode)
        self.assertIn("plan not approved", r.stdout)


class ApproveThrough(unittest.TestCase):
    def test_only_approved_steps_run_and_the_next_batch_waits_for_approval(self):
        proj = multi_project(3, autopilot={})
        self.assertEqual(0, flow(proj, "plan-approve", "--through", "S01").returncode)
        self.assertIn("through=S01", (proj / "AGENT" / "PLAN_APPROVED").read_text(encoding="utf-8"))
        r = flow(proj, "autopilot")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("plan not approved", r.stdout)
        steps = (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8")
        self.assertIn("- [x] S01", steps)
        self.assertIn("- [ ] S02", steps)
        for name in ("00-assumptions.md", "01-architecture.md"):  # leave the REQUIREMENTS/ARCHITECTURE phases behind
            (proj / "AGENT" / "spec" / name).write_text("filled\n", encoding="utf-8")
        self.assertIn("PHASE: PLAN_REVIEW", flow(proj, "status").stdout)
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-qm", "specs"], proj)
        self.assertEqual(1, flow(proj, "plan-approve", "--through", "S99").returncode)
        self.assertEqual(0, flow(proj, "plan-approve").returncode)
        r = flow(proj, "autopilot")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

    def test_editing_an_approved_step_revokes_its_approval(self):
        proj = multi_project(2)
        flow(proj, "plan-approve", "--through", "S01")
        p = proj / "AGENT" / "STEPS.md"
        p.write_text(p.read_text(encoding="utf-8").replace("add one to the input number.", "add two.", 1), encoding="utf-8")
        sh(["git", "commit", "-qam", "edit"], proj)
        r = flow(proj, "autopilot")
        self.assertEqual(1, r.returncode)
        self.assertIn("plan not approved", r.stdout)


class Notifications(unittest.TestCase):
    NOTE = [sys.executable, "-c", "import os; open('notified.txt', 'a').write(os.environ['FLOW_EVENT'] + ':' + os.environ['FLOW_STEP'] + ':' + os.environ['FLOW_REASON'][:20] + '\\n')"]

    def test_stop_and_done_events_run_the_configured_command(self):
        proj = make_project(flow_cfg={"autopilot": dict(AP, on_stop_cmd=self.NOTE, on_done_cmd=self.NOTE)})
        flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        self.assertIn("stop:S01:3 failed attempts", (proj / "notified.txt").read_text(encoding="utf-8"))
        (proj / "notified.txt").unlink()
        sh(["git", "clean", "-fdq"], proj)
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("done:-", (proj / "notified.txt").read_text(encoding="utf-8"))

    def test_a_broken_notifier_changes_nothing(self):
        proj = make_project(flow_cfg={"autopilot": dict(AP, on_done_cmd=["/nonexistent/notifier"])})
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

    def test_the_stop_file_does_not_notify(self):
        proj = make_project(flow_cfg={"autopilot": dict(AP, on_stop_cmd=self.NOTE)})
        (proj / "AGENT" / "STOP").write_text("", encoding="utf-8")
        flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertFalse((proj / "notified.txt").exists())


if __name__ == "__main__":
    unittest.main()
