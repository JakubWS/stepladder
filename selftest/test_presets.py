"""Presets (tools/presets/*.json): the one switch between the remote-supervisor setup, the one-card setup (local supervisor, swapped on the card) and the
strata setup (ONE model on a local OpenAI-compatible engine serves coder and supervisor; the two layers and the cloud escalation stay).

What must hold: the default install is the original setup; the presets cover the same keys, so a switch in either direction is lossless; project keys
survive a switch; `flow preset` previews before it writes and refuses while the autopilot runs; doctor and the handoff name the active setup.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "tools"))

from helpers import flow, make_project, sh  # noqa: E402
from flowlib import presets  # noqa: E402

TEMPLATE = HERE.parent
BASE = json.loads((TEMPLATE / "agent" / "flow.json").read_text(encoding="utf-8"))
PRESET_OWNED = {"supervisor", "gpu", "escalation", "reviewer", "autopilot", "advisor"}
ALL = ("remote", "one-card", "strata")
STRATA_WORKER = {"worker.backend", "worker.base_url", "worker.model", "worker.max_tokens"}  # the one project key a preset may own: the coder lives on the same engine (and gets its output limit)


def install(*extra):
    proj = Path(tempfile.mkdtemp(prefix="flowproj_"))
    r = sh([sys.executable, str(TEMPLATE / "install.py"), str(proj), "--stack", "python-unittest", "--project", "T", *extra], TEMPLATE)
    return proj, r


def read_cfg(proj):
    return json.loads((proj / "AGENT" / "flow.json").read_text(encoding="utf-8"))


class PresetFiles(unittest.TestCase):
    def test_both_presets_exist_and_are_complete(self):
        found = presets.available()
        self.assertEqual(set(ALL), set(found))
        for name, p in found.items():
            for key in ("title", "summary", "needs", "detect", "set"):
                self.assertTrue(p.get(key), f"{name}: '{key}' is missing or empty")
            self.assertEqual(name, p["name"])

    def test_the_presets_cover_exactly_the_same_keys(self):
        """A key set by one preset only would survive a switch to the other one (the project would be half in each setup)."""
        keys = {n: set(presets._leaves(presets.get(n)["set"])) for n in ALL}
        for n in ALL:
            self.assertEqual(keys["remote"], {k for k in keys[n] if not k.startswith("worker.")}, f"{n} differs from remote in the supervisor setup keys")
        self.assertEqual(set(), {k for n in ("remote", "one-card") for k in keys[n] if k.startswith("worker.")}, "only strata owns worker keys")
        self.assertEqual(STRATA_WORKER, {k for k in keys["strata"] if k.startswith("worker.")})

    def test_the_presets_touch_only_the_supervisor_setup(self):
        for name in ALL:
            owned = presets.get(name)["set"]
            self.assertEqual(PRESET_OWNED | ({"worker"} if name == "strata" else set()), set(owned), name)
            self.assertLessEqual(set(owned["autopilot"]), {"attempt_plan", "auto_split", "spec_suspect_attempts", "llm_triage", "push", "push_remote"},
                                 "autopilot.runner_cmd / on_stop_cmd / review / red_check / require_plan_approval belong to the project")

    def test_the_shipped_flow_json_is_the_remote_preset(self):
        """The default must stay the original setup: applying 'remote' to the shipped file changes nothing."""
        self.assertEqual([], presets.changes(BASE, presets.apply_set(BASE, presets.get("remote")["set"])))

    def test_switching_in_any_order_gives_the_same_result_as_applying_the_target_directly(self):
        sets = {n: presets.get(n)["set"] for n in ALL}
        for a in sets:
            for b in sets:
                start = presets.apply_set(BASE, sets[a])
                if a != b:
                    start = presets.leave(start, a)  # what `flow preset` does when it sees the project matching `a`
                self.assertEqual(presets.apply_set(BASE, sets[b]), presets.apply_set(start, sets[b]), f"{a} then {b}")

    def test_null_deletes_and_dicts_merge_without_touching_other_keys(self):
        out = presets.apply_set({"a": {"x": 1, "y": 2}, "keep": 7, "b": {"only": 1}}, {"a": {"x": None, "z": 3}, "b": {"only": None}})
        self.assertEqual({"a": {"y": 2, "z": 3}, "keep": 7}, out, "an emptied dict is removed, not left as {}")

    def test_the_one_card_preset_is_a_safe_local_supervisor_setup(self):
        cfg = presets.apply_set(BASE, presets.get("one-card")["set"])
        self.assertEqual("ollama", cfg["supervisor"]["backend"])
        self.assertNotEqual(cfg["worker"]["model"], cfg["supervisor"]["model"], "the reviewer must not be the coder's own weights")
        self.assertEqual(cfg["worker"]["base_url"], cfg["supervisor"]["base_url"])
        self.assertEqual("on", cfg["gpu"]["swap"])
        self.assertEqual(["worker", "worker", "worker", "escalation"], cfg["autopilot"]["attempt_plan"])
        self.assertEqual("agent_cli", cfg["escalation"]["backend"])
        self.assertEqual("never", cfg["autopilot"]["push"], "publishing is opt-in")
        self.assertEqual("", cfg["supervisor"].get("api_key_env"), "a local model needs no key: EMPTY, not deleted (a deleted key brings the built-in FLOW_SUPERVISOR_API_KEY back)")
        self.assertNotIn("yolo", " ".join(cfg["escalation"]["cmd"]).lower(), "the default must not let the cloud agent run commands")
        self.assertEqual(4, cfg["autopilot"]["spec_suspect_attempts"], "the cloud agent gets its attempt before SPEC SUSPECT halts the step")


class Install(unittest.TestCase):
    def test_default_install_is_the_original_remote_setup(self):
        proj, r = install()
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        cfg = read_cfg(proj)
        self.assertEqual("openai", cfg["supervisor"]["backend"])
        self.assertEqual("qwen4-max", cfg["supervisor"]["model"])
        self.assertNotIn("gpu", cfg)
        self.assertFalse(cfg["escalation"]["enabled"])
        self.assertEqual(["worker", "worker", "escalation"], cfg["autopilot"]["attempt_plan"])
        self.assertIn("'remote' was used", r.stdout, "the default is announced, so a forgotten --preset is visible")
        self.assertEqual("T", cfg["project"])
        self.assertEqual("python-unittest", cfg["stack"])

    def test_explicit_remote_equals_the_default(self):
        a, _ = install()
        b, rb = install("--preset", "remote")
        self.assertEqual(0, rb.returncode, rb.stdout + rb.stderr)
        self.assertEqual(read_cfg(a), read_cfg(b))
        self.assertNotIn("was used", rb.stdout)

    def test_one_card_install_loads_and_doctor_reports_the_swap_setup(self):
        proj, r = install("--preset", "one-card")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual("gpt-oss:20b", read_cfg(proj)["supervisor"]["model"])
        self.assertIn("ollama pull gpt-oss:20b", r.stdout, "the machine preparation of the chosen setup is printed")
        out = flow(proj, "doctor").stdout
        self.assertIn("OK preset: one-card", out)
        self.assertIn("OK gpu swap: on: coder 'qwen3-coder-32k' <-> supervisor 'gpt-oss:20b' on http://127.0.0.1:11434", out)
        self.assertIn("escalation CLI", out)

    def test_an_unknown_preset_is_refused_and_nothing_is_installed(self):
        proj, r = install("--preset", "nope")
        self.assertNotEqual(0, r.returncode)
        self.assertIn("unknown preset 'nope'", r.stdout + r.stderr)
        self.assertIn("one-card", r.stdout + r.stderr, "the message lists what is available")
        self.assertFalse((proj / "AGENT").exists())

    def test_an_existing_flow_json_is_kept_unless_forced(self):
        proj, _ = install()
        before = (proj / "AGENT" / "flow.json").read_bytes()
        r = sh([sys.executable, str(TEMPLATE / "install.py"), str(proj), "--stack", "python-unittest", "--preset", "one-card"], TEMPLATE)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(before, (proj / "AGENT" / "flow.json").read_bytes(), "a re-install must not silently rewrite the project's config")
        self.assertIn("preset one-card --apply", r.stdout)
        r = sh([sys.executable, str(TEMPLATE / "install.py"), str(proj), "--stack", "python-unittest", "--preset", "one-card", "--force"], TEMPLATE)
        self.assertEqual("ollama", read_cfg(proj)["supervisor"]["backend"])


class SwitchCommand(unittest.TestCase):
    def setUp(self):
        self.proj, r = install()
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.path = self.proj / "AGENT" / "flow.json"

    def test_list_names_the_current_setup(self):
        out = flow(self.proj, "preset").stdout
        self.assertIn("PRESET: current=remote", out)
        self.assertIn("one-card", out)

    def test_a_preview_shows_the_changes_and_writes_nothing(self):
        before = self.path.read_bytes()
        r = flow(self.proj, "preset", "one-card")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn('supervisor.model: "qwen4-max" -> "gpt-oss:20b"', r.stdout)
        self.assertIn('gpu.swap: (default) -> "on"', r.stdout, "the remote setup has no gpu section: swapping is off by default")
        self.assertIn("NOT written", r.stdout)
        self.assertEqual(before, self.path.read_bytes())

    def test_apply_switches_there_and_back_exactly(self):
        original = read_cfg(self.proj)
        r = flow(self.proj, "preset", "one-card", "--apply")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("applied one-card", r.stdout)
        self.assertIn("needs:", r.stdout)
        self.assertEqual("one-card", presets.detect(__import__("flowlib.config", fromlist=["Cfg"]).Cfg(self.proj)))
        self.assertIn("OK preset: one-card", flow(self.proj, "doctor").stdout)
        r = flow(self.proj, "preset", "remote", "--apply")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(original, read_cfg(self.proj), "nothing of the one-card setup is left behind")
        self.assertIn("OK preset: remote", flow(self.proj, "doctor").stdout)

    def test_a_second_apply_has_nothing_to_do(self):
        flow(self.proj, "preset", "one-card", "--apply")
        r = flow(self.proj, "preset", "one-card", "--apply")
        self.assertEqual(0, r.returncode)
        self.assertIn("nothing to change", r.stdout)

    def test_project_keys_survive_a_switch(self):
        cfg = read_cfg(self.proj)
        cfg["worker"]["model"] = "my-coder"
        cfg["writable"] = ["lib/", "tmp/"]
        cfg["checkpoints"] = {"every": 3, "ids": ["S02"]}
        cfg["autopilot"].update({"runner_cmd": ["python", "x.py"], "on_stop_cmd": ["notify-send", "stopped"], "review": True})
        self.path.write_text(json.dumps(cfg), encoding="utf-8")
        flow(self.proj, "preset", "one-card", "--apply")
        after = read_cfg(self.proj)
        for key in ("worker", "writable", "checkpoints", "project", "stack", "release", "verify"):
            self.assertEqual(cfg[key], after[key], key)
        for key in ("runner_cmd", "on_stop_cmd", "review", "require_plan_approval"):
            self.assertEqual(cfg["autopilot"].get(key), after["autopilot"].get(key), key)
        self.assertEqual("gpt-oss:20b", after["supervisor"]["model"])

    def test_apply_is_refused_while_the_autopilot_runs(self):
        lock = self.proj / "tmp" / "flow" / "autopilot.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        owner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)  # flow.py autopilot"])  # alive and flow-like
        self.addCleanup(owner.wait)
        self.addCleanup(owner.kill)
        lock.write_text(json.dumps({"pid": owner.pid, "started": "x"}), encoding="utf-8")
        time.sleep(0.3)
        before = self.path.read_bytes()
        r = flow(self.proj, "preset", "one-card", "--apply")
        self.assertEqual(2, r.returncode, r.stdout)
        self.assertIn("the autopilot is running", r.stdout)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(0, flow(self.proj, "preset", "one-card").returncode, "a preview is harmless")
        owner.kill()
        owner.wait()
        self.assertEqual(0, flow(self.proj, "preset", "one-card", "--apply").returncode, "a stale lock of a dead autopilot does not block")

    def test_an_unknown_preset_is_reported_not_crashed(self):
        before = self.path.read_bytes()
        for extra in ((), ("--apply",)):
            r = flow(self.proj, "preset", "nope", *extra)
            self.assertEqual(2, r.returncode)
            self.assertIn("PRESET: ERROR unknown preset 'nope'", r.stdout)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(before, self.path.read_bytes())

    def test_a_local_supervisor_without_swapping_is_reported_as_custom(self):
        """The CPU-supervisor variant (supervisor.num_gpu 0, swap off) is deliberate, not a broken preset."""
        flow(self.proj, "preset", "one-card", "--apply")
        cfg = read_cfg(self.proj)
        cfg["gpu"]["swap"] = "off"
        cfg["supervisor"]["num_gpu"] = 0
        self.path.write_text(json.dumps(cfg), encoding="utf-8")
        self.assertIn("OK preset: custom", flow(self.proj, "doctor").stdout)
        self.assertIn("PRESET: current=custom", flow(self.proj, "preset").stdout)


class Handoff(unittest.TestCase):
    def test_the_handoff_names_the_setup_and_explains_the_local_supervisor(self):
        proj = make_project()
        for name, expect in (("remote", False), ("one-card", True), ("strata", True)):
            self.assertEqual(0, flow(proj, "preset", name, "--apply").returncode)
            r = flow(proj, "ready", "--handoff")
            self.assertEqual(0, r.returncode, r.stdout + r.stderr)
            text = (proj / "AGENT" / "START_SUPERVISOR.md").read_text(encoding="utf-8")
            self.assertIn(f"Supervisor setup: {name}", text)
            self.assertEqual(expect, "runs inside the autopilot" in text, name)


class StrataSetup(unittest.TestCase):
    """The user's own setup (Dec 2026): Ollama is off, a local OpenAI-compatible engine (Strata) keeps ONE model resident and serves the coder AND the supervisor.
    The two-layer approach (coder -> supervisor review/triage/hints -> Claude advisor and escalation) must survive: one set of weights is not one role."""

    def cfg(self):
        return presets.apply_set(BASE, presets.get("strata")["set"])

    def test_one_engine_one_model_but_two_separate_roles(self):
        cfg = self.cfg()
        w, sv = cfg["worker"], cfg["supervisor"]
        self.assertEqual("openai", w["backend"])
        self.assertEqual(("openai", w["base_url"], w["model"]), (sv["backend"], sv["base_url"], sv["model"]), "the same engine and the same model")
        self.assertEqual("http://127.0.0.1:8080/v1", w["base_url"])
        self.assertEqual("qwen4-35b-a3b-compact", w["model"])
        self.assertEqual("off", cfg["gpu"]["swap"], "nothing to swap: the same model serves both roles")
        self.assertEqual("", sv.get("api_key_env"), "a loopback engine needs no key: EMPTY, not deleted (a deleted key brings the built-in FLOW_SUPERVISOR_API_KEY back)")
        self.assertIsNot(cfg["worker"], cfg["supervisor"], "two blocks: the supervisor can be pointed at another model without touching the coder")

    def test_the_layers_above_the_coder_are_all_still_on(self):
        cfg = self.cfg()
        self.assertEqual("supervisor", cfg["reviewer"]["mode"], "the supervisor role reviews")
        self.assertTrue(cfg["reviewer"]["blocking"])
        self.assertEqual("always", cfg["reviewer"]["when"], "a local review costs no tokens: every step is reviewed")
        self.assertEqual("agent_cli", cfg["escalation"]["backend"])
        self.assertTrue(cfg["escalation"]["enabled"])
        self.assertEqual("claude", cfg["escalation"]["cmd"][0])
        self.assertEqual("stdin", cfg["escalation"]["prompt_via"])
        self.assertIn("plan", cfg["advisor"]["cmd"], "the advisor runs read-only")
        self.assertTrue(cfg["advisor"]["required"], "the autopilot refuses to run without its Claude advisor")
        self.assertEqual(3, cfg["advisor"]["rounds"])
        self.assertEqual("escalation", cfg["autopilot"]["attempt_plan"][-1], "the cloud agent gets the last attempt")
        self.assertEqual("never", cfg["autopilot"]["push"])

    def test_the_cloud_part_is_the_one_card_setup_key_for_key(self):
        card = presets.get("one-card")["set"]
        for section in ("escalation", "reviewer", "autopilot", "advisor"):
            self.assertEqual(card[section], presets.get("strata")["set"][section], section)

    def test_the_two_layers_do_not_need_the_card_swapper(self):
        proj, r = install("--preset", "strata")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib import gpu
        from flowlib.config import Cfg
        cfg = Cfg(proj)
        self.assertFalse(gpu.managed(cfg))
        self.assertEqual("strata", presets.detect(cfg))
        self.assertIn("strata", r.stdout)
        self.assertIn("strata launch --preset Qwen4-Compact-32K", r.stdout, "the preparation of the engine is printed")

    def test_detect_prefers_the_most_specific_preset(self):
        """A strata project also satisfies the two loose conditions of `remote` (swap off, supervisor not on ollama)."""
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib.config import Cfg
        proj, _ = install("--preset", "strata")
        self.assertEqual("strata", presets.detect(Cfg(proj)))
        proj, _ = install()
        self.assertEqual("remote", presets.detect(Cfg(proj)))
        proj, _ = install("--preset", "one-card")
        self.assertEqual("one-card", presets.detect(Cfg(proj)))

    def test_switching_to_strata_and_away_is_lossless_and_gives_the_coder_back(self):
        proj, _ = install()
        path = proj / "AGENT" / "flow.json"
        original = read_cfg(proj)
        r = flow(proj, "preset", "strata")
        self.assertIn('worker.base_url: "http://127.0.0.1:11434" -> "http://127.0.0.1:8080/v1"', r.stdout, "the preview names the coder's move too")
        self.assertEqual(original, read_cfg(proj), "a preview writes nothing")
        self.assertEqual(0, flow(proj, "preset", "strata", "--apply").returncode)
        self.assertIn("OK preset: strata", flow(proj, "doctor").stdout)
        r = flow(proj, "preset", "one-card")
        self.assertIn('worker.base_url: "http://127.0.0.1:8080/v1" -> "http://127.0.0.1:11434"', r.stdout, "leaving strata says that the coder goes back to Ollama")
        self.assertEqual(0, flow(proj, "preset", "remote", "--apply").returncode)
        self.assertEqual(original, read_cfg(proj), "nothing of the strata setup is left behind")
        flow(proj, "preset", "strata", "--apply")
        self.assertEqual(0, flow(proj, "preset", "one-card", "--apply").returncode)
        direct, _ = install("--preset", "one-card")
        self.assertEqual(read_cfg(direct), read_cfg(proj), "strata -> one-card equals installing one-card")

    def test_the_output_limits_are_explicit_and_generous(self):
        """Quality over budget, unattended runs: a limit that is too small cuts a long answer off and the turn is lost. Without worker.max_tokens the OpenAI
        body fell back to 4096 - less than the 6000 the same coder had on Ollama."""
        cfg = self.cfg()
        self.assertEqual(12288, cfg["worker"]["max_tokens"])
        self.assertEqual(16384, cfg["supervisor"]["max_tokens"])
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib.config import DEFAULTS
        self.assertGreater(cfg["worker"]["max_tokens"], DEFAULTS["worker"]["num_predict"], "more than the coder had on Ollama")
        self.assertNotIn("max_tokens", self.install_away(), "leaving strata takes the coder's limit away again, back to its own num_predict")

    def install_away(self):
        proj, _ = install("--preset", "strata")
        self.assertEqual(0, flow(proj, "preset", "remote", "--apply").returncode)
        return read_cfg(proj)["worker"]

    def test_no_key_is_empty_so_the_doctor_has_nothing_to_warn_about(self):
        """`null` deleted api_key_env and brought FLOW_SUPERVISOR_API_KEY back: every doctor run warned about a variable nobody needs."""
        for preset in ("strata", "one-card"):
            proj, _ = install("--preset", preset)
            out = flow(proj, "doctor").stdout
            self.assertNotIn("supervisor key", out, preset)
        proj, _ = install()
        cfg = read_cfg(proj)
        cfg["supervisor"]["base_url"] = "http://127.0.0.1:9/v1"  # the doctor checks the key of a CONFIGURED supervisor only
        (proj / "AGENT" / "flow.json").write_text(json.dumps(cfg), encoding="utf-8")
        out = flow(proj, "doctor", env={"FLOW_SUPERVISOR_API_KEY": ""}).stdout
        self.assertIn("supervisor key", out, "the remote setup DOES need its key: still warned about")

    def strata_at(self, worker_url, supervisor_url=None, worker_model=None, supervisor_model=None):
        proj, _ = install("--preset", "strata")
        cfg = read_cfg(proj)
        cfg["worker"]["base_url"] = worker_url
        cfg["supervisor"]["base_url"] = supervisor_url or worker_url
        if worker_model:
            cfg["worker"]["model"] = worker_model
        if supervisor_model:
            cfg["supervisor"]["model"] = supervisor_model
        (proj / "AGENT" / "flow.json").write_text(json.dumps(cfg), encoding="utf-8")
        return proj

    def test_the_engine_may_be_anywhere_it_is_still_strata(self):
        """Seen live: the engine reached through a tunnel on port 11434 was reported as `remote` because detect named 127.0.0.1:8080."""
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib.config import Cfg
        for url in ("http://127.0.0.1:11434/v1", "http://192.168.69.69:8080/v1", "https://engine.example.test/v1"):
            proj = self.strata_at(url)
            self.assertEqual("strata", presets.detect(Cfg(proj)), url)
            self.assertIn("OK preset: strata", flow(proj, "doctor").stdout, url)

    def test_two_different_models_or_two_different_engines_are_not_strata(self):
        """`same_as` is the whole point: openai + openai + swap off is ALSO a coder on a local engine with a REMOTE supervisor."""
        sys.path.insert(0, str(TEMPLATE / "tools"))
        from flowlib.config import Cfg
        self.assertEqual("remote", presets.detect(Cfg(self.strata_at("http://127.0.0.1:8080/v1", supervisor_model="qwen4-max"))), "another model")
        self.assertEqual("remote", presets.detect(Cfg(self.strata_at("http://127.0.0.1:8080/v1", supervisor_url="https://cloud.example.test/v1"))), "another engine")
        proj = self.strata_at("http://127.0.0.1:8080/v1")
        cfg = read_cfg(proj)
        cfg["supervisor"]["base_url"] = cfg["worker"]["base_url"] = ""
        (proj / "AGENT" / "flow.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.assertNotEqual("strata", presets.detect(Cfg(proj)), "two EMPTY addresses are not 'the same engine'")

    def test_leaving_strata_on_another_address_still_gives_the_coder_back(self):
        proj = self.strata_at("http://192.168.69.69:8080/v1")
        r = flow(proj, "preset", "remote")
        self.assertIn('worker.base_url: "http://192.168.69.69:8080/v1" -> "http://127.0.0.1:11434"', r.stdout)
        self.assertEqual(0, flow(proj, "preset", "remote", "--apply").returncode)
        w = read_cfg(proj)["worker"]
        self.assertEqual(("ollama", "http://127.0.0.1:11434", "qwen3-coder-32k"), (w["backend"], w["base_url"], w["model"]))
        self.assertNotIn("max_tokens", w)

    def test_other_project_keys_survive_strata(self):
        proj, _ = install()
        cfg = read_cfg(proj)
        cfg["worker"]["max_turns"] = 40
        cfg["writable"] = ["lib/", "tmp/"]
        (proj / "AGENT" / "flow.json").write_text(json.dumps(cfg), encoding="utf-8")
        flow(proj, "preset", "strata", "--apply")
        after = read_cfg(proj)
        self.assertEqual(40, after["worker"]["max_turns"])
        self.assertEqual(["lib/", "tmp/"], after["writable"])


class OpenAiCoder(unittest.TestCase):
    """A coder on an OpenAI-compatible engine must keep its budget: the worker block says `num_predict`, the OpenAI body wants `max_tokens`."""

    def setUp(self):
        sys.path.insert(0, str(HERE.parent / "tools"))
        os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"

    def ask(self, **rc):
        from flowlib import llm
        from mock_llm import MockLLM
        m = MockLLM(script=[{"content": "ok"}])
        self.addCleanup(m.close)
        llm.chat(dict({"backend": "openai", "base_url": m.url, "model": "mock", "request_timeout_sec": 20}, **rc), [{"role": "user", "content": "hi"}])
        return m.requests[-1][1]

    def test_num_predict_is_the_budget_when_max_tokens_is_not_set(self):
        self.assertEqual(6000, self.ask(num_predict=6000)["max_tokens"])

    def test_max_tokens_wins_and_there_is_a_default(self):
        self.assertEqual(8192, self.ask(max_tokens=8192, num_predict=6000)["max_tokens"])
        self.assertEqual(4096, self.ask()["max_tokens"])

    def test_one_engine_serves_both_roles_through_the_doctor_probe(self):
        """What the user ran live: `flow doctor --probe` with worker and supervisor on the same endpoint."""
        from mock_llm import MockLLM

        def handler(body, n, flavor):
            return {"calls": [("echo", {"text": "hello"})]} if body.get("tools") else {"content": "PONG"}

        m = MockLLM(handler=handler)
        self.addCleanup(m.close)
        proj, _ = install("--preset", "strata")
        path = proj / "AGENT" / "flow.json"
        cfg = read_cfg(proj)
        cfg["worker"]["base_url"] = cfg["supervisor"]["base_url"] = m.url
        path.write_text(json.dumps(cfg), encoding="utf-8")
        out = flow(proj, "doctor", "--probe").stdout
        self.assertIn("OK probe worker: tool call parsed: echo", out)
        self.assertIn("OK probe supervisor: PONG", out)
        self.assertNotIn("probe swap", out, "nothing is swapped")
        self.assertEqual(2, len([1 for fl, b in m.requests if fl == "openai" and b["model"] == "qwen4-35b-a3b-compact"]), "one engine, one model, two roles")


if __name__ == "__main__":
    unittest.main()
