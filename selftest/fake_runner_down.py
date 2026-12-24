"""Coder stand-in whose endpoint is gone: with FAKE_DOWN=1 it ends like a worker that lost its LLM endpoint (exit 4, the autopilot halts and keeps
the work); otherwise it is fake_runner_advice (right answer only with the advisor's advice in the note)."""
import os
import runpy
import sys
from pathlib import Path

if os.environ.get("FAKE_DOWN") == "1":
    sid = sys.argv[1] if len(sys.argv) > 1 else "?"
    print(f"RUNNER: LLM_DOWN step={sid} turns=0 the endpoint went away")
    sys.exit(4)
runpy.run_path(str(Path(__file__).with_name("fake_runner_advice.py")), run_name="__main__")
