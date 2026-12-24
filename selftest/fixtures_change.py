"""Fixtures of the change-request tests (`flow change`): a FINISHED project (one done step, AGENT/DONE), a request, and what a planner would
write for it (new step S02 + its frozen tests + a reference solution), in good and in several wrong variants."""
from helpers import PLAN

FINISHED_PLAN = PLAN.replace("- [ ] S01", "- [x] S01", 1)

REQUEST = """# Count the numbers

The tokenizer is done. We now need a function `count_numbers(s)` in a new module `src/count.py` that returns how many numeric tokens an arithmetic
string holds: "12 * 3" has 2, "a+b" has 0, "" has 0. The tokenizer itself must stay exactly as it is.
"""

STEP_S02 = """## S02 Count numbers
Kind: code
Goal: count the numeric tokens of an arithmetic string.
Files: `src/count.py` (new)
Spec-tests: `tests/test_spec_count.py`
Tests:
1. count_numbers("12 * 3") == 2
2. count_numbers("a+b") == 0
3. count_numbers("") == 0
4. count_numbers("1 2 3") == 3
Success: PASS, tests >= 3
Command: `flow check --filter tests/test_spec_count.py`
Guard: `"12 * 3"`
"""

SPEC_COUNT = '''import unittest

from src.count import count_numbers


class TestCountSpec(unittest.TestCase):
    def test_a(self):
        self.assertEqual(2, count_numbers("12 * 3"))
        self.assertEqual(1, count_numbers("7"))

    def test_b(self):
        self.assertEqual(0, count_numbers("a+b"))
        self.assertEqual(0, count_numbers(""))

    def test_c(self):
        self.assertEqual(3, count_numbers("1 2 3"))
        self.assertEqual(2, count_numbers("10 + 20"))
'''
# the assertion-density gate of the autopilot wants >= 2 assertions per test: one per test is "thin"
SPEC_COUNT_THIN = '''import unittest

from src.count import count_numbers


class TestCountSpec(unittest.TestCase):
    def test_a(self):
        self.assertEqual(2, count_numbers("12 * 3"))

    def test_b(self):
        self.assertEqual(0, count_numbers("a+b"))

    def test_c(self):
        self.assertEqual(3, count_numbers("1 2 3"))
'''

SOL_COUNT = 'import re\n\n\ndef count_numbers(s):\n    return len(re.findall(r"\\d+", s))\n'
SPEC_COUNT_WRONG = SPEC_COUNT.replace('self.assertEqual(2, count_numbers("12 * 3"))', 'self.assertEqual(3, count_numbers("12 * 3"))')  # impossible
# never imports the code under test: it passes before the step - it checks nothing
SPEC_COUNT_VACUOUS = SPEC_COUNT.replace("from src.count import count_numbers", "count_numbers = lambda s: len([w for w in s.split() if w.isdigit()])")
# a "reference" that also breaks the tokenizer the finished step S01 delivered: the old suite must notice
SOL_TOK_BROKEN = 'def tokenize(s):\n    return s.split()\n'
STEP_S02_TOUCHING_TOK = STEP_S02.replace("Files: `src/count.py` (new)", "Files: `src/count.py` (new), `src/tok.py`")
SPEC_COUNT_ENV = SPEC_COUNT.replace("import unittest\n", "import os\nimport unittest\n", 1) + (
    "\n    def test_d(self):\n        self.assertNotIn(\"FLOW_PROBE_TOKEN\", os.environ)\n        self.assertIsNone(os.environ.get(\"FLOW_PROBE_TOKEN\"))\n")
NOTES = "Assumptions\n- a number is a run of digits\nRisks\n- none\nQuestions for the human\n- should negative numbers count?\n"


def files(mode="good", retry=False):
    """{path under tmp/flow/change/out/: text} for a planner mode; `retry` = the pack carried the machine's findings (round 2 or later)."""
    if retry and mode not in ("always_bad", "nothing_on_retry"):
        mode = "dod" if mode == "dod_clash" else "good"
    step, spec, sol = STEP_S02, SPEC_COUNT, SOL_COUNT
    extra = {}
    if mode in ("bad_ids", "always_bad", "nothing_on_retry"):
        step = STEP_S02.replace("S02", "S05")
    elif mode == "wrong_value":
        spec = SPEC_COUNT_WRONG
    elif mode == "thin_test":
        spec = SPEC_COUNT_THIN
    elif mode == "vacuous":
        spec = SPEC_COUNT_VACUOUS
    elif mode == "env_probe":
        spec = SPEC_COUNT_ENV
    elif mode in ("dod", "dod_clash"):
        step = STEP_S02.replace("Kind: code\n", "Kind: code\nCovers: " + ("D2" if mode == "dod" else "D1") + "\n", 1)
        extra["dod.add.md"] = "- D2: count_numbers counts numeric tokens\n" if mode == "dod" else "- D1: count_numbers counts numeric tokens\n"
    elif mode == "regress":
        step = STEP_S02_TOUCHING_TOK
        extra["solution/S02/src/tok.py"] = SOL_TOK_BROKEN
    out = {"STEPS.new.md": step, "NOTES.md": NOTES}
    sid = "S05" if "S05" in step else "S02"
    out[f"spec-tests/{sid}/tests/test_spec_count.py"] = spec
    if mode != "no_solution":
        out[f"solution/{sid}/src/count.py"] = sol
    out.update(extra)
    return out
