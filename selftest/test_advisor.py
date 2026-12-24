"""The blocker advisor (advisor.py), the attempt ladder (ladder.py) and the model chain of the agent CLI (agentcli.py).

Root cause of the field report ("a blocker appeared and everything died, there was no escalation to Gemini at all"): an escalation that was disabled
or whose CLI was missing silently turned into a local attempt, and several blockers (red-check / baseline in the preflight, SPEC SUSPECT, the last
failed attempt) ended the run without ever asking anybody. These tests pin the new guarantees: a blocker meets the advisor, a defect no coder can
fix stops WITH a diagnosis, a missing advisor is announced instead of silent, and a quota that runs out moves on to the next model by itself.

Everything runs against a fake agent CLI and fake coders. NOT covered here (todo.md B6): the real Gemini CLI - its flags, its read-only behaviour,
its quota wording, its model names - and real runs.
"""
import json
import os
import sys
import time
import unittest
from pathlib import Path

from fixtures_tok import TEST, TOK
from helpers import FAKE_RUNNER, HERE, PLAN, TEMPLATE, flow, make_project, sh
from test_supervision import SPEC_PLAN, spec_project

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"
sys.path.insert(0, str(TEMPLATE / "tools"))

FAKE_AGENT = HERE / "fake_agent.py"
FAKE_ADVICE = HERE / "fake_runner_advice.py"
MODELS = ["m-strong", "m-mid", "m-weak"]


def esc(**over):
    base = {"enabled": True, "backend": "agent_cli", "timeout_sec": 60, "quota_wait_sec": 0, "quota_retries": 0,
            "cmd": [sys.executable, str(FAKE_AGENT), "--model", "{model}", "{prompt}"], "models": list(MODELS)}
    base.update(over)
    return base


def ap(plan=("worker", "worker"), runner=FAKE_ADVICE, **over):
    base = {"runner_cmd": [sys.executable, str(runner)], "attempt_plan": list(plan), "auto_split": False, "review": False, "red_check": False,
            "spec_suspect_attempts": 9}
    base.update(over)
    return base


def adv_project(plan=("worker", "worker"), runner=FAKE_ADVICE, advisor=None, escalation=None, autopilot=None, project_plan=PLAN, spec=False):
    cfg = {"autopilot": ap(plan, runner, **(autopilot or {})), "escalation": esc(**(escalation or {})), "advisor": dict({"rounds": 3}, **(advisor or {}))}
    if spec:
        return spec_project(**cfg)
    return make_project(plan=project_plan, flow_cfg=cfg)


def calls(proj):
    p = proj / "tmp" / "flow" / "agent-calls.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def records(proj):
    p = proj / "tmp" / "flow" / "blockers.jsonl"
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []
    return [r for r in rows if "tried" not in r]


def events(proj):
    p = proj / "tmp" / "flow" / "events.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def stop_text(proj):
    return (proj / "AGENT" / "AUTOPILOT_STOP.md").read_text(encoding="utf-8")


def clean(proj):
    return sh(["git", "status", "--porcelain"], proj).stdout.strip() == ""


class LadderLogic(unittest.TestCase):
    def setUp(self):
        from flowlib.ladder import Ladder
        self.L = Ladder

    def walk(self, lad, forced=()):
        out = []
        for i in range(40):
            act, what = lad.next(i in forced)
            out.append(act if act != "attempt" else what)
            if act == "end":
                return out
        raise AssertionError(out)

    def test_without_rounds_it_is_the_plain_plan(self):
        self.assertEqual(["worker", "worker", "escalation", "end"], self.walk(self.L(["worker", "worker", "escalation"])))

    def test_advice_comes_after_the_initial_attempts_then_one_attempt_per_round_then_the_final_rung(self):
        lad = self.L(["worker", "worker"], rounds=3, per_round=1, final="escalation")
        self.assertEqual(["worker", "worker", "advise", "worker", "advise", "worker", "advise", "worker", "escalation", "end"], self.walk(lad))
        self.assertEqual(6, lad.attempts)

    def test_per_round_attempts_and_no_final_rung(self):
        lad = self.L(["worker"], rounds=2, per_round=2)
        self.assertEqual(["worker", "advise", "worker", "worker", "advise", "worker", "worker", "end"], self.walk(lad))

    def test_a_forced_advice_does_not_wait_for_the_phase_to_end(self):
        lad = self.L(["worker", "worker", "worker"], rounds=2, per_round=1)
        self.assertEqual("attempt", lad.next()[0])
        self.assertEqual(("advise", 1), lad.next(True))
        self.assertEqual(("attempt", "worker"), lad.next(True), "never two pieces of advice in a row")
        self.assertEqual(("advise", 2), lad.next(True), "after an attempt the next forced advice is allowed")
        self.assertEqual(("attempt", "worker"), lad.next())
        self.assertEqual(("end", ""), lad.next())

    def test_the_cap_ends_the_ladder_and_no_advice_is_asked_that_could_not_be_used(self):
        lad = self.L(["worker", "worker"], rounds=3, per_round=1, final="escalation", cap=2)
        self.assertEqual(["worker", "worker", "end"], self.walk(lad))
        self.assertEqual(2, lad.planned())

    def test_next_role_looks_through_the_advice(self):
        lad = self.L(["worker"], rounds=1, per_round=1, final="escalation")
        lad.next()
        self.assertEqual("worker", lad.next_role())
        lad.next()
        lad.next()
        self.assertEqual("escalation", lad.next_role())
        lad.next()
        self.assertIsNone(lad.next_role())

    def test_planned_counts_the_whole_ladder(self):
        self.assertEqual(7, self.L(["worker"] * 3, rounds=3, per_round=1, final="escalation").planned())
        self.assertEqual(3, self.L(["worker"] * 3).planned())


