"""One card, two local models: the supervisor on a local model, swapped with the coder by the orchestrator (gpu.py), cumulative per-step hints,
escalation to an external agent CLI (agentcli.py), push policy, the stricter review (UNCLEAR) and `flow bench`.
(The preset that switches all this on - tools/presets/one-card.json - is tested in test_presets.py.)

Everything runs against MockOllama (a STATEFUL Ollama stand-in: it knows which models are resident and logs every load / unload / eviction) and
fake workers / agents. The real Ollama (load times, GPU share, `think`), the real Gemini CLI and a real model's review quality are NOT covered:
see todo.md section B4.
"""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "tools"))

from helpers import FAKE_RUNNER, flow, make_project, sh  # noqa: E402
from mock_ollama import MockOllama  # noqa: E402

FAKE_SEQ = HERE / "fake_runner_seq.py"
FAKE_AGENT = HERE / "fake_agent.py"


def make_cfg(urls, **over):
    """A Cfg over a throw-away root. urls = (worker_url, supervisor_url)."""
    from flowlib.config import Cfg
    root = Path(tempfile.mkdtemp(prefix="onecard_"))
    (root / "AGENT").mkdir()
    data = {"worker": {"backend": "ollama", "base_url": urls[0], "model": "coder", "num_ctx": 32768},
            "supervisor": {"backend": "ollama", "base_url": urls[1], "model": "judge", "num_ctx": 16384, "keep_alive": "10m"},
            "gpu": {"swap": "on"}}
    for k, v in over.items():
        data[k] = {**data.get(k, {}), **v} if isinstance(v, dict) else v
    (root / "AGENT" / "flow.json").write_text(json.dumps(data), encoding="utf-8")
    return Cfg(root)


def one_card_cfg(extra_autopilot=None, **flow_over):
    """flow.json for an autopilot project whose worker and supervisor are two models of the SAME mock server."""
    base = {"worker": {"backend": "ollama", "model": "coder", "num_ctx": 32768},
            "supervisor": {"backend": "ollama", "model": "judge", "num_ctx": 16384, "keep_alive": "10m", "request_timeout_sec": 60},
            "gpu": {"swap": "on"},
            "reviewer": {"mode": "supervisor", "when": "always", "blocking": True},
            "checkpoints": {"every": 0}}
    base.update(flow_over)
    return base


