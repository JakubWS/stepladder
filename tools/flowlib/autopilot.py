"""Autopilot: unattended loop  preflight -> worker -> independent gates -> review -> commit, with retries.

Per step: attempt_plan (default worker, worker+note, escalation+note), rollback after every failed attempt,
failure triage -> a cumulative per-step hint (tmp/flow/Sxx-hint.md) for the next attempt, optional auto-split of a step that keeps failing.
A BLOCKER (the same failure again, a SPEC SUSPECT, a red-check / baseline that fails before the step) goes to the ADVISOR (advisor.py): a
stronger model writes advice that leads the coder's next prompt; a defect that no coder can fix stops the run WITH its diagnosis, never without a word.
STOP file/flag, run state + event log for observers (`flow wait`). One card, two local models (gpu.swap): the conductor puts the right model
on the card for each phase (gpu.py), hiding the load behind CPU-bound work. It pushes only when autopilot.push says so, never forced.
Any unexpected condition ends in AUTOPILOT_STOP.md and a terminal
run state, not in improvisation. Exit codes: 0 done, 1 stopped (report in AUTOPILOT_STOP.md), 2 another autopilot runs, 3 crashed.
"""
import json
import os
import re
import signal
import sys
import time
import traceback

from . import (advisor, agentcli, breakers, brief, gates, gitx, gpu, invariants, ladder, llm, proc, proof, proofix, proofspec, recover, review,
               runstate, specs, state, static, supervisor, suspect, triage)
from .check import run_check
from .lint import lint
from .steps import Steps
from .util import any_match, clip, first_error_fingerprint, now, read_text_or, write_bytes_text


KEEP_CLASSES = {"compile", "test_fail", "no_tests", "weak_tests", "mutation", "sizes", "review", "acceptance"}
KEPT_HEADER = ("THE FILES OF YOUR PREVIOUS ATTEMPT ARE STILL IN THE TREE (see `git status`). Repair them IN PLACE with replace_in_file, "
               "touching only what the errors below point at; do not rewrite files from scratch and do not invent APIs: read the real definitions.\n\n")


def esc_attempts(cfg):
    """escalation.attempts: how many editing-escalation attempts end the ladder (1..10; a bad value counts as 1)."""
    try:
        return max(1, min(int(cfg.get("escalation.attempts", 1)), 10))
    except (TypeError, ValueError, OverflowError):
        return 1


class Halt(Exception):
    def __init__(self, step, reason, evidence="", code=1):
        super().__init__(reason)
        self.step, self.reason, self.evidence, self.code = step, reason, evidence, code


