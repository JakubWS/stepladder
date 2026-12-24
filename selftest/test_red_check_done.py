"""2.10.1 (field: the .NET WPF field project, `init.ps1` after 7 finished steps): `flow ready` red-checked FINISHED steps too, called their spec tests
vacuous (they pass: the step is implemented) and then DELETED the committed spec-test files (the check removed what it had "installed").
Now `flow ready` skips finished steps and a red-check restores the spec-test paths exactly as it found them.
Run: python -m unittest discover -s selftest -v
"""
import sys
import unittest

from fixtures_tok import TEST, TOK
from helpers import TEMPLATE, flow, sh
from test_supervision import spec_project

sys.path.insert(0, str(TEMPLATE / "tools"))


def finish_s01(proj):
    (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
    (proj / "tests" / "test_spec_tok.py").write_text(TEST, encoding="utf-8")
    p = proj / "AGENT" / "STEPS.md"
    p.write_text(p.read_text(encoding="utf-8").replace("- [ ] S01 ", "- [x] S01 "), encoding="utf-8")
    sh(["git", "add", "-A"], proj)
    sh(["git", "commit", "-q", "-m", "S01 done"], proj)


class RedCheckOfFinishedSteps(unittest.TestCase):
    def test_ready_skips_a_finished_step_and_keeps_its_committed_spec_test(self):
        proj = spec_project()
        finish_s01(proj)
        out = flow(proj, "ready").stdout
        self.assertNotIn("S01: spec tests already PASS", out)
        self.assertTrue((proj / "tests" / "test_spec_tok.py").is_file(), "the committed spec test must survive `flow ready`")
        self.assertEqual("", sh(["git", "status", "--porcelain", "--", "tests"], proj).stdout.strip())

    def test_a_red_check_restores_files_that_existed_and_removes_only_its_own(self):
        from flowlib import config, gates
        from flowlib.steps import Steps
        proj = spec_project()
        cfg = config.Cfg(str(proj))
        step = Steps.load(cfg.steps_file).get("S01")
        target = proj / "tests" / "test_spec_tok.py"
        self.assertFalse(target.exists())
        gates.red_check(cfg, step)
        self.assertFalse(target.exists(), "a spec test the check installed is removed again")
        old = ("# an older committed copy\n" + TEST).replace("\n", "\r\n").encode("utf-8")
        target.write_bytes(old)
        gates.red_check(cfg, step)
        self.assertEqual(old, target.read_bytes(), "an existing file gets exactly its own bytes back")


if __name__ == "__main__":
    unittest.main()
