"""doctor: environment + configuration diagnosis (read-only). Prints 'OK|WARN|FAIL name: detail'."""
import os
import platform
import shutil
import sys

from . import agentcli, gitx, gpu, llm
from .lint import lint
from .steps import Steps
from .util import est_tokens, read_text_or
from .worker import step_prompt, system_prompt


PROBE_TOOL = [{"type": "function", "function": {"name": "echo", "description": "Echo a text.",
                                                 "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                                                                "required": ["text"]}}}]


def ps_report(cfg, add, rc):
    """What Ollama really loaded: GPU share and context length (a too-small context truncates prompts silently)."""
    if rc.get("backend") != "ollama":
        return
    want = {rc["model"], rc["model"] + ":latest"}
    loaded = [m for m in llm.ps(rc) if m.get("name") in want]
    if not loaded:
        add("OK", "worker loaded", "model not in memory yet (run doctor --probe to load it and see GPU share / context)")
        return
    m = loaded[0]
    size, vram, ctx = int(m.get("size") or 0), int(m.get("size_vram") or 0), int(m.get("context_length") or 0)
    share = f"{100 * vram // size}% on GPU" if size else "GPU share unknown"
    want_ctx = int(rc.get("num_ctx") or 0)
    if ctx and want_ctx and ctx < want_ctx:
        add("WARN", "worker context", f"{share}; Ollama loaded context_length={ctx} < worker.num_ctx={want_ctx}: prompts are truncated "
            "silently (set 'PARAMETER num_ctx' in the Modelfile or OLLAMA_CONTEXT_LENGTH, recreate the model)")
    else:
        add("OK", "worker loaded", f"{share}, context_length={ctx or 'unknown'}")


def probe(cfg, add):
    """Live probes: does the endpoint return PARSEABLE tool calls (worker/escalation) and plain answers (supervisor)?"""
    msgs = [{"role": "system", "content": "You must answer by calling a tool."},
            {"role": "user", "content": "Call the tool echo with text=hello. Do not write anything else."}]
    if gpu.managed(cfg):  # the real cost of one swap on THIS card: cold supervisor load, then cold coder load
        for m in gpu.measure(cfg):
            where = f", {m['gpu_pct']}% on GPU" if m["gpu_pct"] is not None else ""
            ctx = f", context {m['ctx']}" if m["ctx"] else ""
            if m["error"]:
                add("FAIL", f"probe swap {m['role']}", m["error"])
            else:
                add("OK", f"probe swap {m['role']}", f"{m['model']} resident after {m['sec']}s{where}{ctx}" + ("" if m["swapped"] else " (was already resident)"))
    roles = ["worker"] + (["escalation"] if cfg.get("escalation.enabled") and not agentcli.configured(cfg) else [])
    for role in roles:
        try:
            rc = llm.role_cfg(cfg, role)
            rc["_purpose"] = "probe"
            r = llm.chat(rc, msgs, PROBE_TOOL)
        except llm.LLMError as e:
            add("FAIL", f"probe {role}", str(e))
            continue
        u = r.get("usage") or {}
        speed = f"; ~{u['out'] * 1000 // u['ms']} tok/s incl. load (lower bound)" if u.get("ms") and u.get("out") else ""
        if r["tool_calls"] and r["tool_calls"][0]["arguments"].get("text"):
            add("OK", f"probe {role}", f"tool call parsed: {r['tool_calls'][0]['name']}({r['tool_calls'][0]['arguments']}){speed}")
            if role == "worker":
                ps_report(cfg, add, llm.role_cfg(cfg, "worker"))
        elif "<function=" in r["content"]:
            add("WARN", f"probe {role}", "tool call came as text '<function=...>' - the runner fallback parser handles it, but check the model template")
        else:
            add("FAIL", f"probe {role}", "no tool call returned: " + r["content"][:120])
    sup = llm.role_cfg(cfg, "supervisor")
    if llm.configured(sup):
        try:
            out = llm.ask(cfg, "supervisor", "Answer with exactly one word.", "Reply with the word PONG.", purpose="probe")
            add("OK" if "PONG" in out.upper() else "WARN", "probe supervisor", out[:80])
        except llm.LLMError as e:
            add("FAIL", "probe supervisor", str(e))


def version_report(cfg, add):
    import json
    from . import __version__
    raw = read_text_or(cfg.agent / ".flow-version")
    try:
        stamp = json.loads(raw) if raw else {}
    except ValueError:
        stamp = {}
    if not stamp:
        add("WARN", "template version", f"no AGENT/.flow-version (installed by an older template); tools are {__version__}")
    elif stamp.get("docs") != __version__:
        add("WARN", "template version", f"manuals (AGENT/*.md) come from template {stamp.get('docs')}, tools are {__version__}: "
            "new commands/fields may be missing from the manuals; compare with agent/ in the template (CHANGELOG.md lists the changes)")
    else:
        add("OK", "template version", f"{__version__}")


def doctor_main(cfg, args):
    res = []

    def add(level, name, detail):
        res.append(level)
        print(f"{level} {name}: {detail}")

    add("OK" if sys.version_info >= (3, 8) else "FAIL", "python", platform.python_version())
    add("OK", "platform", f"{platform.system()} {platform.release()} (run_command shell: {cfg.shell_name()})")
    add("OK" if shutil.which("git") else "FAIL", "git", shutil.which("git") or "not in PATH")
    if gitx.is_repo(cfg.root):
        add("OK" if gitx.has_head(cfg.root) else "WARN", "repo", "has commits" if gitx.has_head(cfg.root) else "no commit yet (autopilot needs a base commit)")
        add("OK" if gitx.identity_ok(cfg.root) else "WARN", "git identity", "user.name/email set" if gitx.identity_ok(cfg.root) else "not set - commits will fail")
        add("OK" if gitx.has_remote(cfg.root) else "WARN", "git remote", "configured" if gitx.has_remote(cfg.root) else "none (release/push unavailable)")
    else:
        add("FAIL", "repo", "not a git repository (run install.py or git init)")
    add("OK", "stack", f"{cfg.stack} (profile '{cfg.profile.get('name')}')")
    for exe in cfg.prof("requires", []):
        add("OK" if shutil.which(exe) else "FAIL", f"tool:{exe}", shutil.which(exe) or "not in PATH")
    if not (cfg.get("check.test_cmd") or cfg.prof("test_cmd")):
        add("FAIL", "test command", "none: set check.test_cmd in AGENT/flow.json")
    for name in ("SUPERVISOR.md", "PLANNER.md", "REVIEWER.md", "START.md", "RULES.md", "HINTS.md", "STEPS.md", "STATE.md", "LOG.md", "DEVIATIONS.md", "flow.json"):
        if not (cfg.agent / name).exists():
            add("FAIL", f"AGENT/{name}", "missing")

    version_report(cfg, add)
    from . import initcheck
    lvl, detail = initcheck.status(cfg)
    add(lvl, "init.ps1", detail)
    from . import presets
    mode = presets.detect(cfg)
    if mode == "custom":
        add("OK", "preset", f"custom: supervisor.backend={cfg.get('supervisor.backend')}, gpu.swap={cfg.get('gpu.swap', 'off')} "
            f"(matches none of {', '.join(repr(n) for n in presets.available())}; fine when intended; `flow preset` lists them)")
    else:
        add("OK", "preset", f"{mode}: {presets.get(mode).get('title', '')}")
    from . import sandbox
    if sandbox.mode(cfg) != "none":
        if sandbox.available(cfg):
            add("OK", "worker sandbox", f"{sandbox.mode(cfg)} (run_command runs isolated; check/gates run on the host)")
        else:
            add("FAIL", "worker sandbox", f"worker.sandbox='{sandbox.mode(cfg)}' but the program is not in PATH")
        if sandbox.mode(cfg) == "docker" and not cfg.get("worker.sandbox_image"):
            add("FAIL", "worker sandbox", "docker needs worker.sandbox_image (an image that has the stack's tools)")
    from . import proof
    proof.doctor_checks(cfg, add)
    ok, msg = llm.ping(llm.role_cfg(cfg, "worker"))
    add("OK" if ok else "FAIL", "worker model", msg)
    if ok:
        ps_report(cfg, add, llm.role_cfg(cfg, "worker"))
    sup = llm.role_cfg(cfg, "supervisor")
    if llm.configured(sup):
        ok, msg = llm.ping(sup)
        key_env = sup.get("api_key_env") or ""
        if key_env and not os.environ.get(key_env) and sup.get("backend") == "openai":
            add("WARN", "supervisor key", f"environment variable {key_env} is not set (value is never printed)")
        add("OK" if ok else "WARN", "supervisor model", msg)
    else:
        add("WARN", "supervisor model", "not configured: headless plan/triage/split/review are disabled (an interactive supervisor still works)")
    if cfg.get("escalation.enabled"):
        if agentcli.configured(cfg):
            cmd = agentcli.command(cfg)
            add("OK" if agentcli.available(cfg) else "FAIL", "escalation CLI",
                f"{cmd[0]} found" if agentcli.available(cfg) else f"'{cmd[0] if cmd else '(escalation.cmd empty)'}' is not in PATH (the autopilot would fall back to the local worker)")
            if cmd and any(t in " ".join(cmd).lower() for t in ("yolo", "dangerously", "bypass")):
                add("WARN", "escalation CLI", "its approval mode lets the cloud agent run ANY command on this machine; prefer an edits-only mode "
                    "(Gemini CLI: --approval-mode auto_edit) or the CLI's sandbox")
        elif not llm.configured(sup):
            add("FAIL", "escalation", "enabled but the supervisor model is not configured")
    from . import advisor
    advisor.doctor_checks(cfg, add)
    from . import change
    change.doctor_checks(cfg, add)
    wrc = llm.role_cfg(cfg, "worker")
    if gpu.managed(cfg):
        st = gpu.stats(cfg)
        seen = (f"{st['count']} swaps so far, avg {st['avg_sec']}s, max {st['max_sec']}s" if st["count"]
                else "no swap recorded yet (`doctor --probe` measures one)")
        add("OK", "gpu swap", f"on: coder '{wrc['model']}' <-> supervisor '{sup['model']}' on {wrc['base_url']}; {seen}")
        if st["errors"]:
            add("WARN", "gpu swap", f"{st['errors']} swap(s) failed (tmp/flow/gpu-swaps.jsonl): Ollama then loads the model itself on the next request")
    elif gpu.mode(cfg) == "on":
        add("WARN", "gpu swap", "gpu.swap is on, but worker and supervisor are not two models of one Ollama server (or one is pinned to the CPU "
            "with num_gpu: 0): there is nothing to swap")
    elif sup.get("backend") == "ollama" and wrc.get("backend") == "ollama" and sup.get("base_url") == wrc.get("base_url") and sup.get("model") != wrc.get("model"):
        add("WARN", "gpu swap", "two models on one Ollama server but gpu.swap is off: Ollama will swap implicitly inside requests "
            "(cold prompt cache, load time counted against request timeouts); set gpu.swap to \"on\"")
    mode = cfg.get("reviewer.mode")
    add("OK" if mode == "none" or (mode == "supervisor" and llm.configured(sup)) or (mode == "cli" and cfg.get("reviewer.cmd")) else "WARN",
        "reviewer", f"mode={mode}")

    if cfg.steps_file.exists():
        steps = Steps.load(cfg.steps_file)
        errs, warns = lint(cfg, steps)
        add("OK" if not errs else "FAIL", "plan lint", f"errors={len(errs)} warnings={len(warns)}")
        sid = steps.next_id()
        if sid:
            tok = est_tokens(system_prompt(cfg, "worker") + step_prompt(cfg, steps.get(sid), ""))
            ctx = int(cfg.get("worker.num_ctx"))
            add("OK" if tok < ctx * 0.45 else "WARN", f"prompt budget {sid}", f"~{tok} tokens of {ctx} context before any tool output")
    if getattr(args, "probe", False):
        probe(cfg, add)
    add("OK" if read_text_or(cfg.agent / "Modelfile.qwen") else "WARN", "Modelfile.qwen", "present (create the model: ollama create <name> -f AGENT/Modelfile.qwen)")
    fails, warns = res.count("FAIL"), res.count("WARN")
    print(f"DOCTOR: {'FAIL' if fails else ('WARN' if warns else 'OK')} fail={fails} warn={warns}")
    return 1 if fails else 0