class Terminated(BaseException):
    """SIGTERM / SIGHUP / SIGBREAK turned into an exception, so the run ends with a recorded state instead of silently."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


def lock_path(cfg):
    return cfg.tmp / "autopilot.lock"


def lock_owner(cfg):
    """pid of a LIVE autopilot (or 0)."""
    try:
        pid = int(json.loads(lock_path(cfg).read_text(encoding="utf-8"))["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    return pid if runstate.alive(pid) else 0


def acquire_lock(cfg, run_id=""):
    """Single-instance guard. Returns 0 on success, else the pid of the running autopilot."""
    lock_path(cfg).parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(str(lock_path(cfg)), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, json.dumps({"pid": os.getpid(), "run_id": run_id, "started": now()}).encode("utf-8"))
            os.close(fd)
            return 0
        except FileExistsError:
            owner = lock_owner(cfg)
            if owner and owner != os.getpid():
                return owner
            try:
                lock_path(cfg).unlink()  # stale lock of a dead autopilot
            except OSError:
                pass
    return 1


class Autopilot:
    def __init__(self, cfg, once=False, max_attempts=None, hard=False):
        self.cfg, self.once, self.max_attempts, self.hard = cfg, once, max_attempts, hard
        self.digest, self.branch = "", ""
        self.cur_step, self.terminating, self.warned_remote = "-", False, False
        self.why_not = ""  # why the advisor was not asked at the last blocker (the stop report says it)
        self.wide = False  # see run_step
        self.adopted = ""  # --hard: the step whose leftover work the gates passed and that was committed as it was
        self.vacuous = set()  # steps started although their tests already passed (autopilot.vacuous_red_check = run)
        cfg.tmp.mkdir(parents=True, exist_ok=True)
        self.run_id = os.environ.get("FLOW_RUN_ID") or runstate.new_run_id()
        self.rs = runstate.Run(cfg, self.run_id)

    # ---- attempt state: lets a restart tell "interrupted attempt" from "someone's work"
    def state_path(self):
        return self.cfg.tmp / "attempt-state.json"

    def mark_attempt(self, sid, n, role=""):
        self.cur_step = sid
        runstate.atomic_write(self.state_path(), json.dumps(
            {"step": sid, "attempt": n, "base": gitx.git(self.cfg.root, "rev-parse", "HEAD").stdout.strip(), "t": now()}))
        self.rs.update(step=sid, attempt=n, phase="attempt")
        self.rs.event("attempt_start", step=sid, attempt=n, role=role)

    def note_child(self, argv, marker=None):
        """Record the worker process (pid + a marker of its command line) so that a restart can reap it if this autopilot is killed."""
        def hook(p):
            try:
                st = json.loads(self.state_path().read_text(encoding="utf-8"))
                st["child_pid"] = p.pid
                st["child_marker"] = marker or os.path.basename(str(argv[1] if len(argv) > 1 else argv[0]))
                runstate.atomic_write(self.state_path(), json.dumps(st))
            except (OSError, ValueError):
                pass
        return hook

    def clear_attempt(self):
        try:
            self.state_path().unlink()
        except OSError:
            pass

    def recover(self):
        """After a crash/kill: undo the half-done attempt (only when the state file proves it was ours)."""
        try:
            st = json.loads(self.state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        cfg, sid = self.cfg, st.get("step", "main")
        child = int(st.get("child_pid") or 0)
        if child and proc.pid_alive(child):  # the worker of the killed autopilot may still be writing into the tree
            ours = proc.is_ours(child, st.get("child_marker", ""))
            if ours:
                self.log(f"RECOVERY: killing the orphaned worker process {child} of the interrupted attempt")
                if not proc.kill_pid_tree(child):
                    raise Halt(sid, f"orphaned worker process {child} could not be killed", "kill it by hand, then start again")
            elif ours is None:
                raise Halt(sid, f"a worker process of the interrupted attempt (pid {child}) may still be running and cannot be verified",
                           "check it (ps / Task Manager), kill it if it is a stale flow.py run, then start again")
        try:
            from . import mutate
            mutate.restore_leftovers(cfg, self.log)
        except ImportError:
            pass
        head = gitx.git(cfg.root, "rev-parse", "HEAD").stdout.strip()
        dirty = not gitx.is_clean(cfg.root)
        if head == st.get("base"):
            if dirty and self.hard:
                self.log(f"RECOVERY: {sid}: the killed attempt left work in the tree; --hard will judge it with the gates")
            elif dirty:
                self.log(f"RECOVERY: rolling back the interrupted attempt {st.get('attempt')} of {sid} (started {st.get('t')})")
                self.rollback_raw(sid)
            else:
                self.log(f"RECOVERY: interrupted attempt of {sid} left nothing behind")
        elif dirty and self.hard:
            self.log(f"RECOVERY: {sid}: HEAD moved and the tree is dirty; --hard will judge the leftovers with the gates")
        elif dirty:
            raise Halt(sid, "interrupted attempt and HEAD moved: the tree is dirty and cannot be attributed safely",
                       "\n".join(gitx.dirty_summary(cfg.root)) + "\nKeep it: review, `flow gates <Sxx>`, `flow commit <Sxx>`. "
                       "Throw it away: `flow discard --yes` (a full copy is kept in tmp/flow/discarded-*). Then `flow start`.")
        else:
            self.log(f"RECOVERY: the interrupted attempt of {sid} had already been committed")
        self.clear_attempt()

    def log(self, msg):
        line = f"{now()} {msg}"
        print(line, flush=True)
        with open(self.cfg.tmp / "autopilot.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def beat(self, step, attempt, what):
        write_bytes_text(self.cfg.tmp / "heartbeat.json", json.dumps(
            {"t": now(), "step": step, "attempt": attempt, "state": what}))
        self.rs.update(step=step, attempt=attempt, phase=what)

    def check_branch(self):
        now_branch = gitx.git(self.cfg.root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        if self.branch and now_branch != self.branch:
            raise Halt("main", f"git branch changed from {self.branch} to {now_branch} while the autopilot ran", "someone switched branches")

    def notify(self, event, step, reason=""):
        """Run autopilot.on_stop_cmd / on_done_cmd (argv list or shell string). Context only via FLOW_* env vars."""
        runstate.notify(self.cfg, event, step, reason, self.log)

    def check_stop(self, step):
        if (self.cfg.agent / "STOP").exists():
            raise Halt(step, "stopped by AGENT/STOP file", "remove AGENT/STOP to continue")

    def rollback_raw(self, sid):
        if not gitx.rollback(self.cfg.root):
            raise Halt(sid, "rollback left the working tree dirty", "\n".join(gitx.dirty_summary(self.cfg.root)))

    def rollback(self, step):
        self.rollback_raw(step.id if step else "main")
        self.clear_attempt()

    def stamp(self):
        """Reproducibility fields stored with every attempt record."""
        from . import __version__
        import hashlib
        raw = json.dumps(self.cfg.data, sort_keys=True, default=str).encode("utf-8")
        return {"ver": __version__, "model": self.digest, "cfg": hashlib.sha1(raw).hexdigest()[:10]}

    # ---------------------------------------------------------------- preflight
    def adopt(self):
        """--hard: work left in the tree (a manual escalation, a killed attempt) is judged like an attempt (same approval/dependency checks, spec
        tests installed, same gates, e2e at a checkpoint, same review, same post-commit invariants): PASS -> committed as the next step, FAIL ->
        a COMPLETE copy goes to tmp/flow/discarded-hard-Sxx-* and the tree is rolled back, so the ladder starts from a clean tree."""
        cfg = self.cfg
        if gitx.is_clean(cfg.root):
            return
        ws = runstate.worker_session(cfg)
        if ws and ws.get("alive"):
            raise Halt("main", f"--hard: a manual `flow run` of {ws.get('step', '?')} is still running (pid {ws.get('pid')})",
                       "wait for it (or kill it), then run again: the tree is not touched")
        self.check_stop("main")
        steps = Steps.load(cfg.steps_file)
        sid = steps.next_id()
        step = steps.get(sid) if sid else None
        if not step:
            raise Halt("main", "--hard: the tree is dirty and there is no pending step to attribute it to", "\n".join(gitx.dirty_summary(cfg.root)))
        self.cur_step = sid
        mine = [r for r in gitx.changed_files(cfg.root) if any_match(r, cfg.hard_protected()) and not r.startswith("tmp/")]
        if mine:  # a hand edit of the plan/config/bookkeeping (an ENV fix, a half-done commit) is not the coder's output: never judged, never discarded
            raise Halt(sid, "--hard: the tree holds changes in protected paths (" + ", ".join(mine[:4]) + "), they are neither judged nor discarded",
                       "commit them on their own (e.g. `git add AGENT && git commit -m ...`) or `flow discard --yes`, then run again")
        if cfg.get("autopilot.require_plan_approval", True) and not state.plan_approved(cfg, steps, sid):
            raise Halt(sid, "--hard: plan not approved, the leftovers in the tree are not judged", "the user must agree, then run: flow plan-approve")
        for dep in step.depends():
            if dep not in steps.done_ids():
                raise Halt(sid, f"--hard: dependency {dep} is not done, the leftovers in the tree are not judged")
        for req in cfg.get("step_requires", []):
            if req.get("step") == sid:
                text = (cfg.root / req["file"]).read_text(encoding="utf-8", errors="replace") if (cfg.root / req["file"]).exists() else ""
                if not re.search(req.get("regex", ""), text, re.M):
                    raise Halt(sid, req.get("message") or f"--hard: {req['file']} lacks required marker {req.get('regex')}")
        self.log(f"HARD: {sid}: the tree holds uncommitted work ({len(gitx.dirty_summary(cfg.root))} paths); judging it like an attempt")
        specs.install(cfg, step)  # an attempt starts with the frozen spec tests in place: so does this judgement
        cp = self.is_checkpoint(steps, sid)
        ws = runstate.worker_session(cfg, raw=True) or {}
        role = ws.get("role") if ws.get("step") == sid and ws.get("role") in ("worker", "escalation") else "escalation"
        before = os.environ.get("FLOW_UNDER_AUTOPILOT")
        os.environ["FLOW_UNDER_AUTOPILOT"] = "1"  # like an attempt: nothing is "carried over", every dirty path is judged
        try:  # n = 2: the review sees "more than one attempt" (the leftovers exist because an earlier attempt did not close the step)
            res = self.judge(sid, step, 2, role, cp, False,
                             {"ok": False, "turns": 0, "sec": 0.0, "role": role, "status": "PASS", "report": "", "wide": False})
        finally:
            if before is None:
                os.environ.pop("FLOW_UNDER_AUTOPILOT", None)
            else:
                os.environ["FLOW_UNDER_AUTOPILOT"] = before
        if res["ok"]:
            good, msg = state.commit_step(cfg, sid, who="autopilot-hard", note="adopted leftovers, gates PASS", force_git=True)
            self.log(f"HARD: {sid}: gates PASS -> {msg}")
            if not good:
                raise Halt(sid, "--hard: gates passed but the commit failed", msg)
            self.rs.event("hard_adopted", step=sid)
            self.adopted = sid
            if cfg.get("autopilot.invariants", True):
                problems = invariants.check_commit(cfg, step, self.branch)
                if problems:
                    raise Halt(sid, "invariant violated after the commit: " + "; ".join(problems[:3]), "\n".join(problems))
            self.maybe_push("checkpoint" if cp else "step")
            return
        self.log(f"HARD: {sid}: {res['reason']}, the leftovers are discarded and the step is retried by the ladder\n{clip(res['report'], 400, 900)}")
        keep = cfg.tmp / f"discarded-hard-{sid}-{now('%Y%m%d%H%M%S')}"
        saved = gitx.save_work(cfg.root, keep)  # the COMPLETE work (real patch + verbatim files, untracked ones too)
        patch = keep / "work.patch"
        if not saved and not (patch.is_file() and patch.stat().st_size > 0):  # deletions only / oversized files live in the patch
            raise Halt(sid, "--hard: the leftovers could not be copied, so they are NOT rolled back", "\n".join(gitx.dirty_summary(cfg.root)) +
                       "\nKeep them: `flow gates`, `flow commit`; drop them: `flow discard --yes`")
        self.rollback_raw(sid)

    def preflight(self, steps, sid):
        cfg, step = self.cfg, steps.get(sid)
        errs, _ = lint(cfg, steps)
        if errs:
            raise Halt(sid, "plan lint failed: " + "; ".join(errs[:3]), "run: flow lint")
        if cfg.get("autopilot.require_plan_approval", True) and not state.plan_approved(cfg, steps, sid):
            raise Halt(sid, "plan not approved", "the user must agree, then run: flow plan-approve")
        for dep in step.depends():
            if dep not in steps.done_ids():
                raise Halt(sid, f"dependency {dep} is not done")
        for req in cfg.get("step_requires", []):
            if req.get("step") == sid:
                text = (cfg.root / req["file"]).read_text(encoding="utf-8", errors="replace") if (cfg.root / req["file"]).exists() else ""
                if not re.search(req.get("regex", ""), text, re.M):
                    raise Halt(sid, req.get("message") or f"{req['file']} lacks required marker {req.get('regex')}")
        self.wait_for_worker(sid)
        if not gitx.is_repo(cfg.root) or not gitx.has_head(cfg.root):
            raise Halt(sid, "project is not a git repository with at least one commit")
        if not gitx.is_clean(cfg.root):
            raise Halt(sid, "working tree not clean", "\n".join(gitx.dirty_summary(cfg.root)))
        gpu.prefetch(cfg, "worker", self.log)  # the coder loads while the baseline check below (CPU) runs
        base, flaky = gates.check_with_retry(cfg, "baseline")
        if flaky:
            self.log("WARN: baseline check was flaky (failed once, passed on rerun; see tmp/flow/flaky.log)")
        if not base.passed:
            self.blocked(steps, sid, "preflight:baseline", "baseline check does not PASS on the clean tree", base.text()[-800:])
        if static.whole_project(cfg):
            st, lines = static.run_static(cfg, [], all_files=True)
            if st == "fail":
                self.blocked(steps, sid, "preflight:static", "static analysis baseline fails on the clean tree (fix it or set check.static to false)",
                             "\n".join(lines[:10]))
        if (step.accept() or step.spec_tests()) and cfg.get("autopilot.red_check", True):
            ok, msg = gates.red_check(cfg, step)
            self.log(msg)
            if not ok and gates.only_vacuous(msg) and gates.run_vacuous(cfg, steps):
                # an earlier step already wrote this behaviour: the step still runs (its own tests, all gates), it does not stop the run
                self.log(f"WARN: {sid}: its spec tests / Accept already pass before the step - an earlier step implemented it; "
                         f"the step runs anyway (autopilot.vacuous_red_check = run) and the gates decide")
                self.rs.event("red_check_vacuous_run", step=sid)
                from . import journal
                journal.log(cfg, "NOTE", f"red-check vacuous, step run anyway: {msg[:300]}", step=sid)
                self.vacuous.add(sid)
                ok = True
            if not ok:
                self.blocked(steps, sid, "preflight:red-check", msg, msg, "the supervisor must fix the acceptance test (AGENT/acceptance)")

    # ---------------------------------------------------------------- the advisor
    def advisor_on(self):
        return advisor.status(self.cfg)[0]

    def escalation_ok(self):
        """(usable, why not): can an 'escalation' attempt really run as one? Never answered by guessing: the attempt would otherwise fall back to the local worker."""
        cfg = self.cfg
        if not cfg.get("escalation.enabled"):
            return False, "escalation.enabled is false"
        if agentcli.configured(cfg) and not agentcli.available(cfg):
            return False, f"the agent CLI '{(agentcli.command(cfg) or ['(escalation.cmd is empty)'])[0]}' is not in PATH"
        return True, ""

    def announce_advisor(self):
        """The first lines of every run say whether a blocker will meet a second opinion or stop the run. Required but not effective = no start."""
        cfg = self.cfg
        eff, why = advisor.status(cfg)
        self.log(f"ADVISOR: {'ON' if eff else 'OFF'} - {why}")
        self.rs.event("advisor", on=eff, why=why[:200])
        self.rs.update(advisor="on" if eff else "off")
        plan = cfg.get("autopilot.attempt_plan", [])
        ok, esc_why = self.escalation_ok()
        if "escalation" in plan and not ok:
            self.log(f"WARN: attempt_plan lists 'escalation' but {esc_why}: those attempts run with the LOCAL worker")
        if not eff and advisor.required(cfg):
            raise Halt("main", "advisor.required is set but the advisor is not effective: " + why,
                       "fix the agent CLI (flow doctor), or set advisor.required to false to run without a second opinion")

    def blocked(self, steps, sid, kind, reason, evidence, hint=""):
        """A blocker that happens BEFORE any attempt (the planner's tests fail the red-check, the clean tree is red): no coder can fix it, but the
        advisor can DIAGNOSE it. Always ends in a Halt - with the diagnosis in the stop report instead of a bare reason."""
        cfg = self.cfg
        self.why_not = ""
        if not self.advisor_on():
            self.why_not = "the advisor is not available - " + advisor.status(cfg)[1]
        elif not cfg.get("advisor.preflight", True):
            self.why_not = "advisor.preflight is false"
        else:
            step = steps.get(sid)
            key = advisor.blocker_key(cfg, kind, reason, evidence)
            old = advisor.cached(cfg, step, key)
            if old:
                self.log(f"ADVISOR: the same blocker as before: advice of {old['t']} shown again (no new call): {advisor.summary(old)}")
                advisor.append(cfg, {**{k: v for k, v in old.items() if not k.startswith("_")}, "t": now(), "run": self.run_id, "reused": True})
            else:
                self.advise(steps, sid, kind, reason, evidence, 0, 1, 1, key=key)
        raise Halt(sid, reason, hint or evidence)

    def advise(self, steps, sid, kind, reason, evidence, after_attempt, round_no, total, key=""):
        """One consultation: state + events around advisor.consult. Returns its record (ok or not)."""
        cfg = self.cfg
        self.beat(sid, after_attempt, "advisor")
        self.rs.update(blocker={"step": sid, "kind": kind, "round": round_no, "reason": reason[:160]})
        self.rs.event("advice_request", step=sid, kind=kind, round=round_no)
        gpu.prefetch(cfg, "worker", self.log)  # the cloud advisor works without the card: the coder loads while it thinks
        rec = advisor.consult(cfg, steps.get(sid), kind, reason, evidence, round_no, total, self.log, self.run_id, after_attempt, key=key)
        self.rs.event("advice", step=sid, kind=kind, round=round_no, ok=rec.get("ok", False), cls=rec.get("class", ""), model=rec.get("model", ""),
                      error=(rec.get("error") or "")[:120])
        self.log(f"ADVISOR: {sid} round {round_no}/{total}: {advisor.summary(rec)}")
        return rec

    def not_consulted(self, h):
        """Why the advisor was not asked for this stop: the stop report always says it."""
        if getattr(self, "why_not", ""):
            return self.why_not
        eff, why = advisor.status(self.cfg)
        if not re.fullmatch(r"S\d+[a-z]*", str(h.step)):
            return "this stop is not about a step"
        if not eff:
            return "the advisor is not available - " + why
        return ("this stop is not a blocker of the code or the tests (environment, git state, plan approval, a human decision or a safety check): "
                "a stronger model cannot change it")

    def wait_for_worker(self, sid):
        if self.cfg.get("autopilot.runner_cmd"):
            return
        rc = llm.role_cfg(self.cfg, "worker")
        for n in range(3):
            ok, msg = llm.ping(rc)
            if ok:
                return
            self.log(f"worker endpoint not ready ({msg}); retry {n + 1}/3")
            if n < 2:
                time.sleep(int(self.cfg.get("autopilot.ollama_wait_sec", 30)))
        raise Halt(sid, f"worker endpoint unavailable: {msg}")

    # ---------------------------------------------------------------- attempt
    def is_checkpoint(self, steps, sid):
        cp = self.cfg.get("checkpoints", {})
        every = int(cp.get("every") or 0)
        return sid in cp.get("ids", []) or (every > 0 and (len(steps.done_ids()) + 1) % every == 0)

    def attempt(self, steps, sid, n, role, note_file, checkpoint):
        cfg, step = self.cfg, steps.get(sid)
        custom = cfg.get("autopilot.runner_cmd")
        if custom:
            argv = list(custom) + [sid, "--role", role]
        else:
            argv = [sys.executable, str(cfg.tools / "flow.py"), "run", sid, "--role", role]
        if note_file:
            argv += ["--note", str(note_file)]
        specs.install(cfg, step)  # planner-written tests are in place before ANY runner starts (real worker or fake)
        if role == "escalation" and agentcli.configured(cfg):
            gpu.prefetch(cfg, "supervisor", self.log)  # a cloud agent works without the card: the review/triage model loads meanwhile
        else:
            gpu.ensure(cfg, role, self.log)  # blocking and BEFORE the attempt timer: loading is not the worker's time
        self.beat(sid, n, f"worker({role})")
        t0 = time.time()
        env = proc.make_env(cfg.env())
        env.update({"FLOW_UNDER_AUTOPILOT": "1", "FLOW_ATTEMPT": str(n)})
        wide = role == "escalation" and self.wide
        if wide:
            env["FLOW_WIDE_SCOPE"] = "1"  # read by agentcli.task_text: the task tells the agent it may touch files outside the step
        else:
            env.pop("FLOW_WIDE_SCOPE", None)  # never inherited from the operator's shell
        code, out = proc.run(argv, cfg.root, int(cfg.get("autopilot.attempt_minutes", 90)) * 60, env,
                             on_start=self.note_child(argv), die_with_parent=True)
        (cfg.tmp / f"{sid}-attempt{n}.log").write_text(out, encoding="utf-8")
        m = re.search(r"^RUNNER: (\w+) .*?turns=(\d+)", out, re.M)
        status, turns = (m.group(1), int(m.group(2))) if m else ("FAIL", 0)
        res = {"ok": False, "turns": turns, "sec": time.time() - t0, "role": role, "status": status, "report": out[-2500:], "wide": wide}
        if code == 124:
            return {**res, "status": "TIMEOUT", "cls": "timeout", "reason": "attempt time limit"}
        if code == 4:
            gitx.save_work(cfg.root, recover.work_dir(cfg, sid, n))  # whatever was written before the endpoint/quota died: `flow recover`
            self.rollback(step)
            # closes the attempt_start of the log (no attempt row: a dead endpoint is not a failure of the coder and must not feed the circuit breakers)
            self.rs.event("attempt_end", step=sid, attempt=n, role=role, status="LLM_DOWN", cls="llm_down", reason="worker endpoint went down")
            raise Halt(sid, "worker endpoint went down during the attempt (or the escalation CLI hit a provider limit)", out[-400:])
        if code != 0:
            return {**res, "cls": triage.classify(out), "reason": f"worker returned {status}"}
        return self.judge(sid, step, n, role, checkpoint, wide, res)

    def judge(self, sid, step, n, role, checkpoint, wide, res):
        """What happens to the tree after a worker returned (or, with --hard, to the work found in the tree): the independent gates, the
        checkpoint e2e and the review. Returns `res` with ok/cls/reason/report set."""
        cfg = self.cfg
        self.beat(sid, n, "gates")
        if cfg.get("autopilot.review", True) and cfg.get("reviewer.mode") == "supervisor" and cfg.get("reviewer.when") == "always":
            gpu.prefetch(cfg, "supervisor", self.log)  # a review is certain: the reviewer loads while the gates (CPU) run
        ok, rep = gates.verify_step(cfg, step, "HEAD", build=checkpoint, release=checkpoint, wide=wide)
        (cfg.tmp / f"{sid}-gates.txt").write_text(rep, encoding="utf-8")
        if not ok:
            return {**res, "report": rep, "cls": triage.classify(rep), "reason": "gates failed"}
        if checkpoint:
            for c in cfg.get("verify.e2e", []):
                self.log(f"checkpoint e2e: {c}")
                ecode, eout = gates.run_command(cfg, c)
                if ecode != 0:
                    return {**res, "report": eout[-2000:], "cls": "other", "reason": f"e2e failed: {c}"}
        if cfg.get("autopilot.review", True) and cfg.get("reviewer.mode") != "none":
            stats = brief.diff_stats(gitx.full_diff(cfg.root, "HEAD"))
            risks = [l for l in rep.splitlines() if l.startswith("RISK:")]
            do_review, why = brief.should_review(cfg, step, stats, risks, n, role, checkpoint)
            if not do_review:
                self.log(f"review skipped for {sid}: {why}")
                (cfg.tmp / f"{sid}-review.txt").write_text(f"REVIEW: skipped ({why})", encoding="utf-8")
                return {**res, "ok": True, "cls": "", "reason": ""}
            self.log(f"review {sid}: {why}")
            self.beat(sid, n, "review")
            try:
                blocking, lines = review.review_step(cfg, step)
                (cfg.tmp / f"{sid}-review.txt").write_text("\n".join(lines), encoding="utf-8")
                if blocking:
                    return {**res, "report": "\n".join(blocking), "cls": "review", "reason": "review found MUST items"}
            except llm.LLMError as e:
                self.log(f"review skipped: {e}")
        return {**res, "ok": True, "cls": "", "reason": ""}

    def keeps_work(self, res, role, nxt):
        """autopilot.retry_from = "previous": between two LOCAL worker attempts the files of the failed one stay in the tree, so the next
        attempt repairs them in place instead of regenerating everything (a rolled-back worker given "change only that line" rewrote the
        whole file and invented new APIs). Never after the last attempt, never before an escalation, never for a class where the
        leftovers are the problem (timeouts, protected paths, files outside the step, runaway loops)."""
        if str(self.cfg.get("autopilot.retry_from", "clean")) != "previous" or role != "worker":
            return False
        return nxt == "worker" and res["cls"] in KEEP_CLASSES

    def make_ladder(self, plan):
        """The attempts of a step. Advisor off (or a plan that starts with 'escalation'): exactly the attempt_plan. Advisor on: the attempts of the plan before its first 'escalation' entry,
        then `advisor.rounds` x (advice + `advisor.worker_attempts` attempts), then the editing escalation as the last rung (when the plan has one
        and it is really available)."""
        cfg = self.cfg
        extra = esc_attempts(cfg) - 1
        if not self.advisor_on() or plan[0] == "escalation":  # a plan that goes straight to the escalation is run as written: nothing to advise yet
            if extra and "escalation" in plan:  # escalation.attempts: the last 'escalation' entry is repeated
                last = len(plan) - 1 - plan[::-1].index("escalation")
                plan = plan[:last + 1] + ["escalation"] * extra + plan[last + 1:]
            maxn = self.max_attempts or len(plan)
            return ladder.Ladder([plan[min(i, len(plan) - 1)] for i in range(maxn)])
        lead = []
        for r in plan:
            if r == "escalation":
                break
            lead.append(r)
        final = "escalation" if "escalation" in plan and self.escalation_ok()[0] else None
        return ladder.Ladder(lead or ["worker"], advisor.rounds(cfg), advisor.per_round(cfg), final, self.max_attempts,
                             finals=extra + 1, final_advice=bool(cfg.get("advisor.final_advice", False)))

    def effective_role(self, role, n):
        """An 'escalation' attempt that cannot run as one is NOT silently turned into a local attempt: it is announced (log + event)."""
        if role != "escalation":
            return role
        ok, why = self.escalation_ok()
        if ok:
            return role
        self.log(f"WARN: attempt {n} is planned as 'escalation' but {why}: it runs with the local worker instead")
        self.rs.event("escalation_downgraded", step=self.cur_step, attempt=n, why=why[:120])
        return "worker"

    def write_hint(self, sid, advice, notes, keep, total):
        """tmp/flow/Sxx-hint.md = what the next attempt gets: the advisor's advice first (it must survive the prompt clip), then the notes of
        ALL failed attempts. Never AGENT/HINTS.md: that file is read by every step."""
        text = (KEPT_HEADER if keep else "") + (advisor.hint_text(advice, total) + "\n\n" if advice else "") + triage.combine_notes(notes)
        path = self.cfg.tmp / f"{sid}-hint.md"
        path.write_text(text, encoding="utf-8")
        return path

    def run_step(self, steps, sid):
        cfg, step = self.cfg, steps.get(sid)
        plan = cfg.get("autopilot.attempt_plan", ["worker"])
        cp, note_file, report, reports, notes = self.is_checkpoint(steps, sid), None, "", [], []
        lad = self.make_ladder(plan)
        total = lad.rounds_total + (1 if lad.final_advice else 0)
        base = state.last_attempt(cfg, sid)  # a restarted run continues the numbering of the earlier one (see state.last_attempt)
        advice, fresh, cleared, force, ask, keep, res = None, None, False, False, None, False, None
        diag = ""  # SPEC_DEFECT / ENV diagnosed by the advisor: smaller steps would meet the same blocker, so no auto-split
        self.wide = False  # True after a SPEC/ENV diagnosis: the escalation may change files outside the step's Files list
        pend = advisor.pending(cfg, step) if lad.rounds_total else None  # advice of `flow advise` (or of a stopped run) nobody has tried yet
        if pend:
            advice, fresh = pend, pend
            note_file = self.write_hint(sid, advice, notes, False, total)
            self.log(f"ADVISOR: the first attempt of {sid} starts with the advice of {pend['t']} ({pend['class']})")
        while True:
            self.check_stop(sid)
            act, what = lad.next(force)
            if act == "advise":
                kind, why = ask or ("attempts", f"{lad.attempts} failed attempt(s); the last: {res['reason'] if res else 'none'}")
                force, ask = False, None
                rec = self.advise(steps, sid, kind, why, report, base + lad.attempts, what, total)
                pre_final = not lad.todo and lad.rounds_left == 0 and lad.left("escalation") > 0  # advisor.final_advice: the escalation is next
                if pre_final and rec.get("limit") in ("exhausted", "transient", "unavailable"):
                    self.log(f"WARN: the advice before the escalation is unavailable ({rec.get('error', '?')[:120]}): the escalation runs with the notes only")
                    note_file = self.write_hint(sid, advice, notes, keep, total)
                    continue
                if rec.get("limit") in ("exhausted", "transient", "tree", "unavailable"):  # no advisor, no progress: a RESUMABLE stop
                    if keep:
                        self.rollback(step)
                    raise Halt(sid, "advisor unavailable: " + rec["error"][:200],
                               "nothing is lost: the evidence stays in tmp/flow/; when the CLI works again, `flow start` resumes this step")
                if rec.get("ok"):
                    if rec["class"] != "HINT" and lad.final and lad.skip_to_final():
                        # no local coder can fix a defect of the contract or of the environment: the editing escalation gets
                        # `escalation.attempts` tries with the diagnosis (and a wider file scope) before the run stops
                        if keep:
                            self.rollback(step)
                            keep = False
                        self.wide = rec["class"] == "ENV"  # a SPEC_DEFECT is not fixed elsewhere: the frozen test stays read-only
                        diag = rec["class"]
                        left = lad.left("escalation")
                        self.log(f"ADVISOR: {sid} {rec['class']} - no local coder can fix it: escalating to the agent CLI "
                                 f"({left} attempt(s){', files outside the step allowed' if self.wide else ''}) before stopping")
                        self.rs.event("blocker_escalated", step=sid, cls=rec["class"], attempts=left)
                        advice, fresh = rec, rec
                        cleared = True
                        note_file = self.write_hint(sid, advice, notes, keep, total)
                        continue
                    if rec["class"] != "HINT":  # ... and no escalation is left (or configured): stop
                        if keep:
                            self.rollback(step)
                        raise Halt(sid, f"{rec['class']} (diagnosed by the advisor): {' '.join(rec['cause'].split())[:200]}",
                                   f"see the Advisor section of this report and {rec.get('file')}")
                    advice, fresh = rec, rec
                    cleared = True  # the stronger model read the failing assertion and judged the test fine: the heuristic must not overrule it
                else:
                    self.log(f"WARN: the advisor gave no usable advice ({rec.get('error', '?')[:120]}): the next attempt runs with the local note only")
                note_file = self.write_hint(sid, advice, notes, keep, total)
                continue
            if act == "end":
                break
            n, role = base + lad.attempts, self.effective_role(what, base + lad.attempts)
            self.mark_attempt(sid, n, role)
            res = self.attempt(steps, sid, n, role, note_file, cp)
            if fresh:  # only an attempt that really ran with the advice uses it up: when the endpoint died (attempt() halts) it is still pending
                advisor.mark_tried(cfg, fresh)
                fresh = None
            status = "PASS" if res["ok"] else ("FAIL" if res["status"] == "PASS" else res["status"])
            self.rs.event("attempt_end", step=sid, attempt=n, role=role, status=status, cls=res["cls"], reason=res["reason"][:120])
            state.record_attempt(cfg, sid, n, role, status, res["turns"], res["sec"], res["cls"], res["reason"],
                                 extra=dict(self.stamp(), fp="" if res["ok"] else first_error_fingerprint(res["report"], specific=True)))
            if res["ok"]:
                ok, msg = state.commit_step(cfg, sid, "autopilot", f"attempt {n} [{role}], {res['turns']} turns", force_git=True)
                self.clear_attempt()
                self.log(msg)
                if not ok:
                    raise Halt(sid, "step was not committed", msg)
                self.log(f"PASS: {sid}")
                if sid in self.vacuous:  # nothing proved that this step's own tests check anything new: say so where it is read
                    from . import journal
                    text = (f"{sid} passed after a vacuous red-check (its tests passed before it started); review it: "
                            f"python AGENT/tools/flow.py digest {sid}")
                    self.log("RISK: " + text)
                    journal.log(cfg, "RISK", text, step=sid)
                self.rs.event("step_done", step=sid, attempts=n)
                if lad.round_no:
                    self.rs.event("blocker_resolved", step=sid, advice_rounds=lad.round_no)
                    self.rs.update(blocker=None)
                if cfg.get("autopilot.invariants", True):
                    problems = invariants.check_commit(cfg, step, self.branch, wide=bool(res.get("wide")))
                    if problems:
                        raise Halt(sid, "invariant violated after the commit: " + "; ".join(problems[:3]), "\n".join(problems))
                self.maybe_push("checkpoint" if cp else "step")
                return
            report = res["report"]
            reports.append(report)
            (cfg.tmp / f"{sid}-attempt{n}.report.txt").write_text(report[:6000], encoding="utf-8")
            self.log(f"FAIL: {sid} attempt {n} [{role}] {res['cls']} - {res['reason']}")
            diff = gitx.full_diff(cfg.root, "HEAD") + "\nchanged: " + ", ".join(gitx.changed_files(cfg.root))
            (cfg.tmp / f"{sid}-attempt{n}.diff").write_text(diff[:60000], encoding="utf-8")  # clipped summary for notes/briefs
            gitx.save_work(cfg.root, recover.work_dir(cfg, sid, n))  # the COMPLETE work (real patch + verbatim files) survives the rollback
            missing = triage.missing_deliverables(cfg, step)  # needs the tree as the attempt left it: before the rollback
            keep = self.keeps_work(res, role, lad.next_role())
            if not keep:
                self.rollback(step)
            if triage.learn_hint(cfg, res["cls"], state.read_attempts(cfg)):
                gitx.commit_paths(cfg.root, ["AGENT/HINTS.md"], f"hints: standard line for {res['cls']}")
                self.log(f"HINTS.md: added standard line for class {res['cls']}")
            sus = suspect.suspect(reports) if not cleared and lad.attempts >= min(int(cfg.get("autopilot.spec_suspect_attempts", 3)), lad.planned()) else None
            if sus:
                if lad.rounds_left > 0 and self.advisor_on():  # the advisor judges it (is the test wrong, or the coder?) instead of an instant stop
                    force, ask = True, ("spec-suspect", sus)
                elif lad.left("escalation") and self.escalation_ok()[0]:  # the editing escalation still gets its tries first
                    self.log(f"SPEC SUSPECT on {sid}: {sus[:160]} - the agent CLI still tries ({lad.left('escalation')} attempt(s) left)")
                    ask = ask or ("spec-suspect", sus)  # a final advice (advisor.final_advice) is told what is suspected
                else:
                    if keep:
                        self.rollback(step)
                    raise Halt(sid, sus + self.esc_note(sid, base), "the step's expected values contradict the code: fix the plan (planner/supervisor), not the worker")
            if (not force and res["status"] == "BLOKADA" and lad.rounds_left > 0 and lad.next_role() and self.advisor_on()
                    and cfg.get("advisor.on_blocked", True)):  # the coder itself gave up: ask now instead of after the other local attempts
                force, ask = True, ("worker-blocked", f"the coder stopped and asked for help ({res['cls']})")
                self.log(f"ADVISOR: {sid} attempt {n} ended in BLOKADA: asking the advisor now")
            note = triage.make_note(cfg, step, report, res["cls"], diff=diff)
            if missing:
                note = missing + "\n" + note
            notes.append(note)
            (cfg.tmp / f"{sid}-attempt{n}.note.md").write_text(note, encoding="utf-8")  # the raw note of THIS attempt (brief reads it)
            note_file = self.write_hint(sid, advice, notes, keep, total)  # what the next attempt gets: the advice + ALL failed attempts, bounded
        n = lad.attempts
        try:
            split_ok = (not diag and cfg.get("autopilot.auto_split", True) and re.fullmatch(r"S\d+", sid)
                        and supervisor.split_step(cfg, sid, report, self.log))
        except llm.LLMError as e:
            self.log(f"auto-split unavailable: {e}")
            split_ok = False
        if split_ok:
            gitx.commit_all(cfg.root, f"plan: split {sid} into smaller steps")
            new_steps = Steps.load(cfg.steps_file)
            pieces = [i for i in new_steps.order if re.fullmatch(rf"{sid}[a-z]", i)]
            through = state.approval_through(cfg)
            state.approve_plan(cfg, new_steps, (pieces[-1] if through == sid else through) if through else None)
            gitx.commit_all(cfg.root, f"plan: approve split of {sid}")
            self.log(f"SPLIT: {sid} replaced by smaller steps")
            return
        raise Halt(sid, f"{n} failed attempts" + self.esc_note(sid, base) + (f" after the advisor diagnosed {diag} (no auto-split)" if diag else ""),
                   f"see tmp/flow/{sid}-attempt*.log and *.note.md" + (" and the Advisor section of this report" if diag else ""))

    def esc_note(self, sid, base):
        """' (N of them by the escalation agent)' for the attempts of this run of the step, '' when none was an escalation."""
        esc = sum(1 for a in state.read_attempts(self.cfg) if a.get("step") == sid and a.get("role") == "escalation" and a.get("attempt", 0) > base)
        return f" ({esc} of them by the escalation agent)" if esc else ""

    # ---------------------------------------------------------------- git push (only when configured; never forced)
    def maybe_push(self, when):
        """`when` is 'step' (a step was committed), 'checkpoint' or 'done'. autopilot.push: never | step | checkpoint | done."""
        cfg = self.cfg
        allowed = {"step": ("step", "checkpoint", "done"), "checkpoint": ("checkpoint", "done"), "done": ("done",)}
        if when not in allowed.get(str(cfg.get("autopilot.push", "never")), ()):
            return
        remote = str(cfg.get("autopilot.push_remote", "origin"))
        if not gitx.has_remote(cfg.root):
            if not self.warned_remote:
                self.warned_remote = True
                self.log("PUSH: WARN autopilot.push is set but the repository has no remote; nothing is pushed")
            return
        self.beat(self.cur_step, 0, "push")
        ok, msg = gitx.push(cfg.root, remote)
        self.log(f"PUSH: {'ok' if ok else 'WARN failed (the run goes on; push by hand later)'} {remote} - {msg}")
        self.rs.event("push", step=self.cur_step, ok=ok)

    # ---------------------------------------------------------------- GUI proof of done
    def proof_phase(self):
        """All plan steps are done: prove the product through its GUI scenarios (proof.py). Returns True when fix steps were appended
        (the main loop runs them, then comes back here), False when the proof passed or there is nothing to prove. Else: Halt."""
        cfg = self.cfg
        where = proof.mode(cfg)
        if where == "none":
            return False
        if where == "off":
            self.log("PROOF: skipped (proof.mode=off); `flow final` will refuse to finish the project as unproven")
            return False
        self.cur_step = "proof"
        steps = Steps.load(cfg.steps_file)
        errs, _ = lint(cfg, steps)
        if errs:
            raise Halt("proof", "plan lint failed: " + "; ".join(errs[:3]), "run: flow lint")
        if cfg.get("autopilot.require_plan_approval", True) and not state.plan_approved(cfg, steps):
            raise Halt("proof", "plan not approved", "the user must agree, then run: flow plan-approve")
        if not gitx.is_clean(cfg.root):
            raise Halt("proof", "working tree not clean", "\n".join(gitx.dirty_summary(cfg.root)))
        scens, n = proofspec.load(cfg), proof.fix_count(steps)
        self.mark_attempt("proof", n + 1, "proof")
        self.log(f"PROOF: running {len(scens)} GUI scenario(s) (fix steps so far: {n})")
        self.rs.event("proof_start", step="proof", scenarios=len(scens), fix_steps=n)
        rep = proof.run_all(cfg, scens, f"r{n}", say=self.log, beat=lambda sid: self.beat("proof", n + 1, f"proof {sid}"),
                            on_child=lambda argv: self.note_child(argv, marker="scenario.json"))
        self.clear_attempt()
        if not gitx.is_clean(cfg.root):  # the tree was clean before the run, so the application wrote this; it must not block the next step
            left = [l.strip() for l in gitx.dirty_summary(cfg.root, 5)]
            self.log("PROOF: WARN the application left files in the project tree (rolled back; point its data folder to {work} with app.env): " + "; ".join(left))
            self.rollback_raw("proof")
        bad = [o for o in rep["outcomes"] if o["status"] != "PASS"]
        self.rs.event("proof_end", step="proof", status=rep["status"], failed=",".join(o["id"] for o in bad)[:100])
        if rep["status"] == "PASS":
            self.log(f"PROOF: PASS ({len(rep['outcomes'])} scenario(s), commit {rep['head'][:8]})")
            return False
        summary = "\n".join(proof.describe(o) for o in bad)
        if rep["status"] == "ERROR":
            raise Halt("proof", "the GUI proof could not run (the environment, not the product): " + bad[0]["message"][:200],
                       summary + "\nfix the environment (see tmp/flow/proof/latest.md, `flow doctor`, `flow proof --selfcheck`), then `flow start`")
        if not cfg.get("proof.auto_fix", True):
            raise Halt("proof", f"GUI proof failed: {len(bad)} scenario(s)", summary + "\n`flow proof --fix` turns them into fix steps")
        try:
            ids = proofix.add_fix_steps(cfg, steps, rep, scens, self.log)
        except proofix.FixError as e:
            raise Halt("proof", e.reason, e.evidence or summary)
        self.log(f"PROOF: FAIL -> fix step(s) {', '.join(ids)} appended, approved and committed; the proof reruns after them")
        return True

    # ---------------------------------------------------------------- main loop
    def halt_file(self, h):
        body = (f"# Autopilot stopped\n\n- Step: {h.step}\n- Reason: {h.reason}\n- Time: {now()}\n"
                f"- Evidence: {h.evidence}\n")
        if re.fullmatch(r"S\d+[a-z]*", str(h.step)):
            try:  # the supervisor reads THIS instead of raw logs
                body += "\n## Brief (machine-built; raw logs only if this is not enough)\n\n" + "\n".join(brief.failure_brief(self.cfg, h.step)) + "\n"
            except Exception as e:  # never let the report itself break the stop
                body += f"\n(brief unavailable: {e})\n"
        try:  # EVERY stop says whether a second opinion was asked - and why not, when it was not
            body += "\n" + advisor.stop_section(self.cfg, h.step, self.run_id, self.not_consulted(h))
        except Exception as e:
            body += f"\n(advisor section unavailable: {e})\n"
        if h.step == "proof":
            body += "\n## GUI proof (latest run)\n\n" + (read_text_or(self.cfg.tmp / "proof" / "latest.md") or "(no report)")[:1800] + "\n"
        body += "\nNext: `python AGENT/tools/flow.py manual blockade-procedure`.\n"
        write_bytes_text(self.cfg.agent / "AUTOPILOT_STOP.md", body)
        from . import journal
        text = f"reason: {h.reason}\nevidence: {h.evidence}"
        if "## Brief" in body:
            text += "\n" + body.split("## Brief", 1)[1]
        journal.log(self.cfg, "STOP", text, step=h.step, limit=journal.STOP_LIMIT)

    def install_signals(self):
        def handler(signum, frame):
            if self.terminating:
                return  # already shutting down: a second signal must not interrupt the bookkeeping
            self.terminating = True
            raise Terminated(signum)
        for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
            sig = getattr(signal, name, None)
            if sig is not None:
                try:
                    signal.signal(sig, handler)
                except (ValueError, OSError):  # not the main thread / not supported here
                    pass

    def run(self):
        cfg = self.cfg
        owner = acquire_lock(cfg, self.run_id)
        if owner:
            print(f"AUTOPILOT: ALREADY RUNNING (pid {owner}); stop it first (empty file AGENT/STOP) or wait for it to end")
            return 2
        self.install_signals()
        try:
            try:
                return self._run()
            except BaseException as e:  # an error while handling an error: the outcome must still be recorded
                return self.crashed(e)
        finally:
            try:
                lock_path(cfg).unlink()
            except OSError:
                pass

    def stop_report(self, step, reason, evidence):
        try:
            self.halt_file(Halt(step, reason, evidence))
        except Exception as e:  # the report must never hide the real outcome
            self.log(f"could not write AUTOPILOT_STOP.md: {e}")

    def crashed(self, exc):
        """Uncaught exception: a bug in the tools or the environment. Record it where the supervisor looks, then exit 3."""
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-1800:]
        reason = f"autopilot crashed: {type(exc).__name__}: {str(exc)[:300]}"
        try:
            self.log(reason)
            self.log("TRACEBACK (tail):\n" + tb)
        except Exception:
            pass
        self.stop_report(self.cur_step, reason, "this is a failure of the flow tools or the environment, not of the plan. "
                         "Traceback tail:\n" + tb + "\nThe interrupted attempt (if any) is rolled back by the next start.")
        try:
            self.rs.finish("crashed", step=self.cur_step, reason=reason, traceback=tb, report="AGENT/AUTOPILOT_STOP.md")
        except Exception:
            pass
        try:
            self.notify("crashed", self.cur_step, reason)
        except Exception:
            pass
        return 3

    def _run(self):
        cfg = self.cfg
        stop_md = cfg.agent / "AUTOPILOT_STOP.md"
        self.rs.begin()
        if stop_md.exists():
            stop_md.unlink()
        self.log("autopilot start")
        try:
            self.announce_advisor()
            if not cfg.get("autopilot.runner_cmd"):
                self.digest = llm.model_digest(llm.role_cfg(cfg, "worker"))
            self.recover()
            if self.hard:
                self.adopt()
                if self.adopted and self.once:
                    self.log(f"end (--once): {self.adopted} was closed from the work left in the tree")
                    self.rs.finish("done", complete=False, reason=f"--hard: {self.adopted} adopted")
                    return 0
            self.branch = gitx.git(cfg.root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
            while True:
                self.check_stop("main")
                self.check_branch()
                steps = Steps.load(cfg.steps_file)
                sid = steps.next_id()
                if not sid:
                    self.beat("-", 0, "index complete")
                    if self.proof_phase():
                        continue
                    proved = proof.required(cfg) and proof.mode(cfg) == "run"
                    why = "all steps done" + (" and the GUI proof passed" if proved else "") + "; next: flow final"
                    self.maybe_push("done")
                    self.log(f"AUTOPILOT: DONE (index complete{', GUI proof passed' if proved else ''}) - next: flow final")
                    self.rs.finish("done", complete=True, reason=why)
                    self.notify("done", "-", why)
                    return 0
                self.cur_step = sid
                self.preflight(steps, sid)
                self.run_step(steps, sid)
                reason = breakers.evaluate(cfg)
                if reason:
                    breakers.acknowledge(cfg)
                    raise Halt(sid, "circuit breaker: " + reason, "run `python AGENT/tools/flow.py stats`; fix the cause, then start the autopilot again")
                if self.once:
                    self.log("end (--once)")
                    self.rs.finish("done", complete=False, reason="--once: one step finished, the plan is not complete")
                    return 0
        except Halt as h:
            self.log(f"STOP: {h.step} - {h.reason}")
            if h.evidence:
                self.log(f"EVIDENCE: {h.evidence}")
            self.halt_file(h)
            self.beat(h.step, 0, "stopped")
            user = h.reason.startswith("stopped by AGENT/STOP")
            self.rs.finish("stopped", step=h.step, reason=h.reason, user_stop=user, report="AGENT/AUTOPILOT_STOP.md")
            if not user:
                self.notify("stop", h.step, h.reason)
            return h.code
        except (KeyboardInterrupt, Terminated) as e:
            how = f"terminated by signal {e.signum}" if isinstance(e, Terminated) else "interrupted (Ctrl-C)"
            self.log(f"STOP: {how}")
            self.stop_report(self.cur_step, how, "the attempt in progress was killed with its worker; the next start rolls it back (recovery)")
            self.rs.finish("stopped", step=self.cur_step, reason=how, user_stop=False, report="AGENT/AUTOPILOT_STOP.md")
            self.notify("stop", self.cur_step, how)
            return 1
        except Exception as e:
            return self.crashed(e)


HARD_BREAKERS = ["escalation_streak", "avg_attempts", "same_fp_steps", "time_factor"]


def apply_hard(cfg):
    """`--hard` (this run only, flow.json untouched): every breaker advisory, advice at once on a blocker and once more before the
    escalation, at least 5 editing escalations (and an 'escalation' rung in the plan when it has none); a missing advisor never stops the ladder."""
    d = cfg.data
    d["breakers"] = dict(d.get("breakers") or {}, advisory=list(HARD_BREAKERS))
    d["advisor"] = dict(d.get("advisor") or {}, on_blocked=True, final_advice=True, required=False)
    d["escalation"] = dict(d.get("escalation") or {})
    d["escalation"]["attempts"] = max(esc_attempts(cfg), 5)
    ap = d["autopilot"] = dict(d.get("autopilot") or {})
    plan = list(ap.get("attempt_plan") or ["worker", "escalation"])
    if "escalation" not in plan:
        plan.append("escalation")
    ap["attempt_plan"] = plan


def autopilot_main(cfg, args):
    hard = bool(getattr(args, "hard", False))
    if hard:
        apply_hard(cfg)
    return Autopilot(cfg, once=args.once, max_attempts=args.max_attempts, hard=hard).run()
