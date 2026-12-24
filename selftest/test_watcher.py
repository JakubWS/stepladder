"""The supervisor's watcher: flow start / wait / stop must tell, reliably, how an unattended run ENDED, BROKE or HUNG.
Real autopilot processes, real signals; only the worker is a fake."""
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

from helpers import FAKE_RUNNER, flow, make_project, sh
from test_supervision import FlowlibIn, multi_project

POSIX = os.name == "posix"
HMS = r"\d\d:\d\d:\d\d"
NOTE = [sys.executable, "-c", "import os; open('notified.txt', 'a').write(os.environ['FLOW_EVENT'] + ':' + os.environ['FLOW_STEP'] + '\\n')"]


def state(proj):
    return json.loads((proj / "tmp" / "flow" / "run-state.json").read_text(encoding="utf-8"))


def events(proj):
    p = proj / "tmp" / "flow" / "events.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def alive(pid):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    try:
        from flowlib import proc
        return proc.pid_alive(pid)
    finally:
        sys.path.pop(0)
        for k in [k for k in sys.modules if k == "flowlib" or k.startswith("flowlib.")]:
            del sys.modules[k]


def wait_until(cond, sec=15):
    end = time.time() + sec
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return cond()


class Base(unittest.TestCase):
    def project(self, mode, **kw):
        proj = make_project(**kw)
        self.addCleanup(lambda: flow(proj, "stop", "--kill"))
        self.env = {"FAKE_MODE": mode}
        return proj

    def start(self, proj, *args):
        return flow(proj, "start", *args, env=self.env)


