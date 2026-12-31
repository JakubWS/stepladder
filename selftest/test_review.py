"""Regression tests for the findings of the external review of v2.6.0 (review_hydrogen.md). Every claim of the review was checked against the code
first; these tests pin the ones that were real (a few claims were not: they are listed in CHANGELOG 2.6.1). Linux only: what concerns Windows
(.cmd wrappers, console windows, drive letters) is tested through the pure logic or by faking the platform, never by a real Windows run."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

from fixtures_tok import TEST, TOK
from helpers import HERE, PLAN, TEMPLATE, flow, make_project, sh
from mock_llm import MockLLM
from test_advisor import FAKE_ADVICE, adv_project, calls, records
from test_supervision import FlowlibIn, spec_project

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"


class ManualRunWithSpecTests(unittest.TestCase):
    """2.2: a manual `flow run` on a step whose only tests are Spec-tests ended in `GATE: no test file was created or changed`: the session baseline
    ("already dirty before the worker started") was taken AFTER the frozen tests had been copied into the tree, so they counted as carried over."""

    def test_the_installed_spec_tests_are_judged_not_carried_over(self):
        m = MockLLM(script=[{"calls": [("write_file", {"path": "src/tok.py", "content": TOK})]},
                            {"calls": [("check", {"filter": "tests/test_spec_tok.py"})]},
                            {"calls": [("finish", {"summary": "done"})]}])
        self.addCleanup(m.close)
        proj = spec_project(worker={"backend": "ollama", "base_url": m.url, "model": "mock", "llm_fail_limit": 1})
        r = flow(proj, "run", "S01")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        r = flow(proj, "gates", "S01")
        self.assertEqual(0, r.returncode, "the frozen test is part of the step's change:\n" + r.stdout + r.stderr)
        self.assertNotIn("no test file was created or changed", r.stdout)
        self.assertNotIn("not judged", r.stdout)


FAKE_DOWN = HERE / "fake_runner_down.py"


def tmpf(proj, name):
    return proj / "tmp" / "flow" / name


def set_cfg(proj, **sections):
    """Merge `sections` into AGENT/flow.json (one level deep) and commit it (the autopilot wants a clean tree)."""
    p = proj / "AGENT" / "flow.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    for k, v in sections.items():
        cfg[k] = dict(cfg.get(k, {}), **v)
    p.write_text(json.dumps(cfg), encoding="utf-8")
    sh(["git", "add", "-A"], proj)
    sh(["git", "commit", "-q", "-m", "config"], proj)


class RestartKeepsTheEvidence(unittest.TestCase):
    """2.1: a run that is started again after a stop numbered its attempts from 1 again. It overwrote `Sxx-attempt1..` of the earlier run, left the
    higher numbers of the earlier run next to the new ones (the advisor was shown the OLD "newest" attempt) and mixed the saved files of both runs."""

    def stopped_twice(self):
        proj = adv_project(plan=("worker", "worker"), advisor={"mode": "off"})
        env = {"FAKE_NEEDS": "never"}
        self.assertEqual(1, flow(proj, "autopilot", env=env).returncode)
        return proj, env

    def test_a_second_run_continues_the_numbering_and_leaves_the_first_run_alone(self):
        proj, env = self.stopped_twice()
        first = {n: tmpf(proj, n).read_text(encoding="utf-8") for n in ("S01-attempt1.log", "S01-attempt2.log", "S01-attempt1.report.txt")}
        saved = (tmpf(proj, "S01-attempt1-work") / "work.patch").read_bytes()
        self.assertEqual(1, flow(proj, "autopilot", env=env).returncode)
        for name, text in first.items():
            self.assertEqual(text, tmpf(proj, name).read_text(encoding="utf-8"), f"{name} of the first run was overwritten")
        self.assertEqual(saved, (tmpf(proj, "S01-attempt1-work") / "work.patch").read_bytes())
        for n in (3, 4):
            self.assertTrue(tmpf(proj, f"S01-attempt{n}.log").exists(), f"attempt {n} of the second run")
            self.assertTrue((tmpf(proj, f"S01-attempt{n}-work") / "work.patch").exists())
        rows = [json.loads(l) for l in tmpf(proj, "attempts.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([1, 2, 3, 4], [r["attempt"] for r in rows if r["step"] == "S01"], "one row per attempt, no duplicated numbers")

    def test_the_advisor_is_shown_the_newest_attempt_not_a_stale_report_of_the_first_run(self):
        proj = adv_project(plan=("worker",) * 5, advisor={"mode": "off"})
        env = {"FAKE_NEEDS": "never", "FAKE_ADVISOR": "hint"}
        self.assertEqual(1, flow(proj, "autopilot", env=env).returncode)
        self.assertTrue(tmpf(proj, "S01-attempt5.report.txt").exists())
        set_cfg(proj, advisor={"mode": "auto", "rounds": 1}, autopilot={"attempt_plan": ["worker"]})
        self.assertEqual(1, flow(proj, "autopilot", env=env).returncode)  # attempt 6 fails, the advisor is asked, attempt 7 fails
        pack = tmpf(proj, "S01-blocker.md").read_text(encoding="utf-8")
        listed = [l for l in pack.splitlines() if l.startswith("- attempt ")]
        self.assertTrue(listed, pack)
        self.assertTrue(listed[-1].startswith("- attempt 6 "), "the newest attempt is last (it got attempt 1 before, then the stale 5 was last):\n" + "\n".join(listed))

    def test_a_saved_work_dir_holds_only_the_current_files(self):
        from flowlib import gitx
        repo = Path(tempfile.mkdtemp(prefix="flowsave_"))
        self.addCleanup(shutil.rmtree, str(repo), True)
        sh(["git", "init", "-q"], repo)
        (repo / "keep.txt").write_text("x\n", encoding="utf-8")
        sh(["git", "add", "-A"], repo)
        sh(["git", "-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "-m", "base"], repo)
        dest = repo / "saved"
        (dest / "files" / "src").mkdir(parents=True)
        (dest / "files" / "src" / "Old.cs").write_text("from an earlier save\n", encoding="utf-8")
        (repo / "New.cs").write_text("current\n", encoding="utf-8")
        gitx.save_work(repo, dest)
        self.assertTrue((dest / "files" / "New.cs").is_file())
        self.assertFalse((dest / "files" / "src" / "Old.cs").exists(), "the earlier save must not leak into this one")


class AdviceIsNotUsedUpByAnAttemptThatNeverRan(unittest.TestCase):
    """2.1: the advice of `flow advise` was marked as tried BEFORE the attempt started. When the worker endpoint was down (the attempt halts the run)
    the advice was gone although no coder had seen it."""

    def test_the_pending_advice_survives_a_stop_because_the_endpoint_was_down(self):
        proj = adv_project(plan=("worker", "worker"), runner=FAKE_DOWN, advisor={"mode": "off"})
        self.assertEqual(1, flow(proj, "autopilot", env={"FAKE_DOWN": "1"}).returncode)
        set_cfg(proj, advisor={"mode": "auto", "rounds": 3})
        r = flow(proj, "advise", "S01", env={"FAKE_ADVISOR": "hint"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        r = flow(proj, "autopilot", env={"FAKE_DOWN": "1"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("the first attempt of S01 starts with the advice", r.stdout)
        self.assertEqual([], [x for x in json.loads("[" + ",".join(tmpf(proj, "blockers.jsonl").read_text(encoding="utf-8").splitlines()) + "]")
                              if "tried" in x], "no coder has seen the advice yet")
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint"})  # the endpoint is back
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("the first attempt of S01 starts with the advice", r.stdout)
        seen = [p for p in tmpf(proj, ".").glob("S01-advice-seen-*.txt") if "SUPERVISOR ADVICE" in p.read_text(encoding="utf-8")]
        self.assertTrue(seen, "the coder that finally ran got the advice")


def plain_step(i, dep=None):
    low = i.lower()
    return (f"## {i} Tokenizer copy {i}\nKind: code\nGoal: tokenize arithmetic strings.\n"
            f"Files: `src/t_{low}.py` (new), `tests/test_t_{low}.py` (new)\n" + (f"Depends: {dep}\n" if dep else "")
            + "Tests:\n1. tokenize(\"a+b\") == [\"a\", \"+\", \"b\"]\n2. tokenize(\"12 * 3\") == [\"12\", \"*\", \"3\"]\n3. tokenize(\"\") == []\n"
            f"Success: PASS, tests >= 3\nCommand: `flow check --filter tests/test_t_{low}.py`\nGuard: `\"12 * 3\"`\n")


class StepIdsAreOrderedByNumber(unittest.TestCase):
    """2.3: `flow amend --add` (and `flow change`) wrote the new sections in the order of a STRING sort: S100 and S101 before S99, so the plan
    failed its own lint ("S100 depends on S99, which is not earlier")."""

    def test_the_ids_order_is_numeric_with_the_suffix_after_the_number(self):
        from flowlib.amend import id_order
        self.assertEqual(["S9", "S10", "S99", "S100", "S101"], id_order(["S101", "S9", "S100", "S10", "S99"]))
        self.assertEqual(["S12", "S12a", "S12b", "S13"], id_order(["S13", "S12b", "S12", "S12a"]))

    def test_adding_s99_s100_s101_keeps_them_in_that_order(self):
        proj = make_project()
        f = proj / "more.md"
        f.write_text("\n".join([plain_step("S101", "S100"), plain_step("S99"), plain_step("S100", "S99")]), encoding="utf-8")
        r = flow(proj, "amend", "--add", str(f))
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        text = (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8")
        import re
        self.assertEqual(["S01", "S99", "S100", "S101"], re.findall(r"^- \[ \] (S\d+) ", text, re.M), "the index")
        self.assertEqual(["S01", "S99", "S100", "S101"], re.findall(r"^## (S\d+) ", text, re.M), "the sections")


class GeneratedGuiFixCasesPassTheLint(unittest.TestCase):
    """2.4: the test case `proofix` writes for an expectation with `contains` / `matches` ("`lbl` text matches '^\\d+$'") had no word the plan lint
    accepts as "states an expected result", so the GUI fix step did not lint and the repair loop stopped ("the generated fix step does not lint")."""

    def cases(self, op, val):
        from flowlib import proofix, proofspec
        from test_proof import SCENARIO
        d = json.loads(json.dumps(SCENARIO))
        d["app"] = {"exe": "a", "window": {"title": "My App"}}
        for a in d["actions"]:
            if a.get("do") == "expect":
                for k in ("equals", "not_equals", "contains", "matches"):
                    a.pop(k, None)
                a[op] = val
        sc = proofspec.Scenario(Path("AGENT/scenarios/P01-x.json"), d)
        n = [i + 1 for i, a in enumerate(d["actions"]) if a.get("do") == "expect"][0]
        o = {"id": "P01", "kind": "expectation", "failed_action": n, "message": f"expected `lblStatus` text {op} 'x', got 'Idle'", "target": "btnStart"}
        return proofix.cases_and_guard(sc, o)[1]

    def test_every_operator_gives_cases_that_state_an_expected_result(self):
        from flowlib import lint
        for op, val in (("equals", "Running"), ("not_equals", "Idle"), ("contains", "Run"), ("matches", "^\\d+$")):
            cases = self.cases(op, val)
            self.assertTrue(cases, op)
            for c in cases:
                self.assertTrue(lint.EXPECT_RX.search(c), f"{op}: {c}")

    def test_a_plain_use_of_the_word_is_still_not_an_expected_result(self):
        from flowlib import lint
        self.assertFalse(lint.EXPECT_RX.search("the function contains a loop over the tokens"))
        self.assertFalse(lint.EXPECT_RX.search("it matches the tokens somehow"))
        self.assertTrue(lint.EXPECT_RX.search("`lbl` text contains 'Run'"))


TWO_CMD_PLAN = """# STEPS

