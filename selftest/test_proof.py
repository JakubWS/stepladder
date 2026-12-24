"""GUI proof-of-done: scenario lint, the runner (PASS / FAIL / ERROR, flaky, hang), fix steps, the autopilot loop and the final gate.

The real driver (tools/proof/flaui_driver.ps1, FlaUI) is Windows-only; here a fake driver (fake_driver.py) plays the application:
lblStatus shows "Idle" until src/status.py says STATUS_AFTER_START = "Running", and the fake worker (fake_proof_runner.py) either repairs
that (FAKE_FIX=good) or adds a test and leaves the bug (noop).
"""
import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

from helpers import HERE, flow, make_project, sh

FAKE_DRIVER = HERE / "fake_driver.py"
FAKE_WORKER = HERE / "fake_proof_runner.py"

PLAN = """# STEPS

- [ ] S01 Status label

---

## S01 Status label
Kind: ui
Goal: show the status label `lblStatus` next to the start button `btnStart`.
Files: `src/status.py` (new), `tests/test_status.py` (new)
Tests:
1. initial_status() == "Idle"
2. len(STATUS_AFTER_START) >= 1
3. label_ids() == ["btnStart", "lblStatus"]
Success: PASS, tests >= 3
Command: `flow check --filter tests/test_status.py`
Guard: `"Idle"`
Covers: D1
"""

DOD = """# 00 Assumptions

## Definition of done (product level)
- D1: the build and all tests pass
- D2 (ui): clicking Start makes the status label show Running
"""

SCENARIO = {
    "id": "P01", "title": "Start shows Running", "covers": ["D2"], "steps": ["S01"],
    "app": {"exe": "fakeapp", "window": {"title": "Fake"}},
    "actions": [{"do": "click", "target": "btnStart"},
                {"do": "expect", "target": "lblStatus", "property": "text", "equals": "Running", "timeout_sec": 2}],
}


def cfg_for(**proof):
    p = {"driver": [sys.executable, str(FAKE_DRIVER)], "retries": 0}
    p.update(proof)
    return {"proof": p, "autopilot": {"runner_cmd": [sys.executable, str(FAKE_WORKER)], "attempt_plan": ["worker"], "auto_split": False,
                                      "review": False, "red_check": False}}


def write_scenario(proj, data=None, name="P01-start.json"):
    d = proj / "AGENT" / "scenarios"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(SCENARIO if data is None else data), encoding="utf-8")


def proof_project(scenario=True, dod=True, **proof):
    proj = make_project(plan=PLAN, flow_cfg=cfg_for(**proof))
    if dod:
        (proj / "AGENT" / "spec" / "00-assumptions.md").write_text(DOD, encoding="utf-8")
    if scenario:
        write_scenario(proj)
    sh(["git", "add", "-A"], proj)
    sh(["git", "commit", "-q", "-m", "scenarios"], proj)
    assert flow(proj, "plan-approve").returncode == 0
    return proj