class Outcomes(Base):
    def test_done_stopped_and_none_are_told_apart_with_distinct_exit_codes(self):
        proj = self.project("pass")
        r = flow(proj, "wait")
        self.assertEqual((2, True), (r.returncode, "WAIT: NONE" in r.stdout), r.stdout)
        self.assertRegex(r.stdout.splitlines()[0], rf"^WAIT: NONE at={HMS}\b")
        r = self.start(proj)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertRegex(r.stdout, rf"START: OK pid=\d+ run=\S+ at={HMS}")
        r = flow(proj, "wait")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("WAIT: DONE complete=yes steps=1/1", r.stdout)
        self.assertRegex(r.stdout.splitlines()[0], rf"started={HMS} ended={HMS} at={HMS}$", "start, end and verdict time, HH:MM:SS")
        self.assertIn("committed in this run: S01", r.stdout)
        self.assertIn("ACTION: python AGENT/tools/flow.py final", r.stdout)
        self.assertEqual(0, flow(proj, "wait").returncode, "asking after the end must give the same answer, not hang")
        self.assertFalse((proj / "tmp" / "flow" / "autopilot.lock").exists())
        names = [e["event"] for e in events(proj)]
        self.assertEqual(["run_start", "advisor", "attempt_start", "attempt_end", "step_done", "done"], names)
        self.assertIn("RUN: DONE", flow(proj, "status").stdout)

        proj = self.project("fail")
        self.start(proj)
        r = flow(proj, "wait")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn('WAIT: STOPPED step=S01 reason="3 failed attempts"', r.stdout)
        self.assertRegex(r.stdout.splitlines()[0], rf"started={HMS} ended={HMS} at={HMS}$")
        self.assertIn("REPORT: AGENT/AUTOPILOT_STOP.md", r.stdout)
        self.assertIn("Reason: 3 failed attempts", r.stdout)
        self.assertIn("manual blockade-procedure", r.stdout)
        self.assertEqual(["fail"] * 3, [e["status"].lower() for e in events(proj) if e["event"] == "attempt_end"])

    def test_start_returns_a_verdict_when_the_run_ends_immediately_and_refuses_double_starts(self):
        proj = self.project("pass")
        (proj / "AGENT" / "PLAN_APPROVED").unlink()
        sh(["git", "commit", "-qam", "unapprove"], proj)
        r = self.start(proj)
        if r.returncode == 0:  # a loaded machine: the run was still alive when `start` looked, so the same verdict comes from `wait`
            self.assertIn("START: OK", r.stdout)
            r = flow(proj, "wait", "--timeout", "60", "--poll", "0.3")
            self.assertEqual(1, r.returncode, r.stdout)
            self.assertIn("WAIT: STOPPED", r.stdout)
        else:
            self.assertEqual(1, r.returncode, r.stdout)
            self.assertIn("START: ended immediately", r.stdout)
        self.assertIn("plan not approved", r.stdout)
        (proj / "AGENT" / "STOP").write_text("", encoding="utf-8")
        r = self.start(proj)
        self.assertEqual(1, r.returncode)
        self.assertIn("AGENT/STOP exists", r.stdout)

        proj = self.project("sleep")
        self.assertEqual(0, self.start(proj).returncode)
        r = self.start(proj)
        self.assertEqual(2, r.returncode)
        self.assertIn("START: ALREADY RUNNING", r.stdout)
        r = flow(proj, "wait", "--timeout", "1", "--poll", "0.3")
        self.assertEqual(5, r.returncode, r.stdout)
        self.assertIn("WAIT: TIMEOUT still running step=S01 attempt=1", r.stdout)
        self.assertRegex(r.stdout.splitlines()[0], rf"last_activity={HMS} at={HMS}$")
        self.assertRegex(flow(proj, "status").stdout, rf"RUN: RUNNING .*last_activity={HMS} at={HMS}")
        self.assertIn("RUN: RUNNING", flow(proj, "status").stdout)
        self.assertIn("RUN: RUNNING", flow(proj, "resume").stdout)
        self.assertIn("RUN: RUNNING", flow(proj, "watch", "--once").stdout)

    def test_the_watcher_survives_garbage_and_reports_its_own_misuse(self):
        proj = self.project("pass")
        tmp = proj / "tmp" / "flow"
        tmp.mkdir(parents=True, exist_ok=True)
        (tmp / "run-state.json").write_text("{not json", encoding="utf-8")
        (tmp / "events.jsonl").write_text('{"seq": 1, "event": "x"}\n{half a line', encoding="utf-8")
        r = flow(proj, "wait")
        self.assertEqual(2, r.returncode, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        r = flow(proj, "wait", "--on", "bogus")
        self.assertEqual(7, r.returncode)
        self.assertRegex(r.stdout, rf"WAIT: ERROR at={HMS} unknown --on")


class Breakage(Base):
    def test_uncaught_exception_is_recorded_reported_and_notified_then_recovery_works(self):
        proj = self.project("crashdir", flow_cfg={"autopilot": {"runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker"],
                                                                 "auto_split": False, "review": False, "red_check": False, "on_stop_cmd": NOTE}})
        self.start(proj)
        r = flow(proj, "wait")
        self.assertEqual(3, r.returncode, r.stdout + r.stderr)
        self.assertIn("WAIT: CRASHED step=S01", r.stdout)
        self.assertRegex(r.stdout.splitlines()[0], rf"ended={HMS} at={HMS}$")
        self.assertRegex(r.stdout, r'reason="autopilot crashed: \w*(Error|Exception)', "the exception type must be named (IsADirectoryError / PermissionError)")
        stop = (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8")
        self.assertIn("Traceback", stop)
        self.assertIn("not of the plan", stop)
        self.assertEqual("crashed", state(proj)["state"])
        self.assertTrue(wait_until(lambda: (proj / "notified.txt").exists()))
        self.assertEqual("crashed:S01", (proj / "notified.txt").read_text(encoding="utf-8").strip())
        self.assertFalse((proj / "tmp" / "flow" / "autopilot.lock").exists())
        (proj / "tmp" / "flow" / "S01-attempt1.log").rmdir()  # the environment problem is fixed
        sh(["git", "clean", "-fdq"], proj)
        self.env = {"FAKE_MODE": "pass"}
        self.start(proj)
        r = flow(proj, "wait")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("RECOVERY: interrupted attempt of S01 left nothing behind", (proj / "tmp" / "flow" / "autopilot.log").read_text(encoding="utf-8"))

    @unittest.skipUnless(POSIX, "SIGKILL")
    def test_sigkill_is_detected_as_died_the_worker_dies_with_it_and_a_restart_recovers(self):
        proj = self.project("suicide", flow_cfg={"autopilot": {"runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker"],
                                                                "auto_split": False, "review": False, "red_check": False, "on_stop_cmd": NOTE}})
        self.env["FAKE_ORPHAN_SEC"] = "3"
        r = self.start(proj)
        self.assertIn(r.returncode, (0, 1), r.stdout)  # the kill may land before 'running' is even confirmed
        r = flow(proj, "wait", "--timeout", "30", "--poll", "0.3")
        self.assertEqual(3, r.returncode, r.stdout + r.stderr)
        self.assertIn("WAIT: DIED", r.stdout)
        self.assertRegex(r.stdout.splitlines()[0], rf"last_seen={HMS} at={HMS}$")
        self.assertIn("nothing is lost", r.stdout)
        self.assertEqual("died", state(proj)["state"])
        r2 = flow(proj, "wait")
        self.assertEqual(3, r2.returncode, "the verdict must stay stable")
        time.sleep(4)  # longer than FAKE_ORPHAN_SEC: a surviving worker would have left its marker by now
        self.assertFalse((proj / "tmp" / "flow" / "orphan_alive.txt").exists(), "the worker must die together with the killed autopilot")
        self.assertEqual("died:S01", (proj / "notified.txt").read_text(encoding="utf-8").strip(), "one notification, however often we ask")
        self.env = {"FAKE_MODE": "pass"}
        self.start(proj)
        r = flow(proj, "wait")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

    @unittest.skipUnless(POSIX, "SIGTERM")
    def test_sigterm_ends_with_a_recorded_stop_and_takes_the_worker_with_it(self):
        proj = self.project("sleep")
        self.start(proj)
        self.assertTrue(wait_until(lambda: (proj / "tmp" / "flow" / "attempt-state.json").exists() and
                                   json.loads((proj / "tmp" / "flow" / "attempt-state.json").read_text(encoding="utf-8")).get("child_pid")))
        child = json.loads((proj / "tmp" / "flow" / "attempt-state.json").read_text(encoding="utf-8"))["child_pid"]
        os.kill(state(proj)["pid"], signal.SIGTERM)
        r = flow(proj, "wait", "--timeout", "30", "--poll", "0.3")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("terminated by signal", r.stdout)
        self.assertTrue(wait_until(lambda: not alive(child)), "the worker must not outlive its autopilot")
        self.assertFalse((proj / "tmp" / "flow" / "autopilot.lock").exists())
        self.env = {"FAKE_MODE": "pass"}
        self.start(proj)
        self.assertEqual(0, flow(proj, "wait").returncode)

    def test_a_hung_run_is_reported_as_stalled_once_and_stop_kill_ends_it(self):
        proj = self.project("sleep", flow_cfg={"watch": {"stall_sec": 3, "stall_confirm_sec": 1}, "autopilot": {
            "runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker"], "auto_split": False, "review": False,
            "red_check": False, "on_stop_cmd": NOTE}})
        self.start(proj)
        t0 = time.time()
        r = flow(proj, "wait", "--timeout", "60", "--poll", "0.5")
        self.assertEqual(4, r.returncode, r.stdout + r.stderr)
        self.assertLess(time.time() - t0, 30)
        self.assertIn("WAIT: STALLED step=S01 attempt=1", r.stdout)
        self.assertRegex(r.stdout.splitlines()[0], rf"last_activity={HMS} at={HMS}$")
        self.assertRegex(r.stdout, rf"LAST ACTIVITY: \S+ at {HMS} \(\d+s ago\)")
        self.assertIn("stop --kill", r.stdout)
        flow(proj, "wait", "--poll", "0.5")
        self.assertEqual("stalled:S01", (proj / "notified.txt").read_text(encoding="utf-8").strip())
        child = json.loads((proj / "tmp" / "flow" / "attempt-state.json").read_text(encoding="utf-8")).get("child_pid")
        r = flow(proj, "stop", "--kill")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("STOP: killed pid", r.stdout)
        self.assertRegex(r.stdout, rf"at={HMS}")
        self.assertTrue(wait_until(lambda: not alive(state(proj)["pid"])))
        if child:
            self.assertTrue(wait_until(lambda: not alive(child)))
        r = flow(proj, "wait")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("STOPPED", r.stdout)
        self.assertIn("nothing is running", flow(proj, "stop").stdout)


