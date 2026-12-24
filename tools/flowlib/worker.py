"""Worker session: one fresh conversation = one step. Exit codes: 0 PASS, 1 FAIL/STUCK, 3 BLOKADA, 4 LLM_DOWN."""
import json
import os
import platform
import re
import time
from collections import Counter

from . import agentcli, gates, llm, runstate, specs
from .steps import Step, Steps
from .util import clip, first_error_fingerprint, now, read_text_or
from .wtools import READ_TOOLS, TOOLS, WRITE_TOOLS, Policy, tool_schemas

OLD_OUT, LONG_TXT = "[old output removed]", "[long text removed]"
EXIT = {"PASS": 0, "FAIL": 1, "STUCK": 1, "BLOKADA": 3, "LLM_DOWN": 4}

SYSTEM = """You are an autonomous software engineer (the WORKER) on the project "{project}" (stack: {stack}).
{dialect}
UNATTENDED MODE: nobody can answer questions. Never ask anything; decide, or call blocked.
Work ONLY on the single step given. Use the tools; do not paste code in chat.
Order of work: write the test file first, then the code. After EVERY written file call the check tool with the step's
filter. Fix the FIRST error only. When check passes, call finish.
The runner verifies independently (protected files, Files list, sizes, tests, assertion count, guard tokens, full
regression). A claim without tool evidence is worthless; never weaken or delete tests to make them pass.
Platform: {os}; run_command uses {shell}. Never call test/build tools directly - use the check tool.
Paths are relative to the project root. Only files listed under 'Files' in the step may be written. Keep replies short.
Never delete or move files that are not in the step's Files list and do not try to make `git status` clean: files that are not yours belong
to the supervisor. As soon as check and sizes pass, call finish. The step's Guard tokens must appear literally in your test sources
(quote escapes are fine). Before you use a type, constructor, method or enum, read its definition: never guess signatures, namespaces or imports.
"""
ESCALATION = ("You are the SENIOR FIXER. Earlier worker attempts on this step failed; the NOTE below says why. "
              "Make the smallest correct change, follow the step exactly, and verify with check before finish.\n")


def transcript(cfg, sid, rec):
    """Compact per-turn log (tmp/flow/<step>-transcript.jsonl) for `flow replay`."""
    try:
        with open(cfg.tmp / f"{sid}-transcript.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def keep_awake(on=True):
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)
    except Exception:
        pass


def system_prompt(cfg, role):
    parts = [SYSTEM.format(project=cfg.data["project"], stack=cfg.stack, dialect=cfg.prof("dialect_notes", ""),
                           os=platform.system(), shell=cfg.shell_name())]
    if role == "escalation":
        parts.insert(0, ESCALATION)
    for name in ("RULES.md", "START.md", "HINTS.md"):
        t = read_text_or(cfg.agent / name)
        if t.strip():
            parts.append(f"=== AGENT/{name} ===\n{t}")
    return "\n\n".join(parts)


def step_prompt(cfg, step, note):
    specs, total = [], 0
    for name in step.spec_names():
        t = read_text_or(cfg.agent / "spec" / name)
        if t and total + len(t) <= cfg.data["limits"]["max_spec_chars"]:
            specs.append(f"=== AGENT/spec/{name} ===\n{t}")
            total += len(t)
    parts = ["CURRENT STEP:", step.raw]
    if step.spec_tests():
        parts.append("SPEC TESTS (written by the planner, ALREADY IN PLACE, READ-ONLY - read them first, then write the code that makes "
                     "them pass; you may add more tests in your own test file but never edit these): " + ", ".join(step.spec_tests()))
    if specs:
        parts.append("SPEC FILES FOR THIS STEP (already loaded, do not re-read them):\n" + "\n\n".join(specs))
    if note.strip():
        parts.append("NOTE FROM THE SUPERVISOR / PREVIOUS FAILED ATTEMPT (follow it, do not repeat the mistake):\n"
                     + clip(note, 1800, 2800))
    parts.append("Start now. Follow the step exactly.")
    return "\n\n".join(parts)


