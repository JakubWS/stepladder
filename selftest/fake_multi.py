"""Fake worker for multi-step plans: implements step Sxx as src/mod_sxx.py + tests/test_mod_sxx.py.
FAKE_FAIL_FIRST=n: attempts 1..n of every step fail (FLOW_ATTEMPT is set by the autopilot)."""
import os
import sys
from pathlib import Path

sid = sys.argv[1]
low = sid.lower()
root = Path.cwd()
if int(os.environ.get("FLOW_ATTEMPT", "1")) <= int(os.environ.get("FAKE_FAIL_FIRST", "0")):
    (root / "src" / "junk.py").write_text("x = 1\n", encoding="utf-8")
    print(f"RUNNER: FAIL step={sid} turns=1 fake failure")
    sys.exit(1)
(root / "src" / f"mod_{low}.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
(root / "tests" / f"test_mod_{low}.py").write_text(
    f"import unittest\n\nfrom src.mod_{low} import f\n\n\nclass T(unittest.TestCase):\n"
    "    def test_a(self):\n        self.assertEqual(2, f(1))\n        self.assertEqual(1, f(0))\n\n"
    "    def test_b(self):\n        self.assertEqual(6, f(5))\n        self.assertEqual(-1, f(-2))\n\n"
    "    def test_c(self):\n        self.assertEqual(101, f(100))\n        self.assertEqual(11, f(10))\n", encoding="utf-8")
print(f"RUNNER: PASS step={sid} turns=1 fake worker")
sys.exit(0)