class Residency(unittest.TestCase):
    def setUp(self):
        self.m = MockOllama(models=("coder", "judge", "other"), loaded=("coder",))
        self.addCleanup(self.m.close)
        from flowlib import gpu
        self.gpu = gpu
        self.cfg = make_cfg((self.m.url, self.m.url))

    def test_ensure_puts_the_role_model_alone_on_the_card_and_is_a_no_op_when_already_there(self):
        r = self.gpu.ensure(self.cfg, "supervisor")
        self.assertTrue(r["swapped"], r)
        self.assertEqual(["judge"], list(self.m.loaded))
        self.assertEqual([("unload", "coder"), ("load", "judge")], self.m.kinds())
        self.assertIn("num_ctx=16384 keep_alive=10m", self.m.log[1][2])  # pre-loaded with exactly the options the requests use
        n = len(self.m.log)
        self.assertFalse(self.gpu.ensure(self.cfg, "supervisor")["swapped"])
        self.assertEqual(n, len(self.m.log), "a second ensure must not touch the server")
        self.gpu.ensure(self.cfg, "worker")
        self.assertEqual(["coder"], list(self.m.loaded))

    def test_a_model_resident_with_another_context_is_reloaded_not_trusted(self):
        self.m.loaded["judge"] = 4096
        self.m.loaded.pop("coder")
        self.assertTrue(self.gpu.ensure(self.cfg, "supervisor")["swapped"])
        self.assertEqual({"judge": 16384}, self.m.loaded)
        self.assertEqual([("unload", "judge"), ("load", "judge")], self.m.kinds())

    def test_models_that_are_not_ours_are_left_alone(self):
        m = MockOllama(models=("coder", "judge", "other"), loaded=("other", "coder"), max_loaded=3)
        self.addCleanup(m.close)
        self.gpu.ensure(make_cfg((m.url, m.url)), "supervisor")
        self.assertEqual({"other", "judge"}, set(m.loaded))
        self.assertNotIn(("unload", "other"), m.kinds())

    def test_it_is_off_unless_configured_and_only_for_two_models_competing_for_one_card(self):
        off = make_cfg((self.m.url, self.m.url), gpu={"swap": "off"})
        self.assertFalse(self.gpu.managed(off))
        self.assertFalse(self.gpu.ensure(off, "supervisor")["swapped"])
        self.assertEqual([], self.m.log)
        other = MockOllama(models=("judge",))
        self.addCleanup(other.close)
        self.assertFalse(self.gpu.managed(make_cfg((self.m.url, other.url))), "two servers: nothing to swap")
        self.assertFalse(self.gpu.managed(make_cfg((self.m.url, self.m.url), supervisor={"num_gpu": 0})), "a CPU-pinned model does not use the card")
        self.assertTrue(self.gpu.managed(self.cfg))
        openai = make_cfg((self.m.url, self.m.url), supervisor={"backend": "openai"})
        self.assertFalse(self.gpu.managed(openai))

    def test_prefetch_loads_in_the_background_and_ensure_joins_it(self):
        m = MockOllama(models=("coder", "judge"), loaded=("coder",), load_delay=0.6)
        self.addCleanup(m.close)
        cfg = make_cfg((m.url, m.url))
        t0 = time.time()
        self.assertTrue(self.gpu.prefetch(cfg, "supervisor"))
        self.assertLess(time.time() - t0, 0.4, "prefetch must not block the caller")
        r = self.gpu.ensure(cfg, "supervisor")  # joins the running prefetch, finds the model resident
        self.assertGreaterEqual(time.time() - t0, 0.5)
        self.assertFalse(r["swapped"], "the prefetch already did the swap")
        self.assertEqual(1, len([k for k, _ in m.kinds("load")]))
        self.assertEqual({"judge": 16384}, m.loaded)

    def test_a_failing_swap_never_raises_and_is_logged(self):
        cfg = make_cfg(("http://127.0.0.1:9", "http://127.0.0.1:9"))
        r = self.gpu.ensure(cfg, "supervisor")
        self.assertFalse(r["swapped"], r)
        self.assertIn("cannot reach", r["error"])
        self.assertTrue(self.gpu.prefetch(cfg, "worker"))  # the background variant swallows the error too
        self.gpu.join()
        st = self.gpu.stats(cfg)
        self.assertEqual((0, 2), (st["count"], st["errors"]), st)

    def test_ask_makes_the_model_resident_before_the_request(self):
        from flowlib import llm
        out = llm.ask(self.cfg, "supervisor", "system", "user", purpose="test")
        self.assertEqual("LGTM", out)
        self.assertEqual([("unload", "coder"), ("load", "judge"), ("chat", "judge")], self.m.kinds())
        self.assertNotIn("implicit-load", [k for k, _ in self.m.kinds()])

    def test_swaps_are_recorded_and_measured(self):
        self.gpu.ensure(self.cfg, "supervisor")
        self.gpu.ensure(self.cfg, "worker")
        st = self.gpu.stats(self.cfg)
        self.assertEqual(2, st["count"])
        res = self.gpu.measure(self.cfg)
        self.assertEqual(["supervisor", "worker"], [r["role"] for r in res])
        self.assertEqual([60, 60], [r["gpu_pct"] for r in res])
        self.assertEqual([16384, 32768], [r["ctx"] for r in res])

    def test_think_and_num_gpu_are_passed_through(self):
        from flowlib import llm
        seen = []
        m = MockOllama(models=("judge",), chat=lambda body, n: seen.append(body) or "ok")
        self.addCleanup(m.close)
        cfg = make_cfg((m.url, m.url), supervisor={"think": "low", "num_gpu": 0}, gpu={"swap": "off"})
        llm.ask(cfg, "supervisor", "s", "u")
        self.assertEqual("low", seen[0]["think"])
        self.assertEqual(0, seen[0]["options"]["num_gpu"])


