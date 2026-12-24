"""Tokenizer fixture shared by the fake runner and the mock-LLM tests."""
TOK = 'import re\n\n\ndef tokenize(s):\n    return re.findall(r"\\d+|[A-Za-z]+|[+*/-]", s)\n'
TEST = '''import unittest

from src.tok import tokenize


class TestTok(unittest.TestCase):
    def test_a(self):
        self.assertEqual(["a", "+", "b"], tokenize("a+b"))
        self.assertEqual([], tokenize(""))

    def test_b(self):
        self.assertEqual(["12", "*", "3"], tokenize("12 * 3"))
        self.assertEqual(["1"], tokenize("1"))

    def test_c(self):
        self.assertEqual(["x"], tokenize("x"))
        self.assertEqual(["+"], tokenize("+"))
'''

# Same tests, but the very first run of test_a fails (marker file under tmp/) - a "flaky" test for the retry gate.
FLAKY_TEST = TEST.replace(
    "import unittest\n", "import os\nimport unittest\n\nMARK = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'tmp', 'flaky.marker')\n", 1
).replace(
    "    def test_a(self):\n",
    "    def test_a(self):\n        first = not os.path.exists(MARK)\n        os.makedirs(os.path.dirname(MARK), exist_ok=True)\n"
    "        open(MARK, 'a').close()\n        self.assertFalse(first, 'first run fails')\n", 1)

# Always fails with the same two values (5 != 3): the "expected value in the plan is wrong" situation.
SUSPECT_TEST = TEST.replace('self.assertEqual(["a", "+", "b"], tokenize("a+b"))', 'self.assertEqual(5, len(tokenize("a+b")))', 1)
# A weakened copy of a spec test (what a cheating worker would write).
TAMPERED_TEST = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(True)\n"
