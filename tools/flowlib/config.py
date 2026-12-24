"""Configuration: defaults + AGENT/flow.json + stack profile (tools/profiles/<stack>.json)."""
import copy
import json
import os
import platform
from pathlib import Path

from .util import norm_rel, read_text

HARD_PROTECTED = ["AGENT/", ".git/", "tmp/flow/"]

DEFAULTS = {
    "project": "Project",
    "stack": "auto",
    "chat_language": "pl",
    "limits": {
        "strict_cases": True,
        "max_file_lines": 200, "max_func_lines": 40, "max_files_per_step": 5, "big_file_lines": 400,
        "by_ext": {}, "min_tests_per_step": 3, "max_tests_per_step": 8,
        "max_step_chars": 6000, "max_step_read_tokens": 9000, "max_spec_chars": 14000, "max_base_prompt_chars": 14000,
    },
    "writable": ["src/", "tests/", "docs/", "tmp/"],
    "protected": [],
    "strict_files": True,
    "src_ext": [],
    "skip_dirs": [],
    "eol_rules": {"*.ps1": "crlf+bom", "*.bat": "crlf", "*.cmd": "crlf", "*.sln": "crlf"},
    "env": {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "DOTNET_CLI_UI_LANGUAGE": "en",
            "DOTNET_NOLOGO": "1", "NO_COLOR": "1", "CI": "1"},
    "check": {"test_cmd": None, "build_cmd": None, "build_release_cmd": None, "timeout_sec": 1800,
              "lock_wait_sec": 1800},
    "forbidden": [],
    "gates": {"flaky_retries": 1, "min_asserts_per_test": None, "secrets": {"values_from": []}, "risk_rx": []},
    "worker": {
        "backend": "ollama", "base_url": "http://127.0.0.1:11434", "model": "qwen3-coder-32k",
        "num_ctx": 32768, "temperature": 0.2, "top_p": 0.9, "top_k": 20, "repeat_penalty": 1.05,
        "num_predict": 6000, "keep_alive": "3h", "max_turns": 90, "step_minutes": 90,
        "max_verify_fails": 4, "hist_tokens": 23000, "request_timeout_sec": 1500, "llm_fail_limit": 3,
        "same_fail_limit": 4, "max_reads_without_write": 12, "shell": "default", "block": [], "sandbox": "none", "sandbox_image": "", "sandbox_args": [],
        "api_key_env": "",
    },
    # escalation: backend "" = the supervisor model runs the worker's tool loop (max_turns ...); backend "agent_cli" = an external agent CLI
    # (e.g. Gemini CLI) edits the working tree itself; `cmd` may contain {prompt} (short instruction) and {task_file}; see agentcli.py
    # (the agent_cli keys are NOT listed here on purpose: role_cfg() lets every key of this block override the supervisor block, and an empty
    # default `backend` would break the old escalation through the supervisor's API; agentcli.py supplies its own defaults)
    # `attempts` (read by the autopilot, default 1, max 10): how many editing-escalation attempts end a step's ladder; an advisor diagnosis
    # SPEC_DEFECT / ENV skips the local attempts left and goes straight to them (ENV: files outside the step allowed, tests never)
    "escalation": {"enabled": False, "max_turns": 60, "step_minutes": 60, "hist_tokens": 60000},
    # blocker advisor (advisor.py): at a blocker a STRONGER model (the agent CLI of the escalation: Gemini) writes advice for the local coder, up to
    # `rounds` times, each followed by `worker_attempts` attempts; mode "auto" = on when an agent CLI is configured and in PATH, "off" = never;
    # required = the autopilot REFUSES to start when the advisor is not effective (so a run cannot silently lose its second opinion);
    # cmd = the command for the advisor if it differs from escalation.cmd (e.g. a read-only approval mode); preflight = also diagnose a failing
    # red-check / baseline before the step starts. The agent CLI's model chain (escalation.models, strongest first) is shared with the escalation.
    # on_blocked = a worker attempt that ends in BLOKADA (the coder gave up) asks the advisor at once, the other local attempts are skipped;
    # final_advice = one more advice right before the first editing escalation (it leads that attempt)
    "advisor": {"mode": "auto", "required": False, "rounds": 3, "worker_attempts": 1, "timeout_sec": 600, "max_chars": 12000, "preflight": True,
                "on_blocked": True, "final_advice": False},
    # `flow change FILE`: a stronger model (the agent CLI, same model chain as the advisor) plans a change request into NEW steps + frozen tests + a reference solution;
    # the machine validates all of it in a sandbox copy (rounds = planner <-> machine iterations). cmd = a different command than escalation.cmd for the planner.
    "change": {"rounds": 3, "timeout_sec": 1500, "max_new_steps": 12, "max_request_chars": 20000, "require_independent_tests": True, "cmd": None},
    # one card, two local models: "swap" = "on" makes the orchestrator unload/pre-load explicitly (gpu.py); "off" leaves it to Ollama
    "gpu": {"swap": "off", "prefetch": True, "load_timeout_sec": 900, "unload_wait_sec": 30},
    "supervisor": {
        "backend": "openai", "base_url": "", "model": "qwen4-max", "api_key_env": "FLOW_SUPERVISOR_API_KEY",
        "temperature": 0.2, "max_tokens": 4096, "timeout_sec": 300, "cmd": [], "prompt_via": "arg",
        "budget_tokens": 0,
    },
    "reviewer": {"mode": "supervisor", "blocking": True, "max_chars": 12000, "cmd": [], "prompt_via": "arg",
                 "retry_sleep_sec": 70,
                 # when the autopilot spends model tokens on a review: "always" | "risk" (only when the digest raises
                 # ATTENTION signals) | "never"
                 "when": "risk", "risk_added_lines": 80, "risk_removed_lines": 15, "risk_files": 4},
    "autopilot": {
        "attempt_plan": ["worker", "worker", "escalation"], "attempt_minutes": 90, "commit": True,
        "require_plan_approval": True, "red_check": True, "auto_split": True, "auto_hints": True,
        # a step whose spec tests / Accept already PASS before it starts (an earlier step implemented it): "stop" = a blocker for the
        # supervisor (the test may check nothing), "run" = log a WARN, run the step anyway (its own tests and all gates decide)
        "vacuous_red_check": "stop",
        "review": True, "ollama_wait_sec": 30, "runner_cmd": None,
        # git push by the autopilot (never forced): "never" | "step" (after every commit) | "checkpoint" (at checkpoints and at the end) | "done"
        "push": "never", "push_remote": "origin",
        # supervisor model for failure notes: "auto" = only for classes the rules cannot explain, "always", "never"
        "llm_triage": "auto",
        # post-commit proof of what the autopilot did; same-assertion-fails-everywhere detector (attempts needed)
        "invariants": True, "spec_suspect_attempts": 3,
        # notifications: argv list or shell string; context arrives as FLOW_EVENT / FLOW_STEP / FLOW_REASON / FLOW_PROJECT
        "on_stop_cmd": None, "on_done_cmd": None,
    },
    # watcher: stall_sec 0 = auto (longer than one model request / test run); wait_sec = default blocking time of `flow wait`
    "watch": {"stall_sec": 0, "stall_confirm_sec": 20, "wait_sec": 300, "poll_sec": 2},
    # GUI proof-of-done (Windows click tests through a UI-automation driver, FlaUI by default); see proof.py
    "proof": {"mode": "auto", "driver": [], "prepare": [], "flaui_dir": "", "scenario_timeout_sec": 180, "retries": 1,
              "auto_fix": True, "max_fix_steps": 4, "suspect_after": 2, "kill_stray": True, "start_timeout_sec": 30},
    "breakers": {},  # see breakers.py: enabled, min_steps, window, escalation_streak, avg_attempts, same_fp_steps, time_factor
    "mutation": {"mode": "auto", "max_mutants": 12, "max_seconds": 240, "mutant_timeout_sec": 120, "min_score": 0.6,
                 "min_valid": 5, "ops": []},
    "checkpoints": {"every": 5, "ids": []},
    "verify": {"e2e": [], "final": []},
    "step_requires": [],
    "release": {"version_file": "VERSION", "scheme": "semver", "artifact": "", "name": "App",
                "commit_prefix": "Version", "build": True,
                "publish_dir": "RELEASE/{name}-{version}", "publish_on_final": True, "publish_cmd": None, "publish_project": "",
                "publish_timeout_sec": 1800},
}


