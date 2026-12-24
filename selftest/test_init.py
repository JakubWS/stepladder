"""init.ps1 (2.8.0): the project-root script that verifies everything before the plan approval and before `flow start`.
The script itself needs PowerShell (not available on the build machine: it is checked for structure only); the Python side is tested for real."""
import json
import subprocess
import sys
import unittest

from helpers import TEMPLATE, flow, make_project, sh

SCRIPT = TEMPLATE / "tools" / "templates" / "init.ps1"


def head(proj):
    return sh(["git", "rev-parse", "HEAD"], proj).stdout.strip()


def write_marker(proj, **kw):
    d = {"head": head(proj), "clean": True, "time": "2026-12-10T12:00:00", "warns": 0}
    d.update(kw)
    (proj / "tmp" / "flow").mkdir(parents=True, exist_ok=True)
    (proj / "tmp" / "flow" / "init-ok.json").write_text(json.dumps(d), encoding="utf-8")


class InitScriptShape(unittest.TestCase):
    def setUp(self):
        self.text = SCRIPT.read_text(encoding="utf-8")

    def test_ascii_only_for_windows_powershell_51(self):
        self.assertTrue(all(ord(c) < 128 for c in self.text))

    def test_has_the_checks_and_the_verdict(self):
        for needle in ("ls-files', '--deleted'", "'doctor'", "'ready'", "PROJECT-CHECKS-BEGIN", "PROJECT-CHECKS-END", "init-ok.json",
                       "INIT: {0} fail={1} warn={2}", "[switch]$Start", "[switch]$SkipProbe", "exit 1"):
            self.assertIn(needle, self.text)

    def test_dirty_tree_is_a_fail_only_with_start(self):
        self.assertIn("$lvl = if ($Start) { 'FAIL' } else { 'WARN' }", self.text)

    def test_never_approves_pushes_or_carries_secrets(self):
        low = self.text.lower()
        self.assertNotIn("& python $flow plan-approve", low)
        self.assertNotIn("'plan-approve'", low)
        for bad in ("git push", "authorization", "password", "-u :", "token="):
            self.assertNotIn(bad, low)


class InitInstalled(unittest.TestCase):
    def test_install_puts_the_script_in_the_project_root(self):
        proj = make_project()
        self.assertEqual(SCRIPT.read_text(encoding="utf-8").replace("\r\n", "\n"), (proj / "init.ps1").read_text(encoding="utf-8"))

    def test_update_tools_creates_it_when_missing_and_keeps_the_architects_edits(self):
        proj = make_project()
        mine = (proj / "init.ps1").read_text(encoding="utf-8").replace("# PROJECT-CHECKS-BEGIN", "# PROJECT-CHECKS-BEGIN\n# my check")
        (proj / "init.ps1").write_text(mine, encoding="utf-8")
        r = subprocess.run([sys.executable, str(TEMPLATE / "install.py"), str(proj), "--update-tools"], capture_output=True, text=True)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(mine, (proj / "init.ps1").read_text(encoding="utf-8"))
        (proj / "init.ps1").unlink()
        r = subprocess.run([sys.executable, str(TEMPLATE / "install.py"), str(proj), "--update-tools"], capture_output=True, text=True)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertTrue((proj / "init.ps1").exists())


class InitReporting(unittest.TestCase):
    def test_lint_warns_when_missing_and_is_quiet_when_present(self):
        proj = make_project()
        self.assertNotIn("init.ps1", flow(proj, "lint").stdout)
        (proj / "init.ps1").unlink()
        self.assertIn("LINT: WARN plan: init.ps1 is missing", flow(proj, "lint").stdout)

    def test_ready_fails_without_it(self):
        proj = make_project()
        self.assertIn("OK init.ps1: present", flow(proj, "ready").stdout)
        (proj / "init.ps1").unlink()
        out = flow(proj, "ready").stdout
        self.assertIn("FAIL init.ps1: missing", out)
        self.assertIn("READY: FAIL", out)

    def test_doctor_walks_through_the_states(self):
        proj = make_project()
        self.assertIn("WARN init.ps1: init.ps1 has not passed on this machine yet", flow(proj, "doctor").stdout)
        write_marker(proj)
        self.assertIn("OK init.ps1: passed for the current commit", flow(proj, "doctor").stdout)
        write_marker(proj, head="0" * 40)
        self.assertIn("WARN init.ps1: init.ps1 passed for another commit", flow(proj, "doctor").stdout)
        write_marker(proj, clean=False)
        self.assertIn("WARN init.ps1: init.ps1 passed with uncommitted changes", flow(proj, "doctor").stdout)
        (proj / "tmp" / "flow" / "init-ok.json").write_text("{not json", encoding="utf-8")
        self.assertIn("has not passed on this machine yet", flow(proj, "doctor").stdout)
        (proj / "init.ps1").unlink()
        self.assertIn("WARN init.ps1: init.ps1 is missing in the project root", flow(proj, "doctor").stdout)

    def test_plan_approve_warns_but_still_approves(self):
        proj = make_project()
        (proj / "AGENT" / "PLAN_APPROVED").unlink()
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "revoke"], proj)
        r = flow(proj, "plan-approve")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("PLAN: approved", r.stdout)
        self.assertIn("PLAN: WARN init.ps1:", r.stdout)
        # a fresh approval makes its own commit: the marker of the commit BEFORE it must still count as current
        (proj / "AGENT" / "PLAN_APPROVED").unlink()
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "revoke again"], proj)
        write_marker(proj)
        out = flow(proj, "plan-approve").stdout
        self.assertIn("PLAN: approved", out)
        self.assertNotIn("PLAN: WARN init.ps1", out)

    def test_a_marker_that_is_not_an_object_counts_as_not_passed(self):
        proj = make_project()
        for text in ("null", "[]", "42"):
            (proj / "tmp" / "flow").mkdir(parents=True, exist_ok=True)
            (proj / "tmp" / "flow" / "init-ok.json").write_text(text, encoding="utf-8")
            r = flow(proj, "doctor")
            self.assertIn("WARN init.ps1: init.ps1 has not passed", r.stdout)
            self.assertNotIn("Traceback", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
