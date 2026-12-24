"""Supervisor token economy: brief/digest/resume/manual, review policy, selective triage, token meter and budget,
strict test-case lint, cache-friendly planning, auto-split failure handling. No real model needed.
"""
import json
import os
import sys
import unittest

from fixtures_tok import TEST, TOK
from helpers import FAKE_RUNNER, PLAN, flow, make_project, sh
from mock_llm import MockLLM

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"

AP = {"runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker", "worker", "worker"],
      "auto_split": False, "review": False, "red_check": False}


def sup(m, **extra):
    cfg = {"supervisor": {"backend": "openai", "base_url": m.url, "model": "mock", "api_key_env": ""}}
    cfg.update(extra)
    return cfg


class FlowlibIn:
    """Import the flowlib of a temp project in-process (and clean sys.modules afterwards)."""

    def __init__(self, proj):
        self.path = str(proj / "AGENT" / "tools")

    def __enter__(self):
        sys.path.insert(0, self.path)
        return self

    def __exit__(self, *a):
        sys.path.remove(self.path)
        for k in [k for k in sys.modules if k == "flowlib" or k.startswith("flowlib.")]:
            del sys.modules[k]


class Base(unittest.TestCase):
    def setUp(self):
        self.mocks = []

    def tearDown(self):
        for m in self.mocks:
            m.close()

    def mock(self, **kw):
        m = MockLLM(**kw)
        self.mocks.append(m)
        return m