class AdviceFormat(unittest.TestCase):
    def setUp(self):
        from flowlib import advisor
        self.a = advisor

    def test_a_hint_is_parsed_with_all_its_fields(self):
        r = self.a.parse("chatter\nADVICE-BEGIN\nCLASS: HINT\nCAUSE: x.py:3 is wrong\nFIX:\n1. change a\n2. change b\nDO-NOT: rewrite the file\nADVICE-END\nbye")
        self.assertEqual(("HINT", "x.py:3 is wrong", "1. change a\n2. change b", "rewrite the file"), (r["class"], r["cause"], r["fix"], r["do_not"]))

    def test_the_last_block_wins_and_markdown_labels_are_accepted(self):
        r = self.a.parse("ADVICE-BEGIN\nCLASS: ENV\nCAUSE: old\nADVICE-END\nADVICE-BEGIN\n**CLASS**: SPEC_DEFECT\n**CAUSE:** new\nAMEND: t.py: assert 3\nADVICE-END")
        self.assertEqual(("SPEC_DEFECT", "new", "t.py: assert 3"), (r["class"], r["cause"], r["amend"]))

    def test_the_format_template_echoed_back_is_not_advice(self):
        self.assertIsNone(self.a.parse("ADVICE-BEGIN\nCLASS: HINT or SPEC_DEFECT or ENV\nCAUSE: 1-3 sentences\nFIX: numbered\nADVICE-END"))

    def test_nothing_usable(self):
        self.assertIsNone(self.a.parse("no block at all"))
        self.assertIsNone(self.a.parse("ADVICE-BEGIN\nCLASS: HINT\nCAUSE: something\nADVICE-END"), "a HINT without a fix cannot be given to the coder")
        self.assertIsNone(self.a.parse("ADVICE-BEGIN\nCLASS: MAYBE\nCAUSE: x\nFIX: y\nADVICE-END"))

    def test_the_hint_for_the_coder_is_bounded_and_leads_with_the_advice(self):
        t = self.a.hint_text({"round": 2, "cause": "c" * 900, "fix": "f" * 5000, "do_not": "d" * 900}, 3)
        self.assertTrue(t.startswith("SUPERVISOR ADVICE (round 2/3"))
        self.assertLess(len(t), 2200, "the worker prompt keeps about 4600 characters of a hint and the notes need room too")


class ModelChainUnits(unittest.TestCase):
    def setUp(self):
        from flowlib import agentcli
        self.a = agentcli

    def test_reset_after_reads_the_announced_reset(self):
        r = self.a.reset_after
        self.assertEqual(13 * 3600 + 2 * 60, r("Your quota will reset after 13h 2m. [429]"))
        self.assertEqual(13 * 3600, r("RESOURCE_EXHAUSTED: retry in ~13h"))
        self.assertEqual(45, r("rate limit: please retry in 45s"))
        self.assertEqual(0, r("quota exceeded, no hint"))

    def test_the_model_is_injected_replaced_or_placed(self):
        w = self.a.with_model
        self.assertEqual(["g", "--x", "m1", "-p", "T"], w(["g", "--x", "{model}", "-p", "T"], "m1"))
        self.assertEqual(["g", "-m", "m1", "-p", "T"], w(["g", "-p", "T"], "m1"))
        self.assertEqual(["g", "-m", "m1", "-p", "T"], w(["g", "-m", "old", "-p", "T"], "m1"), "an existing -m is replaced, not doubled")
        self.assertEqual(["g", "-m", "m1", "-p"], w(["g", "--model=old", "-p"], "m1"))
        self.assertEqual(["g", "-p"], w(["g", "-p"], None), "no chain: the command is exactly as configured")

    def test_a_missing_model_is_recognised(self):
        self.assertTrue(self.a.model_missing("ModelNotFoundError: models/x is not found [404]"))
        self.assertFalse(self.a.model_missing("agent: done"))


