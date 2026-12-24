"""Autopilot scenarios with a fake worker (no model needed): pass+commit, 3xfail+rollback+STOP, STOP file, dirty tree.

Run: python -m unittest discover -s selftest -v      (needs git; uses python-unittest as the project stack)
NOTE: written but not yet executed (see todo.md).
"""
import unittest

from helpers import flow, make_project, sh


class AutopilotScenarios(unittest.TestCase):
    def test_a_pass_and_commit(self):
        proj = make_project()
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("AUTOPILOT: DONE", r.stdout)
        self.assertIn("- [x] S01", (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8"))
        self.assertIn("S01: Tokenizer", sh(["git", "log", "--format=%s", "-3"], proj).stdout)
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())
        self.assertFalse((proj / "AGENT" / "AUTOPILOT_STOP.md").exists())

    def test_b_three_failures_rollback_and_stop(self):
        proj = make_project()
        r = flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertTrue((proj / "AGENT" / "AUTOPILOT_STOP.md").exists())
        self.assertFalse((proj / "src" / "junk.py").exists(), "rollback must remove the worker's files")
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())
        self.assertIn("- [ ] S01", (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8"))
        self.assertEqual(3, r.stdout.count("FAIL: S01 attempt"))

    def test_c_stop_file_stops_immediately(self):
        proj = make_project()
        (proj / "AGENT" / "STOP").write_text("", encoding="utf-8")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("AGENT/STOP", (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8"))
        self.assertFalse((proj / "src" / "tok.py").exists())

    def test_d_dirty_tree_is_never_touched(self):
        proj = make_project()
        mine = proj / "my_notes.txt"
        mine.write_text("uncommitted human work\n", encoding="utf-8")
        r = flow(proj, "autopilot", env={"FAKE_MODE": "fail"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("working tree not clean", r.stdout)
        self.assertEqual("uncommitted human work\n", mine.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