class BriefAndDigest(Base):
    def test_failed_autopilot_leaves_a_bounded_brief_for_the_supervisor(self):
        proj = make_project()
        r = flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        stop = (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8")
        self.assertIn("## Brief", stop)
        self.assertIn("ACTION:", stop)
        diff = (proj / "tmp" / "flow" / "S01-attempt3.diff").read_text(encoding="utf-8")
        self.assertIn("src/junk.py", diff, "untracked files of the failed attempt must be in the saved diff")
        out = flow(proj, "brief", "S01").stdout
        self.assertLessEqual(len(out), 3600)
        self.assertIn("LAST ATTEMPT TOUCHED: src/junk.py +1 -0 new", out)
        self.assertIn("ATTEMPTS: #1 worker", out)

    def test_digest_is_clean_for_a_small_passing_step_and_flags_risk_otherwise(self):
        proj = make_project()
        self.assertEqual(0, flow(proj, "autopilot", env={"FAKE_MODE": "pass"}).returncode)
        out = flow(proj, "digest", "S01").stdout
        self.assertIn("FILES: src/tok.py", out)
        self.assertIn("tests/test_tok.py", out)
        self.assertIn("DIGEST: CLEAN", out)
        proj2 = make_project(flow_cfg={"autopilot": AP, "reviewer": {"mode": "none", "risk_added_lines": 3}})
        self.assertEqual(0, flow(proj2, "autopilot", env={"FAKE_MODE": "pass"}).returncode)
        out = flow(proj2, "digest", "S01").stdout
        self.assertIn("ATTENTION: large change", out)
        self.assertIn("DIGEST: ATTENTION", out)

    def test_digest_sees_new_files_in_a_dirty_tree(self):
        proj = make_project()
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
        out = flow(proj, "digest", "S01").stdout
        self.assertIn("src/tok.py +", out)
        self.assertIn("working tree", out)

    def test_diff_stats_and_attention_rules(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import brief
            from flowlib.config import Cfg
            from flowlib.steps import Steps
            cfg = Cfg(proj)
            diff = "diff --git a/a.py b/a.py\nnew file mode 100644\n--- /dev/null\n+++ b/a.py\n+x\n+y\ndiff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n-old\n+new\n"
            st = brief.diff_stats(diff)
            self.assertEqual({"add": 2, "del": 0, "new": True}, st["a.py"])
            self.assertEqual({"add": 1, "del": 1, "new": False}, st["b.py"])
            step = Steps.load(cfg.steps_file).get("S01")
            self.assertEqual([], brief.attention(cfg, step, st, []))
            self.assertTrue(any("escalation" in w for w in brief.attention(cfg, step, st, [], role="escalation")))
            self.assertTrue(any("3 attempts" in w for w in brief.attention(cfg, step, st, [], attempt_no=3)))
            self.assertTrue(any("RISK" in w for w in brief.attention(cfg, step, st, ["RISK: x"])))
            self.assertTrue(any("removes" in w for w in brief.attention(cfg, step, {"c.py": {"add": 0, "del": 99, "new": False}}, [])))


class ReviewPolicy(Base):
    def _run(self, reviewer, mode="pass"):
        m = self.mock(handler=lambda body, n, fl: {"content": "LGTM"})
        ap = dict(AP, review=True)
        proj = make_project(flow_cfg=sup(m, autopilot=ap, reviewer=dict({"mode": "supervisor"}, **reviewer)))
        r = flow(proj, "autopilot", env={"FAKE_MODE": mode})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        return m, r

    def test_risk_policy_spends_no_review_tokens_on_a_clean_step(self):
        m, r = self._run({"when": "risk"})
        self.assertEqual(0, len(m.requests))
        self.assertIn("review skipped for S01: no risk signals", r.stdout)

    def test_risk_policy_reviews_when_there_is_a_signal(self):
        m, r = self._run({"when": "risk", "risk_added_lines": 3})
        self.assertGreaterEqual(len(m.requests), 1)
        self.assertIn("large change", r.stdout)

    def test_always_and_never(self):
        m, _ = self._run({"when": "always"})
        self.assertGreaterEqual(len(m.requests), 1)
        m, _ = self._run({"when": "never"})
        self.assertEqual(0, len(m.requests))


class SelectiveTriage(Base):
    def _note(self, mode, cls):
        m = self.mock(handler=lambda body, n, fl: {"content": "NOTE: use re.findall"})
        proj = make_project(flow_cfg=sup(m, autopilot=dict(AP, llm_triage=mode)))
        with FlowlibIn(proj):
            from flowlib import triage
            from flowlib.config import Cfg
            from flowlib.steps import Steps
            cfg = Cfg(proj)
            note = triage.make_note(cfg, Steps.load(cfg.steps_file).get("S01"), "error: boom", cls, diff="diff --git a b")
        return note, len(m.requests)

    def test_auto_skips_model_for_deterministic_classes_only(self):
        note, n = self._note("auto", "weak_tests")
        self.assertEqual(0, n)
        self.assertIn("Never weaken", note)
        note, n = self._note("auto", "compile")
        self.assertEqual(1, n)
        self.assertIn("use re.findall", note)

    def test_always_and_never(self):
        self.assertEqual(1, self._note("always", "weak_tests")[1])
        self.assertEqual(0, self._note("never", "compile")[1])


class TokenMeter(Base):
    def test_exact_and_estimated_usage_budget_and_stats(self):
        m = self.mock(handler=lambda body, n, fl: {"content": "PONG", "usage": (120, 7)} if n == 1 else {"content": "PONG"})
        proj = make_project(flow_cfg=sup(m, supervisor={"backend": "openai", "base_url": m.url, "model": "mock",
                                                        "api_key_env": "", "budget_tokens": 500}))
        with FlowlibIn(proj):
            from flowlib import llm
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            path = proj / "tmp" / "flow" / "llm-usage.jsonl"
            llm.set_usage_log(path)
            try:
                llm.ask(cfg, "supervisor", "sys", "user", purpose="triage")
                llm.ask(cfg, "supervisor", "s" * 4000, "u" * 4000, purpose="review")
                rows = llm.read_usage(path)
                self.assertEqual((120, 7, True, "triage"), (rows[0]["in"], rows[0]["out"], rows[0]["exact"], rows[0]["purpose"]))
                self.assertFalse(rows[1]["exact"])
                self.assertGreaterEqual(rows[1]["in"], 2000)
                with self.assertRaises(llm.LLMError) as ctx:
                    llm.ask(cfg, "supervisor", "sys", "user", purpose="review")
                self.assertIn("budget exhausted", str(ctx.exception))
                self.assertEqual(2, len(m.requests), "no request may be sent once the budget is spent")
            finally:
                llm.set_usage_log(None)

    def test_stats_command_prints_tokens_per_role_and_purpose(self):
        m = self.mock(script=[{"calls": [("echo", {"text": "hello"})], "usage": (50, 5)}, {"content": "PONG", "usage": (30, 2)}])
        cfg = {"worker": {"backend": "ollama", "base_url": m.url, "model": "mock"}}
        cfg.update(sup(m))
        proj = make_project(flow_cfg=cfg)
        flow(proj, "doctor", "--probe")
        out = flow(proj, "stats").stdout
        self.assertIn("LLM TOKENS", out)
        self.assertIn("worker/probe: 1 calls, in=50 out=5", out)
        self.assertIn("supervisor/probe: 1 calls, in=30 out=2", out)
        self.assertIn("SUPERVISOR TOKENS (headless): 32", out)


class ResumeAndManual(Base):
    def test_resume_is_small_and_complete(self):
        proj = make_project()
        out = flow(proj, "resume").stdout
        for key in ("PHASE:", "DO:", "PROGRESS: 0/1 done; next=S01 Tokenizer", "TREE:", "MANUAL:"):
            self.assertIn(key, out)
        self.assertLess(len(out), 1800)

    def test_manual_prints_only_the_needed_sections(self):
        proj = make_project()
        full = (proj / "AGENT" / "SUPERVISOR.md").read_text(encoding="utf-8")
        out = flow(proj, "manual").stdout  # phase REQUIREMENTS (spec files are unfilled templates)
        self.assertIn("Prime directives", out)
        self.assertIn("Ask ONE round", out)
        self.assertNotIn("Blockade procedure", out)
        self.assertLess(len(out), len(full) * 0.5)
        out = flow(proj, "manual", "blockade-procedure").stdout
        self.assertIn("embeds the brief", out)
        self.assertIn("Prime directives", out)
        self.assertIn("Topics:", flow(proj, "manual", "nonsense").stdout)

    def test_status_points_at_the_manual_command(self):
        out = flow(make_project(), "status").stdout
        self.assertIn("MANUAL: python AGENT/tools/flow.py manual", out)


class PlanningEconomy(Base):
    def test_step_expansion_calls_share_an_identical_system_prompt(self):
        good = PLAN[PLAN.index("## S01"):]
        s2 = good.replace("S01", "S02").replace("tok", "tok2").replace("Tokenizer", "Second")
        outline = ("S01 | code | Tokenizer | `src/tok.py`,`tests/test_tok.py` | -\n"
                   "S02 | code | Second | `src/tok2.py`,`tests/test_tok2.py` | S01")

        def handler(body, n, fl):
            system = body["messages"][0]["content"]
            if "produce ONLY the OUTLINE" in system:
                return {"content": outline}
            user = body["messages"][1]["content"]
            return {"content": good if "S01 |" in user.split("Write the section for:")[-1] else s2}

        m = self.mock(handler=handler)
        proj = make_project(flow_cfg=sup(m))
        r = flow(proj, "plan")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        systems = [b["messages"][0]["content"] for _, b in m.requests if "produce ONLY the OUTLINE" not in b["messages"][0]["content"]]
        self.assertEqual(2, len(systems))
        self.assertEqual(systems[0], systems[1], "system prompt must not vary per step (prefix caching)")
        users = [b["messages"][1]["content"] for _, b in m.requests][1:]
        common = os.path.commonprefix(users)
        self.assertIn("FULL OUTLINE", common, "spec, tree and outline must come before the per-step tail")

    def test_auto_split_with_dead_supervisor_halts_cleanly(self):
        m = self.mock()
        url = m.url
        m.close()
        self.mocks.remove(m)
        cfg = {"supervisor": {"backend": "openai", "base_url": url, "model": "mock", "api_key_env": ""},
               "autopilot": dict(AP, auto_split=True)}
        proj = make_project(flow_cfg=cfg)
        r = flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertTrue((proj / "AGENT" / "AUTOPILOT_STOP.md").exists())


class StrictCaseLint(unittest.TestCase):
    def _lint(self, plan, **limits):
        from test_core import make_project as core_project
        from flowlib.config import Cfg
        from flowlib.lint import lint
        from flowlib.steps import Steps
        cfg = Cfg(core_project(flow={"stack": "python", "limits": limits} if limits else None))
        return lint(cfg, Steps(plan))

    def setUp(self):
        from test_core import PLAN as P
        self.plan = P

    def test_case_without_expected_value_is_an_error(self):
        bad = self.plan.replace('2. tokenize("") == []', "2. tokenize handles the empty string")
        errs, _ = self._lint(bad)
        self.assertTrue(any("test case 2 states no expected result" in e for e in errs), errs)

    def test_case_without_concrete_value_is_an_error(self):
        bad = self.plan.replace('2. tokenize("") == []', "2. tokenize returns something sensible")
        errs, _ = self._lint(bad)
        self.assertTrue(any("test case 2 has no concrete value" in e for e in errs), errs)

    def test_raises_needs_no_literal(self):
        ok = self.plan.replace('2. tokenize("") == []', "2. tokenize raises ValueError on None")
        errs, _ = self._lint(ok)
        self.assertEqual([], [e for e in errs if "test case" in e])

    def test_vague_wording_warns_and_strict_can_be_relaxed(self):
        vague = self.plan.replace('2. tokenize("") == []', '2. tokenize("") == [] and works correctly')
        errs, warns = self._lint(vague)
        self.assertTrue(any("vague wording" in w for w in warns), warns)
        bad = self.plan.replace('2. tokenize("") == []', "2. tokenize handles the empty string")
        errs, warns = self._lint(bad, strict_cases=False)
        self.assertEqual([], [e for e in errs if "test case" in e])
        self.assertTrue(any("test case 2" in w for w in warns))

    def test_filter_must_name_a_file_of_the_step_and_placeholders_fail(self):
        bad = self.plan.replace("--filter tests/test_tokenizer.py", "--filter tests/test_tokenzer.py")
        errs, _ = self._lint(bad)
        self.assertTrue(any("is not among Files" in e for e in errs), errs)
        errs, _ = self._lint(self.plan.replace("tokenize arithmetic strings.", "tokenize <<what exactly>>."))
        self.assertTrue(any("placeholder" in e for e in errs), errs)

    def test_duplicate_cases_warn(self):
        dup = self.plan.replace('3. tokenize("12 * 3") == ["12", "*", "3"]', '3. tokenize("a+b") == ["a", "+", "b"]')
        _, warns = self._lint(dup)
        self.assertTrue(any("duplicates" in w for w in warns), warns)


if __name__ == "__main__":
    unittest.main()