class StallConfirmation(Base):
    """A suspended laptop wakes up with stale mtimes; any sign of life during the confirmation window must cancel the verdict."""

    def _hung(self, confirm):
        return self.project("sleep", flow_cfg={"watch": {"stall_sec": 2, "stall_confirm_sec": confirm}, "autopilot": {
            "runner_cmd": [sys.executable, str(FAKE_RUNNER)], "attempt_plan": ["worker"], "auto_split": False, "review": False, "red_check": False}})

    def test_idle_beyond_the_limit_is_not_a_verdict_until_confirmed(self):
        proj = self._hung(confirm=60)
        self.start(proj)
        r = flow(proj, "wait", "--timeout", "7", "--poll", "0.3")
        self.assertEqual(5, r.returncode, r.stdout)
        self.assertIn("WAIT: TIMEOUT", r.stdout)

    def test_activity_during_the_confirmation_window_resets_it(self):
        proj = self._hung(confirm=3)
        self.start(proj)
        beat = proj / "tmp" / "flow" / "sign_of_life.txt"
        waiter = subprocess.Popen([sys.executable, str(proj / "AGENT" / "tools" / "flow.py"), "wait", "--timeout", "9", "--poll", "0.3"],
                                  cwd=str(proj), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        end = time.time() + 8
        while time.time() < end and waiter.poll() is None:
            beat.write_text(str(time.time()), encoding="utf-8")
            time.sleep(0.4)
        out, _ = waiter.communicate(timeout=30)
        self.assertEqual(5, waiter.returncode, out)
        r = flow(proj, "wait", "--timeout", "30", "--poll", "0.3")  # no more sign of life: now it is a real stall
        self.assertEqual(4, r.returncode, r.stdout)


class Events(Base):
    def test_wait_on_step_returns_after_each_committed_step_without_missing_one(self):
        proj = multi_project(3)
        self.addCleanup(lambda: flow(proj, "stop", "--kill"))
        self.env = {}
        self.assertEqual(0, self.start(proj).returncode)
        seen, since = [], "0"
        for _ in range(8):
            r = flow(proj, "wait", "--on", "step", "--since", since, "--poll", "0.3")
            if r.returncode == 0:
                break
            self.assertEqual(6, r.returncode, r.stdout + r.stderr)
            self.assertIn("WAIT: EVENT step_done", r.stdout)
            self.assertRegex(r.stdout.splitlines()[0], rf"event_at={HMS} at={HMS}$")
            seen += [w for w in r.stdout.replace(",", " ").split() if w.startswith("step=S")]
            seen += [w for l in r.stdout.splitlines() if "also:" in l for w in l.split() if w.startswith("step=S")]
            since = next(l.split()[1] for l in r.stdout.splitlines() if l.startswith("SEQ:"))
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("committed in this run: S01, S02, S03", r.stdout, "the final verdict lists every step of the run")
        self.assertTrue({"step=S01", "step=S02"} <= set(seen), seen)

    def test_wait_on_fail_reports_a_failed_attempt_while_the_run_goes_on(self):
        proj = multi_project(2)
        self.addCleanup(lambda: flow(proj, "stop", "--kill"))
        self.env = {"FAKE_FAIL_FIRST": "1"}
        self.start(proj)
        r = flow(proj, "wait", "--on", "fail", "--since", "0", "--poll", "0.3")
        self.assertEqual(6, r.returncode, r.stdout + r.stderr)
        self.assertIn("WAIT: EVENT attempt_end step=S01 attempt=1 status=FAIL", r.stdout)
        self.assertEqual(0, flow(proj, "wait", "--poll", "0.3").returncode)


class Reaping(unittest.TestCase):
    """The worker of a killed autopilot must never be left writing into the tree while a new run rolls it back."""

    def setUp(self):
        self.proj = make_project()
        self.orphan = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)  # flowtest_orphan_marker"],
                                       start_new_session=POSIX)
        self.addCleanup(lambda: (self.orphan.kill(), self.orphan.wait()))
        tmp = self.proj / "tmp" / "flow"
        tmp.mkdir(parents=True, exist_ok=True)
        head = sh(["git", "rev-parse", "HEAD"], self.proj).stdout.strip()
        self.write_state = lambda marker: (tmp / "attempt-state.json").write_text(json.dumps(
            {"step": "S01", "attempt": 1, "base": head, "t": "x", "child_pid": self.orphan.pid, "child_marker": marker}), encoding="utf-8")
        (self.proj / "src" / "half_done.py").write_text("x = 1\n", encoding="utf-8")

    @unittest.skipUnless(POSIX, "needs /proc or ps")
    def test_verified_orphan_is_killed_before_the_rollback(self):
        self.write_state("flowtest_orphan_marker")
        r = flow(self.proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn(f"killing the orphaned worker process {self.orphan.pid}", r.stdout)
        self.assertEqual(-signal.SIGKILL, self.orphan.wait(timeout=10))
        self.assertFalse((self.proj / "src" / "half_done.py").exists())

    @unittest.skipUnless(POSIX, "needs /proc or ps")
    def test_a_reused_pid_is_not_killed(self):
        self.write_state("this_marker_is_not_in_its_command_line")
        r = flow(self.proj, "autopilot", env={"FAKE_MODE": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIsNone(self.orphan.poll(), "an unrelated process that merely got the same pid must survive")

    @unittest.skipUnless(POSIX, "needs /proc or ps")
    def test_an_unverifiable_orphan_stops_the_run_instead_of_guessing(self):
        self.write_state("flowtest_orphan_marker")
        with FlowlibIn(self.proj):
            from flowlib import autopilot, proc
            from flowlib.config import Cfg
            proc.cmdline = lambda pid: None
            ap = autopilot.Autopilot(Cfg(self.proj))
            ap.log = lambda m: None
            with self.assertRaises(autopilot.Halt) as ctx:
                ap.recover()
            self.assertIn("cannot be verified", ctx.exception.reason)
        self.assertIsNone(self.orphan.poll())


class Clock(unittest.TestCase):
    def test_hh_mm_ss_today_and_date_prefix_for_other_days(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import runstate
            self.assertRegex(runstate.clock(), rf"^{HMS}$")
            self.assertRegex(runstate.clock(time.time() - 3 * 86400), rf"^\d\d-\d\dT{HMS}$")
            self.assertRegex(runstate.clock_str("2020-01-02 03:04:05"), r"^01-02T03:04:05$")
            self.assertEqual("not a time", runstate.clock_str("not a time"))
            today = time.strftime("%Y-%m-%d %H:%M:%S")
            self.assertEqual(today[11:], runstate.clock_str(today))


class ProcessFacts(unittest.TestCase):
    @unittest.skipUnless(POSIX, "zombies")
    def test_a_zombie_counts_as_dead(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        time.sleep(0.5)  # exited, never waited for: a zombie that still answers kill(pid, 0)
        self.assertTrue(alive(p.pid) is False)
        p.wait()

    @unittest.skipUnless(POSIX, "alarm")
    def test_an_exception_while_waiting_kills_the_child_tree(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import proc
            pids = []

            def boom(signum, frame):
                raise RuntimeError("signal turned into an exception")
            old = signal.signal(signal.SIGALRM, boom)
            signal.alarm(1)
            try:
                with self.assertRaises(RuntimeError):
                    proc.run([sys.executable, "-c", "import time; time.sleep(60)"], proj, 120, None, on_start=lambda p: pids.append(p.pid))
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, old)
            self.assertTrue(wait_until(lambda: not proc.pid_alive(pids[0])), "the child must not be orphaned")


if __name__ == "__main__":
    unittest.main()