- [ ] S01 Positive

---

## S01 Positive
Kind: code
Goal: tell positive numbers.
Files: `src/pos.py` (new), `tests/test_pos_weak.py` (new)
Spec-tests: `tests/test_spec_pos.py`
Tests:
1. is_pos(3) == True
2. is_pos(0) == False
3. is_pos(-3) == False
4. is_pos(1) == True
Success: PASS, tests >= 4
Command: `flow check --filter tests/test_pos_weak.py`, `flow check --filter tests/test_spec_pos.py`
Guard: `is_pos`
"""
POS = "def is_pos(n):\n    return n > 0\n"
POS_WEAK = ("import unittest\n\nfrom src.pos import is_pos\n\n\nclass TestPosWeak(unittest.TestCase):\n"
            "    def test_a(self):\n        self.assertTrue(is_pos(3))\n        self.assertTrue(is_pos(9))\n\n"
            "    def test_b(self):\n        self.assertIsInstance(is_pos(2), bool)\n        self.assertIsInstance(is_pos(0), bool)\n")
POS_SPEC = ("import unittest\n\nfrom src.pos import is_pos\n\n\nclass TestPosSpec(unittest.TestCase):\n"
            "    def test_a(self):\n        self.assertTrue(is_pos(1))\n        self.assertFalse(is_pos(0))\n\n"
            "    def test_b(self):\n        self.assertFalse(is_pos(-3))\n        self.assertTrue(is_pos(7))\n")


def two_command_project(plan=TWO_CMD_PLAN, **cfg):
    proj = make_project(plan=plan, flow_cfg=dict(cfg) or None)
    d = proj / "AGENT" / "spec-tests" / "S01" / "tests"
    d.mkdir(parents=True)
    (d / "test_spec_pos.py").write_text(POS_SPEC, encoding="utf-8")
    sh(["git", "add", "-A"], proj)
    sh(["git", "commit", "-q", "-m", "spec tests"], proj)
    assert flow(proj, "plan-approve").returncode == 0
    # what a finished attempt leaves in the tree: the code, the worker's own test file and the installed frozen tests
    (proj / "src" / "pos.py").write_text(POS, encoding="utf-8")
    (proj / "tests" / "test_pos_weak.py").write_text(POS_WEAK, encoding="utf-8")
    (proj / "tests" / "test_spec_pos.py").write_text(POS_SPEC, encoding="utf-8")
    return proj


class SeveralCheckCommandsInOneStep(unittest.TestCase):
    """2.5: the planner prompt asks for one `flow check --filter` per test file when a step has its own tests AND Spec-tests. The gate counted the
    executed tests of the LAST command only ("only 2 tests were executed, need at least 4") and the mutation gate ran only the FIRST filter, so a
    strong frozen test was never held against the mutants of a step whose first command was a weak own test file."""

    def test_the_executed_tests_of_all_check_commands_are_added_up(self):
        proj = two_command_project()
        r = flow(proj, "gates", "S01")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("4 executed", r.stdout)
        self.assertNotIn("were executed for the step command", r.stdout)

    def test_a_step_that_really_runs_too_few_tests_is_still_refused(self):
        proj = two_command_project(plan=TWO_CMD_PLAN.replace("tests >= 4", "tests >= 6"))
        r = flow(proj, "gates", "S01")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"changed test files have 4 test cases, step requires at least 6|only 4 tests were executed")

    def test_every_filter_of_the_step_is_listed_in_order_without_repeats(self):
        from flowlib import mutate
        from flowlib.steps import Steps
        step = Steps(TWO_CMD_PLAN).get("S01")
        self.assertEqual(["tests/test_pos_weak.py", "tests/test_spec_pos.py"], mutate.step_filters(step))
        self.assertEqual("tests/test_pos_weak.py", mutate.step_filter(step))

    def test_the_mutants_are_held_against_the_strong_second_command_too(self):
        proj = two_command_project(mutation={"mode": "fail", "min_valid": 1, "min_score": 0.6})
        r = flow(proj, "mutate", "S01")
        self.assertEqual(0, r.returncode, "the weak first file alone lets the mutants live, the frozen second file kills them:\n" + r.stdout + r.stderr)
        self.assertIn("survived 0", r.stdout)


FAKE_CLI = HERE / "fake_cli_echo.py"


class CliThatReadsStdin(unittest.TestCase):
    """2.6: `llm._cli_stdin` called subprocess.run itself: no PATH/PATHEXT resolution (`gemini` is `gemini.cmd` on Windows), no project directory,
    no process-TREE kill on a timeout, and a `{prompt}` left in the command of a preset made for `prompt_via: arg` was sent as the literal text."""

    def setUp(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))

    def test_stdin_mode_runs_through_proc_run_in_the_project_with_the_prompt_on_stdin(self):
        from flowlib import llm
        here = Path(tempfile.mkdtemp(prefix="flowcli_"))
        self.addCleanup(shutil.rmtree, str(here), True)
        code, out = llm._cli_stdin({"timeout_sec": 30, "_cwd": str(here)}, [sys.executable, str(FAKE_CLI), "--flag"], "the prompt\nwith two lines")
        self.assertEqual(0, code, out)
        out = out.replace("\r\n", "\n")  # a Windows child ends its lines with CRLF
        self.assertIn(f"CWD={here.resolve()}", out)
        self.assertIn("STDIN=the prompt\nwith two lines", out)
        self.assertIn("ARGV=--flag\n", out)

    def test_a_leftover_prompt_placeholder_is_not_sent_as_text(self):
        from flowlib import llm
        self.assertEqual(["gemini", "--approval-mode", "auto_edit"], llm.stdin_argv(["gemini", "--approval-mode", "auto_edit", "-p", "{prompt}"]))
        self.assertEqual(["gemini", "-m", "x"], llm.stdin_argv(["gemini", "-m", "x", "{prompt}"]))
        self.assertEqual(["gemini", "-m", "x"], llm.stdin_argv(["gemini", "-m", "x"]))
        code, out = llm._cli_stdin({"timeout_sec": 30}, [sys.executable, str(FAKE_CLI), "-p", "{prompt}"], "hello")
        self.assertEqual(0, code, out)
        out = out.replace("\r\n", "\n")
        self.assertNotIn("{prompt}", out)
        self.assertIn("ARGV=\n", out)

    def test_a_cli_backend_runs_in_the_project_not_in_the_shell_directory(self):
        from flowlib import llm
        proj = make_project()
        from flowlib.config import Cfg
        cfg = Cfg(proj)
        self.assertEqual(str(cfg.root), llm.role_cfg(cfg, "supervisor")["_cwd"])
        self.assertEqual(str(cfg.root), llm.role_cfg(cfg, "escalation")["_cwd"])
        rc = {"backend": "cli", "cmd": [sys.executable, str(FAKE_CLI)], "prompt_via": "stdin", "timeout_sec": 30, "retries": 1, "_cwd": str(proj)}
        out = llm._cli(rc, [{"role": "user", "content": "review this"}])
        self.assertIn(f"CWD={proj.resolve()}", out)
        self.assertIn("STDIN=review this", out)

    def test_a_timeout_kills_the_whole_process_tree(self):
        from flowlib import llm
        marker = Path(tempfile.mkdtemp(prefix="flowtree_")) / "grandchild.txt"
        self.addCleanup(shutil.rmtree, str(marker.parent), True)
        old = os.environ.get("FAKE_TREE")
        os.environ["FAKE_TREE"] = str(marker)
        try:
            code, out = llm._cli_stdin({"timeout_sec": 1}, [sys.executable, str(FAKE_CLI)], "x")
        finally:
            os.environ.pop("FAKE_TREE", None) if old is None else os.environ.__setitem__("FAKE_TREE", old)
        self.assertEqual(124, code, out)
        import time
        time.sleep(4.5)
        self.assertFalse(marker.exists(), "the grandchild of the CLI survived the timeout")


class CmdWrappersOnWindows(unittest.TestCase):
    """2.6: a CLI installed by npm is a `.cmd` file: it runs through cmd.exe, which cuts a command line at 8191 characters and ACTS on & | < > ^ %VAR%
    and quotes inside the arguments. A prompt with code must not travel that way. Linux only: the platform is faked, nothing here starts a process."""

    def setUp(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib import proc
        self.proc, self.was = proc, proc.IS_WIN
        self.addCleanup(setattr, proc, "IS_WIN", self.was)

    def test_a_prompt_with_code_in_the_argv_of_a_cmd_wrapper_is_refused_with_the_remedy(self):
        self.proc.IS_WIN = True
        why = self.proc.cmd_wrapper_problem(["gemini.cmd", "-p", "line one\nline two"])
        self.assertIn("stdin", why)
        for text in ("a & b", "x | y", "echo %PATH%", 'say "hi"', "a > b", "x" * 8000):
            self.assertTrue(self.proc.cmd_wrapper_problem(["gemini.CMD", "-p", text]), text)

    def test_what_cmd_exe_leaves_alone_and_other_programs_are_not_touched(self):
        self.proc.IS_WIN = True
        self.assertEqual("", self.proc.cmd_wrapper_problem(["gemini.cmd", "-p", "Read the file tmp/flow/S01-blocker.md and follow it. Do not modify any file."]))
        self.assertEqual("", self.proc.cmd_wrapper_problem(["gemini.exe", "-p", "a & b\nc"]), "an .exe takes its arguments as they are")
        self.proc.IS_WIN = False
        self.assertEqual("", self.proc.cmd_wrapper_problem(["gemini.cmd", "-p", "a & b\nc"]), "only Windows has this problem")

    def test_the_cli_backend_refuses_before_it_starts_anything(self):
        from flowlib import llm
        self.proc.IS_WIN = True
        rc = {"backend": "cli", "cmd": ["gemini.cmd", "-p", "{prompt}"], "prompt_via": "arg", "retries": 1}
        with self.assertRaises(llm.LLMError) as e:
            llm._cli(rc, [{"role": "user", "content": "FILE a.py\n1: x = 1 & 2\n"}])
        self.assertIn('prompt_via to "stdin"', str(e.exception))


class LogPathsOfWindows(unittest.TestCase):
    """2.7: `dotnet build` prints `C:\\Users\\jan\\proj\\src\\Foo.cs(12,5): error CS1061`. The path pattern started behind `C:`, so the code window of the failure
    brief was never built; a case-sensitive root comparison would have lost `c:\\users\\...` too. A new file the worker has just written was not in
    `git ls-files`, so the type lookup of the worker's own `check` feedback could not find its declaration. Pure logic, runs on Linux."""

    def setUp(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))

    def refs(self, text):
        from flowlib import brief
        return [m for rx in brief._REFS for m in rx.findall(text)]

    def test_msbuild_gradle_and_node_paths_with_a_drive_are_found_whole(self):
        self.assertEqual([("C:\\Users\\jan\\proj\\src\\Foo.cs", "12")], self.refs("C:\\Users\\jan\\proj\\src\\Foo.cs(12,5): error CS1061: no member"))
        self.assertEqual([("D:/work/app/src/index.ts", "7")], self.refs("    at D:/work/app/src/index.ts:7"))
        self.assertEqual([("C:\\Program Files\\App\\src\\Foo.cs", "44")], self.refs("at C:\\Program Files\\App\\src\\Foo.cs:44"))
        self.assertEqual([("src/foo.py", "12")], self.refs("src/foo.py:12: bad"), "relative paths work as before")

    def test_the_path_is_made_relative_to_the_project_whatever_the_case_or_the_slashes(self):
        from flowlib.brief import rel_in_root
        root = "C:\\Users\\jan\\proj"
        self.assertEqual("src/Foo.cs", rel_in_root("c:\\users\\JAN\\proj\\src\\Foo.cs", root))
        self.assertEqual("src/Foo.cs", rel_in_root("C:/Users/jan/proj/src/Foo.cs", root))
        self.assertEqual("src/Foo.cs", rel_in_root("src\\Foo.cs", root))
        self.assertEqual("src/Foo.cs", rel_in_root("/srv/p/src/Foo.cs", "/srv/p"))

    def test_a_path_outside_the_project_is_never_turned_into_a_window(self):
        from flowlib.brief import rel_in_root
        root = "C:\\Users\\jan\\proj"
        for outside in ("C:\\Users\\jan\\other\\x.cs", "C:\\Users\\jan\\proj2\\x.cs", "D:\\proj\\x.cs", "..\\x.cs", "src/../../x.cs", "/etc/passwd"):
            self.assertIsNone(rel_in_root(outside, root), outside)
        self.assertIsNone(rel_in_root("/srv/p2/x.py", "/srv/p"), "a sibling directory with the same prefix")

    def test_code_windows_reads_only_files_of_the_project(self):
        from flowlib import brief
        from flowlib.config import Cfg
        proj = make_project()
        (proj / "src" / "foo.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
        outside = Path(tempfile.mkdtemp(prefix="flowout_"))
        self.addCleanup(shutil.rmtree, str(outside), True)
        (outside / "secret.py").write_text("token = 'do not send me to a cloud model'\n", encoding="utf-8")
        try:
            (proj / "src" / "link.py").symlink_to(outside / "secret.py")
        except OSError:
            self.skipTest("no symlinks here")
        cfg = Cfg(proj)
        text = (f"{proj}/src/foo.py:2: x\n{outside}/secret.py:1: y\n../{outside.name}/secret.py:1: z\nsrc/link.py:1: w\n"
                "c:\\nowhere\\x.cs(3,1): error\n")
        got = brief.code_windows(cfg, text)
        self.assertEqual(1, len(got), got)
        self.assertIn("src/foo.py:2", got[0])
        self.assertNotIn("token", "".join(got))

    def test_the_type_lookup_sees_a_new_file_that_git_does_not_track_yet(self):
        from flowlib import context
        from flowlib.config import Cfg
        proj = make_project()
        (proj / "src" / "widget.py").write_text("class Widget:\n    def spin(self):\n        return 1\n", encoding="utf-8")
        found = context.find_definitions(Cfg(proj), "Widget")
        self.assertTrue(found and "src/widget.py:1" in found[0], found)


class PyLauncherInStepCommands(unittest.TestCase):
    """2.8: the builder offers `py` (the Windows launcher, often the only working interpreter) and a project can live under `C:\\Users\\First Last`, but
    the flow recognised only `python*` and an unquoted script path: such a `Command:` was run as a plain shell command (no flaky retry, no count of
    executed tests, `red-check` skipped it, `green-check` refused it) and the lint said there was no `flow check`."""

    CALLS = ["flow check --filter a", "python AGENT/tools/flow.py check --filter a", "python3 AGENT/tools/flow.py check --filter a",
             "py AGENT/tools/flow.py check --filter a", "py -3 AGENT\\tools\\flow.py check --filter a", "py -3.11 AGENT/tools/flow.py check --filter a",
             '"C:\\Program Files\\Python311\\python.exe" AGENT/tools/flow.py check --filter a',
             'python "C:\\Users\\First Last\\p\\AGENT\\tools\\flow.py" check --filter a', "AGENT/tools/flow.py check --filter a"]

    def setUp(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))

    def test_every_way_of_calling_the_flow_is_recognised(self):
        from flowlib import gates
        from flowlib.config import Cfg
        cfg = Cfg(make_project())
        for c in self.CALLS:
            argv = gates.flow_argv(cfg, c)
            self.assertIsNotNone(argv, c)
            self.assertEqual(["check", "--filter", "a"], argv[2:], c)

    def test_other_commands_are_still_not_the_flow(self):
        from flowlib import gates
        from flowlib.config import Cfg
        cfg = Cfg(make_project())
        for c in ("echo flow check", "pytester flow check", "make check", "python -m pytest tests", "py -3 -m pytest tests"):
            self.assertIsNone(gates.flow_argv(cfg, c), c)

    def test_the_lint_knows_the_launcher_too(self):
        from flowlib import lint
        for c in ("py -3 -m pytest tests", "py -m unittest", '"C:\\Python311\\python.exe" -m pytest', "python -m pytest"):
            self.assertTrue(lint.DIRECT_TOOLS.match(c), c)

    def test_a_step_with_a_py_command_lints_clean_and_its_tests_are_counted(self):
        plan = PLAN.replace("`flow check --filter tests/test_tok.py`", "`py -3 AGENT/tools/flow.py check --filter tests/test_tok.py`")
        proj = make_project(plan=plan)
        r = flow(proj, "lint")
        self.assertNotIn("no `flow check", r.stdout)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
        (proj / "tests" / "test_tok.py").write_text(TEST, encoding="utf-8")
        r = flow(proj, "gates", "S01")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("3 executed", r.stdout, "the output of the check was parsed: it is a flow check")


