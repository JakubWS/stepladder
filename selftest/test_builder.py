"""The builder kit (builder/PROMPT.md, README.md, REQUIREMENTS.md) must stay consistent with the tools it tells a model to run."""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import TEMPLATE, flow, sh

BUILDER = TEMPLATE / "builder"
LINE = "Read AGENT/START_SUPERVISOR.md and start executing"
LINE_PL = "Przeczytaj AGENT/START_SUPERVISOR.md i zacznij wykonywać"


def parser_commands():
    sys.path.insert(0, str(TEMPLATE / "tools"))
    try:
        import flow as flow_mod
        ap = flow_mod.build_parser()
        sub = next(a for a in ap._actions if a.__class__.__name__ == "_SubParsersAction")
        return {name: {o for a in p._actions for o in a.option_strings} for name, p in sub.choices.items()}
    finally:
        sys.path.remove(str(TEMPLATE / "tools"))
        for k in [k for k in sys.modules if k == "flow" or k == "flowlib" or k.startswith("flowlib.")]:
            del sys.modules[k]


class KitConsistency(unittest.TestCase):
    def test_every_flow_command_and_flag_mentioned_exists(self):
        cmds = parser_commands()
        checked = 0
        for doc in (BUILDER / "PROMPT.md", BUILDER / "README.md", TEMPLATE / "agent" / "SUPERVISOR.md", TEMPLATE / "agent" / "PLANNER.md"):
            text = doc.read_text(encoding="utf-8")
            for m in re.finditer(r"(?:flow\.py|`flow)\s+([a-z][a-z-]+)((?:\s+(?:--[a-z-]+|\S+))*)", text):
                name = m.group(1)
                if name not in cmds:
                    continue  # prose such as "flow is ..." is not a command
                first = m.group(0).lstrip("`").split("`")[0].split("\n")[0]
                for flag in re.findall(r"(--[a-z][a-z-]+)", first):
                    checked += 1
                    self.assertIn(flag, cmds[name], f"{doc.name}: 'flow {name}' has no {flag}")
        self.assertGreater(checked, 10, "the flag scan must actually find flags")
        for needed in ("ready", "amend", "watch", "report", "plan-approve", "red-check", "budget", "lint", "doctor", "resume", "manual", "autopilot"):
            self.assertIn(needed, cmds)
            self.assertIn(needed, (BUILDER / "PROMPT.md").read_text(encoding="utf-8") + (BUILDER / "README.md").read_text(encoding="utf-8"))
        ready = cmds["ready"]
        for flag in ("--handoff", "--notes-file", "--no-red", "--no-baseline"):
            self.assertIn(flag, ready)
            self.assertIn(flag, (BUILDER / "PROMPT.md").read_text(encoding="utf-8"))
        self.assertIn("--through", cmds["plan-approve"])

    def test_the_supervisor_line_is_identical_everywhere(self):
        for name in ("README.md", "PROMPT.md"):
            self.assertIn(LINE, (BUILDER / name).read_text(encoding="utf-8"), name)
        for name in ("README_pl.md", "PROMPT_pl.md"):
            self.assertIn(LINE_PL, (BUILDER / name).read_text(encoding="utf-8"), name)
        self.assertIn("START_SUPERVISOR.md", (TEMPLATE / "agent" / "ROOT_AGENTS.md").read_text(encoding="utf-8"))

    def test_the_builder_prompt_keeps_its_prohibitions(self):
        text = (BUILDER / "PROMPT.md").read_text(encoding="utf-8")
        for must in ("Never push", "Never run `flow plan-approve`", "Never run the worker", "No secrets", "Do not edit the template", "TEMPLATE_DIR", "PROJECT_DIR", "REQUIREMENTS_FILE"):
            self.assertIn(must, text)

    def test_requirements_form_has_placeholders_and_the_fields_the_prompt_relies_on(self):
        text = (BUILDER / "REQUIREMENTS.md").read_text(encoding="utf-8")
        self.assertGreater(text.count("<<"), 15)
        for field in ("Python interpreter", "Acceptance criterion", "Source of truth", "NAME of the environment variable", "context files", "Out of scope"):
            self.assertIn(field, text)
        text_pl = (BUILDER / "REQUIREMENTS_pl.md").read_text(encoding="utf-8")
        for field in ("Interpreter Pythona", "Kryterium odbioru", "Źródło prawdy", "NAZWA zmiennej środowiskowej", "pliki kontekstu", "Poza zakresem"):
            self.assertIn(field, text_pl)
        for key in ("sandbox", "mutation", "api_key_env", "context-files", "(human)"):
            self.assertTrue(key in (BUILDER / "PROMPT.md").read_text(encoding="utf-8"), key)


