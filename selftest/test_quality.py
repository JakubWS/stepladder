"""Quality gates: static analysis, requirements traceability (Definition of done <-> Covers)."""
import sys
import unittest

from helpers import PLAN, flow, make_project, sh
from fixtures_tok import TEST, TOK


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


class StaticGate(unittest.TestCase):
    def test_syntax_error_fails_the_static_gate_before_any_test_runs(self):
        proj = make_project()
        (proj / "src" / "tok.py").write_text("def tokenize(s:\n    return s\n", encoding="utf-8")
        (proj / "tests" / "test_tok.py").write_text(TEST, encoding="utf-8")
        r = flow(proj, "static")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("STATIC: FAIL", r.stdout)
        r = flow(proj, "gates", "S01")
        self.assertEqual(1, r.returncode)
        self.assertIn("GATE: static analysis failed", r.stdout)
        self.assertNotIn("$ flow check", r.stdout, "static analysis must stop before the (slower) tests")

    def test_clean_files_pass_and_disabling_works(self):
        proj = make_project()
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")
        (proj / "tests" / "test_tok.py").write_text(TEST, encoding="utf-8")
        r = flow(proj, "static")
        self.assertIn(r.stdout.strip().splitlines()[-1], ("STATIC: OK", "STATIC: SKIPPED"), r.stdout)
        self.assertEqual(0, r.returncode)
        proj2 = make_project(flow_cfg={"check": {"static": False}})
        (proj2 / "src" / "tok.py").write_text("def broken(:\n", encoding="utf-8")
        self.assertEqual("STATIC: NONE", flow(proj2, "static").stdout.strip().splitlines()[-1])

    def test_per_file_and_whole_project_modes(self):
        per_file = ["{python}", "-c", "import sys; sys.exit(1 if 'BAD' in open(sys.argv[1]).read() else 0)", "{file}"]
        proj = make_project(flow_cfg={"check": {"static_cmd": per_file}})
        (proj / "src" / "good.py").write_text("x = 1\n", encoding="utf-8")
        (proj / "src" / "bad.py").write_text("BAD = 1\n", encoding="utf-8")
        with FlowlibIn(proj):
            from flowlib import static
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            self.assertEqual("ok", static.run_static(cfg, ["src/good.py"])[0])
            st, lines = static.run_static(cfg, ["src/good.py", "src/bad.py"])
            self.assertEqual("fail", st)
            self.assertFalse(static.whole_project(cfg))
        whole = ["{python}", "-c", "raise SystemExit(3)"]
        proj = make_project(flow_cfg={"check": {"static_cmd": whole}})
        with FlowlibIn(proj):
            from flowlib import static
            from flowlib.config import Cfg
            cfg = Cfg(proj)
            self.assertTrue(static.whole_project(cfg))
            self.assertEqual("none", static.run_static(cfg, [])[0], "nothing changed: whole-project tools do not run")
            self.assertEqual("fail", static.run_static(cfg, [], all_files=True)[0], "baseline mode runs it")

    def test_autopilot_stops_when_the_static_baseline_is_already_red(self):
        proj = make_project(flow_cfg={"check": {"static_cmd": ["{python}", "-c", "raise SystemExit(3)"]},
                                      "autopilot": {"runner_cmd": [sys.executable, str(__import__("helpers").FAKE_RUNNER)],
                                                    "attempt_plan": ["worker"], "auto_split": False, "review": False, "red_check": False}})
        r = flow(proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("static analysis baseline fails", r.stdout)


SPEC = """# 00 Assumptions

## Product
- thing

## Definition of done (product level)
- D1: tokenizer splits arithmetic strings (`flow check` PASS)
- D2: empty input returns an empty list
- D3 (human): README reads well

## Assumptions made
- none
"""


class Traceability(unittest.TestCase):
    def _lint(self, plan, spec=SPEC):
        proj = make_project(plan=plan)
        (proj / "AGENT" / "spec" / "00-assumptions.md").write_text(spec, encoding="utf-8")
        with FlowlibIn(proj):
            from flowlib.config import Cfg
            from flowlib.lint import lint
            from flowlib.steps import Steps
            cfg = Cfg(proj)
            return lint(cfg, Steps.load(cfg.steps_file))

    def test_uncovered_item_is_an_error_human_item_is_not(self):
        errs, _ = self._lint(PLAN)
        joined = "\n".join(errs)
        self.assertIn("D1 is not covered", joined)
        self.assertIn("D2 is not covered", joined)
        self.assertNotIn("D3", joined)

    def test_covers_clears_the_errors_and_unknown_ids_are_rejected(self):
        errs, _ = self._lint(PLAN.replace("Kind: code\n", "Kind: code\nCovers: D1, D2\n"))
        self.assertEqual([], [e for e in errs if "requirements" in e or "Covers" in e], errs)
        errs, _ = self._lint(PLAN.replace("Kind: code\n", "Kind: code\nCovers: D1, D2, D9\n"))
        self.assertTrue(any("D9" in e for e in errs), errs)

    def test_unfilled_section_and_missing_ids_are_tolerated_or_warned(self):
        errs, _ = self._lint(PLAN, spec="## Definition of done (product level)\n- D1: <<fill in>>\n")
        self.assertEqual([], [e for e in errs if "requirements" in e])
        errs, warns = self._lint(PLAN, spec="## Definition of done (product level)\n- it works\n- it is fast\n")
        self.assertEqual([], [e for e in errs if "requirements" in e])
        self.assertTrue(any("no IDs" in w for w in warns), warns)

    def test_template_spec_installs_with_ids(self):
        proj = make_project()
        text = (proj / "AGENT" / "spec" / "00-assumptions.md").read_text(encoding="utf-8")
        self.assertIn("- D1:", text)
        self.assertIn("(human)", text)


if __name__ == "__main__":
    unittest.main()
