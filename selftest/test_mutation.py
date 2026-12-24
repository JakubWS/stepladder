"""Mutation gate: strong vs weak tests, byte-exact restore, interrupted-run recovery, gate modes."""
import json
import sys
import unittest

from helpers import flow, make_project, sh

CALC = '''def classify(n):
    if n < 0:
        return "neg"
    if n == 0:
        return "zero"
    return "pos"


def total(a, b, c):
    return a + b + c


def is_adult(age):
    return age >= 18
'''

STRONG = '''import unittest

from src.calc import classify, is_adult, total


class TestCalc(unittest.TestCase):
    def test_classify(self):
        self.assertEqual("neg", classify(-5))
        self.assertEqual("zero", classify(0))
        self.assertEqual("pos", classify(7))

    def test_total(self):
        self.assertEqual(6, total(1, 2, 3))
        self.assertEqual(0, total(0, 0, 0))

    def test_adult(self):
        self.assertTrue(is_adult(18))
        self.assertFalse(is_adult(17))
'''

WEAK = '''import unittest

from src.calc import classify, is_adult, total


class TestCalc(unittest.TestCase):
    def test_classify(self):
        self.assertIsInstance(classify(5), str, "zero")
        self.assertIsInstance(classify(0), str)

    def test_total(self):
        self.assertIsNotNone(total(1, 2, 3))
        self.assertIsNotNone(total(0, 0, 0))

    def test_adult(self):
        self.assertIsInstance(is_adult(20), bool)
        self.assertIsInstance(is_adult(3), bool)
'''

PLAN = """# STEPS

- [ ] S01 Calc

---

## S01 Calc
Kind: code
Goal: classify numbers and compute totals.
Files: `src/calc.py` (new), `tests/test_calc.py` (new)
Tests:
1. classify(-5) == "neg"
2. classify(0) == "zero"
3. total(1, 2, 3) == 6
Success: PASS, tests >= 3
Command: `flow check --filter tests/test_calc.py`
Guard: `"zero"`
"""


def project(tests, **cfg):
    proj = make_project(plan=PLAN, flow_cfg=cfg or None)
    (proj / "src" / "calc.py").write_text(CALC, encoding="utf-8")
    (proj / "tests" / "test_calc.py").write_text(tests, encoding="utf-8")
    return proj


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


class MutationScore(unittest.TestCase):
    def test_strong_tests_kill_the_mutants_and_files_are_restored_byte_for_byte(self):
        proj = project(STRONG)
        before = (proj / "src" / "calc.py").read_bytes()
        r = flow(proj, "mutate", "S01")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("MUTATION: PASS", r.stdout)
        score = float(r.stdout.split("score=")[1].split()[0])
        self.assertGreaterEqual(score, 0.8, r.stdout)
        self.assertEqual(before, (proj / "src" / "calc.py").read_bytes())
        self.assertFalse((proj / "tmp" / "flow" / "mutate" / "manifest.json").exists())

    def test_weak_tests_are_exposed_with_exact_patches(self):
        proj = project(WEAK)
        r = flow(proj, "mutate", "S01")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("MUTATION: FAIL", r.stdout)
        self.assertIn("MUTANT SURVIVED src/calc.py:", r.stdout)
        self.assertIn("=>", r.stdout)
        self.assertEqual(CALC, (proj / "src" / "calc.py").read_text(encoding="utf-8"))

    def test_deterministic_choice(self):
        proj = project(WEAK)
        a = flow(proj, "mutate", "S01", "--max", "6").stdout
        b = flow(proj, "mutate", "S01", "--max", "6").stdout
        self.assertEqual(a.split("MUTATION:")[0], b.split("MUTATION:")[0])


class GateModes(unittest.TestCase):
    def test_warn_mode_flags_risk_and_fail_mode_blocks(self):
        proj = project(WEAK, mutation={"mode": "warn"})
        r = flow(proj, "gates", "S01")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("RISK: mutation score", r.stdout)
        proj = project(WEAK, mutation={"mode": "fail"})
        r = flow(proj, "gates", "S01")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("GATE: mutation score", r.stdout)
        self.assertIn("MUTANT SURVIVED", r.stdout)
        with FlowlibIn(proj):
            from flowlib import triage
            self.assertEqual("mutation", triage.classify(r.stdout))
            self.assertIn("exact values", triage.rule_note("mutation", r.stdout))

    def test_off_and_strong_tests_pass_the_gate(self):
        r = flow(project(WEAK, mutation={"mode": "off"}), "gates", "S01")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertNotIn("mutation", r.stdout)
        r = flow(project(STRONG, mutation={"mode": "fail"}), "gates", "S01")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("mutation: mutation score", r.stdout)

    def test_compiled_stacks_default_to_off(self):
        proj = make_project(stack="python-unittest")
        with FlowlibIn(proj):
            from flowlib import mutate
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            self.assertEqual("warn", mutate.mode_of(cfg))
            cfg.profile["mutation_default"] = None
            self.assertEqual("off", mutate.mode_of(cfg))


class Operators(unittest.TestCase):
    def test_strings_comments_and_augmented_assignment_are_left_alone(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import mutate
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            names = lambda line: [m[0] for m in mutate.mutants_of_line(cfg, line)]  # noqa: E731
            self.assertEqual([], names('msg = "a == b and 5 < 6"\n'))
            self.assertEqual([], names("# x == 1\n"))
            self.assertIn("== -> !=", names("if a == b:\n"))
            self.assertNotIn("+ -> -", names("n += 1\n"))
            self.assertIn("+ -> -", names("n = a + b\n"))
            self.assertIn("1 -> 2", names("n = 1\n"))
            self.assertEqual([], [n for n in names("x = y  # a == b\n") if n.startswith("==")])


class InterruptedRun(unittest.TestCase):
    def test_leftover_mutant_is_restored_from_the_backup(self):
        proj = project(STRONG)
        orig = (proj / "src" / "calc.py").read_bytes()
        mdir = proj / "tmp" / "flow" / "mutate"
        mdir.mkdir(parents=True)
        (mdir / "abc.orig").write_bytes(orig)
        (mdir / "manifest.json").write_text(json.dumps({"src/calc.py": "abc.orig"}), encoding="utf-8")
        (proj / "src" / "calc.py").write_text("MUTANT = True\n", encoding="utf-8")
        with FlowlibIn(proj):
            from flowlib import mutate
            from flowlib.config import Cfg
            self.assertEqual(1, mutate.restore_leftovers(Cfg(proj), lambda m: None))
        self.assertEqual(orig, (proj / "src" / "calc.py").read_bytes())
        self.assertFalse((mdir / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