class ThinkStrictLLM(MockLLM):
    """An Ollama that answers HTTP 400 to a textual `think` level for every model but gpt-oss (what the real one does)."""

    def validate(self, flavor, body):
        t = body.get("think")
        if isinstance(t, str) and not str(body.get("model", "")).startswith("gpt-oss"):
            return f'think value "{t}" is not supported for this model'
        return super().validate(flavor, body)


class ThinkLevelOfTheOneCardPreset(unittest.TestCase):
    """2.9: the one-card preset sets supervisor.think = "medium" (gpt-oss). `flow bench --model qwen3:14b` changed only the model name, so the
    other model answered HTTP 400 to every review and the bench measured nothing - the very command the preset's own notes recommend."""

    def setUp(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))

    def test_a_model_that_rejects_the_think_level_is_asked_again_without_it(self):
        from flowlib import llm
        m = ThinkStrictLLM(script=[{"content": "LGTM"}])
        self.addCleanup(m.close)
        rc = {"backend": "ollama", "base_url": m.url, "model": "qwen3:14b", "think": "medium", "request_timeout_sec": 20}
        out = llm.chat(rc, [{"role": "user", "content": "hi"}])
        self.assertEqual("LGTM", out["content"])
        self.assertTrue(m.requests and all("think" not in b for _, b in m.requests), m.requests)

    def test_gpt_oss_keeps_its_level_and_a_real_error_is_not_swallowed(self):
        from flowlib import llm
        m = ThinkStrictLLM(script=[{"content": "ok"}])
        self.addCleanup(m.close)
        out = llm.chat({"backend": "ollama", "base_url": m.url, "model": "gpt-oss:20b", "think": "medium", "request_timeout_sec": 20}, [{"role": "user", "content": "hi"}])
        self.assertEqual("ok", out["content"])
        self.assertEqual("medium", m.requests[-1][1]["think"])
        m2 = MockLLM(handler=lambda body, n, flavor: {"status": 400})
        self.addCleanup(m2.close)
        with self.assertRaises(llm.LLMError):
            llm.chat({"backend": "ollama", "base_url": m2.url, "model": "qwen3:14b", "think": "medium", "request_timeout_sec": 20}, [{"role": "user", "content": "hi"}])

    def test_bench_drops_the_gpt_oss_level_for_another_model(self):
        from flowlib import bench
        from flowlib.config import Cfg
        proj = make_project()
        cfg = Cfg(proj)
        cfg.data["supervisor"].update({"model": "gpt-oss:20b", "think": "medium"})
        bench.bench_model(cfg, "qwen3:14b", say=lambda *_: None, cases=[])
        self.assertEqual("qwen3:14b", cfg.data["supervisor"]["model"])
        self.assertIsNone(cfg.data["supervisor"]["think"])
        cfg.data["supervisor"]["think"] = "high"
        bench.bench_model(cfg, "gpt-oss:120b", say=lambda *_: None, cases=[])
        self.assertEqual("high", cfg.data["supervisor"]["think"], "gpt-oss keeps its scale")


