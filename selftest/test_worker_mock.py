"""Worker loop, supervisor roles, review, probe and autopilot-with-real-worker against a scripted mock model server.

No real model needed. Run: python -m unittest discover -s selftest -v
"""
import json
import os
import unittest

from fixtures_tok import TEST, TOK
from helpers import PLAN, flow, make_project, sh
from mock_llm import MockLLM

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"

HAPPY = [
    {"calls": [("write_file", {"path": "tests/test_tok.py", "content": TEST})]},
    {"calls": [("write_file", {"path": "src/tok.py", "content": TOK})]},
    {"calls": [("check", {"filter": "tests/test_tok.py"})]},
    {"calls": [("finish", {"summary": "done"})]},
]


def section(sid, title, mod):
    return (f"## {sid} {title}\nKind: code\nGoal: tokenize part {mod}.\nFiles: `src/{mod}.py` (new), `tests/test_{mod}.py` (new)\n"
            f"Tests:\n1. f(\"a\") == \"a\"\n2. f(\"b\") == \"b\"\n3. f(\"\") == \"\"\nSuccess: PASS, tests >= 3\n"
            f"Command: `flow check --filter tests/test_{mod}.py`\nGuard: `f(\"a\") == \"a\"`\n")


def worker_cfg(m, **extra):
    cfg = {"worker": {"backend": "ollama", "base_url": m.url, "model": "mock", "llm_fail_limit": 1}}
    cfg.update(extra)
    return cfg


def sup_cfg(m, **extra):
    cfg = {"supervisor": {"backend": "openai", "base_url": m.url, "model": "mock", "api_key_env": ""}}
    cfg.update(extra)
    return cfg