class BuilderDryRun(unittest.TestCase):
    """Replays the sequence the prompt prescribes (without a model) and checks that its exit criteria are reachable."""

    def test_documented_sequence_reaches_ready_pass_and_the_supervisor_line_works(self):
        proj = Path(tempfile.mkdtemp(prefix="builder_"))
        r = sh([sys.executable, str(TEMPLATE / "install.py"), str(proj), "--stack", "python-unittest", "--project", "Demo",
                "--context-files", "AGENTS.md,QWEN.md,GEMINI.md"], TEMPLATE)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        for fn in ("AGENTS.md", "QWEN.md", "GEMINI.md"):
            self.assertIn("START_SUPERVISOR.md", (proj / fn).read_text(encoding="utf-8"))
        for k, v in (("user.name", "B"), ("user.email", "b@test.invalid")):
            sh(["git", "config", k, v], proj)
        self.assertIn("flow ", flow(proj, "--version").stdout)
        (proj / "AGENT" / "spec" / "00-assumptions.md").write_text(
            "# Assumptions\n\nAdds numbers.\n\n## Definition of done\n- D1: add(a, b) returns the sum\n- D2 (human): the README reads well\n", encoding="utf-8")
        (proj / "AGENT" / "spec" / "01-architecture.md").write_text("# Architecture\n\nOne module src/calc.py.\n", encoding="utf-8")
        (proj / "src").mkdir(exist_ok=True)
        (proj / "tests").mkdir(exist_ok=True)
        (proj / "src" / "__init__.py").write_text("", encoding="utf-8")
        (proj / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (proj / "tests" / "test_base.py").write_text("import unittest\n\n\nclass T(unittest.TestCase):\n    def test_base(self):\n        self.assertEqual(1, 1)\n", encoding="utf-8")
        spec = proj / "AGENT" / "spec-tests" / "S01" / "tests"
        spec.mkdir(parents=True)
        (spec / "test_calc_spec.py").write_text(
            "import unittest\n\nfrom src.calc import add\n\n\nclass Spec(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(5, add(2, 3))\n        self.assertIsInstance(add(2, 3), int)\n"
            "    def test_neg(self):\n        self.assertEqual(-1, add(2, -3))\n        self.assertLess(add(2, -3), 0)\n"
            "    def test_zero(self):\n        self.assertEqual(0, add(0, 0))\n        self.assertFalse(add(0, 0))\n", encoding="utf-8")
        (proj / "AGENT" / "STEPS.md").write_text("""# STEPS

- [ ] S01 Add

---

## S01 Add
Kind: code
Goal: provide add(a, b) returning the sum of two integers.
Files: `src/calc.py` (new)
Spec-tests: `tests/test_calc_spec.py`
Covers: D1
Tests:
1. add(2, 3) == 5
2. add(2, -3) == -1
3. add(0, 0) == 0
Success: PASS, tests >= 3
Command: `flow check --filter tests/test_calc_spec.py`
Guard: `-1`
""", encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "Skeleton, specs and flow configuration"], proj)
        r = flow(proj, "lint")
        self.assertEqual(0, r.returncode, r.stdout)
        r = flow(proj, "red-check", "S01")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        notes = proj.parent / (proj.name + "_notes.txt")
        notes.write_text("Batches: approve through S01.\nSkipped: none.\n", encoding="utf-8")
        self.assertEqual(0, flow(proj, "ready", "--handoff", "--notes-file", str(notes)).returncode)
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "Plan, spec tests and supervisor handoff"], proj)
        r = flow(proj, "ready")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("READY: PASS", r.stdout)
        # the supervisor's first command after reading the handoff: a compact, phase-aware resume that points at approval
        out = flow(proj, "resume").stdout
        self.assertIn("PHASE: PLAN_REVIEW", out)
        self.assertEqual(1, flow(proj, "autopilot").returncode, "an unapproved plan must not run")
        self.assertIn("plan not approved", flow(proj, "autopilot").stdout)


if __name__ == "__main__":
    unittest.main()