def steps_text(proj):
    return (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8")


def events(proj):
    path = proj / "tmp" / "flow" / "events.jsonl"
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


class ScenarioLint(unittest.TestCase):
    def test_a_valid_scenario_lints_clean(self):
        proj = proof_project()
        r = flow(proj, "lint")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertNotIn("scenario", r.stdout)

    def test_every_kind_of_scenario_mistake_is_reported(self):
        proj = proof_project()
        base = json.loads(json.dumps(SCENARIO))

        def broken(mutate, expect):
            data = json.loads(json.dumps(base))
            mutate(data)
            write_scenario(proj, data)
            out = flow(proj, "lint").stdout
            self.assertIn("LINT: ERROR", out, expect)
            self.assertIn(expect, out)

        broken(lambda d: d["actions"].pop(), "has no expectation")
        broken(lambda d: d["actions"].__setitem__(0, {"do": "tap", "target": "btnStart"}), "unknown verb 'tap'")
        broken(lambda d: d.__setitem__("steps", ["S09"]), "step S09 is not in the plan")
        broken(lambda d: d.__setitem__("steps", []), "'steps' is empty")
        broken(lambda d: d["actions"][0].__setitem__("target", "btnStrat"), "AutomationId 'btnStrat' is not mentioned by any plan step")
        broken(lambda d: d.__setitem__("covers", ["D9"]), "covers D9, which is not a Definition-of-done item")
        broken(lambda d: d["app"].__setitem__("exe", "{rooot}/x.exe"), "unknown placeholder {rooot}")
        broken(lambda d: d["actions"][1].pop("equals"), "needs a comparator")
        broken(lambda d: d["actions"][1].__setitem__("equals", ""), "expected value is empty")
        broken(lambda d: d.__setitem__("id", "X1"), "'id' must look like P01")
        broken(lambda d: d.__setitem__("title", "TBD"), "unfilled placeholder")
        broken(lambda d: d["actions"][1].__setitem__("timeout_sec", 600), "timeout_sec must be a number in (0, 60]")
        (proj / "AGENT" / "scenarios" / "P01-start.json").write_text("{not json", encoding="utf-8")
        self.assertIn("not valid JSON", flow(proj, "lint").stdout)

    def test_ui_items_need_a_scenario_and_ui_steps_without_scenarios_warn(self):
        proj = proof_project(scenario=False)
        out = flow(proj, "lint")
        self.assertEqual(1, out.returncode, out.stdout)
        self.assertIn("D2 is not covered by a GUI scenario", out.stdout)
        self.assertIn("Kind: ui step(s) (S01) but no GUI scenarios", out.stdout)
        write_scenario(proj)
        out = flow(proj, "lint")
        self.assertEqual(0, out.returncode, out.stdout)
        text = steps_text(proj)
        (proj / "AGENT" / "STEPS.md").write_text(text.replace("Covers: D1", "Covers: D1, D2"), encoding="utf-8")
        (proj / "AGENT" / "scenarios" / "P01-start.json").write_text(json.dumps(dict(SCENARIO, covers=[])), encoding="utf-8")
        self.assertIn("(ui) item: it needs a GUI scenario", flow(proj, "lint").stdout)

    def test_changing_a_scenario_after_approval_revokes_the_approval(self):
        proj = proof_project()
        self.assertEqual(0, flow(proj, "autopilot", "--once").returncode)  # approved: S01 runs
        proj = proof_project()
        write_scenario(proj, dict(SCENARIO, title="Start shows Running (edited)"))
        sh(["git", "commit", "-qam", "edit scenario"], proj)
        r = flow(proj, "autopilot")
        self.assertEqual(1, r.returncode)
        self.assertIn("plan not approved", r.stdout)


class Runner(unittest.TestCase):
    def test_fail_then_pass_and_the_record_goes_stale_when_the_code_changes(self):
        proj = proof_project()
        self.assertEqual(0, flow(proj, "autopilot", "--once").returncode)
        r = flow(proj, "proof")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("PROOF: P01 FAIL action 2 (expectation): expected `lblStatus` text equals 'Running', got 'Idle'", r.stdout)
        self.assertRegex(r.stdout.splitlines()[-1], r"^PROOF: FAIL scenarios=1 not_passed=1 commit=\w{8}")
        latest = json.loads((proj / "tmp" / "flow" / "proof" / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual("FAIL", latest["status"])
        r = flow(proj, "proof", "--status")
        self.assertEqual(1, r.returncode)
        self.assertIn("NOT PROVEN", r.stdout)
        p = proj / "src" / "status.py"
        p.write_text(p.read_text(encoding="utf-8").replace('"Idle"\n\n\ndef initial', '"Running"\n\n\ndef initial', 1), encoding="utf-8")
        sh(["git", "commit", "-qam", "fix"], proj)
        r = flow(proj, "proof")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertRegex(r.stdout.splitlines()[-1], r"^PROOF: PASS scenarios=1 not_passed=0")
        r = flow(proj, "proof", "--status")
        self.assertEqual(0, r.returncode)
        self.assertIn("PASS", r.stdout)
        (proj / "src" / "other.py").write_text("x = 1\n", encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-qm", "later change"], proj)
        r = flow(proj, "proof", "--status")
        self.assertEqual(1, r.returncode)
        self.assertIn("stale: the code changed", r.stdout)

    def test_an_environment_problem_is_an_error_not_a_failure_and_creates_no_fix_step(self):
        proj = proof_project()
        flow(proj, "autopilot", "--once")
        before = steps_text(proj)
        r = flow(proj, "proof", "--fix", env={"FAKE_DRIVER": "env_error"})
        self.assertEqual(2, r.returncode, r.stdout)
        self.assertIn("PROOF: P01 ERROR", r.stdout)
        self.assertIn("no interactive desktop session", r.stdout)
        self.assertEqual(before, steps_text(proj), "an ERROR must never turn into a fix step")
        r = flow(proj, "proof", env={"FAKE_DRIVER": "no_result"})
        self.assertEqual(2, r.returncode)
        self.assertIn("exited with code 3 without a valid RESULT.json: driver blew up", r.stdout)

    def test_a_missing_executable_is_an_environment_error(self):
        proj = proof_project()
        flow(proj, "autopilot", "--once")
        data = json.loads(json.dumps(SCENARIO))
        data["app"]["exe"] = "{root}/dist/Missing.exe"
        write_scenario(proj, data)
        r = flow(proj, "proof")
        self.assertEqual(2, r.returncode, r.stdout)
        self.assertIn("app.exe not found", r.stdout)

    def test_a_hanging_scenario_is_killed_and_reported_as_a_failure(self):
        proj = proof_project()
        flow(proj, "autopilot", "--once")
        write_scenario(proj, dict(SCENARIO, timeout_sec=2))
        r = flow(proj, "proof", env={"FAKE_DRIVER": "hang"})
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("(timeout): the scenario did not finish within 2s", r.stdout)

    def test_the_driver_gets_the_effective_timeout_so_it_can_stop_before_the_orchestrator_kills_it(self):
        proj = proof_project()
        flow(proj, "autopilot", "--once")
        src = proj / "src" / "status.py"
        src.write_text(src.read_text(encoding="utf-8").replace('"Idle"\n\n\ndef initial', '"Running"\n\n\ndef initial', 1), encoding="utf-8")
        sh(["git", "commit", "-qam", "fix"], proj)
        sent = lambda: [json.loads(p.read_text(encoding="utf-8"))["timeout_sec"] for p in sorted((proj / "tmp" / "flow" / "proof").rglob("scenario.json"))]  # noqa: E731
        self.assertEqual(0, flow(proj, "proof").returncode)
        self.assertEqual([180], sent())  # the default of proof.scenario_timeout_sec
        self.assertNotIn("timeout_sec", json.loads((proj / "AGENT" / "scenarios" / "P01-start.json").read_text(encoding="utf-8")))  # the source stays as written
        write_scenario(proj, dict(SCENARIO, timeout_sec=77))
        self.assertEqual(0, flow(proj, "proof").returncode)
        self.assertEqual([77], sent())
        self.assertEqual(77, json.loads((proj / "AGENT" / "scenarios" / "P01-start.json").read_text(encoding="utf-8"))["timeout_sec"])

    def test_a_pass_on_the_rerun_is_flaky_not_a_failure(self):
        proj = proof_project(retries=1)
        flow(proj, "autopilot", "--once")
        p = proj / "src" / "status.py"
        p.write_text(p.read_text(encoding="utf-8").replace('"Idle"\n\n\ndef initial', '"Running"\n\n\ndef initial', 1), encoding="utf-8")
        sh(["git", "commit", "-qam", "fix"], proj)
        r = flow(proj, "proof", env={"FAKE_DRIVER": "flaky"})
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("P01 FAIL (expected something, got 'flaky'); running it once more", r.stdout)
        self.assertIn("P01 PASS (flaky: passed on the rerun)", r.stdout)
        self.assertIn("proof P01: failed once, passed on rerun", (proj / "tmp" / "flow" / "flaky.log").read_text(encoding="utf-8"))
        self.assertIn("flaky: P01", flow(proj, "proof", "--status", env={"FAKE_DRIVER": "flaky"}).stdout)

    def test_exit_code_and_file_expectations_are_checked_after_the_app_closed(self):
        proj = proof_project()
        flow(proj, "autopilot", "--once")
        p = proj / "src" / "status.py"
        p.write_text(p.read_text(encoding="utf-8").replace('"Idle"\n\n\ndef initial', '"Running"\n\n\ndef initial', 1), encoding="utf-8")
        sh(["git", "commit", "-qam", "fix"], proj)
        data = dict(SCENARIO, final={"exit_code": 0, "files": [{"path": "{work}/report.txt", "exists": False}]})
        write_scenario(proj, data)
        self.assertEqual(0, flow(proj, "proof").returncode)
        r = flow(proj, "proof", env={"FAKE_EXIT": "3"})
        self.assertEqual(1, r.returncode)
        self.assertIn("(exit_code): the application exited with code 3, the scenario expects 0", r.stdout)
        write_scenario(proj, dict(SCENARIO, final={"files": [{"path": "{work}/report.txt", "contains": "ok"}]}))
        r = flow(proj, "proof")
        self.assertIn("report.txt does not exist", r.stdout)

    def test_setup_files_are_written_into_the_work_dir_and_outside_paths_are_refused(self):
        proj = proof_project()
        flow(proj, "autopilot", "--once")
        write_scenario(proj, dict(SCENARIO, setup={"files": [{"path": "{work}/config.json", "content": '{"hosts": []}'}]}))
        flow(proj, "proof")
        cfg_file = proj / "tmp" / "flow" / "proof" / "manual" / "P01" / "a1" / "work" / "config.json"
        self.assertEqual('{"hosts": []}', cfg_file.read_text(encoding="utf-8"))
        write_scenario(proj, dict(SCENARIO, setup={"files": [{"path": "/etc/flow-proof-evil", "content": "x"}]}))
        r = flow(proj, "proof")
        self.assertEqual(2, r.returncode)
        self.assertIn("setup file outside the project", r.stdout)

    def test_a_single_scenario_run_is_diagnosis_only(self):
        proj = proof_project()
        flow(proj, "autopilot", "--once")
        r = flow(proj, "proof", "--scenario", "P01")
        self.assertIn("partial run: does not count as the proof of done", r.stdout)
        self.assertFalse((proj / "tmp" / "flow" / "proof" / "latest.json").exists())
        self.assertEqual(2, flow(proj, "proof", "--scenario", "P77").returncode)
        self.assertIn("PROOF: VALID scenarios=1", flow(proj, "proof", "--validate").stdout)

    def test_only_scenarios_that_validate_are_run(self):
        proj = proof_project()
        data = json.loads(json.dumps(SCENARIO))
        data["actions"][0]["target"] = "btnTypo"
        write_scenario(proj, data)
        r = flow(proj, "proof")
        self.assertEqual(2, r.returncode)
        self.assertIn("nothing was run", r.stdout)

    def test_prepare_commands_run_first_and_a_failing_one_is_an_error(self):
        proj = proof_project(prepare=[[sys.executable, "-c", "open('prepared.txt','w').write('x')"]])
        flow(proj, "autopilot", "--once")
        flow(proj, "proof")
        self.assertTrue((proj / "prepared.txt").exists())
        proj = proof_project(prepare=[[sys.executable, "-c", "import sys; print('build broke'); sys.exit(4)"]])
        flow(proj, "autopilot", "--once")
        r = flow(proj, "proof")
        self.assertEqual(2, r.returncode)
        self.assertIn("prepare command failed (exit 4)", r.stdout)
        self.assertIn("build broke", r.stdout)


class FixSteps(unittest.TestCase):
    def _stopped_proof(self, **proof):
        proj = proof_project(auto_fix=False, **proof)
        r = flow(proj, "autopilot")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        return proj

    def test_a_failed_scenario_becomes_an_approved_linted_committed_fix_step(self):
        proj = self._stopped_proof()
        stop = (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8")
        self.assertIn("GUI proof failed: 1 scenario(s)", stop)
        self.assertIn("P01 FAIL action 2 (expectation)", stop)
        r = flow(proj, "proof", "--fix")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("fix step S02 added", r.stdout)
        text = steps_text(proj)
        self.assertIn("- [ ] S02 Fix proof P01 (action 2)", text)
        sec = text[text.index("## S02"):]
        for want in ("Kind: fix", "Depends: S01", "Files: `src/status.py`, `tests/test_status.py`", "Guard: `P01`, `Running`",
                     "`lblStatus` text == 'Running'", "`lblStatus` text != 'Idle'", "Command: `flow check --filter tests/test_status.py`",
                     "Read: `AGENT/proof/evidence/P01-r1.md`"):
            self.assertIn(want, sec)
        self.assertRegex(sec, r"Proof: P01 r1 sig=\w{8}")
        self.assertEqual(0, flow(proj, "lint").returncode, flow(proj, "lint").stdout)
        self.assertIn("PROGRESS: 1/2 steps, next=S02", flow(proj, "status").stdout)
        evidence = (proj / "AGENT" / "proof" / "evidence" / "P01-r1.md").read_text(encoding="utf-8")
        for want in ("Failed action 2: expect `lblStatus` text == 'Running'", "Responsible steps: S01", "Button id='btnStart'",
                     "Text id='lblStatus' name='Idle'", "1. click btnStart - PASS"):
            self.assertIn(want, evidence)
        self.assertIn("plan: proof fix S02", sh(["git", "log", "-1", "--format=%s"], proj).stdout)
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip(), "tree must be clean after the commit")
        self.assertEqual(1, flow(proj, "proof", "--fix").returncode)
        self.assertIn("steps are still pending", flow(proj, "proof", "--fix").stdout)

    def test_a_partial_approval_up_to_the_last_step_is_extended_to_the_new_step(self):
        proj = proof_project(auto_fix=False)
        self.assertEqual(0, flow(proj, "plan-approve", "--through", "S01").returncode)
        flow(proj, "autopilot")
        flow(proj, "proof", "--fix")
        self.assertIn("through=S02", (proj / "AGENT" / "PLAN_APPROVED").read_text(encoding="utf-8"))

    def test_the_cases_of_every_failure_kind_pass_the_strict_plan_lint(self):
        sys.path.insert(0, str(HERE.parent / "tools"))
        try:
            from flowlib import lint, proofix, proofspec
            from pathlib import Path
            sc = proofspec.Scenario(Path("AGENT/scenarios/P01-x.json"), dict(SCENARIO, app={"exe": "a", "window": {"title": "My App"}}))
            kinds = [("expectation", 2, "expected `lblStatus` text equals 'Running', got 'Idle'"), ("not_found", 1, "no element with AutomationId 'btnStart'"),
                     ("window_not_found", None, "no window titled 'My App'"), ("app_exited", None, "exited with code -1073741819"),
                     ("timeout", 1, "did not finish within 180s"), ("exit_code", None, "the application exited with code 3, the scenario expects 0"),
                     ("action", 1, "element is disabled"), ("file", None, "file x does not exist"), ("whatever", 2, "odd")]
            for kind, n, msg in kinds:
                o = {"id": "P01", "kind": kind, "failed_action": n, "message": msg, "target": "btnStart"}
                headline, cases, guard = proofix.cases_and_guard(sc, o)
                self.assertTrue(cases, kind)
                self.assertLessEqual(len(headline), 230, kind)
                for c in cases:
                    self.assertTrue(lint.EXPECT_RX.search(c), f"{kind}: {c}")
                    self.assertTrue(lint.LITERAL_RX.search(c), f"{kind}: {c}")
                    self.assertNotIn("`.", c)
            self.assertEqual("a b; c", proofix.clean("a b. c"))
            self.assertEqual("expected 'x' got", proofix.clean("expected `x` got"))
            self.assertEqual(proofix.signature({"kind": "k", "failed_action": 1, "message": "pid 1234567"}),
                             proofix.signature({"kind": "k", "failed_action": 1, "message": "pid 7654321"}), "volatile numbers must not change the fingerprint")
        finally:
            sys.path.remove(str(HERE.parent / "tools"))
            for k in [k for k in sys.modules if k == "flowlib" or k.startswith("flowlib.")]:
                del sys.modules[k]


class AutopilotLoop(unittest.TestCase):
    def test_fail_fix_step_rerun_until_the_proof_passes(self):
        proj = proof_project()
        r = flow(proj, "autopilot", env={"FAKE_FIX": "good"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("PROOF: P01 FAIL action 2", r.stdout)
        self.assertIn("PROOF: FAIL -> fix step(s) S02 appended, approved and committed", r.stdout)
        self.assertIn("PASS: S02", r.stdout)
        self.assertIn("PROOF: P01 PASS", r.stdout)
        self.assertIn("AUTOPILOT: DONE (index complete, GUI proof passed)", r.stdout)
        text = steps_text(proj)
        self.assertIn("- [x] S01", text)
        self.assertIn("- [x] S02", text)
        ev = [(e["event"], e.get("status")) for e in events(proj) if e["event"].startswith("proof")]
        self.assertEqual([("proof_start", None), ("proof_end", "FAIL"), ("proof_start", None), ("proof_end", "PASS")], ev)
        state = json.loads((proj / "tmp" / "flow" / "run-state.json").read_text(encoding="utf-8"))
        self.assertEqual("done", state["state"])
        self.assertIn("GUI proof passed", state["reason"])
        self.assertEqual(0, flow(proj, "proof", "--status").returncode)
        r = flow(proj, "wait", "--on", "proof", "--timeout", "1")
        self.assertNotIn("unknown --on", r.stdout)

    def test_a_fix_that_changes_nothing_ends_in_proof_suspect_not_in_an_endless_loop(self):
        proj = proof_project()
        r = flow(proj, "autopilot", env={"FAKE_FIX": "noop"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        stop = (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8")
        self.assertIn("PROOF SUSPECT: scenario P01 fails in exactly the same way after 2 fix steps (S02, S03)", stop)
        self.assertIn("Check the scenario against the UI tree", stop)
        text = steps_text(proj)
        self.assertIn("- [x] S03", text)
        self.assertNotIn("S04", text)
        self.assertEqual(3, sum(1 for e in events(proj) if e["event"] == "proof_start"))

    def test_files_the_application_wrote_into_the_tree_are_rolled_back_not_a_blocker(self):
        proj = proof_project()
        r = flow(proj, "autopilot", env={"FAKE_FIX": "good", "FAKE_DRIVER": "dirty"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("PROOF: WARN the application left files in the project tree", r.stdout)
        self.assertIn("src/runtime_junk.txt", r.stdout)
        self.assertFalse((proj / "src" / "runtime_junk.txt").exists())
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())

    @unittest.skipUnless(os.name == "posix", "needs /proc")
    def test_a_manual_proof_is_refused_while_the_autopilot_runs(self):
        proj = proof_project()
        flow(proj, "autopilot", "--once")
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)  # flow.py"])
        self.addCleanup(lambda: (other.kill(), other.wait()))
        tmp = proj / "tmp" / "flow"
        (tmp / "autopilot.lock").write_text(json.dumps({"pid": other.pid, "run_id": "x", "started": "now"}), encoding="utf-8")
        (tmp / "run-state.json").write_text(json.dumps({"run_id": "x", "state": "running", "pid": other.pid, "step": "proof", "t_epoch": time.time()}), encoding="utf-8")
        r = flow(proj, "proof")
        self.assertEqual(2, r.returncode, r.stdout)
        self.assertIn("the autopilot is running", r.stdout)
        self.assertEqual(2, flow(proj, "proof", "--selfcheck", env={"FAKE_DRIVER": "selfcheck"}).returncode)
        self.assertEqual(0, flow(proj, "proof", "--validate").returncode, "read-only subcommands stay available")

    def test_the_fix_step_limit_stops_the_loop(self):
        proj = proof_project(max_fix_steps=1, suspect_after=5)
        r = flow(proj, "autopilot", env={"FAKE_FIX": "noop"})
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("scenario P01 still fails after 1 fix steps (S02)", (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8"))

    def test_an_environment_error_stops_the_run_without_touching_the_plan(self):
        proj = proof_project()
        r = flow(proj, "autopilot", env={"FAKE_DRIVER": "env_error"})
        self.assertEqual(1, r.returncode, r.stdout)
        stop = (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8")
        self.assertIn("the GUI proof could not run (the environment, not the product)", stop)
        self.assertIn("flow proof --selfcheck", stop)
        self.assertNotIn("S02", steps_text(proj))
        self.assertEqual("stopped", json.loads((proj / "tmp" / "flow" / "run-state.json").read_text(encoding="utf-8"))["state"])
        r = flow(proj, "autopilot", env={"FAKE_FIX": "good"})  # the environment is repaired: the proof runs, fails, is fixed
        self.assertEqual(0, r.returncode, r.stdout)

    def test_proof_mode_off_finishes_the_steps_but_final_refuses(self):
        proj = proof_project(mode="off")
        r = flow(proj, "autopilot")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("PROOF: skipped (proof.mode=off)", r.stdout)
        out = flow(proj, "final").stdout
        self.assertIn("FINAL: PROBLEM GUI proof skipped (proof.mode=off)", out)
        self.assertFalse((proj / "AGENT" / "DONE").exists())

    def test_final_wants_a_fresh_pass_and_status_shows_it(self):
        proj = proof_project(auto_fix=False)
        flow(proj, "autopilot")
        out = flow(proj, "final").stdout
        self.assertIn("FINAL: PROBLEM GUI proof is FAIL", out)
        self.assertIn("PROOF: NOT PROVEN", flow(proj, "status").stdout)
        r = flow(proj, "autopilot", env={"FAKE_FIX": "good"})  # still auto_fix False: stops again at the proof
        self.assertEqual(1, r.returncode)
        flow(proj, "proof", "--fix")
        r = flow(proj, "autopilot", env={"FAKE_FIX": "good"})
        self.assertEqual(0, r.returncode, r.stdout)
        out = flow(proj, "final").stdout
        self.assertIn("FINAL: note GUI proof PASS: 1 scenario(s)", out)
        self.assertNotIn("PROBLEM GUI proof", out)
        self.assertIn("PROOF: PASS (fresh)", flow(proj, "status").stdout)
        self.assertIn("D2 <- P01", out)


class Surfaces(unittest.TestCase):
    """What the supervisor and the user see: phase pointer, manual, handoff, report."""

    def test_phase_manual_handoff_and_report(self):
        proj = proof_project()
        (proj / "AGENT" / "spec" / "01-architecture.md").write_text("# Architecture\nfilled\n", encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-qm", "specs"], proj)
        flow(proj, "plan-approve")
        flow(proj, "autopilot", "--once")
        out = flow(proj, "status").stdout
        self.assertIn("PHASE: PROOF", out)
        self.assertIn("PROOF: NOT PROVEN", out)
        manual = flow(proj, "manual", "gui-proof").stdout
        for want in ("PROOF SUSPECT", "could not run (the environment, not the product)", "flow proof --selfcheck"):
            self.assertIn(want, manual)
        self.assertIn("PROOF SUSPECT", flow(proj, "manual").stdout, "the phase pointer must lead to the GUI-proof section")
        handoff = flow(proj, "ready", "--handoff")
        self.assertEqual(0, handoff.returncode, handoff.stdout)
        text = (proj / "AGENT" / "START_SUPERVISOR.md").read_text(encoding="utf-8")
        self.assertIn("## GUI scenarios", text)
        self.assertIn("- P01 Start shows Running -> covers D2; built by S01", text)
        self.assertIn("D2 (ui: proven by a GUI click scenario)", text)
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-qm", "handoff"], proj)
        r = flow(proj, "autopilot", env={"FAKE_FIX": "good"})
        self.assertEqual(0, r.returncode, r.stdout)
        rep = flow(proj, "report").stdout
        self.assertIn("D2: P01✓", rep)
        self.assertIn("PHASE: DONE" if (proj / "AGENT" / "DONE").exists() else "PHASE: FINAL", flow(proj, "status").stdout)


@unittest.skipUnless(os.name == "posix", "needs /proc and PR_SET_PDEATHSIG")
class Hygiene(unittest.TestCase):
    @staticmethod
    def alive(pid):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        except OSError:
            return False
        return stat.rsplit(")", 1)[1].split()[0] != "Z"

    def test_a_killed_autopilot_leaves_no_driver_behind_and_the_next_run_recovers(self):
        proj = proof_project()
        env = dict(os.environ, FAKE_DRIVER="hang")
        ap = subprocess.Popen([sys.executable, str(proj / "AGENT" / "tools" / "flow.py"), "autopilot"], cwd=str(proj), env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (ap.kill(), ap.wait()))
        state, child = proj / "tmp" / "flow" / "attempt-state.json", 0
        deadline = time.time() + 60
        while time.time() < deadline and not child:
            try:
                d = json.loads(state.read_text(encoding="utf-8"))
                if d.get("step") == "proof" and d.get("child_marker") == "scenario.json":
                    child = int(d["child_pid"])
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(0.2)
        self.assertTrue(child, "the autopilot must record the driver process while the proof runs")
        ap.kill()
        ap.wait()
        deadline = time.time() + 15
        while time.time() < deadline and self.alive(child):
            time.sleep(0.2)
        self.assertFalse(self.alive(child), "the driver (and with it the application) must die with the autopilot")
        r = flow(proj, "autopilot", env={"FAKE_FIX": "good"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("RECOVERY: interrupted attempt of proof left nothing behind", r.stdout)
        self.assertIn("PROOF: P01 PASS", r.stdout)


class Selfcheck(unittest.TestCase):
    def test_the_driver_must_pass_a_good_scenario_catch_a_bad_one_and_dump_the_tree(self):
        proj = proof_project()
        r = flow(proj, "proof", "--selfcheck", env={"FAKE_DRIVER": "selfcheck"})
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("PROOF: SELFCHECK PASS", r.stdout)
        r = flow(proj, "proof", "--selfcheck", env={"FAKE_DRIVER": "selfcheck_blind"})
        self.assertEqual(1, r.returncode)
        self.assertIn("P99 should FAIL with kind=expectation but is PASS", r.stdout)
        r = flow(proj, "proof", "--selfcheck", env={"FAKE_DRIVER": "selfcheck_notree"})
        self.assertEqual(1, r.returncode)
        self.assertIn("produced no UI-tree dump", r.stdout)

    def test_without_a_driver_on_this_os_the_selfcheck_is_an_error_and_doctor_fails(self):
        proj = proof_project()
        cfg = json.loads((proj / "AGENT" / "flow.json").read_text(encoding="utf-8"))
        cfg["proof"]["driver"] = []
        (proj / "AGENT" / "flow.json").write_text(json.dumps(cfg), encoding="utf-8")
        if os.name != "nt":
            r = flow(proj, "proof", "--selfcheck")
            self.assertEqual(2, r.returncode, r.stdout)
            self.assertIn("no proof driver for this OS", r.stdout)
            self.assertRegex(flow(proj, "doctor").stdout, r"FAIL proof driver: no driver for this OS")

    def test_doctor_probes_the_configured_driver(self):
        proj = proof_project()
        self.assertIn("OK proof driver: OK fake driver", flow(proj, "doctor").stdout)


class Shipped(unittest.TestCase):
    def test_the_shipped_demo_and_driver_files_are_consistent(self):
        d = HERE.parent / "tools" / "proof"
        for name in ("flaui_driver.ps1", "demo_app.ps1", "demo_scenario.json", "demo_scenario_fail.json", "README.md"):
            self.assertTrue((d / name).is_file(), name)
        ok, bad = (json.loads((d / n).read_text(encoding="utf-8")) for n in ("demo_scenario.json", "demo_scenario_fail.json"))
        self.assertEqual(("P00", "P99"), (ok["id"], bad["id"]))
        sys.path.insert(0, str(HERE.parent / "tools"))
        try:
            from flowlib import proofspec
            for data in (ok, bad):
                errs = []
                for n, a in enumerate(data["actions"], 1):
                    proofspec._check_action(n, a, errs.append)
                self.assertEqual([], errs, data["id"])
            driver = (d / "flaui_driver.ps1").read_text(encoding="utf-8")
            for verb in proofspec.VERBS:  # the driver must implement every verb of the closed vocabulary
                self.assertRegex(driver, rf"['\"]{verb}['\"]", f"driver does not mention verb {verb}")
            self.assertRegex(driver, r"probe")
            self.assertRegex(driver, r"tree-")
            self.assertFalse(re.search(r"[^\x00-\x7f]", driver), "the PowerShell 5.1 driver must be pure ASCII (no BOM needed)")
        finally:
            sys.path.remove(str(HERE.parent / "tools"))
            for k in [k for k in sys.modules if k == "flowlib" or k.startswith("flowlib.")]:
                del sys.modules[k]


if __name__ == "__main__":
    unittest.main()
