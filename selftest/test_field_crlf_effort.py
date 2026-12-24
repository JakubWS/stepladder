"""2.9.2 fixes from the the .NET WPF field project run (Windows worker, Strata engine, Abacus.AI CLI for blockers).

- plan hashes and plan digests do not depend on line endings (a CRLF checkout made the approval and the handoff look stale);
- the OpenAI backend sends `reasoning_effort` and drops it (remembered per engine) only when the engine rejects the field;
- an answer cut at max_tokens is discarded (its tool calls are never run), the history is trimmed harder and the worker is told so;
- Abacus.AI "insufficient credits" is a provider limit (exhausted), not a coder failure.
Run: python -m unittest discover -s selftest -v
"""
import json
import os
import sys
import unittest
from pathlib import Path

from helpers import PLAN, TEMPLATE, flow, make_project
from mock_llm import MockLLM

sys.path.insert(0, str(TEMPLATE / "tools"))
from flowlib import agentcli, llm  # noqa: E402
from flowlib.steps import Steps  # noqa: E402

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"


class LineEndings(unittest.TestCase):
    def test_plan_hash_is_the_same_for_crlf(self):
        self.assertEqual(Steps(PLAN).plan_hash(), Steps(PLAN.replace("\n", "\r\n")).plan_hash())

    def test_plan_digest_is_the_same_for_a_crlf_checkout(self):
        """The approval covers the Accept scripts under AGENT/: their digest must not change with the line endings either."""
        plan = PLAN.replace("Guard: `\"12 * 3\"`", "Guard: `\"12 * 3\"`\nAccept: `sh AGENT/acceptance/s01.sh`")
        proj = make_project(plan=plan)
        from flowlib import config, state
        cfg = config.Cfg(str(proj))
        steps = Steps.load(cfg.steps_file)
        acc = proj / "AGENT" / "acceptance" / "s01.sh"
        acc.parent.mkdir(parents=True, exist_ok=True)
        acc.write_bytes(b"#!/bin/sh\necho ok\nexit 0\n")
        self.assertIn(acc, state.step_assets(cfg, steps.sections["S01"]))
        lf = state.plan_digest(cfg, steps)
        acc.write_bytes(b"#!/bin/sh\r\necho ok\r\nexit 0\r\n")
        self.assertEqual(lf, state.plan_digest(cfg, steps))
        acc.write_bytes(b"#!/bin/sh\necho changed\nexit 0\n")
        self.assertNotEqual(lf, state.plan_digest(cfg, steps), "a real change must still change the digest")


    def test_gui_scenarios_digest_ignores_line_endings(self):
        from flowlib import config, proofspec
        proj = make_project()
        cfg = config.Cfg(str(proj))
        d = proj / "AGENT" / "scenarios"
        d.mkdir(parents=True, exist_ok=True)
        f = d / "s1.json"
        f.write_bytes(b'{\n  "id": "s1"\n}\n')
        self.assertEqual([f], proofspec.files(cfg))
        lf = proofspec.digest(cfg)
        f.write_bytes(b'{\r\n  "id": "s1"\r\n}\r\n')
        self.assertEqual(lf, proofspec.digest(cfg))


class ReasoningEffort(unittest.TestCase):
    def setUp(self):
        llm._NO_EFFORT.clear()
        self.mocks = []

    def tearDown(self):
        for m in self.mocks:
            m.close()
        llm._NO_EFFORT.clear()

    def rc(self, handler):
        m = MockLLM(handler=handler)
        self.mocks.append(m)
        return m, {"backend": "openai", "base_url": m.url, "model": "mock", "api_key_env": "", "reasoning_effort": "medium",
                   "llm_retries": 0}

    def test_effort_is_sent_and_finish_is_returned(self):
        m, rc = self.rc(lambda body, n, fl: {"content": "ok", "finish": "length"})
        out = llm.chat(rc, [{"role": "user", "content": "hi"}])
        self.assertEqual("medium", m.requests[0][1].get("reasoning_effort"))
        self.assertEqual("length", out["finish"])

    def test_a_rejected_field_is_dropped_and_remembered(self):
        m, rc = self.rc(lambda body, n, fl: {"status": 400} if "reasoning_effort" in body else {"content": "ok"})
        self.assertEqual("ok", llm.chat(rc, [{"role": "user", "content": "a"}])["content"])
        self.assertEqual("ok", llm.chat(rc, [{"role": "user", "content": "b"}])["content"])
        sent = ["reasoning_effort" in b for _, b in m.requests]
        self.assertEqual([True, False, False], sent)

    def test_an_unrelated_400_is_raised_and_not_remembered(self):
        m, rc = self.rc(lambda body, n, fl: {"status": 400})
        with self.assertRaises(llm.LLMError):
            llm.chat(rc, [{"role": "user", "content": "a"}])
        self.assertFalse(llm._NO_EFFORT)


class CutAnswers(unittest.TestCase):
    def test_a_cut_answer_is_discarded_and_the_worker_is_told(self):
        script = [{"calls": [("write_file", {"path": "src/tok.py", "content": "def tokenize(s):\n    return ["})], "finish": "length"},
                  {"calls": [("blocked", {"reason": "stop here"})]}]
        m = MockLLM(script=script)
        try:
            proj = make_project(flow_cfg={"worker": {"backend": "openai", "base_url": m.url, "model": "mock", "api_key_env": "",
                                                     "llm_fail_limit": 1}})
            r = flow(proj, "run", "S01")
            self.assertEqual(3, r.returncode, r.stdout + r.stderr)
            self.assertFalse((proj / "src" / "tok.py").exists(), "the tool call of a cut answer must not run")
            self.assertIn("cut off at the output limit", r.stdout)
            last = json.dumps(m.requests[-1][1]["messages"][-1])
            self.assertIn("cut off at the output limit", last)
        finally:
            m.close()


class AbacusCredits(unittest.TestCase):
    def test_insufficient_credits_is_an_exhausted_quota(self):
        self.assertEqual("exhausted", agentcli.provider_limit("Error: insufficient credits for this request"))
        self.assertEqual("exhausted", agentcli.provider_limit("You are out of credits."))
        self.assertEqual("", agentcli.provider_limit("All 6 tests passed; credits page updated"))


class DoctorPinnedModel(unittest.TestCase):
    def lines(self, cmd):
        from flowlib import advisor, config
        proj = make_project(flow_cfg={"escalation": {"enabled": True, "backend": "agent_cli", "cmd": cmd, "models": []}})
        out = []
        advisor.doctor_checks(config.Cfg(str(proj)), lambda lvl, what, msg: out.append((lvl, what, msg)))
        return [o for o in out if o[1] == "agent models"]

    def test_a_model_fixed_in_the_cmd_is_not_reported_as_missing(self):
        got = self.lines(["abacusai", "--model", "CLAUDE_V5_5_SONNET", "--print"])
        self.assertEqual("OK", got[0][0], got)
        self.assertIn("CLAUDE_V5_5_SONNET", got[0][2])

    def test_python_dash_m_is_not_a_model(self):
        self.assertEqual("WARN", self.lines(["python", "-m", "myagent", "--print"])[0][0])

    def test_the_equals_form_is_recognised(self):
        got = self.lines(["agent", "--model=SONNET", "--print"])
        self.assertEqual(("OK", True), (got[0][0], "SONNET" in got[0][2]))

    def test_no_model_at_all_still_warns(self):
        got = self.lines(["abacusai", "--print"])
        self.assertEqual("WARN", got[0][0], got)


if __name__ == "__main__":
    unittest.main()