class FlowChangeDetails(unittest.TestCase):
    """2.11: `git status --porcelain` shows an untracked directory as `?? changes/`, so a request written to a NEW folder was reported as dirt and
    `flow change` refused to start; and a GUI scenario the planner renamed between two rounds was applied twice (two files, one scenario id)."""

    def test_a_request_in_a_new_untracked_folder_is_not_dirt(self):
        from test_change import REQUEST, finished, porcelain
        proj = finished(request=None)
        (proj / "changes").mkdir()
        (proj / "changes" / "fix.md").write_text(REQUEST, encoding="utf-8")
        self.assertIn("?? changes/", porcelain(proj))
        r = flow(proj, "change", "changes/fix.md", env={"FAKE_PLANNER": "good"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("CHANGE: OK", r.stdout)

    def test_other_dirt_is_still_refused_next_to_a_request_in_a_folder(self):
        from test_change import REQUEST, finished
        proj = finished(request=None)
        (proj / "changes").mkdir()
        (proj / "changes" / "fix.md").write_text(REQUEST, encoding="utf-8")
        (proj / "changes" / "notes.md").write_text("my other notes\n", encoding="utf-8")
        r = flow(proj, "change", "changes/fix.md", env={"FAKE_PLANNER": "good"})
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertIn("notes.md", r.stdout + r.stderr)

    def test_a_renamed_scenario_keeps_only_the_newest_file(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib import change as C
        d = Path(tempfile.mkdtemp(prefix="staged_"))
        self.addCleanup(shutil.rmtree, str(d), True)
        (d / "scenarios").mkdir()
        old, new, other = d / "scenarios" / "P02-old.json", d / "scenarios" / "P02-new.json", d / "scenarios" / "P03-x.json"
        for f, i in ((old, "P02"), (new, "P02"), (other, "P03")):
            f.write_text(json.dumps({"id": i, "title": f.name}), encoding="utf-8")
        os.utime(old, (1000, 1000))
        os.utime(new, (2000, 2000))
        st = C.staged(d)
        ignored = C.prune_scenarios(st)
        self.assertEqual(["P02-new.json", "P03-x.json"], sorted(st["scenarios"]))
        self.assertEqual(1, len(ignored))
        self.assertIn("P02-old.json", ignored[0])

    def test_a_scenario_without_an_id_field_is_grouped_by_the_prefix_of_its_name(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib import change as C
        self.assertEqual("P02", C.scenario_id("P02-anything.json", b"not json"))
        self.assertEqual("P07", C.scenario_id("whatever.json", json.dumps({"id": "P07"}).encode()))


class LongAgentSessionsAreNotAStall(unittest.TestCase):
    """2.10: `flow wait` calls a live autopilot STALLED when nothing in tmp/flow changed for `stall_sec`. An agent CLI session (advisor, escalation)
    wrote nothing for as long as its model chain and retries took, and `stall_sec` did not even know the agent timeouts. (The review's other claim of
    2.10, that a timed-out session skips the provider-limit check, is wrong: a timeout WITHOUT a result is checked like any other failure.)"""

    def setUp(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))

    def test_stall_sec_covers_the_longest_agent_wait(self):
        from flowlib import runstate
        from flowlib.config import Cfg
        cfg = Cfg(make_project())
        base = runstate.stall_sec(cfg)
        self.assertEqual(1980, base, "the default did not change")
        cfg.data["escalation"]["timeout_sec"] = 4000
        self.assertEqual(4180, runstate.stall_sec(cfg))
        cfg.data["escalation"]["timeout_sec"] = 100
        cfg.data["advisor"]["timeout_sec"] = 5000
        self.assertEqual(5180, runstate.stall_sec(cfg))
        cfg.data["watch"] = {"stall_sec": 77}
        self.assertEqual(77, runstate.stall_sec(cfg), "an explicit watch.stall_sec still wins")

    def test_every_launch_of_a_session_leaves_a_sign_of_life(self):
        from flowlib import agentcli
        from flowlib.config import Cfg
        proj = make_project()
        cfg = Cfg(proj)
        res = agentcli.session(cfg, "tmp/flow/x.md", "do it", say=lambda *_: None, produced=lambda out, before: True,
                               cmd=[sys.executable, str(FAKE_CLI)], timeout=30)
        self.assertEqual(0, res["code"], res)
        pulse = proj / "tmp" / "flow" / "agent-activity.json"
        self.assertTrue(pulse.is_file())
        self.assertIn("launching", json.loads(pulse.read_text(encoding="utf-8"))["what"])


class WindowsProcessHandling(unittest.TestCase):
    """The review's Windows findings that can be fixed and checked without Windows (3.1.1, 3.1.3, 3.1.4, 3.4.1): the platform is faked and every
    process call is a stub. What this does NOT prove: that Windows behaves as documented (todo.md, TARGET_MACHINE_PROMPT)."""

    def setUp(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib import proc
        self.proc = proc

    def test_every_child_gets_its_own_group_and_no_console_window(self):
        from unittest import mock
        seen = {}

        class P:
            returncode = 0
            pid = 1

            def __init__(self, cmd, **kw):
                seen.update(kw)

            def communicate(self, input=None, timeout=None):
                return b"ok", None

        with mock.patch.object(self.proc, "IS_WIN", True), mock.patch.object(self.proc.subprocess, "Popen", P):
            self.assertEqual((0, "ok"), self.proc.run(["x"], ".", 5))
        self.assertTrue(seen["creationflags"] & 0x08000000, "CREATE_NO_WINDOW")
        self.assertTrue(seen["creationflags"] & 0x00000200, "CREATE_NEW_PROCESS_GROUP")

    def test_the_command_line_of_a_pid_is_asked_once_not_every_poll(self):
        from unittest import mock
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(stdout="python AGENT/tools/flow.py autopilot\n")

        self.proc._CMDLINES.clear()
        with mock.patch.object(self.proc, "IS_WIN", True), mock.patch.object(self.proc.subprocess, "run", fake_run), \
                mock.patch.object(self.proc, "pid_alive", lambda pid: True):
            for _ in range(5):
                self.assertTrue(self.proc.is_ours(4242, "flow.py"))
            self.assertEqual(1, len(calls), "one PowerShell for five polls")
            later = time.time() + self.proc.CMDLINE_TTL + 1
            with mock.patch.object(self.proc.time, "time", lambda: later):
                self.proc.cmdline(4242)
            self.assertEqual(2, len(calls), "asked again after the TTL")
        self.proc._CMDLINES.clear()

    def test_a_dead_pid_is_not_answered_from_the_memory(self):
        from unittest import mock
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(stdout="something else\n")

        self.proc._CMDLINES.clear()
        alive = {"v": True}
        with mock.patch.object(self.proc, "IS_WIN", True), mock.patch.object(self.proc.subprocess, "run", fake_run), \
                mock.patch.object(self.proc, "pid_alive", lambda pid: alive["v"]):
            self.assertEqual("something else", self.proc.cmdline(77))
            alive["v"] = False
            self.proc.cmdline(77)
            self.assertEqual(2, len(calls))
        self.proc._CMDLINES.clear()

    def test_the_start_knows_whether_the_breakaway_from_the_hosts_job_worked(self):
        from unittest import mock
        out = Path(tempfile.mkdtemp(prefix="flowspawn_"))
        self.addCleanup(shutil.rmtree, str(out), True)

        def popen_factory(allow):
            class P:
                def __init__(self, argv, creationflags=0, **kw):
                    if creationflags & 0x01000000 and not allow:
                        raise PermissionError("access denied")
                    self.flags = creationflags
            return P

        for allow in (True, False):
            with mock.patch.object(self.proc, "IS_WIN", True), mock.patch.object(self.proc.subprocess, "Popen", popen_factory(allow)):
                p = self.proc.spawn_detached(["x"], str(out), {}, out / "o.txt")
            self.assertIs(allow, p.breakaway)
            self.assertTrue(p.flags & 0x08000000 and p.flags & 0x200, "no window, own group - with or without the breakaway")

    def test_flow_start_warns_when_the_host_does_not_allow_breakaway(self):
        import contextlib
        import io
        from types import SimpleNamespace
        from flowlib import runstate, waiter
        from flowlib.config import Cfg
        cfg = Cfg(make_project())
        runstate.write(cfg, {"run_id": "r1", "state": "running", "pid": 1, "step": "S01", "attempt": 1, "phase": "attempt", "t": "x", "t_epoch": 1.0})
        for breakaway, warned in ((False, True), (True, False)):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = waiter._confirm_start(cfg, SimpleNamespace(startup_timeout=5), SimpleNamespace(pid=1, breakaway=breakaway, poll=lambda: None), "r1", {})
            self.assertEqual(0, rc)
            self.assertEqual(warned, "could not break away" in buf.getvalue(), buf.getvalue())

    def test_git_is_asked_for_long_paths(self):
        from unittest import mock
        from flowlib import gitx
        seen = []

        def fake_run(cmd, **kw):
            seen.append(cmd)
            return mock.Mock(stdout="", returncode=0)

        with mock.patch.object(gitx.subprocess, "run", fake_run):
            gitx.git(".", "status")
        self.assertIn("core.longpaths=true", seen[0])


class SandboxImportsItsOwnCode(unittest.TestCase):
    """3.4.2: the sandbox of `flow change` / `flow green-check` is a COPY of the project; a package installed in editable mode (or a `src/` layout)
    was imported from the ORIGINAL directory, so the proof of a plan could be about code that never ran in the copy."""

    def test_the_copy_wins_over_an_installation_of_the_original(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib import proc
        base = Path(tempfile.mkdtemp(prefix="flowsb_"))
        self.addCleanup(shutil.rmtree, str(base), True)
        for where, value in (("orig", "original"), ("sandbox/src", "sandbox")):
            (base / where / "pkgx").mkdir(parents=True)
            (base / where / "pkgx" / "__init__.py").write_text(f"VALUE = {value!r}\n", encoding="utf-8")
        probe = [sys.executable, "-c", "import pkgx; print(pkgx.VALUE)"]
        installed = {**os.environ, "PYTHONPATH": str(base / "orig")}  # what the editable install amounts to
        code, out = proc.run(probe, str(base), 30, dict(installed))
        self.assertEqual("original", out.strip(), "premise: the original wins when nothing is done")
        env = proc.sandbox_env(dict(installed), base / "sandbox")
        code, out = proc.run(probe, str(base), 30, env)
        self.assertEqual("sandbox", out.strip())
        self.assertEqual(str(base / "sandbox"), env["FLOW_ROOT"])
        self.assertTrue(env["PYTHONPATH"].endswith(str(base / "orig")), "what was there stays, behind the copy")

    def test_the_change_sandbox_and_green_check_use_it(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib import change
        from flowlib.config import Cfg
        proj = make_project()
        env = change._env(Cfg(proj), proj / "sb")
        self.assertTrue(env["PYTHONPATH"].startswith(str(proj / "sb")))
        src = (TEMPLATE / "tools" / "flowlib" / "greencheck.py").read_text(encoding="utf-8")
        self.assertIn("proc.sandbox_env(", src)


class SmallerFindingsOfTheDxSection(unittest.TestCase):
    """Section 4 of the review: auto-split must work with a CLI supervisor (it asked for a base_url, which a `cli` backend does not have), and an
    attempt that ends with a dead endpoint closes its `attempt_start` in the event log (without becoming an attempt row: a dead endpoint is not a
    failure of the coder and must not feed the circuit breakers)."""

    def test_a_cli_supervisor_is_asked_to_split_a_step(self):
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib import supervisor
        from flowlib.config import Cfg
        proj = make_project()
        marker = proj / "tmp" / "asked.txt"
        script = proj / "tmp" / "ask.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(f"import sys, pathlib\npathlib.Path({str(marker)!r}).write_text('asked')\nsys.stdin.read()\nprint('no sections here')\n", encoding="utf-8")
        cfg = Cfg(proj)
        cfg.data["supervisor"].update({"backend": "cli", "base_url": "", "model": "", "cmd": [sys.executable, str(script)], "prompt_via": "stdin"})
        self.assertFalse(supervisor.split_step(cfg, "S01", "it failed", say=lambda *_: None), "garbage answer: no split")
        self.assertTrue(marker.is_file(), "the CLI supervisor was asked (the old guard wanted a base_url and never got that far)")

    def test_a_dead_endpoint_closes_the_attempt_in_the_event_log_but_leaves_no_attempt_row(self):
        proj = adv_project(plan=("worker",), runner=FAKE_DOWN, advisor={"mode": "off"})
        self.assertEqual(1, flow(proj, "autopilot", env={"FAKE_DOWN": "1"}).returncode)
        rows = [json.loads(l) for l in tmpf(proj, "events.jsonl").read_text(encoding="utf-8").splitlines()]
        kinds = [(r.get("ev") or r.get("event") or r.get("type")) for r in rows]
        self.assertIn("attempt_start", kinds, rows)
        ends = [r for r in rows if (r.get("ev") or r.get("event") or r.get("type")) == "attempt_end"]
        self.assertEqual(["LLM_DOWN"], [r["status"] for r in ends], rows)
        p = tmpf(proj, "attempts.jsonl")
        self.assertEqual("", p.read_text(encoding="utf-8").strip() if p.exists() else "")


if __name__ == "__main__":
    unittest.main()