class ModelFallback(unittest.TestCase):
    """The user's plan has several models and the strongest run out of quota first: the next one must take over by itself."""

    def run_esc(self, proj, **env):
        return flow(proj, "run", "S01", "--role", "escalation", env=env)

    def proj(self, **e):
        return make_project(flow_cfg={"escalation": esc(**e), "autopilot": ap(("escalation",))})

    def test_an_exhausted_model_hands_over_to_the_next_one(self):
        proj = self.proj()
        r = self.run_esc(proj, FAKE_EXHAUSTED_MODELS="m-strong")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["m-strong", "m-mid"], [c["model"] for c in calls(proj)])
        self.assertIn("falling back to m-mid", r.stdout)
        self.assertIn("[m-mid]", r.stdout)
        held = json.loads((proj / "tmp" / "flow" / "agent-models.json").read_text(encoding="utf-8"))
        self.assertEqual(["m-strong"], list(held))
        self.assertGreater(held["m-strong"]["until"] - time.time(), 13 * 3600, "held until the reset the CLI announced (13h 2m)")

    def test_the_next_session_skips_the_dead_model_at_once(self):
        proj = self.proj()
        self.run_esc(proj, FAKE_EXHAUSTED_MODELS="m-strong")
        (proj / "tmp" / "flow" / "agent-calls.jsonl").unlink()
        sh(["git", "checkout", "-q", "--", "."], proj)
        sh(["git", "clean", "-fdq"], proj)
        r = self.run_esc(proj, FAKE_EXHAUSTED_MODELS="m-strong")
        self.assertEqual(["m-mid"], [c["model"] for c in calls(proj)], "no call is wasted on the model that is on hold")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

    def test_the_strong_model_is_used_again_when_its_hold_has_expired(self):
        proj = self.proj()
        self.run_esc(proj, FAKE_EXHAUSTED_MODELS="m-strong")
        hp = proj / "tmp" / "flow" / "agent-models.json"
        held = json.loads(hp.read_text(encoding="utf-8"))
        held["m-strong"]["until"] = time.time() - 5
        hp.write_text(json.dumps(held), encoding="utf-8")
        (proj / "tmp" / "flow" / "agent-calls.jsonl").unlink()
        sh(["git", "checkout", "-q", "--", "."], proj)
        sh(["git", "clean", "-fdq"], proj)
        r = self.run_esc(proj)  # the quota is back
        self.assertEqual(["m-strong"], [c["model"] for c in calls(proj)])
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

    def test_a_persistent_503_also_moves_on_to_the_next_model(self):
        proj = self.proj(quota_retries=3)
        r = self.run_esc(proj, FAKE_TRANSIENT_MODELS="m-strong,m-mid")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["m-strong", "m-strong", "m-mid", "m-mid", "m-weak"], [c["model"] for c in calls(proj)],
                         "with a weaker model still waiting one retry is enough: a different model beats a long pause; the LAST model gets all its retries")

    def test_a_model_the_plan_does_not_have_is_skipped_not_fatal(self):
        proj = self.proj()
        r = self.run_esc(proj, FAKE_MISSING_MODELS="m-strong")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["m-strong", "m-mid"], [c["model"] for c in calls(proj)])
        held = json.loads((proj / "tmp" / "flow" / "agent-models.json").read_text(encoding="utf-8"))
        self.assertGreater(held["m-strong"]["until"] - time.time(), 3600, "a name the plan does not know will not become valid in a minute")
        self.assertIn("model not available", held["m-strong"]["why"])

    def test_when_every_model_is_out_the_run_ends_as_llm_down_and_names_them(self):
        proj = self.proj()
        r = self.run_esc(proj, FAKE_EXHAUSTED_MODELS="m-strong,m-mid,m-weak")
        self.assertEqual(4, r.returncode, r.stdout + r.stderr)
        self.assertIn("RUNNER: LLM_DOWN", r.stdout)
        self.assertEqual(3, len(calls(proj)))
        for m in MODELS[:2]:
            self.assertIn(m, r.stdout)
        self.assertIn("every model", r.stdout)
        r2 = self.run_esc(proj, FAKE_EXHAUSTED_MODELS="m-strong,m-mid,m-weak")
        self.assertEqual(3, len(calls(proj)), "all on hold: not a single further call is wasted")
        self.assertEqual(4, r2.returncode)

    def test_without_a_chain_the_command_runs_exactly_as_configured(self):
        proj = self.proj(models=[], cmd=[sys.executable, str(FAKE_AGENT), "{prompt}"])
        r = self.run_esc(proj)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual([""], [c["model"] for c in calls(proj)])


