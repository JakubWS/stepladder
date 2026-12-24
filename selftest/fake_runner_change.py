"""Coder stand-in for the change-request e2e test: it implements the step the planner planned (S02) with the REFERENCE solution, the way a good
worker would. Any other step: it fails (a plan that grew by accident must not pass silently)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures_change import SOL_COUNT  # noqa: E402

sid = sys.argv[1] if len(sys.argv) > 1 else "?"
if sid != "S02":
    print(f"RUNNER: FAIL step={sid} turns=1 unexpected step")
    sys.exit(1)
(Path.cwd() / "src" / "count.py").write_text(SOL_COUNT, encoding="utf-8")
print(f"RUNNER: PASS step={sid} turns=1 fake worker")
