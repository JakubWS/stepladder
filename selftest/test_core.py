"""Self-test of the flow toolkit core (no model, no network). Run from the template root:

    python -m unittest discover -s selftest -v

NOTE: written together with the toolkit but not yet executed on the target machine (see todo.md).
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from flowlib import check, gates, release, steps as stepsmod, testgate, triage  # noqa: E402
from flowlib.config import Cfg  # noqa: E402
from flowlib.lint import lint  # noqa: E402
from flowlib.util import glob_match  # noqa: E402

PLAN = """# STEPS

- [ ] S01 Tokenizer
- [ ] S02 Parser

---

## S01 Tokenizer
Kind: code
Goal: tokenize arithmetic strings.
Files: `src/tokenizer.py` (new), `tests/test_tokenizer.py` (new)
Tests:
1. tokenize("a+b") == ["a", "+", "b"]
2. tokenize("") == []
3. tokenize("12 * 3") == ["12", "*", "3"]
Success: PASS, tests >= 3
Command: `flow check --filter tests/test_tokenizer.py`
Guard: `"12 * 3"`

## S02 Parser
Kind: code
Goal: parse tokens into a tree.
Depends: S01
Files: `src/parser.py` (new), `tests/test_parser.py` (new)
Tests:
1. parse(["1"]) == 1
2. parse(["1", "+", "2"]) == ("+", 1, 2)
3. parse([]) raises ValueError
Success: PASS, tests >= 3
Command: `flow check --filter tests/test_parser.py`
Guard: `("+", 1, 2)`
"""


def make_project(files=None, flow=None):
    d = Path(tempfile.mkdtemp(prefix="flowtest_"))
    (d / "AGENT").mkdir()
    (d / "AGENT" / "flow.json").write_text(json.dumps(flow or {"stack": "python"}), encoding="utf-8")
    (d / "AGENT" / "STEPS.md").write_text(PLAN, encoding="utf-8")
    for rel, text in (files or {}).items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return d


class GlobTests(unittest.TestCase):
    def test_patterns(self):
        self.assertTrue(glob_match("src/a/b.py", "src/"))
        self.assertTrue(glob_match("x/y/test_a.py", "tests/**/test_*.py") is False)
        self.assertTrue(glob_match("tests/x/test_a.py", "tests/**/test_*.py"))
        self.assertTrue(glob_match("tests/test_a.py", "tests/**/test_*.py"))
        self.assertTrue(glob_match("a/b/App.csproj", "*.csproj"))
        self.assertFalse(glob_match("src/a.py", "tests/"))
        self.assertTrue(glob_match(".gitignore", ".gitignore"))


class StepsTests(unittest.TestCase):
    def test_parse_and_fields(self):
        st = stepsmod.Steps(PLAN)
        self.assertEqual("S01", st.next_id())
        s = st.get("S02")
        self.assertEqual(["S01"], s.depends())
        self.assertEqual(["src/parser.py", "tests/test_parser.py"], s.files())
        self.assertEqual(3, s.test_cases())
        self.assertEqual(3, s.need_tests())
        self.assertEqual(['("+", 1, 2)'], s.guard_tokens())

    def test_polish_aliases(self):
        st = stepsmod.Steps("- [ ] S01 X\n\n## S01 X\nCel: a\nPliki: `a.py`\nKomenda: `check`\nStrażnik: `1`\n")
        s = st.get("S01")
        self.assertEqual(["a.py"], s.files())
        self.assertEqual(["check"], s.commands())
        self.assertEqual(["1"], s.guard_tokens())

    def test_mark_done(self):
        d = make_project()
        self.assertTrue(stepsmod.mark_done(d / "AGENT" / "STEPS.md", "S01"))
        self.assertEqual("S02", stepsmod.Steps.load(d / "AGENT" / "STEPS.md").next_id())


class LintTests(unittest.TestCase):
    def test_valid_plan_has_no_errors(self):
        cfg = Cfg(make_project())
        errs, _ = lint(cfg, stepsmod.Steps(PLAN))
        self.assertEqual([], errs)

    def test_detects_problems(self):
        bad = PLAN.replace("`flow check --filter tests/test_tokenizer.py`", "`pytest tests`").replace("Depends: S01", "Depends: S09")
        errs, _ = lint(Cfg(make_project()), stepsmod.Steps(bad))
        joined = "\n".join(errs)
        self.assertIn("call the flow", joined)
        self.assertIn("unknown step S09", joined)

    def test_guard_token_must_be_in_tests(self):
        bad = PLAN.replace("Guard: `\"12 * 3\"`", "Guard: `999`")
        errs, _ = lint(Cfg(make_project()), stepsmod.Steps(bad))
        self.assertTrue(any("guard token" in e for e in errs))


class TestGateTests(unittest.TestCase):
    def test_counts_python(self):
        cfg = Cfg(make_project())
        c = testgate.count(cfg.profile, "def test_a():\n    assert 1 == 2\n    assert 3\ndef test_b():\n    assert x\n")
        self.assertEqual(2, c["cases"])
        self.assertEqual(3, c["asserts"])
        self.assertFalse(c["trivial"])
        self.assertTrue(testgate.count(cfg.profile, "def test_a():\n    assert True\n")["trivial"])


class ResultParsingTests(unittest.TestCase):
    def test_regex_dotnet_and_rust_and_go(self):
        cfg = Cfg(make_project(flow={"stack": "dotnet"}))
        out = "Passed!  - Failed:     0, Passed:     5, Skipped:     1, Total:     6, Duration: 1 s"
        self.assertEqual({"total": 6, "failed": 0, "skipped": 1}, check.parse_results(cfg, out, Path("."), 0))
        cfg = Cfg(make_project(flow={"stack": "rust"}))
        out = "test result: ok. 3 passed; 1 failed; 2 ignored; 0 measured\ntest result: ok. 2 passed; 0 failed; 0 ignored"
        self.assertEqual({"total": 8, "failed": 1, "skipped": 2}, check.parse_results(cfg, out, Path("."), 0))
        cfg = Cfg(make_project(flow={"stack": "go"}))
        out = '{"Action":"run","Test":"A"}\n{"Action":"pass","Test":"A"}\n{"Action":"fail","Test":"B"}\n{"Action":"fail","Package":"p"}'
        self.assertEqual({"total": 2, "failed": 1, "skipped": 0}, check.parse_results(cfg, out, Path("."), 0))

    def test_unittest_summary(self):
        cfg = Cfg(make_project(flow={"stack": "python-unittest"}))
        out = "Ran 7 tests in 0.01s\n\nFAILED (failures=2, errors=1, skipped=1)"
        self.assertEqual({"total": 7, "failed": 3, "skipped": 1}, check.parse_results(cfg, out, Path("."), 0))


class MiscTests(unittest.TestCase):
    def test_bump_is_integer_math(self):
        self.assertEqual("1.2.10", release.bump("1.2.9"))
        self.assertEqual("1.0.1", release.bump("1.0"))
        self.assertEqual("2.00", release.bump("1.99", "minor2"))

    def test_classify(self):
        self.assertEqual("turn_limit", triage.classify("FAIL turn limit reached"))
        self.assertEqual("weak_tests", triage.classify("GATE: test weakened in tests/a.py"))
        self.assertEqual("outside_files", triage.classify("GATE FAIL: file outside the step's Files list: x.py"))

    def test_flow_argv(self):
        cfg = Cfg(make_project())
        a = gates.flow_argv(cfg, "flow check --filter tests/test_a.py")
        self.assertEqual(["check", "--filter", "tests/test_a.py"], a[2:])
        self.assertIsNone(gates.flow_argv(cfg, "python tests/accept.py"))
        self.assertEqual("sizes", gates.flow_argv(cfg, "python AGENT/tools/flow.py sizes")[2])


class PlanEditTests(unittest.TestCase):
    def test_replace_step_keeps_crlf_and_retargets_depends(self):
        d = make_project()
        path = d / "AGENT" / "STEPS.md"
        path.write_bytes(PLAN.replace("\n", "\r\n").encode("utf-8"))
        new_a = "## S01a Tok A\nKind: doc\nGoal: a.\nFiles: `src/a.py` (new)\nSuccess: PASS\nCommand: `check`"
        new_b = new_a.replace("S01a Tok A", "S01b Tok B").replace("a.py", "b.py")
        stepsmod.replace_step(path, "S01", new_a + "\n\n" + new_b, ["- [ ] S01a Tok A", "- [ ] S01b Tok B"])
        stepsmod.retarget_depends(path, "S01", "S01b")
        raw = path.read_bytes().decode("utf-8")
        self.assertIn("\r\n", raw)
        st = stepsmod.Steps(raw.replace("\r\n", "\n"))
        self.assertEqual(["S01a", "S01b", "S02"], st.order)
        self.assertEqual(["S01b"], st.get("S02").depends())
        self.assertEqual("S01a", st.next_id())


class CountPatternTests(unittest.TestCase):
    def test_bats_tap_counts(self):
        cfg = Cfg(make_project(flow={"stack": "bats"}))
        out = "1..4\nok 1 a\nnot ok 2 b\nnot ok 3 c\nok 4 d # skip why"
        self.assertEqual({"total": 4, "failed": 2, "skipped": 1}, check.parse_results(cfg, out, Path("."), 0))


if __name__ == "__main__":
    unittest.main()
