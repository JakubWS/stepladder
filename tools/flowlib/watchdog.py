"""The logic of supervisor.py (project root): a deterministic watchdog over the autopilot. No model of its own: it reads `flow status` every few minutes and reacts.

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
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time

from . import advisor, gitx, planfix, proc, rescue, runstate, state
from .config import Cfg
from .steps import Steps

USER_STOP = "stopped by AGENT/STOP file"
RETRY_AFTER = 6 * 3600  # a problem that could not be solved is looked at again after this long (the provider, the machine may have changed)


class Supervisor:
    def __init__(self, cfg, max_fixes=2, dry_run=False, auto_approve=True, max_rescues=10):
        self.cfg, self.max_fixes, self.dry = cfg, max_fixes, dry_run
        self.auto_approve, self.max_rescues = auto_approve, max_rescues
        self.status = ""
        self.memory_path = cfg.tmp / "supervisor.json"
        try:
            self.memory = json.loads(self.memory_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.memory = {}
        if not isinstance(self.memory.get("given_up", {}), dict):  # written by the first version
            del self.memory["given_up"]
        self.last_message = ""

    # ---------------------------------------------------------------- small things
    def say(self, text):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}"
        print(line, flush=True)
        self.cfg.tmp.mkdir(parents=True, exist_ok=True)
        with open(self.cfg.tmp / "supervisor.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def say_once(self, text):
        """For states that wait for a human: announce them once, not on every look."""
        if text != self.last_message:
            self.last_message = text
            self.say(text)

    def count(self, kind, key):
        return int(self.memory.get(kind, {}).get(key, 0))

    def bump(self, kind, key, by=1):
        self.memory.setdefault(kind, {})[key] = self.count(kind, key) + by
        self.save()

    def save(self):
        if not self.dry:
            self.cfg.tmp.mkdir(parents=True, exist_ok=True)
            self.memory_path.write_text(json.dumps(self.memory, indent=1), encoding="utf-8")

    def flow(self, *args, capture=False):
        """(exit code, output). Without `capture` the output goes straight to the console."""
        if self.dry and args[0] != "status":
            self.say("DRY RUN: would run flow " + " ".join(args))
            return 0, ""
        if args[0] != "status":
            self.say("run: flow " + " ".join(args))
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run([sys.executable, str(self.cfg.tools / "flow.py"), *args], cwd=str(self.cfg.root), env=env, capture_output=capture,
                           encoding="utf-8" if capture else None, errors="replace" if capture else None)
        return r.returncode, (r.stdout or "") + (r.stderr or "") if capture else ""

    def head(self):
        return gitx.git(self.cfg.root, "rev-parse", "HEAD").stdout.strip()

    # ---------------------------------------------------------------- one look
    def tick(self):
        """Look once and react. True = nothing will ever be left to do here (the watchdog may end)."""
        _, status = self.flow("status", capture=True)
        self.status = status
        found = re.search(r"^PHASE: (\S+)", status, re.M)
        if not found:
            self.say("flow status gave no PHASE:\n" + status.strip()[:600])
            return False
        phase = found.group(1)
        progress = re.search(r"^PROGRESS: (.*)$", status, re.M)
        run = runstate.classify(self.cfg)["cls"]
        print(f"{time.strftime('%H:%M:%S')} phase={phase} run={run} {progress.group(1) if progress else ''}", flush=True)
        if run == "STALLED":
            if self.may_start("stalled"):
                self.say("the autopilot hangs: killing and starting it again")
                self.flow("stop", "--kill")
                self.flow("start")
            return False
        session = runstate.worker_session(self.cfg)
        if run in ("RUNNING", "STARTING") or (session and session.get("alive")):
            return False
        if phase == "DONE":
            self.say("the project is finished")
            return True
        if (self.cfg.agent / "STOP").exists():
            self.say_once("stopped on your request (AGENT/STOP): waiting")
        elif phase == "FINAL":
            return self.final()
        elif phase == "PLAN_REVIEW" and self.auto_approve:
            if self.may_start("plan-review"):
                self.approve_and_start(state.approval_through(self.cfg), "supervisor.py approved the plan (autonomous run)", "the plan lints")
        elif phase == "BLOCKED":
            self.unblock()
        elif phase in ("EXECUTING", "PROOF"):
            step = Steps.load(self.cfg.steps_file).next_id() or "proof"
            if self.may_start(step):
                self.flow("start")
        elif phase == "PLANNING" and planfix.errors_of(self.cfg)[1]:
            self.repair_plan()
        else:
            self.say_once(f"phase {phase} needs you (see `flow status`): waiting")
        return False

    def may_start(self, what):
        """A start that keeps ending without progress (same step, same commit) is not repeated for ever."""
        key = f"{what}@{self.head()}"
        if self.count("starts", key) >= 3:
            self.save_problem(what, f"{what}: `flow start` was tried 3 times without any progress")
            return False
        self.bump("starts", key)
        return True

    def final(self):
        code, out = self.flow("final", capture=True)
        if code == 0 or (self.cfg.agent / "DONE").exists():
            self.say("`flow final` passed: the project is finished")
            return True
        self.save_problem("final", "`flow final` failed:\n" + out[-3000:], restart=False)
        return False

    # ---------------------------------------------------------------- the catch-all
    def parked(self, key):
        """True while a problem that could not be solved waits for its next try."""
        return time.time() - float(self.memory.get("given_up", {}).get(key, 0)) < RETRY_AFTER

    def park(self, key, what):
        self.memory.setdefault("given_up", {})[key] = time.time()
        self.save()
        self.say(f"{what}. It could not be solved automatically; trying again in {RETRY_AFTER // 3600} h. Still watching.")
        self.flow("issue", f"supervisor.py could not solve: {what[:300]}")
        if not self.dry:
            runstate.notify(self.cfg, "stop", "supervisor", what, self.say)

    def save_problem(self, name, problem, restart=True):
        """Hand a situation no rule solves to the rescue session. True = its work was kept."""
        key = f"{name}@{self.head()}"
        if self.parked(key):
            return False
        recent = [t for t in self.memory.get("rescues", []) if time.time() - t < 86400]
        if len(recent) >= self.max_rescues:
            self.park(key, f"{name}: {self.max_rescues} rescue sessions in 24 h are used up")
            return False
        self.say("rescue: " + problem.splitlines()[0][:300])
        if self.dry:
            self.say("DRY RUN: would hand this to the editing agent CLI")
            return False
        self.memory["rescues"] = recent + [time.time()]
        self.save()
        kept, what, limit = rescue.run(self.cfg, problem, self.status, self.say)
        self.say(f"rescue: {what}")
        if limit:
            self.memory["rescues"] = recent
            self.save()
        elif not kept:
            self.park(key, problem.splitlines()[0][:300])
        elif restart:
            self.memory.get("starts", {}).clear()
            self.memory.get("tries", {}).clear()
            steps = Steps.load(self.cfg.steps_file)
            if planfix.errors_of(self.cfg)[1] or state.plan_approved(self.cfg, steps, steps.next_id()):
                self.flow("start")
            elif self.auto_approve:
                self.approve_and_start(state.approval_through(self.cfg), "supervisor.py approved the plan after a rescue", problem.splitlines()[0][:200])
        return kept

    # ---------------------------------------------------------------- a plan that does not lint
    def repair_plan(self):
        steps, errors = planfix.errors_of(self.cfg)
        key = hashlib.sha1(("|".join(errors) + self.head()).encode("utf-8")).hexdigest()[:12]
        if self.parked(key):
            return
        self.say(f"the plan does not lint ({len(errors)} error(s)): " + "; ".join(errors)[:600])
        ready, why = advisor.status(self.cfg)
        problem = "the plan does not lint:\n" + "\n".join(errors)
        if not self.auto_approve and not state.plan_approved(self.cfg, steps, steps.next_id()):
            self.say_once("the plan was not approved as it is now, so it is not repaired and approved for you")
        elif not ready or not gitx.is_clean(self.cfg.root):
            self.say_once(f"no quick repair ({why if not ready else 'the tree is dirty'})")
            self.save_problem("lint", problem)
        elif self.dry:
            self.say("DRY RUN: would ask the advisor to repair the plan")
        else:
            self.ask_and_apply(steps, errors, key)

    def ask_and_apply(self, steps, errors, key):
        through = state.approval_through(self.cfg)
        for round_no in range(1, self.max_fixes + 1):
            self.say(f"asking the advisor for a repair (round {round_no}/{self.max_fixes})")
            blocks, limit = planfix.ask(self.cfg, steps, errors, self.say)
            if limit:
                self.say("the model provider is at its limit: trying again at the next look")
                return
            refused = planfix.apply_all(self.cfg, blocks) if blocks else ["the answer had no usable PLAN block (tmp/flow/planfix-answer.log)"]
            if not refused:
                for b in blocks:
                    self.say(f"applied {b['action']} {b['path']}: {b['reason'][:300]}")
                self.approve_and_start(through, "supervisor.py repaired the plan lint errors and approved the plan", "; ".join(errors)[:300])
                return
            self.say("repair not kept: " + "; ".join(refused)[:600])
            errors = errors + [f"(your previous answer was rejected) {r}" for r in refused]
        if not self.save_problem("lint", "the plan does not lint:\n" + "\n".join(errors)):
            self.park(key, "the plan could not be repaired")

    def approve_and_start(self, through, note, cause):
        code, _ = self.flow("plan-approve", *(["--through", through] if through else []))
        if code != 0:
            self.say("`flow plan-approve` failed: it needs you")
            return False
        self.flow("issue", note, "--cause", cause)
        self.flow("start")
        return True

    # ---------------------------------------------------------------- a blocked step
    def stop_report(self):
        try:
            return (self.cfg.agent / "AUTOPILOT_STOP.md").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def unblock(self):
        report = self.stop_report()
        if USER_STOP in report:
            self.say_once("stopped on your request: waiting (`flow start` to go on)")
            return
        sid = (re.search(r"^- Step: (\S+)", report, re.M) or [None, ""])[1]
        reason = (re.search(r"^- Reason: (.*)$", report, re.M) or [None, "?"])[1]
        steps = Steps.load(self.cfg.steps_file)
        if reason.startswith("working tree not clean"):  # starting again changes nothing while the tree is dirty
            if not gitx.is_clean(self.cfg.root):
                self.save_problem(sid or "run", "the run cannot start: the working tree is not clean")
            elif self.may_start(sid or "run"):
                self.flow("start")
            return
        if "this stop is not a blocker of the code or the tests" in report:  # nothing for a model to advise: the cause may be gone by now
            if self.may_start(sid or "run"):
                self.flow("start")
            return
        if sid != steps.next_id():
            self.save_problem(sid or "run", f"the run stopped outside the next step ({sid or 'run'}): {reason}")
            return
        if self.parked(self.fingerprint(sid)):
            return
        self.say(f"{sid} is blocked: {reason[:200]}")
        if self.plan_of(sid):
            self.apply(sid)
            return
        if self.count("tries", sid) >= self.max_fixes:
            self.give_up(sid, f"{self.max_fixes} rounds of `advise --hard` did not finish it")
            return
        self.bump("tries", sid)
        self.flow("advise", sid, "--hard")
        if self.dry:
            return
        if sid in Steps.load(self.cfg.steps_file).done_ids() and not (self.cfg.agent / "AUTOPILOT_STOP.md").exists():
            self.say(f"{sid} finished")
            self.flow("start")
        elif self.provider_limit(sid):
            self.bump("tries", sid, -1)
            self.say("the model provider is at its limit: trying again at the next look")
        elif self.plan_of(sid):
            self.apply(sid)
        elif sid not in Steps.load(self.cfg.steps_file).done_ids():
            self.give_up(sid, "the advisor gave no plan change (no PLAN block)")

    def fingerprint(self, sid):
        """This stop as it is NOW: a later `flow start` that stops differently (or a new commit) is looked at again."""
        reason = (re.search(r"^- Reason: (.*)$", self.stop_report(), re.M) or [None, "?"])[1]
        return hashlib.sha1(f"{sid}|{reason}|{self.head()}".encode("utf-8")).hexdigest()[:12]

    def give_up(self, sid, why):
        """The rules are used up for this step: the rescue session is the last rung."""
        kept = self.save_problem(sid, f"step {sid} stays blocked: {why}\n{self.stop_report()[-1500:]}")
        if not kept and not self.dry:
            self.memory.setdefault("given_up", {})[self.fingerprint(sid)] = time.time()
            self.save()

    def provider_limit(self, sid):
        records = [r for r in advisor.records(self.cfg, sid) if "tried" not in r]
        report = self.stop_report()
        return bool(records and records[-1].get("limit") in ("exhausted", "transient")) or "provider limit" in report or "quota exhausted" in report

    def plan_of(self, sid):
        """The newest unused PLAN block the advisor wrote for this step AS IT IS NOW (changed text = old advice is void)."""
        step = Steps.load(self.cfg.steps_file).get(sid)
        if not step or sid in Steps.load(self.cfg.steps_file).done_ids():
            return None
        for r in reversed(advisor.mine(self.cfg, step)):
            if r.get("ok") and r.get("plan") and r.get("id") not in self.memory.get("used", []):
                return r
        return None

    def apply(self, sid):
        record = self.plan_of(sid)
        plan = record["plan"]
        if self.count("applied", sid) >= self.max_fixes:
            self.give_up(sid, f"the plan of this step was already changed {self.max_fixes} times")
            return
        if not gitx.is_clean(self.cfg.root):
            self.save_problem(sid, f"{sid}: a plan change is waiting but the tree is dirty")
            return
        steps = Steps.load(self.cfg.steps_file)
        if not self.auto_approve and not state.plan_approved(self.cfg, steps, sid):
            self.give_up(sid, "the plan was not approved before the change, so it is not approved for you")
            return
        through = state.approval_through(self.cfg)
        self.say(f"{sid}: applying the advisor's plan change ({plan['action']}): {plan['reason'][:300]}")
        weaker = planfix.weakens(self.cfg, steps.get(sid), plan["path"], plan["content"]) if plan["action"] == "SPEC" else ""
        if weaker:
            self.give_up(sid, "the advisor's test change weakens the test: " + weaker)
            return
        new_file = self.cfg.tmp / f"{sid}-supervisor-plan.txt"
        if plan["action"] == "REPLACE":
            args = ["amend", "--replace", sid, str(new_file)]
        else:
            args = ["amend", "--spec", sid, plan["path"], "--reason", plan["reason"], "--from", str(new_file)]
        if self.dry:
            self.flow(*args)
            return
        new_file.write_bytes(plan["content"].encode("utf-8"))
        self.memory.setdefault("used", []).append(record.get("id"))
        self.bump("applied", sid)
        code, _ = self.flow(*args)
        if code != 0:
            self.give_up(sid, "`flow amend` refused the change (see the lines above)")
            return
        if plan["action"] == "SPEC" and not gitx.is_tracked(self.cfg.root, plan["path"]):
            (self.cfg.root / plan["path"]).unlink(missing_ok=True)  # the autopilot copies it in again; left here it only dirties the tree
        code, _ = self.flow("plan-approve", *(["--through", through] if through else []))
        if code != 0:
            self.give_up(sid, "`flow plan-approve` failed")
            return
        self.flow("issue", f"supervisor.py changed the plan of {sid} ({plan['action']}) and approved it", "--step", sid, "--cause", plan["reason"][:300])
        self.memory.get("tries", {}).pop(sid, None)
        self.save()
        self.flow("start")


def already_running(cfg):
    lock = cfg.tmp / "supervisor.lock"
    try:
        pid = int(lock.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pid = 0
    if pid and pid != os.getpid() and proc.pid_alive(pid) and proc.is_ours(pid, "supervisor.py") is not False:
        return pid
    cfg.tmp.mkdir(parents=True, exist_ok=True)
    lock.write_text(str(os.getpid()), encoding="utf-8")
    return 0


def main(root, argv=None, description=""):
    ap = argparse.ArgumentParser(prog="supervisor.py", description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("minutes", type=float, help="how often to look at the project")
    ap.add_argument("--once", action="store_true", help="look once and end")
    ap.add_argument("--dry-run", action="store_true", help="only say what would be done")
    ap.add_argument("--max-fixes", type=int, default=2, help="advise --hard rounds and plan changes per step (default 2)")
    ap.add_argument("--no-auto-approve", action="store_true", help="never approve a plan that was not approved before")
    ap.add_argument("--max-rescues", type=int, default=10, help="rescue sessions of the editing agent CLI per 24 h (default 10)")
    ap.add_argument("--reset", action="store_true", help="forget earlier tries (tmp/flow/supervisor.json)")
    a = ap.parse_args(argv)
    if a.minutes <= 0:
        ap.error("minutes must be greater than 0")
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    cfg = Cfg(root)
    other = already_running(cfg)
    if other:
        print(f"supervisor.py already watches this project (pid {other})")
        return 2
    if a.reset:
        (cfg.tmp / "supervisor.json").unlink(missing_ok=True)
    return watch(Supervisor(cfg, a.max_fixes, a.dry_run, not a.no_auto_approve, a.max_rescues), a.minutes, a.once)


def watch(sup, minutes, once):
    sup.say(f"watching {sup.cfg.root} every {minutes:g} min" + (" (dry run)" if sup.dry else "") + "; Ctrl+C ends the watching, not the autopilot")
    try:
        while True:
            try:
                finished = sup.tick()
            except Exception as e:  # one bad look (a locked file, a half-edited plan) must not end the watch
                sup.say(f"error: {type(e).__name__}: {e}")
                finished = False
            if finished or once:
                return 0
            time.sleep(minutes * 60)
    except KeyboardInterrupt:
        sup.say("watching ended")
        return 0
    finally:
        (sup.cfg.tmp / "supervisor.lock").unlink(missing_ok=True)