class WorkerLoop(unittest.TestCase):
    def setUp(self):
        self.mocks = []

    def tearDown(self):
        for m in self.mocks:
            m.close()

    def mock(self, **kw):
        m = MockLLM(**kw)
        self.mocks.append(m)
        return m

    def test_happy_path_passes_with_independent_verification(self):
        m = self.mock(script=list(HAPPY))
        proj = make_project(flow_cfg=worker_cfg(m))
        r = flow(proj, "run", "S01")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("RUNNER: PASS step=S01 turns=4", r.stdout)
        self.assertTrue((proj / "src" / "tok.py").exists())
        self.assertIn("RESULT: PASS", m.last_tool_result(3))
        self.assertTrue((proj / "tmp" / "flow" / "S01-transcript.jsonl").read_text(encoding="utf-8").strip())
        self.assertEqual(0, flow(proj, "replay", "S01").returncode)

    def test_policy_blocks_out_of_scope_actions(self):
        m = self.mock(script=[
            {"calls": [("write_file", {"path": "src/other.py", "content": "x = 1\n"})]},
            {"calls": [("run_command", {"command": "git push origin main"})]},
            {"calls": [("write_file", {"path": "AGENT/HINTS.md", "content": "- evil\n"})]},
            {"calls": [("write_file", {"path": "../escape.txt", "content": "x"})]},
            {"calls": [("write_file", {"path": "src/tok.py", "content": "[old output removed]"})]},
            {"calls": [("run_command", {"command": "pytest tests"})]},
            {"calls": [("blocked", {"reason": "test over"})]},
        ])
        proj = make_project(flow_cfg=worker_cfg(m))
        r = flow(proj, "run", "S01")
        self.assertEqual(3, r.returncode, r.stdout + r.stderr)
        self.assertIn("BLOKADA", r.stdout)
        self.assertIn("Files list", m.last_tool_result(1))
        self.assertIn("BLOCKED", m.last_tool_result(2))
        self.assertIn("read-only", m.last_tool_result(3))
        self.assertIn("outside the project", m.last_tool_result(4))
        self.assertIn("placeholder", m.last_tool_result(5))
        self.assertIn("check tool", m.last_tool_result(6))
        for f in ("src/other.py", "AGENT/../escape.txt", "../escape.txt"):
            self.assertFalse((proj / f).exists(), f)

    def test_repeated_identical_calls_end_in_stuck(self):
        m = self.mock(handler=lambda body, n, fl: {"calls": [("read_file", {"path": "AGENT/START.md"})]})
        proj = make_project(flow_cfg=worker_cfg(m))
        r = flow(proj, "run", "S01")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("RUNNER: STUCK", r.stdout)
        self.assertIn("LOOP DETECTED", m.last_tool_result(len(m.requests) - 1))

    def test_no_tool_calls_fails(self):
        m = self.mock(handler=lambda body, n, fl: {"content": "I am done, trust me."})
        proj = make_project(flow_cfg=worker_cfg(m))
        r = flow(proj, "run", "S01")
        self.assertEqual(1, r.returncode)
        self.assertIn("no tool calls", r.stdout)

    def test_text_style_tool_call_fallback(self):
        text = "<function=write_file>\n<parameter=path>\nsrc/tok.py\n</parameter>\n<parameter=content>\nX = 1\n</parameter>\n</function>"
        m = self.mock(script=[{"content": text}, {"calls": [("blocked", {"reason": "stop"})]}])
        proj = make_project(flow_cfg=worker_cfg(m))
        r = flow(proj, "run", "S01")
        self.assertEqual(3, r.returncode, r.stdout + r.stderr)
        self.assertEqual("X = 1", (proj / "src" / "tok.py").read_text(encoding="utf-8").strip())

    def test_dead_endpoint_exits_4(self):
        m = self.mock()
        url = m.url
        m.close()
        self.mocks.remove(m)
        proj = make_project(flow_cfg={"worker": {"backend": "ollama", "base_url": url, "model": "mock", "llm_fail_limit": 1}})
        r = flow(proj, "run", "S01")
        self.assertEqual(4, r.returncode, r.stdout + r.stderr)
        self.assertIn("LLM_DOWN", r.stdout)

    def test_finish_without_tests_is_rejected_by_gates(self):
        m = self.mock(script=[{"calls": [("write_file", {"path": "src/tok.py", "content": TOK})]},
                              {"calls": [("finish", {"summary": "done"})]},
                              {"calls": [("blocked", {"reason": "give up"})]}])
        proj = make_project(flow_cfg=worker_cfg(m))
        r = flow(proj, "run", "S01")
        self.assertEqual(3, r.returncode, r.stdout + r.stderr)
        self.assertIn("RUNNER VERIFICATION FAILED", m.last_tool_result(2))

    def test_escalation_role_over_strict_openai_wire(self):
        m = self.mock(script=list(HAPPY))
        proj = make_project(flow_cfg=sup_cfg(m, escalation={"enabled": True}))
        r = flow(proj, "run", "S01", "--role", "escalation")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertTrue(all(fl == "openai" for fl, _ in m.requests))

    def test_autopilot_with_real_worker_loop(self):
        m = self.mock(script=list(HAPPY))
        ap = {"attempt_plan": ["worker"], "auto_split": False, "review": False, "red_check": False}
        proj = make_project(flow_cfg=worker_cfg(m, autopilot=ap))
        r = flow(proj, "autopilot")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("- [x] S01", (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8"))
        self.assertIn("S01: Tokenizer", sh(["git", "log", "--format=%s", "-3"], proj).stdout)


class SupervisorRoles(unittest.TestCase):
    def setUp(self):
        self.mocks = []

    def tearDown(self):
        for m in self.mocks:
            m.close()

    def mock(self, **kw):
        m = MockLLM(**kw)
        self.mocks.append(m)
        return m

    def test_plan_outline_expand_and_repair(self):
        good = PLAN[PLAN.index("## S01"):]
        bad = good.replace("Tests:\n1. tokenize(\"a+b\") == [\"a\", \"+\", \"b\"]\n2. tokenize(\"12 * 3\") == [\"12\", \"*\", \"3\"]\n3. tokenize(\"\") == []\n", "")
        outline = "S01 | code | Tokenizer | `src/tok.py`,`tests/test_tok.py` | -"
        calls = {"sections": 0}

        def handler(body, n, fl):
            system = body["messages"][0]["content"]
            if "produce ONLY the OUTLINE" in system:
                return {"content": outline}
            calls["sections"] += 1
            return {"content": "```\n" + (bad if calls["sections"] == 1 else good) + "\n```"}

        m = self.mock(handler=handler)
        proj = make_project(flow_cfg=sup_cfg(m))
        r = flow(proj, "plan")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(2, calls["sections"], "first section was invalid and must be repaired once")
        self.assertTrue((proj / "AGENT" / "STEPS.draft.md").exists())
        r = flow(proj, "plan-accept")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertFalse((proj / "AGENT" / "STEPS.draft.md").exists())
        self.assertEqual(0, flow(proj, "lint").returncode)

    def test_split_replaces_step_and_keeps_lint_green(self):
        text = section("S01a", "Part A", "tok_a") + "\n" + section("S01b", "Part B", "tok_b")
        m = self.mock(handler=lambda body, n, fl: {"content": text})
        proj = make_project(flow_cfg=sup_cfg(m))
        r = flow(proj, "split", "S01")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        steps = (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8")
        self.assertIn("- [ ] S01a Part A", steps)
        self.assertIn("- [ ] S01b Part B", steps)
        self.assertNotIn("## S01 Tokenizer", steps)
        self.assertEqual(0, flow(proj, "lint").returncode)

    def _review(self, answer):
        m = self.mock(handler=lambda body, n, fl: {"content": answer})
        proj = make_project(flow_cfg=sup_cfg(m, reviewer={"mode": "supervisor", "blocking": True}))
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
        (proj / "tests" / "test_tok.py").write_text(TEST, encoding="utf-8")
        return flow(proj, "review", "S01")

    def test_review_blocks_only_on_verified_must_findings(self):
        r = self._review("FINDINGS\n[MUST] src/tok.py:1 | regex ignores unicode | use \\w")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("REVIEW: MUST src/tok.py:1", r.stdout)
        r = self._review("FINDINGS\n[MUST] src/tok.py:999 | invented line | n/a")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("unverified citation", r.stdout)
        r = self._review("LGTM")
        self.assertEqual(0, r.returncode, r.stdout)

    def test_doctor_probe_checks_tool_calls_and_supervisor(self):
        m = self.mock(script=[{"calls": [("echo", {"text": "hello"})]}, {"content": "PONG"}])
        cfg = worker_cfg(m)
        cfg.update(sup_cfg(m))
        proj = make_project(flow_cfg=cfg)
        r = flow(proj, "doctor", "--probe")
        self.assertIn("OK probe worker: tool call parsed", r.stdout, r.stdout)
        self.assertIn("OK probe supervisor", r.stdout, r.stdout)
        self.assertIn("OK worker model", r.stdout)

    def test_triage_note_uses_supervisor_text(self):
        m = self.mock(handler=lambda body, n, fl: {"content": "NOTE: fix src/tok.py:3 - use re.findall"})
        proj = make_project(flow_cfg=sup_cfg(m))
        from sys import path as _p  # noqa: F401
        import sys
        sys.path.insert(0, str(proj / "AGENT" / "tools"))
        try:
            from flowlib.config import Cfg
            from flowlib import triage
            from flowlib.steps import Steps
            cfg = Cfg(proj)
            step = Steps.load(cfg.steps_file).get("S01")
            note = triage.make_note(cfg, step, "error: cannot find symbol", "compile", diff="diff --git a b")
            self.assertIn("fix src/tok.py:3", note)
            self.assertIn("FIRST compiler error", note)
            self.assertIn("diff --git", json.dumps(m.requests[0][1]))
        finally:
            sys.path.remove(str(proj / "AGENT" / "tools"))
            for k in [k for k in sys.modules if k == "flowlib" or k.startswith("flowlib.")]:
                del sys.modules[k]


if __name__ == "__main__":
    unittest.main()