class Hints(unittest.TestCase):
    def test_the_hint_keeps_the_newest_note_in_full_and_earlier_ones_as_a_line_each_within_a_bound(self):
        from flowlib import triage
        notes = ["first failure " * 40, "second failure " * 40, "THE NEWEST NOTE with file:line detail"]
        text = triage.combine_notes(notes)
        self.assertIn("ATTEMPT 3 FAILED", text)
        self.assertIn("THE NEWEST NOTE with file:line detail", text)
        self.assertIn("- attempt 1: first failure", text)
        self.assertIn("- attempt 2: second failure", text)
        self.assertLessEqual(len(text), 2100 + 20)
        self.assertEqual("", triage.combine_notes([]))
        self.assertNotIn("EARLIER", triage.combine_notes(["only one"]))

    def test_clip_with_a_zero_tail_shortens_instead_of_returning_the_whole_text(self):
        from flowlib import util
        text = "x" * 5000
        self.assertLessEqual(len(util.clip(text, 100, 0)), 120)
        self.assertEqual("short", util.clip("short", 100, 0))
        self.assertEqual(text[:10] + "\n...[cut]...\n" + text[-5:], util.clip(text, 10, 5))


class OneCardAutopilot(unittest.TestCase):
    """The real autopilot, a fake worker and a stateful mock server: the exact order in which models are put on the card."""

    def project(self, plan_roles, mock, extra_autopilot=None, runner=FAKE_SEQ, **over):
        flow_cfg = one_card_cfg(**over)
        for role in ("worker", "supervisor"):
            flow_cfg[role]["base_url"] = mock.url
        flow_cfg["autopilot"] = dict({"runner_cmd": [sys.executable, str(runner)], "attempt_plan": plan_roles, "auto_split": False,
                                      "review": True, "red_check": False}, **(extra_autopilot or {}))
        return make_project(flow_cfg=flow_cfg)

    def test_every_swap_is_explicit_and_hidden_behind_cpu_work(self):
        m = MockOllama(chat=lambda body, n: "LGTM", loaded=())
        self.addCleanup(m.close)
        proj = self.project(["worker"], m)
        r = flow(proj, "autopilot", env={"FAKE_PASS_ON": "1"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        kinds = m.kinds()
        self.assertEqual(("load", "coder"), kinds[0], kinds)  # the coder is pre-loaded while the baseline check runs
        self.assertIn(("unload", "coder"), kinds)
        self.assertLess(kinds.index(("load", "coder")), kinds.index(("load", "judge")), kinds)
        self.assertLess(kinds.index(("load", "judge")), kinds.index(("chat", "judge")), "the reviewer is resident BEFORE its first request")
        self.assertNotIn("implicit-load", [k for k, _ in kinds], "Ollama must never have to swap inside a request")
        self.assertNotIn("evict", [k for k, _ in kinds], "the orchestrator unloads, the server never has to evict")
        self.assertIn("GPU: supervisor model judge resident", r.stdout)

    def test_each_load_is_started_before_the_cpu_phase_it_hides_behind(self):
        """The point of prefetch: the coder loads while the baseline check runs, the reviewer while the gates run. Timing is flaky to assert, so
        assert the structure: the call that STARTS a load precedes the CPU-bound phase, the blocking ensure follows it."""
        import os
        from unittest import mock
        from flowlib import gates, gpu, review
        from flowlib.autopilot import Autopilot
        from flowlib.config import Cfg
        m = MockOllama(chat=lambda body, n: "LGTM", loaded=())
        self.addCleanup(m.close)
        proj = self.project(["worker"], m)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(proj)  # the autopilot runs its subprocesses in the working directory, like `flow autopilot` started from the project root
        seen = []

        def spy(mod, name, label):
            real = getattr(mod, name)

            def wrapper(*a, **k):
                seen.append(label(a) if callable(label) else label)
                return real(*a, **k)
            return mock.patch.object(mod, name, wrapper)
        with spy(gpu, "prefetch", lambda a: f"prefetch:{a[1]}"), spy(gpu, "ensure", lambda a: f"ensure:{a[1]}"), \
                spy(gates, "check_with_retry", "baseline"), spy(gates, "verify_step", "gates"), spy(review, "review_step", "review"), \
                mock.patch.dict(os.environ, {"FAKE_PASS_ON": "1", "FLOW_ROOT": str(proj)}):  # in-process: the template tools must target this project
            code = Autopilot(Cfg(proj), once=True).run()
            gpu.join()
        self.assertEqual(0, code, seen)
        wanted = ("prefetch:worker", "baseline", "ensure:worker", "prefetch:supervisor", "gates", "review", "ensure:supervisor")
        self.assertTrue(all(w in seen for w in wanted), seen)
        order = [seen.index(w) for w in wanted]
        self.assertEqual(sorted(order), order, seen)

    def test_a_failed_attempt_gets_a_cumulative_hint_and_the_coder_returns_to_the_card(self):
        m = MockOllama(chat=lambda body, n: "NOTE: tokenize must return a list of strings" if "NOTE:" in json.dumps(body["messages"])[-40:] else "LGTM")
        self.addCleanup(m.close)
        proj = self.project(["worker", "worker", "worker", "worker"], m)
        r = flow(proj, "autopilot", env={"FAKE_PASS_ON": "4"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        hint = (proj / "tmp" / "flow" / "S01-hint.md").read_text(encoding="utf-8")
        self.assertIn("ATTEMPT 3 FAILED", hint)
        self.assertIn("EARLIER FAILED ATTEMPTS", hint)
        self.assertIn("- attempt 1:", hint)
        self.assertIn("- attempt 2:", hint)
        seen = lambda n: (proj / "tmp" / "flow" / f"S01-note-seen-{n}.txt").read_text(encoding="utf-8")  # noqa: E731
        self.assertNotIn("ATTEMPT", seen(1))
        self.assertIn("ATTEMPT 1 FAILED", seen(2))
        self.assertIn("ATTEMPT 3 FAILED", seen(4))
        self.assertIn("- attempt 2:", seen(4), "the last attempt is told about ALL earlier failures")
        order = [k for k in m.kinds("load")]
        self.assertGreaterEqual(order.count(("load", "coder")), 3, order)  # back to the coder after every supervisor window
        self.assertNotIn("implicit-load", [k for k, _ in m.kinds()])

    def test_the_cloud_agent_attempt_needs_no_card_and_the_reviewer_loads_meanwhile(self):
        m = MockOllama(chat=lambda body, n: "LGTM")
        self.addCleanup(m.close)
        flow_cfg = one_card_cfg()
        for role in ("worker", "supervisor"):
            flow_cfg[role]["base_url"] = m.url
        flow_cfg["escalation"] = {"enabled": True, "backend": "agent_cli", "timeout_sec": 60, "cmd": [sys.executable, str(FAKE_AGENT), "{prompt}"]}
        flow_cfg["autopilot"] = {"attempt_plan": ["escalation"], "auto_split": False, "review": True, "red_check": False}
        proj = make_project(flow_cfg=flow_cfg)  # no runner_cmd: the autopilot starts the real `flow run --role escalation`
        r = flow(proj, "autopilot")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("agent CLI:", (proj / "tmp" / "flow" / "worker.log").read_text(encoding="utf-8"))
        kinds = m.kinds()
        self.assertIn(("load", "judge"), kinds)
        self.assertLess(kinds.index(("load", "judge")), kinds.index(("chat", "judge")), "the reviewer is resident before its first request")
        self.assertNotIn(("chat", "coder"), kinds, "the coder model is never asked anything in an agent attempt")
        self.assertNotIn("implicit-load", [k for k, _ in kinds])

    def test_two_servers_means_no_swapping_at_all(self):
        a, b = MockOllama(models=("coder",)), MockOllama(models=("judge",), chat=lambda body, n: "LGTM")
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        proj = self.project(["worker"], a)
        cfg = json.loads((proj / "AGENT" / "flow.json").read_text(encoding="utf-8"))
        cfg["supervisor"]["base_url"] = b.url
        (proj / "AGENT" / "flow.json").write_text(json.dumps(cfg), encoding="utf-8")
        sh(["git", "commit", "-qam", "cfg"], proj)
        r = flow(proj, "autopilot", env={"FAKE_PASS_ON": "1"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual([], a.kinds("load", "unload"))
        self.assertEqual([], b.kinds("load", "unload"))
        self.assertTrue(b.kinds("chat"))


class AgentEscalation(unittest.TestCase):
    def project(self, mode_env=None, plan=("escalation",), cmd=None, **extra):
        m = MockOllama(models=("coder",))
        self.addCleanup(m.close)
        flow_cfg = {"worker": {"backend": "ollama", "base_url": m.url, "model": "coder"},
                    "escalation": {"enabled": True, "backend": "agent_cli", "timeout_sec": 60,
                                   "cmd": cmd or [sys.executable, str(FAKE_AGENT), "{prompt}"]},
                    "autopilot": {"attempt_plan": list(plan), "auto_split": False, "review": False, "red_check": False},
                    "reviewer": {"mode": "none"}, "checkpoints": {"every": 0}}
        flow_cfg.update(extra)
        return make_project(flow_cfg=flow_cfg)

    def test_the_agent_edits_the_tree_and_the_autopilot_gates_commit_it(self):
        proj = self.project()
        r = flow(proj, "autopilot")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("PASS: S01", r.stdout)
        self.assertIn("S01: Tokenizer", sh(["git", "log", "--format=%s", "-2"], proj).stdout)
        seen = (proj / "tmp" / "flow" / "agent-seen.txt").read_text(encoding="utf-8")
        self.assertIn("tmp/flow/S01-escalation-task.md", seen)
        self.assertIn("## Hard rules", seen)
        self.assertIn("Change ONLY the files listed under `Files`", seen)
        self.assertIn("tokenize(\"a+b\")", seen)  # the step itself is in the task file

    def test_the_task_file_carries_the_earlier_attempts_hint_and_evidence(self):
        proj = self.project(plan=("worker", "escalation"))
        cfg = json.loads((proj / "AGENT" / "flow.json").read_text(encoding="utf-8"))
        cfg["autopilot"]["runner_cmd"] = [sys.executable, str(FAKE_SEQ)]
        (proj / "AGENT" / "flow.json").write_text(json.dumps(cfg), encoding="utf-8")
        sh(["git", "commit", "-qam", "cfg"], proj)
        # the custom runner replaces `flow run`, so the agent is not reached here: build the task file from the evidence the autopilot leaves
        r = flow(proj, "autopilot", env={"FAKE_PASS_ON": "9"})
        self.assertEqual(1, r.returncode, r.stdout)
        from flowlib import agentcli
        from flowlib.config import Cfg
        from flowlib.steps import Steps
        c = Cfg(proj)
        text = agentcli.task_text(c, Steps.load(c.steps_file).get("S01"), "ATTEMPT 1 FAILED (newest)\nfix the tokenizer")
        self.assertIn("fix the tokenizer", text)
        self.assertIn("tmp/flow/S01-attempt1.report.txt", text)
        self.assertIn("tmp/flow/S01-attempt1-work/files/", text)  # the COMPLETE files of the rolled-back attempt, not the clipped .diff
        self.assertNotIn("tmp/flow/S01-attempt1.diff", text)
        import shutil
        shutil.rmtree(proj / "tmp" / "flow" / "S01-attempt1-work")  # an older run without the saved work: the clipped diff is still pointed at
        self.assertIn("tmp/flow/S01-attempt1.diff", agentcli.task_text(c, Steps.load(c.steps_file).get("S01"), ""))

    def test_an_agent_that_commits_anyway_is_un_committed_and_judged_like_any_worker(self):
        proj = self.project()
        base = sh(["git", "rev-parse", "HEAD"], proj).stdout.strip()
        r = flow(proj, "run", "S01", "--role", "escalation", env={"FAKE_AGENT": "commit"})
        self.assertIn("RUNNER: PASS", r.stdout, r.stdout + r.stderr)
        self.assertIn("un-committed", r.stdout)
        self.assertEqual(base, sh(["git", "rev-parse", "HEAD"], proj).stdout.strip())
        self.assertIn("src/tok.py", sh(["git", "status", "--porcelain"], proj).stdout)

    def test_a_failing_or_idle_agent_is_a_failed_attempt_not_a_success(self):
        proj = self.project()
        r = flow(proj, "run", "S01", "--role", "escalation", env={"FAKE_AGENT": "fail"})
        self.assertEqual(1, r.returncode)
        self.assertIn("RUNNER: FAIL", r.stdout)
        self.assertIn("exited with 3", r.stdout)
        r = flow(proj, "autopilot", env={"FAKE_AGENT": "nothing"})  # exit 0 but no work: the GATES say no
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("FAIL: S01 attempt 1 [escalation]", r.stdout)
        self.assertFalse((proj / "src" / "tok.py").exists())

    def test_a_missing_agent_binary_falls_back_to_the_local_worker_instead_of_burning_the_attempt(self):
        proj = self.project(plan=("worker", "escalation"), cmd=["no-such-agent-cli-xyz", "{prompt}"])
        cfg = json.loads((proj / "AGENT" / "flow.json").read_text(encoding="utf-8"))
        cfg["autopilot"]["runner_cmd"] = [sys.executable, str(FAKE_SEQ)]
        (proj / "AGENT" / "flow.json").write_text(json.dumps(cfg), encoding="utf-8")
        sh(["git", "commit", "-qam", "cfg"], proj)
        r = flow(proj, "autopilot", env={"FAKE_PASS_ON": "2"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("WARN: attempt 2 is planned as 'escalation' but the agent CLI 'no-such-agent-cli-xyz' is not in PATH: it runs with the local worker instead", r.stdout)
        self.assertIn("role=worker", (proj / "tmp" / "flow" / "S01-note-seen-2.txt").read_text(encoding="utf-8"))

    def test_doctor_checks_the_agent_binary_and_warns_about_a_command_running_mode(self):
        ok = flow(self.project(), "doctor").stdout
        self.assertIn("OK escalation CLI:", ok)
        bad = flow(self.project(cmd=["no-such-agent-cli-xyz", "-p", "{prompt}"]), "doctor").stdout
        self.assertIn("FAIL escalation CLI:", bad)
        risky = flow(self.project(cmd=[sys.executable, "--yolo", "{prompt}"]), "doctor").stdout
        self.assertIn("WARN escalation CLI: its approval mode lets the cloud agent run ANY command", risky)


class Push(unittest.TestCase):
    def project(self, policy, remote=True, checkpoints=0):
        proj = make_project(flow_cfg={"autopilot": {"runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker"], "auto_split": False,
                                                    "review": False, "red_check": False, "push": policy},
                                      "checkpoints": {"every": checkpoints}})
        self.remote = Path(tempfile.mkdtemp(prefix="remote_")) / "r.git"
        sh(["git", "init", "-q", "--bare", str(self.remote)], proj)
        if remote:
            sh(["git", "remote", "add", "origin", str(self.remote)], proj)
        return proj

    def remote_log(self):
        r = sh(["git", "--git-dir", str(self.remote), "log", "--all", "--format=%s"], self.remote.parent)
        return r.stdout.splitlines() if r.returncode == 0 else []

    def test_step_policy_pushes_after_the_commit_and_never_forces(self):
        proj = self.project("step")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("PUSH: ok origin", r.stdout)
        self.assertIn("S01: Tokenizer", self.remote_log())

    def test_never_is_the_default_and_pushes_nothing(self):
        proj = self.project("never")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertNotIn("PUSH:", r.stdout)
        self.assertEqual([], self.remote_log())

    def test_done_policy_pushes_once_at_the_end(self):
        proj = self.project("done")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(1, r.stdout.count("PUSH: ok"), r.stdout)
        self.assertIn("S01: Tokenizer", self.remote_log())

    def test_a_failing_push_is_a_warning_and_the_run_still_finishes(self):
        proj = self.project("step")
        sh(["git", "remote", "set-url", "origin", str(self.remote.parent / "does-not-exist.git")], proj)
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("PUSH: WARN failed", r.stdout)
        self.assertIn("AUTOPILOT: DONE", r.stdout)

    def test_no_remote_is_one_warning_not_a_stop(self):
        proj = self.project("step", remote=False)
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(1, r.stdout.count("PUSH: WARN autopilot.push is set but the repository has no remote"))

    def test_credentials_in_a_remote_url_never_reach_the_log(self):
        from flowlib import gitx
        self.assertEqual("fatal: https://***@example.com/x.git", gitx.redact("fatal: https://user:s3cret@example.com/x.git"))
        self.assertEqual("ssh://***@host/x", gitx.redact("ssh://git:tok@host/x"))


class ReviewAndBench(unittest.TestCase):
    CASE = ("STEP SPEC", "src/a.py", "def f():\n    return 1\n")

    def cfg_with(self, chat):
        m = MockOllama(models=("judge",), chat=chat)
        self.addCleanup(m.close)
        return m, make_cfg((m.url, m.url), reviewer={"mode": "supervisor"}, gpu={"swap": "off"})

    def test_an_unusable_answer_is_retried_once_and_then_reported_as_unclear_never_as_lgtm(self):
        from flowlib import review
        prompts = []
        m, cfg = self.cfg_with(lambda body, n: prompts.append(body["messages"][-1]["content"]) or "")
        verdict, must, advice, _ = review.review_text(cfg, *self.CASE)
        self.assertEqual(("UNCLEAR", [], []), (verdict, must, advice))
        self.assertEqual(2, m.chats)
        self.assertNotIn("not in the required format", prompts[0])
        self.assertIn("not in the required format", prompts[1], "the second try tells the model what was wrong")
        m2, cfg2 = self.cfg_with(lambda body, n: "rambling" if n == 1 else "[MUST] src/a.py:2 | returns 1 for every input | compute it")
        verdict, must, _, _ = review.review_text(cfg2, *self.CASE)
        self.assertEqual(("FINDINGS", [2]), (verdict, [n for n, _ in must]))
        self.assertEqual(2, m2.chats)

    def test_an_unclear_review_does_not_block_a_step_but_is_visible_in_the_review_lines(self):
        from flowlib import review
        from flowlib.steps import Steps
        proj = make_project(flow_cfg={"reviewer": {"mode": "supervisor"}})
        m = MockOllama(models=("judge",), chat=lambda body, n: "")
        self.addCleanup(m.close)
        cfg_path = proj / "AGENT" / "flow.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["supervisor"] = {"backend": "ollama", "base_url": m.url, "model": "judge"}
        cfg["gpu"] = {"swap": "off"}
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        (proj / "src" / "tok.py").write_text("def tokenize(s):\n    return []\n", encoding="utf-8")
        from flowlib.config import Cfg
        c = Cfg(proj)
        blocking, lines = review.review_step(c, Steps.load(c.steps_file).get("S01"))
        self.assertEqual([], blocking)
        self.assertIn("REVIEW: UNCLEAR src/tok.py must=0 advice=0", lines)

    def test_lgtm_needs_no_retry(self):
        from flowlib import review
        m, cfg = self.cfg_with(lambda body, n: "LGTM")
        self.assertEqual("LGTM", review.review_text(cfg, *self.CASE)[0])
        self.assertEqual(1, m.chats)

    def test_the_prompt_demands_a_concrete_failing_input_for_a_must(self):
        from flowlib import review
        self.assertIn("A [MUST] needs a concrete input or condition", review.SYSTEM)

    def test_bench_counts_caught_defects_false_alarms_and_unclear_answers(self):
        from flowlib import bench

        def judge(body, n):
            text = json.dumps(body["messages"])
            cid = text.split("=== FILE src/")[1][:2].upper()
            case = next(c for c in bench.CASES if c["id"] == cid)
            if cid in ("B1", "B2"):  # caught: a MUST on the defective line
                return f"FINDINGS\n[MUST] src/{cid.lower()}.py:{bench.line_of(case['code'], case['bug'])} | wrong | fix"
            if cid == "B3":  # flagged, but on the wrong (valid) line: the defect is on line 5
                return f"FINDINGS\n[MUST] src/{cid.lower()}.py:1 | wrong | fix"
            if cid == "C1":  # a false alarm on correct code
                return f"FINDINGS\n[MUST] src/c1.py:1 | looks wrong | fix"
            if cid == "C2":
                return ""  # unusable, twice
            return "LGTM"
        m, cfg = self.cfg_with(judge)
        lines = []
        res = bench.bench_model(cfg, say=lines.append)
        self.assertEqual((2, 8), (res["caught"], res["bugs"]))
        self.assertEqual((1, 4), (res["false_alarms"], res["clean"]))
        self.assertEqual(1, res["unclear"])
        self.assertTrue(any("B3" in l and "MISSED (flagged elsewhere)" in l for l in lines), lines)
        self.assertTrue(lines[-1].startswith("BENCH: model=judge caught=2/8 false_alarms=1/4 unclear=1"), lines[-1])

    def test_flow_bench_compares_models_on_one_card_and_times_the_swap(self):
        m = MockOllama(models=("judge", "judge2"), chat=lambda body, n: "LGTM", loaded=("judge",))
        self.addCleanup(m.close)
        proj = make_project(flow_cfg={"worker": {"backend": "ollama", "base_url": m.url, "model": "judge"},
                                      "supervisor": {"backend": "ollama", "base_url": m.url, "model": "judge", "num_ctx": 32768},
                                      "gpu": {"swap": "on"}, "reviewer": {"mode": "supervisor"}})
        r = flow(proj, "bench", "--model", "judge", "--model", "judge2")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(2, r.stdout.count("BENCH: model="))
        self.assertIn("COMPARE", r.stdout)
        self.assertIn(("load", "judge2"), m.kinds("load"))


if __name__ == "__main__":
    unittest.main()