class AdvisorStatus(unittest.TestCase):
    def cfg(self, **flow_cfg):
        from flowlib.config import Cfg
        return Cfg(make_project(flow_cfg=flow_cfg))

    def test_every_way_of_being_ineffective_is_named(self):
        from flowlib import advisor
        c = self.cfg(advisor={"mode": "off"}, escalation=esc())
        eff, why = advisor.status(c)
        self.assertFalse(eff)
        self.assertIn("advisor.mode = off", why)
        c = self.cfg()
        eff, why = advisor.status(c)
        self.assertFalse(eff)
        self.assertIn("no agent CLI configured", why)
        c = self.cfg(escalation={"backend": "agent_cli", "cmd": ["no-such-agent-cli-xyz", "-p", "{prompt}"]})
        eff, why = advisor.status(c)
        self.assertFalse(eff)
        self.assertIn("'no-such-agent-cli-xyz' is not in PATH", why)
        c = self.cfg(escalation=esc())
        eff, why = advisor.status(c)
        self.assertTrue(eff)
        self.assertIn("m-strong > m-mid > m-weak", why)
        self.assertIn("sent to the CLI's cloud provider", why, "the data flow is stated, not hidden")

    def test_doctor_reports_it(self):
        proj = adv_project()
        out = flow(proj, "doctor").stdout
        self.assertIn("advisor: ", out)
        self.assertIn("OK advisor", out)
        self.assertIn("agent models: m-strong > m-mid > m-weak", out)
        proj = make_project()
        out = flow(proj, "doctor").stdout
        self.assertIn("WARN advisor: no agent CLI configured", out)
        proj = make_project(flow_cfg={"advisor": {"required": True}})
        self.assertIn("FAIL advisor", flow(proj, "doctor").stdout)

    def test_doctor_warns_when_the_plan_lists_an_escalation_that_would_run_locally(self):
        proj = make_project(flow_cfg={"autopilot": ap(("worker", "escalation")), "escalation": {"enabled": False}})
        self.assertIn("WARN escalation: attempt_plan lists 'escalation' but escalation.enabled is false", flow(proj, "doctor").stdout)

    def test_start_says_whether_a_blocker_will_meet_a_second_opinion(self):
        proj = make_project()
        out = flow(proj, "start", "--once").stdout
        self.assertIn("ADVISOR: OFF - no agent CLI configured", out)
        flow(proj, "wait", "--timeout", "60")
        proj = adv_project()
        self.assertIn("ADVISOR: ON - ", flow(proj, "start", "--once").stdout)
        flow(proj, "wait", "--timeout", "60")

    def test_a_required_advisor_that_is_not_effective_refuses_to_start(self):
        proj = make_project(flow_cfg={"advisor": {"required": True}, "autopilot": ap()})
        r = flow(proj, "start")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("START: FAIL", r.stdout)
        self.assertIn("advisor.required", r.stdout)
        r = flow(proj, "autopilot")  # also when the autopilot is started directly
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("advisor.required is set but the advisor is not effective", stop_text(proj))


