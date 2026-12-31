"""Observation, reporting, plan changes, sandbox, version stamps and the builder checklist (flow ready)."""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import PLAN, TEMPLATE, flow, make_project, sh
from mock_llm import MockLLM
from test_supervision import FlowlibIn, multi_plan, multi_project

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"


def commit(proj, msg="update"):
    sh(["git", "add", "-A"], proj)
    r = sh(["git", "commit", "-q", "-m", msg], proj)
    assert r.returncode == 0, r.stdout + r.stderr


def step_section(i, goal="add one to the input number.", depends=""):
    low = f"s{i:02d}"
    return f"""## S{i:02d} Step {i}
Kind: code
Goal: {goal}
""" + (f"Depends: {depends}\n" if depends else "") + f"""Files: `src/mod_{low}.py` (new), `tests/test_mod_{low}.py` (new)
Tests:
1. f(1) == 2
2. f(5) == 6
3. f(100) == 101
Success: PASS, tests >= 3
Command: `flow check --filter tests/test_mod_{low}.py`
Guard: `101`
"""


class Watch(unittest.TestCase):
    def test_idle_and_running_snapshots(self):
        proj = make_project()
        out = flow(proj, "watch", "--once").stdout
        self.assertIn("RUN: NONE", out)
        tmp = proj / "tmp" / "flow"
        tmp.mkdir(parents=True, exist_ok=True)
        # a live process whose command line says flow.py stands in for the autopilot
        fake = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)  # flow.py autopilot"])
        self.addCleanup(lambda: (fake.kill(), fake.wait()))
        (tmp / "autopilot.lock").write_text(json.dumps({"pid": fake.pid, "run_id": "r1"}), encoding="utf-8")
        (tmp / "run-state.json").write_text(json.dumps({"run_id": "r1", "state": "running", "pid": fake.pid, "step": "S01", "attempt": 2,
                                                         "phase": "worker(worker)", "t": "12:00"}), encoding="utf-8")
        (tmp / "S01-transcript.jsonl").write_text(
            json.dumps({"turn": 4, "say": "", "calls": [{"name": "write_file", "args": {"path": "src/tok.py"}}]}) + "\n", encoding="utf-8")
        rows = [{"role": "worker", "in": 16384, "out": 100, "ms": 2000, "exact": True, "purpose": "run"}]
        (tmp / "llm-usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        (tmp / "autopilot.log").write_text("2026-01-01 12:00:00 START\n2026-01-01 12:00:01 S01 attempt 2\n", encoding="utf-8")
        out = flow(proj, "watch", "--once").stdout
        self.assertIn(f"RUN: RUNNING step=S01 attempt=2 phase=worker(worker) pid={fake.pid}", out)
        self.assertIn("turn 4 last call write_file", out)
        self.assertIn("16384 tokens (50% of ctx)", out)
        self.assertIn("~50 tok/s", out)
        self.assertIn("LOG: 2026-01-01 12:00:01 S01 attempt 2", out)

    def test_stopped_run_shows_the_reason(self):
        proj = make_project()
        flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        out = flow(proj, "watch", "--once").stdout
        self.assertIn("RUN: STOPPED", out)
        self.assertIn("STOPPED:", out)


class Report(unittest.TestCase):
    def _project(self, **kw):
        proj = make_project(plan=PLAN.replace("Kind: code\n", "Kind: code\nCovers: D1\n"), flow_cfg=kw or None)
        (proj / "AGENT" / "spec" / "00-assumptions.md").write_text(
            "# Assumptions\n\nA tokenizer.\n\n## Definition of done\n- D1: arithmetic strings are tokenized\n- D2 (human): the output looks right to the user\n",
            encoding="utf-8")
        commit(proj, "spec")
        return proj

    def test_polish_report_has_evidence_coverage_and_unverified_items(self):
        proj = self._project()
        self.assertEqual(0, flow(proj, "autopilot", env={"FAKE_MODE": "pass"}).returncode)
        out = flow(proj, "report").stdout
        self.assertIn("RAPORT: T", out)
        self.assertIn("Postęp: 1/1 kroków", out)
        self.assertIn("S01 Tokenizer: RESULT: PASS", out)
        self.assertIn("D1: S01✓", out)
        self.assertIn("D2: wymaga akceptacji człowieka", out)
        self.assertIn("Niezweryfikowane / ryzyka", out)
        self.assertIn("Drzewo robocze: czyste", out)

    def test_english_report_and_write_option_and_uncovered_item(self):
        proj = self._project(chat_language="en")
        with open(proj / "AGENT" / "spec" / "00-assumptions.md", "a", encoding="utf-8") as f:
            f.write("- D3: something nobody covers\n")
        out = flow(proj, "report", "--write").stdout
        self.assertIn("REPORT: T", out)
        self.assertIn("D3: NOT COVERED", out)
        self.assertIn("REPORT: T", (proj / "AGENT" / "REPORT.md").read_text(encoding="utf-8"))

    def test_blocker_and_flaky_are_reported(self):
        proj = self._project(chat_language="en")
        flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        out = flow(proj, "report").stdout
        self.assertIn("Blocker:", out)


class Amend(unittest.TestCase):
    def _file(self, text):
        p = Path(tempfile.mkdtemp(prefix="amend_")) / "sections.md"
        p.write_text(text, encoding="utf-8")
        return str(p)

    def test_add_appends_index_and_section_commits_and_revokes_nothing_before_it(self):
        proj = multi_project(2)
        flow(proj, "plan-approve", "--through", "S02")
        r = flow(proj, "amend", "--add", self._file(step_section(3, depends="S02")))
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        text = (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8")
        self.assertIn("- [ ] S03 Step 3", text)
        self.assertIn("## S03 Step 3", text)
        self.assertIn("+- [ ] S03 Step 3", r.stdout)
        self.assertIn("AMEND: committed", r.stdout)
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())
        self.assertIn("plan: amended", sh(["git", "log", "-1", "--format=%s"], proj).stdout)
        with FlowlibIn(proj):
            from flowlib import state
            from flowlib.config import Cfg
            from flowlib.steps import Steps
            cfg = Cfg(proj)
            steps = Steps.load(cfg.steps_file)
            self.assertTrue(state.plan_approved(cfg, steps, "S02"), "steps before the addition stay approved")
            self.assertFalse(state.plan_approved(cfg, steps, "S03"), "the added step is not approved")

    def test_replace_unfinished_step_revokes_its_approval_and_finished_steps_are_protected(self):
        proj = multi_project(2)
        r = flow(proj, "amend", "--replace", "S02", self._file(step_section(2, goal="add two to the input number.")))
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("add two", (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8"))
        self.assertEqual(1, flow(proj, "autopilot").returncode)
        self.assertIn("plan not approved", flow(proj, "autopilot").stdout)
        flow(proj, "plan-approve")
        self.assertEqual(0, flow(proj, "autopilot", env={"FAKE_FAIL_FIRST": "0"}).returncode)
        r = flow(proj, "amend", "--replace", "S01", self._file(step_section(1, goal="x")))
        self.assertEqual(1, r.returncode)
        self.assertIn("already finished", r.stdout)
        r = flow(proj, "amend", "--drop", "S01")
        self.assertEqual(1, r.returncode)

    def test_drop_refuses_when_another_step_depends_on_it(self):
        proj = multi_project(2)
        flow(proj, "amend", "--add", self._file(step_section(3, depends="S02")))
        r = flow(proj, "amend", "--drop", "S02")
        self.assertEqual(1, r.returncode)
        self.assertIn("S03 depend on S02", r.stdout)
        r = flow(proj, "amend", "--drop", "S03")
        self.assertEqual(0, r.returncode, r.stdout)
        text = (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8")
        self.assertNotIn("S03", text)
        self.assertIn("## S02 Step 2", text)

    def test_a_section_that_does_not_lint_is_rejected_and_the_plan_is_restored(self):
        proj = multi_project(2)
        before = (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8")
        bad = step_section(3).replace("1. f(1) == 2", "1. f works somehow")
        r = flow(proj, "amend", "--add", self._file(bad))
        self.assertEqual(1, r.returncode)
        self.assertIn("LINT: ERROR", r.stdout)
        self.assertIn("STEPS.md restored", r.stdout)
        self.assertEqual(before, (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8"))
        r = flow(proj, "amend", "--add", self._file(step_section(2)))
        self.assertIn("ids already exist: S02", r.stdout)
        self.assertEqual(2, flow(proj, "amend").returncode)


class Sandbox(unittest.TestCase):
    def test_argv_for_bwrap_and_docker(self):
        proj = make_project(flow_cfg={"worker": {"sandbox": "bwrap", "sandbox_args": ["--share-net"]}})
        with FlowlibIn(proj):
            from flowlib import sandbox
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            argv = sandbox.argv(cfg, "echo hi")
            self.assertEqual("bwrap", argv[0])
            self.assertIn("--unshare-net", argv)
            self.assertIn("--share-net", argv)
            self.assertEqual(["--", "sh", "-c", "echo hi"], argv[-4:])
            self.assertEqual([str(cfg.root)] * 2, argv[argv.index("--bind") + 1:argv.index("--bind") + 3])
            cfg.data["worker"].update({"sandbox": "docker", "sandbox_image": "img:1", "sandbox_args": []})
            argv = sandbox.argv(cfg, "make test")
            self.assertEqual(["docker", "run", "--rm", "--network", "none"], argv[:5])
            self.assertIn(f"{cfg.root}:/work", argv)
            self.assertEqual(["img:1", "sh", "-c", "make test"], argv[-4:])
            cfg.data["worker"]["sandbox_image"] = ""
            with self.assertRaises(ValueError):
                sandbox.argv(cfg, "x")
            cfg.data["worker"]["sandbox"] = "none"
            self.assertTrue(sandbox.available(cfg))

    def test_run_command_goes_through_the_sandbox_program(self):
        if os.name == "nt":
            self.skipTest("fake bwrap is a POSIX script")
        bindir = Path(tempfile.mkdtemp(prefix="fakebin_"))
        log = bindir / "bwrap.log"
        script = bindir / "bwrap"
        script.write_text(f"#!{sys.executable}\nimport os, sys\nopen({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                          "i = sys.argv.index('--')\nos.execvp(sys.argv[i + 1], sys.argv[i + 1:])\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        m = MockLLM(script=[{"calls": [("run_command", {"command": "echo sandboxed-hello"})]},
                            {"calls": [("blocked", {"reason": "done"})]}])
        try:
            proj = make_project(flow_cfg={"worker": {"backend": "ollama", "base_url": m.url, "model": "mock", "llm_fail_limit": 1,
                                                     "sandbox": "bwrap"}})
            env = {"PATH": str(bindir) + os.pathsep + os.environ["PATH"]}
            r = flow(proj, "run", "S01", env=env)
            self.assertEqual(3, r.returncode, r.stdout + r.stderr)
            self.assertIn("sandboxed-hello", m.last_tool_result(1))
            self.assertIn("--unshare-net", log.read_text(encoding="utf-8"))
            # without the program the worker is told so instead of silently running unisolated
            m2 = MockLLM(script=[{"calls": [("run_command", {"command": "echo x"})]}, {"calls": [("blocked", {"reason": "done"})]}])
            try:
                proj2 = make_project(flow_cfg={"worker": {"backend": "ollama", "base_url": m2.url, "model": "mock", "llm_fail_limit": 1,
                                                          "sandbox": "bwrap"}})
                nobwrap = Path(tempfile.mkdtemp(prefix="nobwrap_"))
                (nobwrap / "git").symlink_to(shutil.which("git"))  # everything the run needs, but no bwrap
                flow(proj2, "run", "S01", env={"PATH": str(nobwrap)})
                self.assertIn("not installed", m2.last_tool_result(1))
            finally:
                m2.close()
        finally:
            m.close()

    def test_doctor_fails_for_a_missing_sandbox_program(self):
        proj = make_project(flow_cfg={"worker": {"sandbox": "docker"}})
        nodocker = Path(tempfile.mkdtemp(prefix="nodocker_"))
        try:
            (nodocker / "git").symlink_to(shutil.which("git"))
        except OSError:  # Windows without the symlink privilege: git's own directory as PATH does the same, as long as docker is not in it
            nodocker = Path(shutil.which("git")).parent
            if shutil.which("docker", path=str(nodocker)):
                self.skipTest("docker sits next to git: no PATH with git and without docker")
        out = flow(proj, "doctor", env={"PATH": str(nodocker)}).stdout
        self.assertIn("FAIL worker sandbox: worker.sandbox='docker' but the program is not in PATH", out)

    def test_real_bwrap_isolates_when_it_is_available(self):
        if not shutil.which("bwrap"):
            self.skipTest("bwrap not installed")
        proj = make_project(flow_cfg={"worker": {"sandbox": "bwrap"}})
        with FlowlibIn(proj):
            from flowlib import sandbox
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            probe = subprocess.run(sandbox.argv(cfg, "true"), capture_output=True, text=True)
            if probe.returncode != 0:
                self.skipTest("bwrap cannot create a sandbox here: " + probe.stderr.strip()[:100])
            cmd = ("echo inside > made_inside.txt; touch /etc/flow_probe 2>/dev/null && echo ROOT_WRITABLE; "
                   f"{sys.executable} -c \"import socket; socket.create_connection(('1.1.1.1', 80), 2)\" 2>/dev/null && echo NET_OPEN; echo end")
            r = subprocess.run(sandbox.argv(cfg, cmd), capture_output=True, text=True)
            self.assertEqual("end", r.stdout.strip(), r.stdout + r.stderr)
            self.assertTrue((proj / "made_inside.txt").exists(), "the project directory must stay writable")


class VersionStamp(unittest.TestCase):
    def test_install_stamps_versions_and_doctor_warns_about_old_manuals(self):
        proj = make_project()
        stamp = json.loads((proj / "AGENT" / ".flow-version").read_text(encoding="utf-8"))
        with FlowlibIn(proj):
            from flowlib import __version__
        self.assertEqual({"docs": __version__, "tools": __version__}, {k: stamp[k] for k in ("docs", "tools")})
        self.assertIn(f"OK template version: {__version__}", flow(proj, "doctor").stdout)
        stamp["docs"] = "0.9.0"
        (proj / "AGENT" / ".flow-version").write_text(json.dumps(stamp), encoding="utf-8")
        self.assertIn("WARN template version: manuals (AGENT/*.md) come from template 0.9.0", flow(proj, "doctor").stdout)
        (proj / "AGENT" / ".flow-version").unlink()
        self.assertIn("WARN template version: no AGENT/.flow-version", flow(proj, "doctor").stdout)

    def test_update_tools_keeps_the_docs_stamp(self):
        proj = make_project()
        p = proj / "AGENT" / ".flow-version"
        stamp = json.loads(p.read_text(encoding="utf-8"))
        stamp["docs"], stamp["tools"] = "0.9.0", "0.9.0"
        p.write_text(json.dumps(stamp), encoding="utf-8")
        r = subprocess.run([sys.executable, str(TEMPLATE / "install.py"), str(proj), "--update-tools"], capture_output=True, text=True)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        new = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual("0.9.0", new["docs"])
        self.assertNotEqual("0.9.0", new["tools"])
        version = re.search(r'__version__ = "([^"]+)"', (TEMPLATE / "tools" / "flowlib" / "__init__.py").read_text(encoding="utf-8")).group(1)
        self.assertIn(version, flow(proj, "--version").stdout)


READY_PLAN = PLAN.replace("Kind: code\n", "Kind: code\nCovers: D1\n")
SPEC = "# Assumptions\n\nA tokenizer for arithmetic strings.\n\n## Definition of done\n- D1: arithmetic strings are tokenized\n- D2 (human): the output looks right\n"


class Ready(unittest.TestCase):
    def _built(self):
        proj = make_project(plan=READY_PLAN)
        (proj / "AGENT" / "spec" / "00-assumptions.md").write_text(SPEC, encoding="utf-8")
        (proj / "AGENT" / "spec" / "01-architecture.md").write_text("# Architecture\n\nOne module.\n", encoding="utf-8")
        (proj / "AGENT" / "PLAN_APPROVED").unlink()  # the builder never approves
        commit(proj, "built")
        return proj

    def test_full_builder_cycle(self):
        proj = self._built()
        r = flow(proj, "ready")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("FAIL handoff: AGENT/START_SUPERVISOR.md missing", r.stdout)
        self.assertIn("OK spec/00-assumptions.md: filled", r.stdout)
        self.assertIn("OK definition of done: 2 items, 1 human-accepted", r.stdout)
        self.assertIn("OK baseline check", r.stdout)
        self.assertIn("OK approval: not approved yet", r.stdout)
        self.assertIn("WARN independent verification", r.stdout)
        notes = proj / "notes.txt"
        notes.write_text("Decision: stdlib only.\nOpen: none.", encoding="utf-8")
        r = flow(proj, "ready", "--handoff", "--notes-file", str(notes))
        self.assertEqual(0, r.returncode, r.stdout)
        h = (proj / "AGENT" / "START_SUPERVISOR.md").read_text(encoding="utf-8")
        for key in ("# START HERE (supervisor)", "flow.py resume", "doctor --probe", "Never approve on your own", "- S01 code Tokenizer -> D1",
                    "- D2 (human: the user accepts it)", "Decision: stdlib only."):
            self.assertIn(key, h)
        r = flow(proj, "ready")
        self.assertIn("FAIL git: uncommitted changes", r.stdout)
        commit(proj, "handoff")
        r = flow(proj, "ready")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("READY: PASS fail=0", r.stdout)
        flow(proj, "ready", "--handoff")  # regenerate: notes survive, output is deterministic
        self.assertEqual(h, (proj / "AGENT" / "START_SUPERVISOR.md").read_text(encoding="utf-8"))
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())

    def test_stale_handoff_uncovered_item_and_placeholders_fail(self):
        proj = self._built()
        flow(proj, "ready", "--handoff")
        commit(proj, "handoff")
        self.assertEqual(0, flow(proj, "ready").returncode)
        p = proj / "AGENT" / "STEPS.md"
        p.write_text(p.read_text(encoding="utf-8").replace("tokenize arithmetic strings.", "tokenize arithmetic text."), encoding="utf-8")
        commit(proj, "edit plan")
        self.assertIn("FAIL handoff: AGENT/START_SUPERVISOR.md is stale", flow(proj, "ready").stdout)
        a = proj / "AGENT" / "spec" / "00-assumptions.md"
        a.write_text(SPEC + "- D3: nothing covers this\n", encoding="utf-8")
        self.assertIn("NOT covered: D3", flow(proj, "ready").stdout)
        a.write_text(SPEC + "- D4: <<fill me>>\n", encoding="utf-8")
        self.assertIn("FAIL spec/00-assumptions.md: 1 unfilled", flow(proj, "ready").stdout)

    def test_already_approved_plan_warns_and_a_broken_baseline_fails(self):
        proj = self._built()
        flow(proj, "plan-approve")
        flow(proj, "ready", "--handoff")
        commit(proj, "approved+handoff")
        out = flow(proj, "ready").stdout
        self.assertIn("WARN approval: the plan is already approved", out)
        (proj / "tests" / "test_base.py").write_text("import unittest\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(1, 2)\n", encoding="utf-8")
        commit(proj, "break")
        r = flow(proj, "ready", "--no-red")
        self.assertEqual(1, r.returncode)
        self.assertIn("FAIL baseline check: the skeleton does not build/pass", r.stdout)

    def test_vacuous_accept_script_is_reported(self):
        acc = "AGENT/acceptance/S01.py"
        plan = READY_PLAN.replace("Guard:", f"Accept: `{sys.executable} {acc}`\nGuard:")
        proj = make_project(plan=plan)
        (proj / "AGENT" / "acceptance").mkdir(exist_ok=True)
        (proj / acc).write_text("print('always passes')\n", encoding="utf-8")
        (proj / "AGENT" / "spec" / "00-assumptions.md").write_text(SPEC, encoding="utf-8")
        (proj / "AGENT" / "spec" / "01-architecture.md").write_text("# Architecture\n\nOne.\n", encoding="utf-8")
        commit(proj, "built")
        out = flow(proj, "ready").stdout
        self.assertIn("FAIL red-check: S01: all Accept commands already PASS", out)


if __name__ == "__main__":
    unittest.main()
