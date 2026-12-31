#!/usr/bin/env python3
"""supervisor.py - a deterministic watchdog over the autopilot. No model of its own: it reads `flow status` every few minutes and reacts.

    python supervisor.py 5              look at the project every 5 minutes
    python supervisor.py 5 --once       look once and end
    python supervisor.py 5 --dry-run    only say what it would do

What it does (autonomous: you are only needed for what no program can do):
  autopilot running / a manual worker running -> nothing
  autopilot stalled                           -> `flow stop --kill`, then `flow start`
  autopilot not running, steps left           -> `flow start`
  plan waiting for approval                   -> `flow plan-approve`, `flow start` (--no-auto-approve turns this off)
  plan does not lint                          -> ask the advisor for PLAN blocks, keep them only if the whole plan lints, approve, start
  blocked on a step                           -> `flow advise Sxx --hard` (advice, attempts, escalations, gates, commit), then `flow start`
  still blocked and the advisor wrote a PLAN  -> `flow amend`, `flow plan-approve`, `flow start`
  all steps done                              -> `flow final`
  anything else, or the rules above fail      -> RESCUE: the editing agent CLI repairs the project; its work is thrown away if it removes or
                                                 weakens a test, unticks a finished step, touches the tools or rewrites history
  nothing helps                               -> notify (autopilot.on_stop_cmd), try again in 6 h, go on watching

It never pushes or releases, and a stop you asked for (`flow stop`) stays stopped. Running this program IS your approval of its plan changes.
Log: tmp/flow/supervisor.log; memory: tmp/flow/supervisor.json (delete it, or use --reset, to give a step new tries).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / "AGENT" / "tools"


def run():
    if not (TOOLS / "flowlib" / "watchdog.py").is_file():
        print(f"no {TOOLS / 'flowlib' / 'watchdog.py'}: put supervisor.py in the root of a project with the flow installed")
        return 2
    sys.path.insert(0, str(TOOLS))
    from flowlib.watchdog import main
    return main(ROOT, sys.argv[1:], __doc__)


if __name__ == "__main__":
    sys.exit(run())