class BlockerLadder(unittest.TestCase):
    """The core promise: a step the coder cannot finish alone meets the advisor, and its advice is what finishes it."""

    def test_the_advice_unblocks_the_step_and_is_applied_by_the_coder(self):
        proj = adv_project()
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["advisor"], [c["kind"] for c in calls(proj)], "one consultation, no editing escalation needed")
        self.assertEqual("m-strong", calls(proj)[0]["model"])
        rec = records(proj)
        self.assertEqual(1, len(rec))
        self.assertEqual(("HINT", True, "attempts"), (rec[0]["class"], rec[0]["ok"], rec[0]["kind"]))
        seen = [(proj / "tmp" / "flow" / f"S01-advice-seen-{n}.txt").read_text(encoding="utf-8") for n in (1, 2, 3)]
        self.assertNotIn("SUPERVISOR ADVICE", seen[0] + seen[1])
        self.assertIn("SUPERVISOR ADVICE (round 1/3", seen[2])
        self.assertIn("ADVICE-FIX-MARKER", seen[2])
        self.assertIn("ATTEMPT 2 FAILED", seen[2], "the notes of the failed attempts stay in the hint, after the advice")
        self.assertLess(seen[2].index("SUPERVISOR ADVICE"), seen[2].index("ATTEMPT 2 FAILED"))
        self.assertNotIn("ADVICE", (proj / "AGENT" / "HINTS.md").read_text(encoding="utf-8"),
                         "the advice goes to the step's hint, never to the standing HINTS.md that every step reads")
        names = [e["event"] for e in events(proj)]
        self.assertIn("advice_request", names)
        self.assertIn("advice", names)
        self.assertIn("blocker_resolved", names)
        self.assertIn("step_done", names)
        self.assertTrue(clean(proj))

    def test_the_pack_holds_what_the_advisor_needs_and_nothing_else(self):
        proj = adv_project()
        flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint"})
        pack = (proj / "tmp" / "flow" / "S01-blocker.md").read_text(encoding="utf-8")
        self.assertTrue(pack.startswith("# Blocker pack: step S01 (advice round 1 of 3)"))
        for need in ("ADVICE-BEGIN", "## Step (verbatim", 'tokenize("12 * 3")', "test command:", "tmp/flow/S01-attempt2-work/files/", "failed"):
            self.assertIn(need, pack)
        self.assertLess(len(pack), 12000)
        self.assertNotIn("FLOW_SUPERVISOR_API_KEY", pack)

    def test_the_second_round_sees_what_the_first_advice_led_to(self):
        proj = adv_project(advisor={"rounds": 2})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint", "FAKE_NEEDS": "never"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["advisor", "advisor"], [c["kind"] for c in calls(proj)])
        pack = (proj / "tmp" / "flow" / "S01-blocker.md").read_text(encoding="utf-8")
        self.assertIn("advice round 2 of 2", pack)
        self.assertIn("Earlier advice for this step and what came of it", pack)
        self.assertIn("advice #1 [HINT]", pack)
        self.assertIn("afterwards failed", pack)

    def test_when_the_rounds_are_spent_the_run_stops_with_the_dossier(self):
        proj = adv_project(advisor={"rounds": 2})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint", "FAKE_NEEDS": "never"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        stop = stop_text(proj)
        self.assertIn("4 failed attempts", stop)
        self.assertIn("## Advisor", stop)
        self.assertIn("round 1/2", stop)
        self.assertIn("round 2/2", stop)
        self.assertIn("ADVICE-FIX-MARKER", stop)
        self.assertTrue(clean(proj))
        st = json.loads((proj / "tmp" / "flow" / "run-state.json").read_text(encoding="utf-8"))
        self.assertEqual("stopped", st["state"])
        self.assertEqual("S01", st["blocker"]["step"], "the open blocker is in the run state for `flow wait` / `flow status`")

    def test_the_editing_escalation_stays_the_last_rung(self):
        proj = adv_project(plan=("worker", "escalation"), advisor={"rounds": 1})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint", "FAKE_NEEDS": "never", "FAKE_AGENT": "pass"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["advisor", "edit"], [c["kind"] for c in calls(proj)])
        roles = [e["role"] for e in events(proj) if e["event"] == "attempt_start"]
        self.assertEqual(["worker", "worker", "escalation"], roles)

    def test_a_plan_that_goes_straight_to_the_escalation_is_run_as_written(self):
        proj = adv_project(plan=("escalation",), runner=FAKE_RUNNER)
        r = flow(proj, "autopilot", env={"FAKE_MODE": "fail"})  # the fake runner stands in for `flow run`, whatever the role
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual(["escalation"], [e["role"] for e in events(proj) if e["event"] == "attempt_start"], "no advice rounds, no local attempt in front of it")
        self.assertIn("1 failed attempts", stop_text(proj))
        self.assertEqual([], calls(proj), "no advisor call: there was nothing to advise before the escalation")

    def test_an_unusable_answer_does_not_kill_the_run(self):
        proj = adv_project(advisor={"rounds": 2})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "garbage"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("the advisor gave no usable advice", r.stdout)
        self.assertEqual(4, len([e for e in events(proj) if e["event"] == "attempt_start"]), "the ladder went on with the local notes")
        self.assertIn("NO ADVICE", stop_text(proj))

    def test_the_echoed_template_counts_as_no_advice(self):
        proj = adv_project(advisor={"rounds": 1})
        flow(proj, "autopilot", env={"FAKE_ADVISOR": "template"})
        self.assertFalse(records(proj)[0]["ok"])

    def test_the_advisor_cannot_edit_the_tree(self):
        proj = adv_project()
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "edit"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertFalse((proj / "src" / "evil.py").exists())
        self.assertIn("the advisor changed files although it is read-only; reverted", r.stdout)
        self.assertTrue((proj / "tmp" / "flow" / "S01-advisor-wrote-1" / "files" / "src" / "evil.py").is_file(), "what it wrote is kept for inspection")
        self.assertTrue(records(proj)[0].get("tree_touched"))
        self.assertTrue(clean(proj))

    def test_retry_from_previous_leaves_the_coders_files_alone_during_the_consultation(self):
        proj = adv_project(autopilot={"retry_from": "previous"})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "edit"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertFalse((proj / "src" / "evil.py").exists())
        self.assertIn("THE FILES OF YOUR PREVIOUS ATTEMPT ARE STILL IN THE TREE", (proj / "tmp" / "flow" / "S01-advice-seen-3.txt").read_text(encoding="utf-8"))

    def test_the_advisor_off_means_the_old_behaviour_and_the_report_says_so(self):
        proj = adv_project(advisor={"mode": "off"})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual([], calls(proj))
        stop = stop_text(proj)
        self.assertIn("2 failed attempts", stop)
        self.assertIn("NOT consulted", stop)
        self.assertIn("advisor.mode = off", stop)

    def test_a_missing_cli_is_announced_not_swallowed(self):
        proj = adv_project(escalation={"cmd": ["no-such-agent-cli-xyz", "-p", "{prompt}"]}, plan=("worker", "escalation"))
        r = flow(proj, "autopilot")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("ADVISOR: OFF - the agent CLI 'no-such-agent-cli-xyz' is not in PATH", r.stdout)
        self.assertIn("WARN: attempt_plan lists 'escalation' but the agent CLI 'no-such-agent-cli-xyz' is not in PATH", r.stdout)
        self.assertIn("is planned as 'escalation' but the agent CLI", r.stdout)
        self.assertIn("NOT consulted", stop_text(proj))

    def test_a_disabled_escalation_in_the_plan_is_announced(self):
        proj = make_project(flow_cfg={"autopilot": ap(("worker", "escalation")), "escalation": {"enabled": False}})
        r = flow(proj, "autopilot")
        self.assertIn("WARN: attempt 2 is planned as 'escalation' but escalation.enabled is false: it runs with the local worker instead", r.stdout)
        self.assertIn("downgraded", " ".join(e["event"] for e in events(proj)))

    def test_without_a_step_the_stop_report_still_says_why_nobody_was_asked(self):
        proj = adv_project()
        (proj / "tmp").mkdir(exist_ok=True)
        (proj / "dirty.txt").write_text("x", encoding="utf-8")  # a dirty tree is a stop no model can change
        r = flow(proj, "autopilot")
        self.assertEqual(1, r.returncode)
        self.assertIn("NOT consulted for this stop: this stop is not a blocker of the code or the tests", stop_text(proj))
        self.assertEqual([], calls(proj))