def est(messages):
    return sum(len(m.get("content") or "") + len(json.dumps(m.get("tool_calls") or "")) for m in messages) // 3


def trim(messages, budget):
    i = 2
    while est(messages) > budget and i < len(messages) - 4:
        m = messages[i]
        if m["role"] == "tool" and len(m["content"]) > 120:
            m["content"] = OLD_OUT
        elif m["role"] == "assistant" and m.get("tool_calls"):
            for c in m["tool_calls"]:
                for k, v in list(c["arguments"].items()):
                    if isinstance(v, str) and len(v) > 200:
                        c["arguments"][k] = LONG_TXT
        i += 1
    while est(messages) > budget and len(messages) > 8:
        del messages[2]
        while len(messages) > 8 and messages[2]["role"] == "tool":
            del messages[2]


def fallback_calls(content):
    calls = []
    for n, m in enumerate(re.finditer(r"<function=(\w+)>(.*?)</function>", content or "", re.S)):
        args = {p.group(1): p.group(2) for p in re.finditer(r"<parameter=(\w+)>\n?(.*?)\n?</parameter>", m.group(2), re.S)}
        calls.append({"id": f"f{n}", "name": m.group(1), "arguments": args})
    return calls


def limits(cfg, role):
    w = dict(cfg.data["worker"])
    if role == "escalation":
        w.update({k: v for k, v in cfg.data["escalation"].items() if k != "enabled"})
    return w


