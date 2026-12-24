"""Shared helpers for the self-tests: build a throw-away project with the flow installed (needs git + python)."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE.parent
FAKE_RUNNER = HERE / "fake_runner.py"

PLAN = """# STEPS

- [ ] S01 Tokenizer

---

## S01 Tokenizer
Kind: code
Goal: tokenize arithmetic strings.
Files: `src/tok.py` (new), `tests/test_tok.py` (new)
Tests:
1. tokenize("a+b") == ["a", "+", "b"]
2. tokenize("12 * 3") == ["12", "*", "3"]
3. tokenize("") == []
Success: PASS, tests >= 3
Command: `flow check --filter tests/test_tok.py`
Guard: `"12 * 3"`
"""

BASE_TEST = ("import unittest\n\n\nclass TestBase(unittest.TestCase):\n"
             "    def test_base(self):\n        self.assertEqual(1, 1)\n")


def sh(args, cwd, env=None, timeout=600):
    return subprocess.run(args, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def flow(proj, *args, env=None):
    e = dict(os.environ)
    e.update(env or {})
    return sh([sys.executable, str(proj / "AGENT" / "tools" / "flow.py"), *args], proj, e)


def make_project(stack="python-unittest", flow_cfg=None, plan=PLAN):
    """Install the flow into a temp dir, add a green baseline (1 test), write the plan, commit, approve the plan."""
    proj = Path(tempfile.mkdtemp(prefix="flowproj_"))
    r = sh([sys.executable, str(TEMPLATE / "install.py"), str(proj), "--stack", stack, "--project", "T"], TEMPLATE)
    assert r.returncode == 0, r.stdout + r.stderr
    cfg = {"stack": stack, "project": "T", "reviewer": {"mode": "none"}, "checkpoints": {"every": 0},
           "autopilot": {"runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker", "worker", "worker"],
                         "auto_split": False, "review": False, "red_check": False}}
    for k, v in (flow_cfg or {}).items():
        cfg[k] = v
    (proj / "AGENT" / "flow.json").write_text(json.dumps(cfg), encoding="utf-8")
    for rel, text in {"src/__init__.py": "", "tests/__init__.py": "", "tests/test_base.py": BASE_TEST}.items():
        p = proj / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (proj / "AGENT" / "STEPS.md").write_text(plan, encoding="utf-8")
    for k, v in (("user.name", "Flow Test"), ("user.email", "flow@test.invalid")):
        sh(["git", "config", k, v], proj)
    sh(["git", "add", "-A"], proj)
    r = sh(["git", "commit", "-q", "-m", "baseline"], proj)
    assert r.returncode == 0, r.stdout + r.stderr
    r = flow(proj, "plan-approve")
    assert r.returncode == 0, r.stdout + r.stderr
    return proj