class DefectsStopWithADiagnosis(unittest.TestCase):
    def test_a_spec_defect_stops_the_run_with_the_proposed_amendment(self):
        proj = adv_project(runner=FAKE_RUNNER)
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "spec", "FAKE_MODE": "fail"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        stop = stop_text(proj)
        self.assertIn("SPEC_DEFECT (diagnosed by the advisor)", stop)
        self.assertIn("PROPOSED AMENDMENT", stop)
        self.assertIn("assertEqual(3, len(tokenize('a+b')))", stop)
        self.assertIn("flow.py amend --spec S01", stop)
        self.assertEqual(1, len(calls(proj)), "no further attempts are burnt on an impossible test")
        self.assertTrue(clean(proj))

    def test_flow_wait_shows_what_the_advisor_said(self):
        proj = adv_project(runner=FAKE_RUNNER)
        flow(proj, "autopilot", env={"FAKE_ADVISOR": "spec", "FAKE_MODE": "fail"})
        out = flow(proj, "wait", "--timeout", "30").stdout
        self.assertIn("WAIT: STOPPED", out)
        self.assertIn("ADVISOR: SPEC_DEFECT (m-strong): tests/test_tok.py:7 expects 5 tokens", out)
        proj = adv_project(advisor={"mode": "off"})
        flow(proj, "autopilot")
        self.assertIn("ADVISOR: not consulted for this stop", flow(proj, "wait", "--timeout", "30").stdout)

    def test_an_environment_problem_stops_the_run_with_the_diagnosis(self):
        proj = adv_project(runner=FAKE_RUNNER)
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "env", "FAKE_MODE": "fail"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("ENV (diagnosed by the advisor)", stop_text(proj))
        self.assertIn("environment problem", stop_text(proj))

    def test_spec_suspect_goes_to_the_advisor_instead_of_an_instant_stop(self):
        proj = adv_project(runner=FAKE_RUNNER, autopilot={"spec_suspect_attempts": 2})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "spec", "FAKE_MODE": "suspect"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual("spec-suspect", records(proj)[0]["kind"])
        stop = stop_text(proj)
        self.assertIn("SPEC_DEFECT (diagnosed by the advisor)", stop)
        self.assertNotIn("Reason: SPEC SUSPECT", stop, "the advisor, not the bare heuristic, ended it")

    def test_if_the_advisor_says_the_test_is_right_the_coder_goes_on(self):
        proj = adv_project(runner=FAKE_RUNNER, autopilot={"spec_suspect_attempts": 2}, advisor={"rounds": 2})
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint", "FAKE_MODE": "suspect"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertNotIn("SPEC SUSPECT", stop_text(proj).split("## Advisor")[0].split("- Reason:")[1].split("\n")[0])
        self.assertGreater(len([e for e in events(proj) if e["event"] == "attempt_start"]), 2, "the suspicion was cleared: more attempts followed")

    def test_spec_suspect_without_an_advisor_still_stops_as_before(self):
        proj = adv_project(runner=FAKE_RUNNER, autopilot={"spec_suspect_attempts": 2}, advisor={"mode": "off"})
        r = flow(proj, "autopilot", env={"FAKE_MODE": "suspect"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("SPEC SUSPECT", stop_text(proj))
        self.assertIn("NOT consulted", stop_text(proj))


class PreflightBlockers(unittest.TestCase):
    """Before any attempt: the planner's tests are vacuous / the clean tree is red. No coder can fix that, but it must not be a bare stop."""

    def vacuous(self, **kw):
        proj = adv_project(spec=True, project_plan=SPEC_PLAN, autopilot={"red_check": True}, **kw)
        (proj / "src" / "tok.py").write_text(TOK, encoding="utf-8")  # the implementation is already there: the spec tests pass before the step
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "impl"], proj)
        return proj

    def test_a_failing_red_check_is_diagnosed_by_the_advisor(self):
        proj = self.vacuous()
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "spec"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual([], [e for e in events(proj) if e["event"] == "attempt_start"], "it never reached a worker attempt")
        rec = records(proj)
        self.assertEqual(("preflight:red-check", "SPEC_DEFECT"), (rec[0]["kind"], rec[0]["class"]))
        stop = stop_text(proj)
        self.assertIn("already PASS before implementation", stop)
        self.assertIn("## Advisor", stop)
        self.assertIn("PROPOSED AMENDMENT", stop)

    def test_the_same_blocker_after_a_restart_does_not_cost_another_call(self):
        proj = self.vacuous()
        flow(proj, "autopilot", env={"FAKE_ADVISOR": "spec"})
        n = len(calls(proj))
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "spec"})
        self.assertEqual(1, r.returncode)
        self.assertEqual(n, len(calls(proj)))
        self.assertIn("the same blocker as before", r.stdout)
        self.assertIn("PROPOSED AMENDMENT", stop_text(proj), "the stop report carries the advice again")

    def test_a_red_baseline_is_diagnosed_too(self):
        proj = adv_project()
        (proj / "tests" / "test_base.py").write_text("import unittest\n\n\nclass T(unittest.TestCase):\n    def test_base(self):\n        self.assertEqual(1, 2)\n", encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "break the baseline"], proj)
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "env"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertEqual("preflight:baseline", records(proj)[0]["kind"])
        self.assertIn("ENV", stop_text(proj))
        self.assertIn("baseline check does not PASS", stop_text(proj))

    def test_advisor_preflight_off_says_so_in_the_report(self):
        proj = self.vacuous(advisor={"preflight": False})
        flow(proj, "autopilot", env={"FAKE_ADVISOR": "spec"})
        self.assertEqual([], calls(proj))
        self.assertIn("advisor.preflight is false", stop_text(proj))


