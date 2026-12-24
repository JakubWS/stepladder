"""Fake worker for the GUI-proof tests. S01 builds the status module (with the UI bug: the label never shows 'Running');
every later step is a fix step: FAKE_FIX=good repairs the module, FAKE_FIX=noop only adds a (passing) test, so the bug stays."""
import os
import sys
from pathlib import Path

sid = sys.argv[1]
root = Path.cwd()
STATUS, TESTS = root / "src" / "status.py", root / "tests" / "test_status.py"
BASE = '''import unittest

from src import status


class TestStatus(unittest.TestCase):
    def test_initial(self):
        self.assertEqual("Idle", status.initial_status())
        self.assertEqual(4, len(status.initial_status()))

    def test_after_start_is_text(self):
        self.assertIsInstance(status.STATUS_AFTER_START, str)
        self.assertGreater(len(status.STATUS_AFTER_START), 0)

    def test_ids(self):
        self.assertEqual(["btnStart", "lblStatus"], status.label_ids())
        self.assertEqual(2, len(status.label_ids()))
'''
if sid == "S01":
    STATUS.write_text('STATUS_AFTER_START = "Idle"\n\n\ndef initial_status():\n    return "Idle"\n\n\ndef label_ids():\n    return ["btnStart", "lblStatus"]\n', encoding="utf-8")
    TESTS.write_text(BASE, encoding="utf-8")
else:
    good = os.environ.get("FAKE_FIX", "good") == "good"
    if good:
        STATUS.write_text(STATUS.read_text(encoding="utf-8").replace('STATUS_AFTER_START = "Idle"', 'STATUS_AFTER_START = "Running"'), encoding="utf-8")
    expected = "Running" if good else "Idle"
    TESTS.write_text(TESTS.read_text(encoding="utf-8") + f'''
    def test_proof_P01_{sid.lower()}(self):  # P01 Running
        self.assertEqual("{expected}", status.STATUS_AFTER_START)
        self.assertEqual({len(expected)}, len(status.STATUS_AFTER_START))
''', encoding="utf-8")
print(f"RUNNER: PASS step={sid} turns=1 fake worker")
sys.exit(0)