def deep_merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def find_root():
    env = os.environ.get("FLOW_ROOT")
    if env:
        return Path(env).resolve()
    return Path(__file__).resolve().parents[3]


class Cfg:
    def __init__(self, root=None):
        self.root = Path(root).resolve() if root else find_root()
        self.agent = self.root / "AGENT"
        self.tmp = self.root / "tmp" / "flow"
        self.tools = Path(__file__).resolve().parents[1]
        self.steps_file = self.agent / "STEPS.md"
        user = {}
        fj = self.agent / "flow.json"
        if fj.exists():
            user = json.loads(read_text(fj))
        self.data = deep_merge(DEFAULTS, user)
        self.profile = self._load_profile(user)

    def _profile_paths(self, name):
        return [self.agent / "profiles" / f"{name}.json", self.tools / "profiles" / f"{name}.json"]

    def _load_profile_file(self, name):
        for p in self._profile_paths(name):
            if p.exists():
                return json.loads(read_text(p))
        return None

    def _detect_stack(self):
        legacy = self.agent / "stack.txt"
        if legacy.exists():
            return read_text(legacy).strip().lower()
        found = []
        for p in sorted((self.tools / "profiles").glob("*.json")):
            prof = json.loads(read_text(p))
            for pat in prof.get("detect", []):
                try:
                    if any(self.root.glob(pat)):
                        found.append((prof.get("priority", 50), prof["name"]))
                        break
                except (ValueError, OSError):
                    continue
        return sorted(found)[0][1] if found else "custom"

    def _load_profile(self, user):
        name = self.data.get("stack", "auto")
        if name in ("", "auto"):
            name = self._detect_stack()
        prof = self._load_profile_file(name) or self._load_profile_file("custom") or {"name": name}
        prof = deep_merge(prof, user.get("profile_overrides", {}))
        prof.setdefault("name", name)
        self.stack = name
        return prof

    def get(self, dotted, default=None):
        cur = self.data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def prof(self, key, default=None):
        return self.profile.get(key, default)

    def rel(self, path):
        p = Path(path)
        if not p.is_absolute():
            p = self.root / p
        return norm_rel(p.resolve().relative_to(self.root))

    def protected(self):
        return list(self.data["protected"]) + list(self.profile.get("protected_defaults", []))

    def hard_protected(self):
        return list(HARD_PROTECTED)

    def writable(self):
        return list(self.data["writable"])

    def env(self):
        env = dict(self.data["env"])
        env.update(self.profile.get("env", {}))
        return env

    def src_ext(self):
        return sorted(set(self.data["src_ext"]) | set(self.profile.get("src_ext", [])))

    def shell_name(self):
        return "cmd/PowerShell" if platform.system() == "Windows" else "POSIX sh"
