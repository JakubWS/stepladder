"""CLI end-to-end checks from section 17 of the document, on a throw-away python-unittest project.

NOTE: written but not yet executed (see todo.md).
"""
import unittest

from helpers import flow, make_project, sh


class CliChecks(unittest.TestCase):
    def test_check_green_red_zero(self):
        proj = make_project()
        r = flow(proj, "check")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("RESULT: PASS", r.stdout)
        self.assertIn("tests=1", r.stdout)
        test = proj / "tests" / "test_base.py"
        good = test.read_text(encoding="utf-8")
        test.write_text(good.replace("assertEqual(1, 1)", "assertEqual(1, 2)"), encoding="utf-8")
        r = flow(proj, "check")
        self.assertEqual(1, r.returncode)
        self.assertIn("RESULT: FAIL", r.stdout)
        test.unlink()
        r = flow(proj, "check")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("RESULT: FAIL", r.stdout)

    def test_sizes_too_long(self):
        proj = make_project()
        (proj / "src" / "big.py").write_text("x = 1\n" * 300, encoding="utf-8")
        r = flow(proj, "sizes")
        self.assertEqual(1, r.returncode)
        self.assertIn("TOO LONG", r.stdout)

    def test_lint_rejects_direct_tool_command(self):
        proj = make_project()
        steps = proj / "AGENT" / "STEPS.md"
        steps.write_text(steps.read_text(encoding="utf-8").replace("`flow check --filter tests/test_tok.py`", "`pytest tests`"), encoding="utf-8")
        r = flow(proj, "lint")
        self.assertEqual(1, r.returncode)
        self.assertIn("call the flow", r.stdout)

    def test_release_refused_and_no_remote(self):
        proj = make_project()
        r = flow(proj, "release")
        self.assertEqual(2, r.returncode)
        self.assertIn("PUSH: REFUSED", r.stdout)
        r = flow(proj, "release", "--i-understand")
        self.assertEqual(1, r.returncode)
        self.assertIn("no git remote", r.stdout)
        self.assertFalse((proj / "VERSION").exists(), "version file must not be touched")

    def test_gates_catch_protected_outside_and_secret(self):
        proj = make_project()
        (proj / "AGENT" / "HINTS.md").write_text("- tampered\n", encoding="utf-8")
        r = flow(proj, "gates", "S01")
        self.assertEqual(1, r.returncode)
        self.assertIn("hard-protected", r.stdout)
        sh(["git", "checkout", "--", "AGENT/HINTS.md"], proj)
        (proj / "src" / "other.py").write_text("y = 2\n", encoding="utf-8")
        r = flow(proj, "gates", "S01")
        self.assertIn("outside the step's Files list", r.stdout)
        (proj / "src" / "other.py").unlink()
        (proj / "src" / "tok.py").write_text("KEY = '-----BEGIN RSA PRIVATE KEY-----'\n", encoding="utf-8")
        r = flow(proj, "gates", "S01")
        self.assertIn("secret found in src/tok.py", r.stdout)
        self.assertNotIn("BEGIN RSA", r.stdout)

    def test_status_names_the_phase(self):
        proj = make_project()
        r = flow(proj, "status")
        self.assertEqual(0, r.returncode)
        self.assertIn("PHASE: REQUIREMENTS", r.stdout)


if __name__ == "__main__":
    unittest.main()
