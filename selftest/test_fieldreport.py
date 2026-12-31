"""Regression tests for what a real run found (worflow_issues.md: a .NET/WPF project built by a local Qwen3-coder worker with a Gemini
escalation, on an older flow). One class per root cause; each test fails on the pre-fix behaviour.

Everything runs against fake workers / agents / a scripted model server. NOT covered (todo.md B4): the real Gemini CLI (flags, quota
messages), real compiler output, and Windows (job objects, WPF).
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from fixtures_tok import TEST, TOK
from helpers import FAKE_RUNNER, HERE, PLAN, TEMPLATE, flow, make_project, sh
from mock_llm import MockLLM
from test_supervision import FlowlibIn, spec_project

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"
sys.path.insert(0, str(TEMPLATE / "tools"))

FAKE_AGENT = HERE / "fake_agent.py"
FAKE_KEEP = HERE / "fake_runner_keep.py"
LONG = "".join(f"line {i}\n" for i in range(500))


def write(path, text, binary=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if binary else text.encode("utf-8"))


def lines(path):
    return path.read_text(encoding="utf-8").splitlines()


def writer_runner(tmp):
    """A worker that writes a 500-line NEW file, modifies a tracked file, adds a binary file, and fails."""
    p = Path(tmp) / "writer_runner.py"
    p.write_text(
        "import sys\nfrom pathlib import Path\nroot = Path.cwd()\n"
        f"(root / 'src' / 'big.py').write_text({LONG!r}, encoding='utf-8')\n"
        "(root / 'src' / '__init__.py').write_text('X = 1\\n', encoding='utf-8')\n"
        "(root / 'src' / 'blob.bin').write_bytes(bytes(range(256)) * 4)\n"
        "print('RUNNER: FAIL step=%s turns=1 error CS0246 the work is not finished' % sys.argv[1])\nsys.exit(1)\n", encoding="utf-8")
    return p


class SavedWork(unittest.TestCase):
    """Root cause: the only trace of a rolled-back attempt was a clipped pseudo-diff (200 lines per new file), so a takeover could not
    recover what the worker had written."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fr_")
        self.proj = make_project(flow_cfg={"autopilot": {"runner_cmd": [sys.executable, str(writer_runner(self.tmp))],
                                                         "attempt_plan": ["worker"], "auto_split": False, "review": False, "red_check": False}})
        self.run_ap = flow(self.proj, "autopilot")
        self.work = self.proj / "tmp" / "flow" / "S01-attempt1-work"

    def test_the_complete_work_survives_the_rollback(self):
        self.assertEqual(1, self.run_ap.returncode, self.run_ap.stdout + self.run_ap.stderr)
        self.assertEqual("", sh(["git", "status", "--porcelain"], self.proj).stdout.strip(), "the rollback still happens")
        self.assertFalse((self.proj / "src" / "big.py").exists())
        self.assertEqual(500, len(lines(self.work / "files" / "src" / "big.py")), "a new file must be saved whole, not clipped")
        self.assertEqual(bytes(range(256)) * 4, (self.work / "files" / "src" / "blob.bin").read_bytes())
        manifest = (self.work / "MANIFEST.txt").read_text(encoding="utf-8")
        for rel in ("src/big.py", "src/__init__.py", "src/blob.bin"):
            self.assertIn(rel, manifest)

    def test_the_saved_patch_is_a_real_patch_that_reproduces_the_work(self):
        patch = self.work / "work.patch"
        self.assertTrue(patch.is_file())
        text = patch.read_bytes().decode("utf-8", "replace")
        self.assertNotIn("more lines", text, "the pseudo-format of the clipped .diff must not leak into the real patch")
        r = sh(["git", "apply", "--check", str(patch)], self.proj)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(0, sh(["git", "apply", str(patch)], self.proj).returncode)
        self.assertEqual(LONG, (self.proj / "src" / "big.py").read_text(encoding="utf-8"))
        self.assertEqual(bytes(range(256)) * 4, (self.proj / "src" / "blob.bin").read_bytes())
        self.assertEqual("X = 1\n", (self.proj / "src" / "__init__.py").read_text(encoding="utf-8"))

    def test_recover_previews_then_restores_and_never_clobbers(self):
        r = flow(self.proj, "recover", "S01")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("would restore: src/big.py", r.stdout)
        self.assertFalse((self.proj / "src" / "big.py").exists(), "no --apply: nothing is written")
        r = flow(self.proj, "recover", "S01", "--only", "src/big.py", "--apply")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertEqual(LONG, (self.proj / "src" / "big.py").read_text(encoding="utf-8"))
        self.assertFalse((self.proj / "src" / "blob.bin").exists(), "--only restores just what was asked")
        r = flow(self.proj, "recover", "S01", "--apply")
        self.assertIn("src/big.py: already identical", r.stdout)
        (self.proj / "src" / "__init__.py").write_text("MINE = 1\n", encoding="utf-8")  # uncommitted work of the user
        r = flow(self.proj, "recover", "S01", "--apply")
        self.assertIn("src/__init__.py: exists with other uncommitted changes", r.stdout)
        self.assertEqual("MINE = 1\n", (self.proj / "src" / "__init__.py").read_text(encoding="utf-8"))
        flow(self.proj, "recover", "S01", "--apply", "--force")
        self.assertEqual("X = 1\n", (self.proj / "src" / "__init__.py").read_text(encoding="utf-8"))

    def test_recover_says_so_when_nothing_was_saved(self):
        r = flow(self.proj, "recover", "S99")
        self.assertEqual(1, r.returncode)
        self.assertIn("nothing saved", r.stdout)

    def test_the_hint_for_the_next_attempt_names_the_saved_evidence(self):
        self.assertIn("flow recover", self.run_ap.stdout + (self.proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8"))


class SavedWorkEdges(unittest.TestCase):
    def test_the_flows_own_working_files_never_enter_the_patch(self):
        root = project_files(Path(tempfile.mkdtemp(prefix="sw_")), {"keep.txt": "k\n"})  # no .gitignore: tmp/ is not ignored here
        sh(["git", "-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "-m", "base"], root)
        write(root / "src" / "new.py", "x = 1\n")
        write(root / "tmp" / "flow" / "S01-attempt1-work" / "work.patch", "nested\n")
        from flowlib import gitx
        patch = gitx.snapshot_patch(root).decode("utf-8")
        self.assertIn("src/new.py", patch)
        self.assertNotIn("tmp/flow", patch)

    def test_an_attempt_that_only_deleted_files_is_still_listed_and_explained(self):
        proj = make_project(flow_cfg={"autopilot": {"runner_cmd": [sys.executable, "-c", "import os,sys;os.remove('tests/test_base.py');"
                                                                  "print('RUNNER: FAIL step=S01 turns=1 error CS0246 x');sys.exit(1)"],
                                                     "attempt_plan": ["worker"], "auto_split": False, "review": False, "red_check": False}})
        self.assertEqual(1, flow(proj, "autopilot").returncode)
        r = flow(proj, "recover", "S01")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("only deleted files", r.stdout)
        self.assertIn("D tests/test_base.py", (proj / "tmp" / "flow" / "S01-attempt1-work" / "MANIFEST.txt").read_text(encoding="utf-8"))


class Discard(unittest.TestCase):
    def test_discard_needs_yes_and_keeps_a_copy(self):
        proj = make_project()
        write(proj / "src" / "half.py", "half = 1\n")
        write(proj / "src" / "__init__.py", "CHANGED = 1\n")
        r = flow(proj, "discard")
        self.assertEqual(2, r.returncode, r.stdout)
        self.assertTrue((proj / "src" / "half.py").exists(), "without --yes nothing is deleted")
        r = flow(proj, "discard", "--yes")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())
        kept = list((proj / "tmp" / "flow").glob("discarded-*/files/src/half.py"))
        self.assertEqual(1, len(kept), "a copy of what was thrown away is kept")
        self.assertEqual("half = 1\n", kept[0].read_text(encoding="utf-8"))

    def test_discard_clean_tree_removes_a_stale_attempt_record(self):
        proj = make_project()
        rec = proj / "tmp" / "flow" / "attempt-state.json"
        write(rec, "{}")
        r = flow(proj, "discard")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertFalse(rec.exists())


class Fingerprints(unittest.TestCase):
    """Root cause: "verification failed repeatedly" (the runner's own words) matches the error regex, so EVERY stuck step got the same
    fingerprint and the same-cause breaker tripped on unrelated failures."""

    def test_boilerplate_is_not_a_fingerprint(self):
        from flowlib.util import first_error_fingerprint as fp
        a = "RUNNER: STUCK step=S03\nverification failed repeatedly:\nerror CS0246: the type X could not be found"
        b = "RUNNER: STUCK step=S04\nverification failed repeatedly:\nassert expected 3 but was 4"
        self.assertNotEqual(fp(a, specific=True), fp(b, specific=True))
        self.assertNotEqual("", fp(a, specific=True))
        self.assertEqual("", fp("RUNNER: STUCK step=S03\nverification failed repeatedly:\nsame check failure repeated:", specific=True),
                         "only boilerplate: no concrete error, so no fingerprint")
        self.assertEqual(fp("x\nerror CS0246 at line 12", specific=True), fp("error CS0246 at line 99", specific=True), "digits are normalised")

    def test_unrelated_failures_do_not_trip_the_same_cause_breaker_but_a_real_repeat_does(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import breakers, state
            from flowlib.config import Cfg
            from flowlib.util import first_error_fingerprint as fp
            cfg = Cfg(proj)
            cfg.data["breakers"] = {"advisory": []}  # since 2.9.0 this breaker only notes by default; here it must stop
            for i, err in enumerate(["error CS0246 type A", "assert expected 3 got 4", "Traceback: KeyError", "ImportError cannot import b"], 1):
                rep = f"RUNNER: STUCK step=S0{i}\nverification failed repeatedly:\n{err}"
                state.record_attempt(cfg, f"S0{i}", 1, "worker", "FAIL", 5, 1.0, "stuck", "x", extra={"fp": fp(rep, specific=True)})
            self.assertIsNone(breakers.evaluate(cfg))
            for i in (5, 6, 7):
                rep = f"RUNNER: STUCK step=S0{i}\nverification failed repeatedly:\nerror CS0246 the type Mail could not be found"
                state.record_attempt(cfg, f"S0{i}", 1, "worker", "FAIL", 5, 1.0, "stuck", "x", extra={"fp": fp(rep, specific=True)})
            self.assertIn("same error fingerprint", breakers.evaluate(cfg) or "")


class GuardTokens(unittest.TestCase):
    """Root cause: a guard token is the TEXT the code must produce (`"sensors":`), but C# can only spell a quote as \\" (or "" in a
    verbatim string): a token holding a quote could never be found, and a correct step failed every attempt on the guard alone."""

    def test_escaped_quotes_count_as_the_literal(self):
        from flowlib.testgate import missing_guard_tokens as miss
        self.assertEqual([], miss(['"sensors":'], 'Assert.Contains("\\"sensors\\":", json);'))
        self.assertEqual([], miss(['"sensors":'], 'var s = @"{ ""sensors"": 1 }";'))
        self.assertEqual([], miss(["it's"], "Assert.Equal(\"it\\'s\", x);"))
        self.assertEqual([], miss(["C:\\temp"], 'var p = "C:\\\\temp";'))
        self.assertEqual([], miss(['"12 * 3"'], 'tokenize("12 * 3")'), "plain text still matches verbatim")

    def test_a_missing_token_is_still_missing(self):
        from flowlib.testgate import missing_guard_tokens as miss
        self.assertEqual(['"nope":'], miss(['"sensors":', '"nope":'], 'Assert.Contains("\\"sensors\\":", json);'))
        self.assertEqual(['"x"'], miss(['"x"'], "no quotes at all"))


class GateDetails(unittest.TestCase):
    def test_flaky_retries_is_a_real_count(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import check, gates
            from flowlib.config import Cfg

            class R:
                def __init__(self, ok):
                    self.passed = ok

                def text(self):
                    return "RESULT: PASS tests=5 failures=0" if self.passed else "RESULT: FAIL tests=5 failures=1"

            cfg, real = Cfg(proj), check.run_check
            try:
                for retries, seq, want in ((2, [False, False, True], (True, True)), (1, [False, False, True], (False, False)),
                                           (3, [False, False, False, True], (True, True))):
                    cfg.data.setdefault("gates", {})["flaky_retries"] = retries
                    runs = iter(seq)
                    check.run_check = lambda *a, **k: R(next(runs))
                    r, flaky = gates.check_with_retry(cfg, "t", "f")
                    self.assertEqual(want, (r.passed, flaky), f"flaky_retries={retries} seq={seq}")

                class NoTests:
                    passed = False

                    def text(self):
                        return "RESULT: FAIL tests=0 failures=0 zero tests executed"

                calls = []
                check.run_check = lambda *a, **k: calls.append(1) or NoTests()
                cfg.data["gates"]["flaky_retries"] = 3
                gates.check_with_retry(cfg, "t", "f")
                self.assertEqual(1, len(calls), "zero tests is never flaky: no retry")
            finally:
                check.run_check = real

    def test_a_filter_on_a_file_the_step_creates_is_not_a_wrong_reason_failure(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import gates
            from flowlib.config import Cfg
            from flowlib.steps import Steps
            cfg = Cfg(proj)
            step = Steps.load(cfg.steps_file).get("S01")
            self.assertTrue(gates.filter_targets_new_file(cfg, step, "flow check --filter tests/test_tok.py"))
            self.assertTrue(gates.filter_targets_new_file(cfg, step, "dotnet test --filter test_tok"), "a class/stem filter names the same file")
            self.assertTrue(gates.filter_targets_new_file(cfg, step, "flow check --filter Acme.Tests.test_tok"), "a qualified class name")
            self.assertTrue(gates.filter_targets_new_file(cfg, step, "flow check --filter FullyQualifiedName~test_tok"), "a dotnet filter expression")
            self.assertFalse(gates.filter_targets_new_file(cfg, step, "flow check --filter tests/test_other.py"))
            self.assertFalse(gates.filter_targets_new_file(cfg, step, "flow check --filter FullyQualifiedName~other_tests"))
            write(proj / "tests" / "test_tok.py", TEST)
            self.assertFalse(gates.filter_targets_new_file(cfg, step, "flow check --filter tests/test_tok.py"), "the file exists now")

    def test_stub_admissions_in_comments_are_flagged_for_review(self):
        proj = make_project()
        write(proj / "src" / "eq.py", "def same(a, b):\n    # simplified comparison, we'll assume they are equal\n    return True\n"
                                      "def other(a):\n    return a  # for now\n"
                                      "def fine(a):\n    placeholder = 3\n    return a + placeholder\n")
        with FlowlibIn(proj):
            from flowlib import gates
            from flowlib.config import Cfg
            risks = gates.risk_warnings(Cfg(proj), ["src/eq.py"])
            self.assertEqual(2, len(risks), risks)
            self.assertTrue(all("stub admitted" in r for r in risks))
            self.assertIn("src/eq.py:2", risks[0])

    def test_lint_judges_the_size_of_existing_tracked_source_only(self):
        proj = make_project()
        write(proj / "src" / "tok.py", "".join(f"v{i} = {i}\n" for i in range(300)))
        r = flow(proj, "lint")
        self.assertNotIn("lines >", r.stdout, "an untracked file is the half-finished output of an interrupted attempt")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "big source"], proj)
        r = flow(proj, "lint")
        self.assertIn("src/tok.py has 300 lines > 200", r.stdout)

    def test_ignored_source_check_skips_generated_output_directories(self):
        proj = make_project()
        (proj / ".gitignore").write_text(".gitignore\ntmp/\nsrc/hidden.py\nsrc/obj/\nsrc/bin/\nsrc/gen/\n", encoding="utf-8")
        for rel in ("src/hidden.py", "src/obj/Debug/a.py", "src/bin/b.py", "src/gen/c.py"):
            write(proj / rel, "X = 1\n")
        with FlowlibIn(proj):
            from flowlib import invariants
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            got = invariants.ignored_sources(cfg)
            self.assertEqual(2, len(got), got)
            self.assertTrue(any("src/hidden.py" in g for g in got) and any("src/gen/c.py" in g for g in got))
            cfg.data.setdefault("invariants", {})["generated_dirs"] = ["gen"]
            got = invariants.ignored_sources(cfg)
            self.assertEqual(1, len(got), got)
            self.assertIn("src/hidden.py", got[0])


class SpecAmendment(unittest.TestCase):
    """Root cause: a frozen spec test can be impossible (a library normalises newlines, `IsType<T>` on an interface, a guard that needs a
    quote). Amending only the tree copy fails the gate ("spec test modified"); both copies must change, with a recorded reason."""

    def amend(self, proj, new_text, reason="assertion 2 expects CRLF but the library normalises to LF; verified with a probe", rel="tests/test_spec_tok.py"):
        src = proj / "new_spec.txt"
        src.write_text(new_text, encoding="utf-8")
        args = ["amend", "--spec", "S01", rel, "--from", str(src)]
        return flow(proj, *args, *(["--reason", reason] if reason else []))

    def test_both_copies_change_with_a_reason_and_a_commit(self):
        proj = spec_project()
        new = TEST.replace('["1"], tokenize("1")', '["1"], tokenize("1 ")')
        r = self.amend(proj, new)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        frozen = proj / "AGENT" / "spec-tests" / "S01" / "tests" / "test_spec_tok.py"
        self.assertEqual(new, frozen.read_text(encoding="utf-8"))
        self.assertEqual(new, (proj / "tests" / "test_spec_tok.py").read_text(encoding="utf-8"), "the tree copy is amended too")
        dev = (proj / "AGENT" / "DEVIATIONS.md").read_text(encoding="utf-8")
        self.assertIn("SPEC AMENDMENT S01 tests/test_spec_tok.py", dev)
        self.assertIn("normalises to LF", dev)
        self.assertIn("spec: amend", sh(["git", "log", "--format=%s", "-3"], proj).stdout)
        self.assertIn("no longer approved", r.stdout)
        r = flow(proj, "autopilot", env={"FAKE_MODE": "spec"})
        self.assertNotEqual(0, r.returncode, "the plan (it holds the spec tests) must be approved again")
        self.assertEqual(0, flow(proj, "plan-approve").returncode)

    def test_a_reason_is_mandatory_and_only_spec_tests_can_be_amended(self):
        proj = spec_project()
        frozen = proj / "AGENT" / "spec-tests" / "S01" / "tests" / "test_spec_tok.py"
        before = frozen.read_text(encoding="utf-8")
        r = self.amend(proj, "x = 1\n", reason="")
        self.assertEqual(2, r.returncode, r.stdout)
        self.assertIn("--reason is required", r.stdout)
        r = self.amend(proj, "x = 1\n", reason="short")
        self.assertEqual(2, r.returncode, r.stdout)
        r = self.amend(proj, "x = 1\n", rel="src/tok.py")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("is not a spec test of S01", r.stdout)
        self.assertEqual(before, frozen.read_text(encoding="utf-8"), "a refused amendment changes nothing")


class DetachedStart(unittest.TestCase):
    """Hypothesis from the field report: on Windows a restarted host session killed the autopilot (`RUN: DIED`) because the child stayed in
    the host's job object. The breakaway flag is tried first and dropped when the job refuses it. (The real effect needs Windows: B4.)"""

    def start(self, refuse_breakaway):
        from unittest import mock
        from flowlib import proc
        calls = []

        def popen(argv, **kw):
            calls.append(kw.get("creationflags"))
            if refuse_breakaway and kw.get("creationflags", 0) & proc.CREATE_BREAKAWAY_FROM_JOB:
                raise PermissionError(5, "Access is denied")
            return "child"

        with mock.patch.object(proc, "IS_WIN", True), mock.patch.object(proc.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, create=True), \
                mock.patch.object(proc.subprocess, "Popen", popen):
            got = proc.spawn_detached(["x"], ".", {}, os.path.join(tempfile.mkdtemp(prefix="sd_"), "out.txt"))
        return got, calls

    def test_the_job_breakaway_flag_is_tried_first(self):
        from flowlib import proc
        got, calls = self.start(refuse_breakaway=False)
        self.assertEqual("child", got)
        self.assertEqual(1, len(calls))
        self.assertTrue(calls[0] & proc.CREATE_BREAKAWAY_FROM_JOB and calls[0] & 0x200 and calls[0] & proc.CREATE_NO_WINDOW)

    def test_a_job_that_refuses_breakaway_falls_back_to_the_plain_flags(self):
        from flowlib import proc
        got, calls = self.start(refuse_breakaway=True)
        self.assertEqual("child", got)
        self.assertEqual(2, len(calls))
        self.assertFalse(calls[1] & proc.CREATE_BREAKAWAY_FROM_JOB)
        self.assertTrue(calls[1] & 0x200 and calls[1] & proc.CREATE_NO_WINDOW)

    def test_on_posix_it_is_still_a_new_session(self):
        from unittest import mock
        from flowlib import proc
        seen = {}
        with mock.patch.object(proc, "IS_WIN", False), mock.patch.object(proc.subprocess, "Popen", lambda argv, **kw: seen.update(kw) or "child"):
            proc.spawn_detached(["x"], ".", {}, os.path.join(tempfile.mkdtemp(prefix="sd_"), "out.txt"))
        self.assertTrue(seen.get("start_new_session"))
        self.assertNotIn("creationflags", seen)


class GreenCheck(unittest.TestCase):
    """Root cause: spec tests were never executed against code before the worker met them, so an IMPOSSIBLE assertion cost a whole step."""

    def solution(self, text):
        d = Path(tempfile.mkdtemp(prefix="solution_"))
        write(d / "src" / "tok.py", text)
        return d

    def test_a_satisfiable_spec_passes_and_the_tree_is_untouched(self):
        proj = spec_project()
        r = flow(proj, "green-check", "S01", "--solution", str(self.solution(TOK)))
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("GREEN-CHECK: PASS S01", r.stdout)
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())
        self.assertFalse((proj / "src" / "tok.py").exists(), "the solution lives in the sandbox only")
        self.assertFalse((proj / "tests" / "test_spec_tok.py").exists(), "so do the installed spec tests")

    def test_an_impossible_assertion_is_caught_before_any_worker_runs(self):
        proj = spec_project()
        impossible = TEST.replace('self.assertEqual(["12", "*", "3"], tokenize("12 * 3"))', 'self.assertEqual(["12 * 3"], tokenize("12 * 3"))')
        frozen = proj / "AGENT" / "spec-tests" / "S01" / "tests" / "test_spec_tok.py"
        frozen.write_text(impossible, encoding="utf-8")
        sh(["git", "commit", "-qam", "impossible spec"], proj)
        r = flow(proj, "green-check", "S01", "--solution", str(self.solution(TOK)))
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("GREEN-CHECK: FAIL S01", r.stdout)
        self.assertIn("flow amend --spec S01", r.stdout)

    def test_the_frozen_tests_win_over_a_solution_that_brings_its_own_copy(self):
        proj = spec_project()
        sol = self.solution(TOK)
        write(sol / "tests" / "test_spec_tok.py", "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(True)\n")
        impossible = TEST.replace('self.assertEqual([], tokenize(""))', 'self.assertEqual(["x"], tokenize(""))')
        (proj / "AGENT" / "spec-tests" / "S01" / "tests" / "test_spec_tok.py").write_text(impossible, encoding="utf-8")
        sh(["git", "commit", "-qam", "impossible spec"], proj)
        r = flow(proj, "green-check", "S01", "--solution", str(sol))
        self.assertEqual(1, r.returncode, "a weakened copy brought by the solution must not hide the real spec:\n" + r.stdout)

    def test_usage_errors(self):
        proj = spec_project()
        self.assertEqual(2, flow(proj, "green-check", "S01", "--solution", str(proj / "nope")).returncode)
        empty = Path(tempfile.mkdtemp(prefix="empty_"))
        self.assertEqual(2, flow(proj, "green-check", "S01", "--solution", str(empty)).returncode)
        plain = make_project()  # a step without Spec-tests: nothing to prove
        r = flow(plain, "green-check", "S01", "--solution", str(self.solution(TOK)))
        self.assertEqual(2, r.returncode)
        self.assertIn("nothing to prove", r.stdout)


class WorkerSessions(unittest.TestCase):
    """Root cause: a manual `flow run` was invisible to `flow wait`, which answered with the PREVIOUS autopilot verdict."""

    def finished_project(self):
        proj = make_project()
        self.assertEqual(0, flow(proj, "autopilot", env={"FAKE_MODE": "pass"}).returncode)
        return proj

    def session(self, proj, **kw):
        d = {"pid": 1, "step": "S02", "role": "worker", "started": "2026-12-08 10:00:00", "started_epoch": time.time() + 5}
        d.update(kw)
        write(proj / "tmp" / "flow" / "worker-session.json", json.dumps(d))

    def test_a_finished_manual_worker_is_reported_once_as_worker_done(self):
        proj = self.finished_project()
        self.session(proj, ended="2026-12-08 10:05:00", ended_epoch=time.time() + 60, status="PASS", summary="done in 4 turns", reported=False)
        r = flow(proj, "wait", "--timeout", "5", "--poll", "0.2")
        self.assertEqual(8, r.returncode, r.stdout + r.stderr)
        self.assertIn("WAIT: WORKER_DONE step=S02", r.stdout)
        self.assertIn("flow.py gates S02", r.stdout)
        r = flow(proj, "wait", "--timeout", "5", "--poll", "0.2")
        self.assertEqual(0, r.returncode, "asked again: the run's own verdict (DONE), the session is not announced twice")

    def test_a_running_manual_worker_is_healthy_not_done(self):
        proj = self.finished_project()
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "flow.py"])
        self.addCleanup(child.kill)
        self.addCleanup(child.wait)
        self.session(proj, pid=child.pid)
        r = flow(proj, "wait", "--timeout", "1", "--poll", "0.2")
        self.assertEqual(5, r.returncode, r.stdout + r.stderr)
        self.assertIn("a manual worker is still running", r.stdout)

    def test_a_vanished_manual_worker_is_reported_as_died(self):
        proj = self.finished_project()
        gone = subprocess.Popen([sys.executable, "-c", "pass", "flow.py"])
        gone.wait()
        self.session(proj, pid=gone.pid)
        r = flow(proj, "wait", "--timeout", "5", "--poll", "0.2")
        self.assertEqual(3, r.returncode, r.stdout + r.stderr)
        self.assertIn("vanished without a result", r.stdout)

    def test_a_real_manual_run_leaves_its_session_behind(self):
        m = MockLLM(script=[{"calls": [("write_file", {"path": "tests/test_tok.py", "content": TEST})]},
                            {"calls": [("write_file", {"path": "src/tok.py", "content": TOK})]},
                            {"calls": [("check", {"filter": "tests/test_tok.py"})]},
                            {"calls": [("finish", {"summary": "done"})]}])
        self.addCleanup(m.close)
        proj = make_project(flow_cfg={"worker": {"backend": "ollama", "base_url": m.url, "model": "mock", "llm_fail_limit": 1}})
        r = flow(proj, "run", "S01")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        d = json.loads((proj / "tmp" / "flow" / "worker-session.json").read_text(encoding="utf-8"))
        self.assertEqual(("S01", "PASS", False), (d["step"], d["status"], d["reported"]))
        self.assertIn("ended_epoch", d)


class PreexistingDirt(unittest.TestCase):
    """Issue #10: uncommitted supervisor files (docs, HINTS.md) tripped the changed-files gate of every manual `flow gates` run."""

    def run_worker(self, proj):
        return flow(proj, "run", "S01")

    def setUp(self):
        self.m = MockLLM(script=[{"calls": [("write_file", {"path": "tests/test_tok.py", "content": TEST})]},
                                 {"calls": [("write_file", {"path": "src/tok.py", "content": TOK})]},
                                 {"calls": [("check", {"filter": "tests/test_tok.py"})]},
                                 {"calls": [("finish", {"summary": "done"})]}])
        self.addCleanup(self.m.close)
        self.proj = make_project(flow_cfg={"worker": {"backend": "ollama", "base_url": self.m.url, "model": "mock", "llm_fail_limit": 1}})

    def test_the_supervisors_uncommitted_notes_are_not_blamed_on_the_worker(self):
        write(self.proj / "notes.md", "supervisor notes\n")
        r = self.run_worker(self.proj)
        self.assertEqual(0, r.returncode, "the worker's own finish verification must not trip on a file it never touched:\n" + r.stdout + r.stderr)
        r = flow(self.proj, "gates", "S01")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("not judged (already modified before the worker session started", r.stdout)
        self.assertIn("notes.md", r.stdout)

    def test_a_path_the_worker_changed_or_that_appeared_later_is_still_judged(self):
        write(self.proj / "notes.md", "supervisor notes\n")
        self.assertEqual(0, self.run_worker(self.proj).returncode)
        (self.proj / "notes.md").write_text("edited after the session started\n", encoding="utf-8")
        r = flow(self.proj, "gates", "S01")
        self.assertNotEqual(0, r.returncode, "content differs from the baseline: judged again")
        self.assertIn("notes.md", r.stdout)
        (self.proj / "notes.md").write_text("supervisor notes\n", encoding="utf-8")
        write(self.proj / "stray.txt", "new\n")
        r = flow(self.proj, "gates", "S01")
        self.assertNotEqual(0, r.returncode, "a file nobody listed before the session is not carried over")
        self.assertIn("stray.txt", r.stdout)

    def test_the_autopilot_never_carries_anything_over(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import runstate
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            write(proj / "notes.md", "x\n")
            runstate.worker_session_start(cfg, "S01", "worker")
            self.assertEqual(["notes.md"], runstate.preexisting(cfg, "S01", ["notes.md"]))
            self.assertEqual([], runstate.preexisting(cfg, "S02", ["notes.md"]), "a baseline belongs to its step")
            os.environ["FLOW_UNDER_AUTOPILOT"] = "1"
            try:
                self.assertEqual([], runstate.preexisting(cfg, "S01", ["notes.md"]))
            finally:
                del os.environ["FLOW_UNDER_AUTOPILOT"]


class FileOperations(unittest.TestCase):
    """Root cause: a worker spent ten turns deleting a supervisor's document (del, then `git rm`) to make `git status` look clean."""

    def check(self, cmd):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib.config import Cfg
            from flowlib.steps import Steps
            from flowlib.wtools import Policy
            cfg = Cfg(proj)
            return Policy(cfg, Steps.load(cfg.steps_file).get("S01"), []).check_command(cmd)

    def test_deleting_or_moving_files_outside_the_step_is_blocked(self):
        for cmd in ("rm docs/design.md", "del docs\\design.md", "mv docs/design.md /tmp/x", "Remove-Item worflow_issues.md",
                    "git rm docs/design.md", "git add -A", "ls && rm docs/design.md", "rm ../outside.txt"):
            self.assertIn("BLOCKED", self.check(cmd) or "", cmd)

    def test_the_steps_own_files_and_tmp_can_still_be_removed(self):
        for cmd in ("rm src/tok.py", "rm tmp/flow/x.log", "ls src", "echo hi"):
            self.assertIsNone(self.check(cmd), cmd)

    def test_the_worker_prompt_carries_the_rules(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import worker
            from flowlib.config import Cfg
            text = worker.system_prompt(Cfg(proj), "worker")
            self.assertIn("Never delete or move files that are not in the step's Files list", text)
            self.assertIn("read its definition", text)
            self.assertIn("Guard tokens must appear literally", text)


class RetryFromPrevious(unittest.TestCase):
    """Root cause: the rollback erased the failed attempt, so a note saying "change only that line" made the next worker rewrite everything
    (and invent new APIs). autopilot.retry_from = "previous" lets the next LOCAL attempt repair the files in place. Off by default."""

    def run_ap(self, retry_from, plan=("worker", "worker")):
        ap = {"runner_cmd": [sys.executable, str(FAKE_KEEP)], "attempt_plan": list(plan), "auto_split": False, "review": False, "red_check": False}
        if retry_from:
            ap["retry_from"] = retry_from
        proj = make_project(flow_cfg={"autopilot": ap})
        r = flow(proj, "autopilot")
        return proj, r

    def seen(self, proj, n):
        return (proj / "tmp" / "flow" / f"S01-kept-seen-{n}.txt").read_text(encoding="utf-8")

    def test_default_is_a_clean_tree_for_every_attempt(self):
        proj, r = self.run_ap(None)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("tok_exists=False", self.seen(proj, 2))
        self.assertNotIn("STILL IN THE TREE", (proj / "tmp" / "flow" / "S01-kept-note-2.txt").read_text(encoding="utf-8"))

    def test_previous_keeps_the_files_and_tells_the_worker_so(self):
        proj, r = self.run_ap("previous")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("tok_exists=True", self.seen(proj, 2))
        self.assertIn("test_exists=True", self.seen(proj, 2))
        note = (proj / "tmp" / "flow" / "S01-kept-note-2.txt").read_text(encoding="utf-8")
        self.assertIn("STILL IN THE TREE", note)
        self.assertIn("ATTEMPT 1 FAILED", note)
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip(), "the passing attempt was committed")

    def test_an_escalation_always_starts_from_a_clean_tree(self):
        proj, r = self.run_ap("previous", plan=("worker", "escalation"))
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("tok_exists=False", self.seen(proj, 2))

    def test_the_last_failed_attempt_is_still_rolled_back(self):
        proj, r = self.run_ap("previous", plan=("worker",))
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())
        self.assertTrue((proj / "tmp" / "flow" / "S01-attempt1-work" / "files" / "src" / "tok.py").is_file(), "the work is saved, not lost")


def project_files(root, files):
    for rel, text in files.items():
        write(root / rel, text)
    sh(["git", "init", "-q"], root)
    sh(["git", "add", "-A"], root)
    return root


class ContextInjection(unittest.TestCase):
    """Root cause: hallucinated APIs dominated the worker's failures (a wrong constructor, a missing using, an invented member). What the
    supervisor did by hand - open the declaration and paste it into the note - the runner now does from the compiler's own message."""

    FILES = {
        "src/Core/Mail.cs": ("namespace Acme.Core\n{\n    public sealed class MailSettings\n    {\n        public string Host { get; init; }\n"
                             "        public int Port { get; init; }\n        public MailSettings(string host, int port) { Host = host; Port = port; }\n"
                             "        public void Validate() { }\n        private int _secret;\n    }\n\n    public interface IMailer\n    {\n"
                             "        void Send(string to);\n    }\n}\n"),
        "src/Util/Greeter.java": "package com.acme.util;\n\npublic class Greeter {\n    public Greeter(String name) {}\n    public String greet() { return \"\"; }\n}\n",
        "src/Util/helpers.py": "class Parser:\n    def __init__(self, text):\n        self.text = text\n    def parse(self):\n        return 1\n",
    }

    class Cfg:
        def __init__(self, root):
            self.root = root

        def src_ext(self):
            return [".cs", ".java", ".py"]

    def setUp(self):
        from flowlib import context
        self.context = context
        self.cfg = self.Cfg(project_files(Path(tempfile.mkdtemp(prefix="ctx_")), self.FILES))

    def inject(self, report):
        return self.context.inject(self.cfg, None, report)

    def test_a_missing_type_names_the_namespace_to_import(self):
        out = self.inject("src/T/MailTests.cs(12,9): error CS0246: The type or namespace name 'MailSettings' could not be found (are you missing a using)")
        self.assertIn("`MailSettings` is declared in src/Core/Mail.cs:3", out)
        self.assertIn("add `using Acme.Core;`", out)
        self.assertIn("add `using Acme.Core;`", self.inject("error CS0246: The type or namespace name 'IMailer' could not be found"))

    def test_other_languages_get_their_own_import_hint(self):
        self.assertIn("`import com.acme.util.Greeter`", self.inject("error: cannot find symbol\n  symbol:   class Greeter"))
        self.assertIn("`from Util.helpers import Parser`", self.inject("NameError: name 'Parser' is not defined"))

    def test_a_wrong_constructor_or_member_shows_the_types_real_public_surface(self):
        for report in ("x.cs(5,3): error CS7036: There is no argument given that corresponds to the required parameter 'port' of "
                       "'MailSettings.MailSettings(string, int)'",
                       "x.cs(5,3): error CS1729: 'MailSettings' does not contain a constructor that takes 0 arguments",
                       "x.cs(5,3): error CS1061: 'MailSettings' does not contain a definition for 'Timeout' and no accessible extension method"):
            out = self.inject(report)
            self.assertIn("`MailSettings` (src/Core/Mail.cs:3) declares:", out, report)
            self.assertIn("public MailSettings(string host, int port)", out, report)
            self.assertIn("public string Host { get; init; }", out, report)
            self.assertNotIn("_secret", out, "only the public surface")
        out = self.inject("x.cs(5,3): error CS1061: 'MailSettings' does not contain a definition for 'Timeout'")
        self.assertIn("`Timeout` is not among the members listed above", out)
        self.assertIn("def parse(self):", self.inject("AttributeError: 'Parser' object has no attribute 'run'"))

    def test_nothing_is_invented_for_an_unknown_type(self):
        out = self.inject("error CS0246: The type or namespace name 'Nonexistent' could not be found")
        self.assertNotIn("add `using", out)
        self.assertNotIn("declares", out)

    def test_the_note_keeps_the_context_inside_its_budget(self):
        from flowlib import triage
        members = "".join(f"    def method_{i:02d}(self, argument_one, argument_two):\n        return {i}\n" for i in range(1, 25))
        write(Path(self.cfg.root) / "src" / "big.py", "class Big:\n" + members)
        sh(["git", "add", "-A"], self.cfg.root)
        filler = "".join(f"\ntests/SomeFolder/ALongTestFileName{i}.py(12{i},45): error: something went wrong on this rather long line" for i in range(2))
        report = "AttributeError: 'Big' object has no attribute 'nope'" + filler  # a real build prints several long error lines
        out = self.inject(report)
        rule = triage.rule_note("compile", report)
        note = triage.combine_notes([rule + "\nCONTEXT (looked up by the runner):\n" + out])
        self.assertIn("def method_18(", note, "the surface of a large type must survive the note's size bound")
        self.assertLessEqual(len(note), 2100 + 20)


class InSessionLookup(unittest.TestCase):
    """The same facts reach the worker in the TURN where the error appears (the result of `check`), not only in the next attempt's note, and
    the stack profile adds the known remedy of an error signature."""

    def setUp(self):
        self.proj = make_project()
        write(self.proj / "src" / "helpers.py", "class Parser:\n    def __init__(self, text):\n        self.text = text\n    def parse(self):\n        return 1\n")
        sh(["git", "add", "-A"], self.proj)
        sh(["git", "commit", "-q", "-m", "helpers"], self.proj)

    def tool(self, results, **cfg):
        """t_check over canned check results; returns the list of tool outputs."""
        from unittest import mock
        with FlowlibIn(self.proj):
            from flowlib import wtools
            from flowlib.config import Cfg
            from flowlib.steps import Steps

            class R:
                def __init__(self, text, ok):
                    self.passed, self._t = ok, text

                def text(self):
                    return self._t
            c = Cfg(self.proj)
            for k, v in cfg.items():
                c.data.setdefault("worker", {})[k] = v
            pol = wtools.Policy(c, Steps.load(c.steps_file).get("S01"), [])
            feed = iter(results)
            with mock.patch.object(wtools, "run_check", lambda *a, **k: R(*next(feed))):
                return [wtools.t_check(pol, {"filter": "tests/test_tok.py"}) for _ in results]

    FAIL = ("RESULT: FAIL tests=1 failures=1\nNameError: name 'Parser' is not defined", False)

    def test_a_failed_check_carries_the_declaration_and_the_import(self):
        out = self.tool([self.FAIL])[0]
        self.assertIn("CONTEXT (looked up by the runner", out)
        self.assertIn("`from helpers import Parser`", out)

    def test_a_passing_check_gets_nothing_and_the_same_text_is_not_repeated_at_once(self):
        outs = self.tool([("RESULT: PASS tests=3 failures=0", True), self.FAIL, self.FAIL, self.FAIL, self.FAIL])
        self.assertNotIn("CONTEXT", outs[0])
        self.assertIn("CONTEXT", outs[1])
        self.assertNotIn("CONTEXT", outs[2], "the model has just seen it")
        self.assertNotIn("CONTEXT", outs[3])
        self.assertIn("CONTEXT", outs[4], "after a few checks it is shown again (the old output was trimmed from the history)")

    def test_it_can_be_switched_off(self):
        self.assertNotIn("CONTEXT", self.tool([self.FAIL], inject_context=False)[0])

    def test_the_profile_adds_the_remedy_of_a_known_error_signature(self):
        proj = make_project(stack="dotnet")
        with FlowlibIn(proj):
            from flowlib import context
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            hints = context.profile_hints(cfg, "System.IO.DirectoryNotFoundException: Could not find a part of the path "
                                               "'C:\\\\x\\\\bin\\\\Debug\\\\net10.0\\\\src\\\\Views\\\\A.xaml'.")
            self.assertEqual(1, len(hints), hints)
            self.assertIn("repo-root helper", hints[0])
            self.assertEqual([], context.profile_hints(cfg, "System.IO.DirectoryNotFoundException: Could not find 'D:\\\\data\\\\a.txt'"))
            both = context.profile_hints(cfg, "x.cs(3,1): error CS8618: Non-nullable property\nxUnit2013: Do not use Assert.Equal() to check for collection size")
            self.assertEqual(2, len(both))
            self.assertTrue(context.inject(cfg, None, "error CS8618: Non-nullable").startswith("CS8618:"), "inject() leads with the remedy")


class DeliverablesNote(unittest.TestCase):
    def test_files_the_attempt_never_created_are_named_in_the_next_note(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import triage
            from flowlib.config import Cfg
            from flowlib.steps import Steps
            cfg = Cfg(proj)
            step = Steps.load(cfg.steps_file).get("S01")
            note = triage.missing_deliverables(cfg, step)
            self.assertIn("DELIVERABLE MISSING: src/tok.py, tests/test_tok.py", note)
            write(proj / "src" / "tok.py", TOK)
            note = triage.missing_deliverables(cfg, step)
            self.assertIn("tests/test_tok.py", note)
            self.assertNotIn("src/tok.py", note)
            write(proj / "tests" / "test_tok.py", TEST)
            self.assertEqual("", triage.missing_deliverables(cfg, step))

    def test_the_autopilot_puts_it_at_the_top_of_the_hint(self):
        proj = make_project()
        r = flow(proj, "autopilot", env={"FAKE_MODE": "fail"})  # writes only src/junk.py
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        hint = (proj / "tmp" / "flow" / "S01-attempt1.note.md").read_text(encoding="utf-8")
        self.assertTrue(hint.startswith("DELIVERABLE MISSING:"), hint[:200])


class ProviderLimits(unittest.TestCase):
    """Root cause: Gemini's free tier died on 503 "high demand" and then on a daily 429 ("retry in ~13h"); each death burned an attempt."""

    def test_classification(self):
        from flowlib.agentcli import provider_limit as pl
        self.assertEqual("transient", pl("[API Error: 503 The model is overloaded due to high demand. Please try again later.]"))
        self.assertEqual("transient", pl("429 rate limit exceeded, please retry in 45s"))
        self.assertEqual("transient", pl("status: UNAVAILABLE"))
        self.assertEqual("exhausted", pl("RetryableQuotaError: You have exhausted your daily quota. Your quota will reset after 13h 2m. [429]"))
        self.assertEqual("exhausted", pl("Quota exceeded for metric GenerateRequestsPerDayPerProjectPerModel 429"))
        self.assertEqual("", pl("the quota feature of this project failed to compile"), "a word in the agent's own text is not a provider limit")
        self.assertEqual("", pl("agent: done"))

    def test_the_pause_follows_the_providers_own_hint(self):
        from flowlib.agentcli import retry_pause as rp

        class C:
            def get(self, k, d=None):
                return {"escalation.quota_wait_sec": 7}.get(k, d)
        self.assertEqual(7, rp(C(), "503 high demand"))
        self.assertEqual(50, rp(C(), "429 rate limit: please retry in 45s"))
        self.assertEqual(85, rp(C(), "RESOURCE_EXHAUSTED retry in 1m 20s"))
        self.assertEqual(600, rp(C(), "retry in 5000s"), "capped")

    def esc(self, mode, **esc):
        cfg = {"escalation": {"enabled": True, "backend": "agent_cli", "timeout_sec": 60, "quota_wait_sec": 0,
                              "cmd": [sys.executable, str(FAKE_AGENT), "{prompt}"], **esc},
               "autopilot": {"runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["escalation"], "auto_split": False,
                             "review": False, "red_check": False}}
        proj = make_project(flow_cfg=cfg)
        return proj, flow(proj, "run", "S01", "--role", "escalation", env={"FAKE_AGENT": mode})

    def runs(self, proj):
        return int((proj / "tmp" / "flow" / "agent-runs.txt").read_text(encoding="utf-8"))

    def test_a_transient_limit_is_retried_after_a_pause(self):
        proj, r = self.esc("quota_once")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("RUNNER: PASS", r.stdout)
        self.assertEqual(2, self.runs(proj))
        self.assertIn("provider limit", r.stdout)
        log = (proj / "tmp" / "flow" / "S01-escalation.log").read_text(encoding="utf-8")
        self.assertIn("=== session 1", log)
        self.assertIn("=== session 2", log)

    def test_a_transient_limit_that_never_clears_ends_as_llm_down_not_as_a_failed_attempt(self):
        proj, r = self.esc("quota_always", quota_retries=2)
        self.assertEqual(4, r.returncode, r.stdout + r.stderr)
        self.assertIn("RUNNER: LLM_DOWN", r.stdout)
        self.assertEqual(3, self.runs(proj), "one try plus two retries")
        self.assertIn("after 2 retries", r.stdout)

    def test_an_exhausted_quota_is_not_retried(self):
        proj, r = self.esc("exhausted")
        self.assertEqual(4, r.returncode, r.stdout + r.stderr)
        self.assertEqual(1, self.runs(proj))
        self.assertIn("quota exhausted", r.stdout)
        self.assertIn("wait for the reset", r.stdout)

    def test_the_autopilot_halts_clearly_and_keeps_what_the_agent_wrote(self):
        cfg = {"escalation": {"enabled": True, "backend": "agent_cli", "timeout_sec": 60, "quota_wait_sec": 0,
                              "cmd": [sys.executable, str(FAKE_AGENT), "{prompt}"]},
               "autopilot": {"attempt_plan": ["escalation"], "auto_split": False, "review": False, "red_check": False}}
        m = MockLLM()  # the autopilot pings its worker endpoint before the first step: a local mock keeps the test independent of a real Ollama
        self.addCleanup(m.close)
        cfg["worker"] = {"backend": "ollama", "base_url": m.url, "model": "mock"}
        proj = make_project(flow_cfg=cfg)
        r = flow(proj, "autopilot", env={"FAKE_AGENT": "exhausted"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        stop = (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8")
        self.assertIn("provider limit", stop)
        self.assertIn("quota exhausted", stop)
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip(), "rolled back")
        self.assertTrue((proj / "tmp" / "flow" / "S01-attempt1-work" / "files" / "src" / "tok.py").is_file(),
                        "the partial work written before the quota died is recoverable")

    def test_an_ordinary_agent_failure_is_still_a_failure(self):
        proj, r = self.esc("fail")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("RUNNER: FAIL", r.stdout)


if __name__ == "__main__":
    unittest.main()