def work_step(cfg, step, note="", role="worker", allow=(), say=print):
    rc, lim = llm.role_cfg(cfg, role), limits(cfg, role)
    rc.update({k: lim[k] for k in ("request_timeout_sec",) if k in lim})
    rc["_purpose"] = "step"
    attempt = int(os.environ.get("FLOW_ATTEMPT", "1") or 1)
    if attempt > 1:  # a retry must not replay the same sampling path: nudge temperature, change the seed
        rc["temperature"] = min(0.5, float(rc.get("temperature", 0.2)) + 0.1 * (attempt - 1))
        rc["seed"] = 1000 * attempt + sum(map(ord, step.id)) % 997
    pol = Policy(cfg, step, allow)
    schemas = tool_schemas(cfg)
    msgs = [{"role": "system", "content": system_prompt(cfg, role)},
            {"role": "user", "content": step_prompt(cfg, step, note)}]
    t0, turn, verify_fails, llm_fails, loops, nudged = time.time(), 0, 0, 0, 0, 0
    writes, reads_since_write = 0, 0
    scale, hot = 1.0, 0  # scale: real tokens / estimated tokens (calibrated from the API); hot: consecutive near-overflow turns
    ctx = int(rc.get("num_ctx") or lim.get("num_ctx") or 32768)
    # the prompt and the answer share the context: the history may only fill what a full answer (max_tokens) leaves free
    out_room = int(rc.get("max_tokens") or rc.get("num_predict") or 4096) + 1024
    hist_cap = max(4000, min(int(lim["hist_tokens"]), ctx - out_room))
    squeeze = 0  # turns left with a smaller history after an answer was cut off at the output limit
    sigs, fps = [], Counter()
    while turn < int(lim["max_turns"]):
        if time.time() - t0 > int(lim["step_minutes"]) * 60:
            return "FAIL", "step time limit", turn
        keep_awake()
        budget = int(hist_cap / scale)
        trim(msgs, int(budget * 0.6) if (hot or squeeze) else budget)
        est_before = est(msgs)
        try:
            reply = llm.chat(rc, msgs, schemas)
            llm_fails = 0
        except llm.LLMError as e:
            llm_fails += 1
            say(f"llm error ({llm_fails}): {e}")
            if llm_fails >= int(lim["llm_fail_limit"]):
                return "LLM_DOWN", f"model endpoint not responding: {e}", turn
            time.sleep(20)
            continue
        turn += 1
        u = reply.get("usage") or {}
        if u.get("exact") and est_before:
            # Never trust the char-based estimate blindly: calibrate it with the real prompt size reported by the API.
            scale = max(1.0, min(2.5, 0.5 * scale + 0.5 * (u["in"] / est_before)))
            if u["in"] >= 0.9 * ctx:
                hot += 1
                say(f"context nearly full: {u['in']} of {ctx} tokens (history budget lowered)")
                if hot >= 2:
                    return "FAIL", f"context overflow: prompt {u['in']} tokens of {ctx} (the model would silently drop the start of the conversation)", turn
            else:
                hot = 0
        cut = reply.get("finish") in ("length", "max_tokens")
        if cut:
            squeeze = 2
            say(f"answer cut off at the output limit (out {u.get('out')}, prompt {u.get('in')} tokens): history trimmed harder for 2 turns")
        elif squeeze:
            squeeze -= 1
        # a cut answer is incomplete: its tool calls may carry truncated arguments and its text is unfinished reasoning that
        # trim() could never shorten - keep only a short excerpt and no calls, then ask for one small call
        calls = [] if cut else (reply["tool_calls"] or fallback_calls(reply["content"]))
        content = clip(reply["content"], 300, 300) if cut else reply["content"]
        msgs.append({"role": "assistant", "content": content, "tool_calls": calls})
        transcript(cfg, step.id, {"turn": turn, "say": clip(reply["content"], 300, 300), "calls": [
            {"name": c["name"], "args": {k: clip(str(v), 120, 80) for k, v in c["arguments"].items()}} for c in calls]})
        if not calls:
            nudged += 1
            if nudged > 6:
                return "FAIL", "model produced no tool calls", turn
            msgs.append({"role": "user", "content": "Your previous answer was cut off at the output limit and was discarded: think briefly and call ONE tool now (write a big file in smaller pieces)."
                         if cut else "Use the tools. When the step is complete call finish; if stuck call blocked."})
            continue
        for c in calls:
            name, args = c["name"], c["arguments"]
            say(f"turn {turn} {name} {json.dumps(args, ensure_ascii=False)[:110]}")
            if name == "blocked":
                return "BLOKADA", "worker blocked: " + str(args.get("reason")), turn
            if name == "finish":
                ok, rep = gates.verify_step(cfg, step)
                if ok:
                    return "PASS", rep, turn
                verify_fails += 1
                fps[first_error_fingerprint(rep)] += 1
                if verify_fails >= int(lim["max_verify_fails"]) or max(fps.values()) >= int(lim["same_fail_limit"]):
                    return ("STUCK" if max(fps.values()) >= int(lim["same_fail_limit"]) else "FAIL"), \
                        "verification failed repeatedly:\n" + clip(rep, 500, 1800), turn
                result = "RUNNER VERIFICATION FAILED. Fix the first error and call finish again.\n" + clip(rep, 700, 2200)
            else:
                sig = (name, json.dumps(args, sort_keys=True), writes)
                sigs.append(sig)
                if sigs[-8:].count(sig) >= (3 if name == "check" else 4):
                    loops += 1
                    if loops >= 3:
                        return "STUCK", f"repeated the same {name} call without changes", turn
                    result = "LOOP DETECTED: same call, same state. Change your approach (read a different file, edit, or call blocked)."
                else:
                    result = _run_tool(pol, name, args)
                    if name in WRITE_TOOLS and not result.startswith("ERROR"):
                        writes += 1
                        reads_since_write = 0
                    elif name in READ_TOOLS:
                        reads_since_write += 1
                        if reads_since_write == int(lim["max_reads_without_write"]):
                            result += "\nHINT: you have only read files for many turns. Write the test file or code now."
                    if name == "check" and "RESULT: FAIL" in result:
                        fps[first_error_fingerprint(result)] += 1
                        if max(fps.values()) >= int(lim["same_fail_limit"]):
                            return "STUCK", "same check failure repeated:\n" + clip(result, 300, 1200), turn
            msgs.append({"role": "tool", "id": c["id"], "name": name, "content": str(result)})
            transcript(cfg, step.id, {"turn": turn, "result": clip(str(result), 300, 500)})
    return "FAIL", "turn limit reached", turn


