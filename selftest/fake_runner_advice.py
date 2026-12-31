"""Coder stand-in for the advisor tests. It writes a WRONG tokenizer (whitespace split) unless the hint it is given contains the advisor's advice
("SUPERVISOR ADVICE"); with the advice it writes the right one - like a small model that needed the second opinion. FAKE_NEEDS=never makes it
fail even with the advice (the advisor's advice did not help); FAKE_BLOCKED=1 makes a failing attempt end in BLOKADA. Records the hint it saw in tmp/flow/<step>-advice-seen-<attempt>.txt."""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures_tok import TEST, TOK  # noqa: E402

sid = sys.argv[1] if len(sys.argv) > 1 else "?"
root = Path.cwd()
attempt = int(os.environ.get("FLOW_ATTEMPT", "1"))
note = ""
if "--note" in sys.argv:
    p = Path(sys.argv[sys.argv.index("--note") + 1])
    note = p.read_text(encoding="utf-8") if p.is_file() else ""
tmp = root / "tmp" / "flow"
tmp.mkdir(parents=True, exist_ok=True)
(tmp / f"{sid}-advice-seen-{attempt}.txt").write_text(note, encoding="utf-8")
if "--role" in sys.argv and sys.argv[sys.argv.index("--role") + 1] == "escalation":  # the editing escalation is the real `flow run` (agent CLI)
    argv = [sys.executable, str(root / "AGENT" / "tools" / "flow.py"), "run", sid, "--role", "escalation"] + (sys.argv[sys.argv.index("--note"):][:2] if "--note" in sys.argv else [])
    sys.exit(subprocess.run(argv, cwd=str(root)).returncode)
(root / "tests" / "test_tok.py").write_text(TEST, encoding="utf-8")
good = "SUPERVISOR ADVICE" in note and os.environ.get("FAKE_NEEDS", "advice") != "never"
good = good or "PLAN-FIXED" in (root / "AGENT" / "STEPS.md").read_text(encoding="utf-8")  # the step was corrected (supervisor.py)
# the wrong answer differs from attempt to attempt: identical failures would (rightly) look like a wrong test (SPEC SUSPECT)
(root / "src" / "tok.py").write_text(TOK if good else f"def tokenize(s):\n    return s.split() + ['wrong-{attempt}']\n", encoding="utf-8")
if not good and os.environ.get("FAKE_BLOCKED"):  # a coder that gives up (calls `blocked`) instead of finishing
    print(f"RUNNER: BLOKADA step={sid} turns=1 fake worker gave up")
    sys.exit(3)
print(f"RUNNER: PASS step={sid} turns=1 fake worker")
sys.exit(0)