class AdvisorUnavailable(unittest.TestCase):
    def test_every_model_out_of_quota_is_a_resumable_stop_with_a_clear_reason(self):
        proj = adv_project()
        r = flow(proj, "autopilot", env={"FAKE_EXHAUSTED_MODELS": ",".join(MODELS)})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        stop = stop_text(proj)
        self.assertIn("advisor unavailable", stop)
        self.assertIn("quota exhausted on every model", stop)
        self.assertIn("flow start", stop)
        self.assertTrue(clean(proj))

    def test_the_weaker_model_answers_when_the_strong_one_is_out(self):
        proj = adv_project()
        r = flow(proj, "autopilot", env={"FAKE_EXHAUSTED_MODELS": "m-strong", "FAKE_ADVISOR": "hint"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual("m-mid", records(proj)[0]["model"])
        self.assertIn("m-strong: quota exhausted", records(proj)[0]["models_note"])
        self.assertIn("falling back to m-mid", r.stdout)


class FlowAdvise(unittest.TestCase):
    def blocked(self):
        proj = adv_project(advisor={"mode": "off"})
        r = flow(proj, "autopilot")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        return proj

    def switch_on(self, proj):
        cfgp = proj / "AGENT" / "flow.json"
        cfg = json.loads(cfgp.read_text(encoding="utf-8"))
        cfg["advisor"] = {"rounds": 3}
        cfgp.write_text(json.dumps(cfg), encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "advisor on"], proj)

    def test_advise_on_a_stopped_step_gives_a_hint_that_leads_the_next_start(self):
        proj = self.blocked()
        self.switch_on(proj)
        r = flow(proj, "advise", "S01", "--note", "it fails on the very first test", env={"FAKE_ADVISOR": "hint"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("ADVISE: HINT S01", r.stdout)
        self.assertIn("ADVICE-FIX-MARKER", r.stdout)
        pack = (proj / "tmp" / "flow" / "S01-blocker.md").read_text(encoding="utf-8")
        self.assertIn("it fails on the very first test", pack, "the human's observation is evidence")
        self.assertIn("a human asked for advice", pack)
        r = flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint"})
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("the first attempt of S01 starts with the advice", r.stdout)
        # the blocked run used attempts 1 and 2: the first attempt of the new run is attempt 3 (numbering continues, the old evidence stays)
        self.assertIn("SUPERVISOR ADVICE", (proj / "tmp" / "flow" / "S01-advice-seen-3.txt").read_text(encoding="utf-8"))
        self.assertEqual(["advisor"], [c["kind"] for c in calls(proj)], "the pending advice was enough: no further consultation")

    def test_the_advice_is_not_reused_for_a_step_that_was_changed(self):
        proj = self.blocked()
        self.switch_on(proj)
        flow(proj, "advise", "S01", env={"FAKE_ADVISOR": "hint"})
        p = proj / "AGENT" / "STEPS.md"
        p.write_text(p.read_text(encoding="utf-8").replace("Goal: tokenize arithmetic strings.", "Goal: split arithmetic strings into tokens."), encoding="utf-8")
        sh(["git", "add", "-A"], proj)
        sh(["git", "commit", "-q", "-m", "reword"], proj)
        self.assertEqual(0, flow(proj, "plan-approve").returncode)
        flow(proj, "autopilot", env={"FAKE_ADVISOR": "hint"})
        self.assertNotIn("SUPERVISOR ADVICE", (proj / "tmp" / "flow" / "S01-advice-seen-1.txt").read_text(encoding="utf-8"))

    def test_advise_reports_a_spec_defect_with_the_next_command(self):
        proj = self.blocked()
        self.switch_on(proj)
        r = flow(proj, "advise", "S01", env={"FAKE_ADVISOR": "spec"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("ADVISE: SPEC_DEFECT S01", r.stdout)
        self.assertIn("flow amend --spec S01", r.stdout)

    def test_advise_without_an_advisor_says_so(self):
        proj = self.blocked()
        r = flow(proj, "advise", "S01")
        self.assertEqual(2, r.returncode)
        self.assertIn("ADVISE: UNAVAILABLE", r.stdout)

    def test_advise_reports_a_provider_limit(self):
        proj = self.blocked()
        self.switch_on(proj)
        r = flow(proj, "advise", "S01", env={"FAKE_EXHAUSTED_MODELS": ",".join(MODELS)})
        self.assertEqual(3, r.returncode, r.stdout + r.stderr)
        self.assertIn("ADVISE: NO ADVICE", r.stdout)
        self.assertTrue(clean(proj))


if __name__ == "__main__":
    unittest.main()