def _run_tool(pol, name, args):
    fn = TOOLS.get(name)
    if not fn:
        return f"ERROR: unknown tool {name}"
    try:
        return fn(pol, args)
    except Exception as e:  # tool errors go back to the model, not up the stack
        return f"ERROR: {type(e).__name__}: {e}"


def worker_main(cfg, args):
    from .autopilot import lock_owner
    owner = lock_owner(cfg)
    if owner and os.environ.get("FLOW_UNDER_AUTOPILOT") != "1":
        print(f"RUNNER: FAIL the autopilot is running (pid {owner}); a second worker would corrupt the tree. "
              f"Stop it first (empty file AGENT/STOP).")
        return 2
    note = read_text_or(args.note) if args.note else ""
    allow = [a for a in (args.allow or "").split(",") if a.strip()]
    if args.task:
        text = read_text_or(args.task)
        step = Step("TASK", "ad-hoc task", ["## TASK ad-hoc task"] + text.split("\n"))
        sid = "TASK"
    else:
        steps = Steps.load(args.steps or cfg.steps_file)
        sid = args.id or steps.next_id()
        if not sid:
            print("RUNNER: ALL DONE")
            return 0
        step = steps.get(sid)
        if not step:
            print(f"RUNNER: FAIL no section for {sid}")
            return 1
    cfg.tmp.mkdir(parents=True, exist_ok=True)
    manual = os.environ.get("FLOW_UNDER_AUTOPILOT") != "1"
    if manual:  # not started by the autopilot: let `flow wait` / `flow discard` see this session
        # BEFORE the spec-tests are installed: they are the worker session's own (frozen) files; a baseline taken after the install would
        # list them as "already modified before the session" and `flow gates` would not judge them (no test file "created or changed")
        runstate.worker_session_start(cfg, sid, args.role)
    installed = specs.install(cfg, step) if sid != "TASK" else []
    (cfg.tmp / f"{sid}-transcript.jsonl").write_text("", encoding="utf-8")
    logf = cfg.tmp / "worker.log"

    def say(m):
        line = f"{now()} {m}"
        print(line, flush=True)
        with open(logf, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    agent = args.role == "escalation" and agentcli.configured(cfg)
    who = (agentcli.command(cfg) or ["?"])[0] if agent else llm.role_cfg(cfg, args.role).get("model")
    say(f"=== worker start step={sid} role={args.role} model={who} attempt={os.environ.get('FLOW_ATTEMPT', '1')}")
    status, rep, turns = "FAIL", "worker session ended abnormally", 0
    try:
        if agent:  # an external agent CLI edits the tree itself; the autopilot's gates judge the result as for any worker
            status, rep, turns = agentcli.run(cfg, step, note, say)
        else:
            status, rep, turns = work_step(cfg, step, note, args.role, allow, say)
    finally:
        keep_awake(False)
        if manual:
            runstate.worker_session_end(cfg, status, (rep.strip().splitlines() or [""])[-1])
    say(f"=== {sid} {status} turns={turns}")
    (cfg.tmp / f"{sid}-worker-report.md").write_text(f"# {sid} {status} turns={turns}\n\n{rep}\n", encoding="utf-8")
    first = rep.strip().splitlines()[-1] if rep.strip() else ""
    print(clip(rep, 1000, 3000))
    print(f"RUNNER: {status} step={sid} turns={turns} {first[:200]}")
    return EXIT[status]
