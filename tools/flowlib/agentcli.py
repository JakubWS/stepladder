"""Escalation through an external AGENT CLI (Claude CLI in the presets): after the local coder failed N times the step goes to a stronger cloud
model that edits the working tree itself. Same contract as a worker session (`flow run --role escalation`): the run ends with
'RUNNER: PASS|FAIL step=Sxx turns=1 ...'. PASS only means "the CLI finished": the autopilot's independent gates decide exactly as for the local
worker, and a failed attempt is rolled back the same way.

What this module adds around the CLI (a black box: its flags are configuration, `escalation.cmd`, not code):
  - a TASK FILE (tmp/flow/Sxx-escalation-task.md): the step, the rules, the supervisor's hints and where the evidence of the earlier attempts
    is. The command only gets a one-line instruction pointing at it, so nothing depends on command-line length limits or on how the CLI
    reads stdin;
  - a guard on HEAD: an agent that commits anyway is un-committed (git reset --mixed) so the gates see its work as an ordinary diff.
  - provider limits: a cloud CLI dies on 503 "high demand", a per-minute 429 or an exhausted DAILY quota ("retry in ~13h"). Those are not work
    failures: a transient one is retried here after a pause (escalation.quota_retries / quota_wait_sec); an exhausted quota ends the session
    as LLM_DOWN so the autopilot halts with a clear diagnosis instead of burning the last attempt on an error message.
  - a MODEL CHAIN (escalation.models, strongest first): a plan has several models and the strongest ones run out of quota first. A model whose
    daily quota is exhausted (or that is unavailable) is put on HOLD until the reset the CLI announced ("retry in ~13h"; else
    escalation.exhausted_hold_sec) and the session goes on with the next model, automatically. Holds live in tmp/flow/agent-models.json, so
    later sessions skip a dead model at once and come back to the strong one when its hold has expired. A transient limit (503/429) is retried on
    the same model, then the next model takes over (a short hold). Only when EVERY model is out does the session end as LLM_DOWN.
What it cannot do: stop the CLI from using the tools its approval mode allows. `--approval-mode auto_edit` (edits only, no shell) is the safe
default; a mode that lets it run commands (yolo) lets it run ANY command on this machine - choose that knowingly, ideally with the CLI's sandbox.
"""
import hashlib
import json
import re
import os
import shutil
import time

from . import gitx, proc, runstate
from .util import clip, now, read_text_or

RULES = """## Hard rules
- Change ONLY the files listed under `Files` in the step below (create them where marked new). Never touch AGENT/, tmp/, .git/, build or lock files.
- Do not run git commands that change state (commit, push, reset, checkout, stash, rebase), do not install packages, do not use the network.
- Never weaken, delete or skip a test. Follow the step's test cases literally, with their exact values.
- If you can run commands, verify with the step's `Command:` line (write `python AGENT/tools/flow.py` for `flow`). If you cannot, re-read
  your code against every test case before you stop.
- Use paths RELATIVE to the project root (src/Foo.cs), never absolute ones (C:/..., /home/...): your file tools may refuse them.
- Nobody can answer questions: decide and finish. Make the smallest correct change; do not refactor unrelated code."""


WIDE = ("- WIDER SCOPE for this attempt: the supervisor diagnosed a blocker outside the step (see the advice below). You MAY change files "
        "outside `Files` when the fix needs it (e.g. split an over-long file that the size gate rejects), but never AGENT/, tmp/, .git/, "
        "build or lock files, and never ANY test file outside `Files` (no edit, no delete, no move). Keep such changes minimal.")


def rules():
    """RULES; under FLOW_WIDE_SCOPE=1 (set by the autopilot for an escalation after a SPEC/ENV diagnosis) the Files-only line is replaced."""
    if os.environ.get("FLOW_WIDE_SCOPE") != "1":
        return RULES
    return "\n".join(WIDE if ln.startswith("- Change ONLY the files") else ln for ln in RULES.splitlines())


def configured(cfg):
    return cfg.get("escalation.backend") == "agent_cli"


def command(cfg):
    c = cfg.get("escalation.cmd") or []
    return [str(x) for x in c] if isinstance(c, list) else []


def available(cfg):
    cmd = command(cfg)
    return bool(cmd) and shutil.which(cmd[0]) is not None


def task_text(cfg, step, note):
    sid = step.id
    earlier = sorted(p.name for p in cfg.tmp.glob(f"{sid}-attempt*.report.txt"))
    evidence = []
    for name in earlier:
        n = name.split("attempt")[1].split(".")[0]
        evidence.append(f"- tmp/flow/{name}   (what the verification said about attempt {n})")
        if (cfg.tmp / f"{sid}-attempt{n}-work" / "files").is_dir():
            evidence.append(f"- tmp/flow/{sid}-attempt{n}-work/files/   (the COMPLETE files the local model wrote in attempt {n}; the attempt was rolled back; "
                            f"MANIFEST.txt lists them)")
        elif (cfg.tmp / f"{sid}-attempt{n}.diff").exists():
            evidence.append(f"- tmp/flow/{sid}-attempt{n}.diff   (what the local model wrote in attempt {n}; it was rolled back; long new files are clipped)")
    specs = [f"- AGENT/spec/{n}" for n in step.spec_names()]
    standing = "\n\n".join(f"### AGENT/{n}\n{clip(read_text_or(cfg.agent / n), 2500, 0)}" for n in ("RULES.md", "HINTS.md")
                           if read_text_or(cfg.agent / n).strip())
    parts = [f"# Task: make step {sid} pass",
             "You are the senior fixer of an automated pipeline. A small local model failed on this step several times; the evidence is below.",
             rules(), "## Step", step.raw]
    if specs:
        parts += ["## Specification files to read first", "\n".join(specs)]
    if step.spec_tests():
        parts += ["## Planner-written tests (already in place, READ-ONLY)", ", ".join(step.spec_tests())]
    if note.strip():
        parts += ["## Hints about the failed attempts (newest first)", clip(note, 3000, 1500)]
    if evidence:
        parts += ["## Evidence of the earlier attempts (read what you need)", "\n".join(evidence)]
    if standing:
        parts += ["## Standing project rules", standing]
    return "\n\n".join(parts) + "\n"


_EXHAUSTED = re.compile(r"(?:insufficient|not enough|out of|no (?:more )?)\s*credits?|credit (?:limit|balance)|hit your (?:[\w-]+ ){0,2}limit|usage limit reached|per[- ]?day|daily|requests? per day|(?:retry|reset|try again)[^.\n]{0,40}?\b(?:in|after)\s+(?:~|about\s+)?\d+(?:\.\d+)?\s*h(?:ours?|rs?)?\b", re.I)
_TRANSIENT = re.compile(r"RetryableQuotaError|RESOURCE_EXHAUSTED|\b429\b|rate[- ]?limit|\b503\b|high demand|(?-i:\bUNAVAILABLE\b)|overloaded|"
                        r"quota (?:exceeded|exhausted)|exhausted your|ECONNRESET|socket hang up|"
                        r"(?:insufficient|not enough|out of|no (?:more )?)\s*credits?|credit (?:limit|balance)|"
                        r"hit your (?:[\w-]+ ){0,2}limit|usage limit reached", re.I)  # Abacus.AI: credits; Claude CLI: plan limits
_RETRY_IN = re.compile(r"(?:retry|try again)[^.\n]{0,30}?\b(?:in|after)\s+(?:~|about\s+)?(?:(\d+)\s*m(?:in(?:ute)?s?)?\s*)?(\d+(?:\.\d+)?)\s*(?:s\b|sec)", re.I)
_RESET_AFTER = re.compile(r"(?:reset|retry|try again)[^.\n]{0,40}?\b(?:in|after)\s+(?:~|about\s+)?((?:\d+(?:\.\d+)?\s*(?:h(?:ours?|rs?)?|m(?:in(?:ute)?s?)?|s(?:ec(?:ond)?s?)?)\b\s*)+)", re.I)
_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*([hms])", re.I)
_NO_MODEL = re.compile(r"ModelNotFound|model[^.\n]{0,60}\b(?:not found|does not exist|is not supported|not available)\b|\b404\b[^.\n]{0,60}model|"
                       r"unknown model|invalid model|NOT_FOUND", re.I)


def provider_limit(out):
    """'' | 'transient' | 'exhausted': what a provider-side limit looks like in the CLI's output (judged on the last 4000 characters).
    exhausted = a daily/long quota (waiting minutes will not help); transient = 503 / a per-minute 429 (a pause will)."""
    tail = (out or "")[-4000:]
    if not _TRANSIENT.search(tail):
        return ""
    return "exhausted" if _EXHAUSTED.search(tail) else "transient"


def model_missing(out):
    """True when the CLI says the requested model does not exist for this account (a wrong name in escalation.models, or a model the plan lacks)."""
    return bool(_NO_MODEL.search((out or "")[-4000:]))


def retry_pause(cfg, out):
    """Seconds to wait before a retry: the provider's own "retry in 45s" when it says one (capped), else escalation.quota_wait_sec."""
    default = int(cfg.get("escalation.quota_wait_sec", 75))
    m = _RETRY_IN.search((out or "")[-4000:])
    if not m:
        return default
    secs = float(m.group(2)) + 60 * int(m.group(1) or 0)
    return int(min(max(secs + 5, 10), 600))


def reset_after(out):
    """Seconds until the quota resets when the CLI announces it ("Your quota will reset after 13h 2m", "retry in ~13h"), else 0."""
    m = _RESET_AFTER.search((out or "")[-4000:])
    if not m:
        return 0
    mult = {"h": 3600, "m": 60, "s": 1}
    return int(sum(float(n) * mult[u.lower()] for n, u in _UNIT.findall(m.group(1))))


# ---------------------------------------------------------------- the model chain (escalation.models, strongest first)
def models(cfg):
    """The configured model names, strongest first ([] = no chain: the command runs exactly as configured)."""
    m = cfg.get("escalation.models") or []
    return [str(x) for x in m if str(x).strip()] if isinstance(m, list) else []


def _holds_path(cfg):
    return cfg.tmp / "agent-models.json"


def holds(cfg, at=None):
    """{model: {"until": epoch, "why": text}} of the models that are on hold NOW (expired holds are dropped)."""
    at = time.time() if at is None else at
    try:
        data = json.loads(_holds_path(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and float(v.get("until", 0)) > at} if isinstance(data, dict) else {}


def hold(cfg, model, secs, why):
    data = holds(cfg)
    data[model] = {"until": time.time() + max(60, int(secs)), "why": why, "set": now()}
    runstate.atomic_write(_holds_path(cfg), json.dumps(data, ensure_ascii=False))
    from . import journal
    journal.log(cfg, "MODEL", f"{model} on hold for {int(secs)}s: {why}")


def chain(cfg):
    """[(model, on_hold_reason)] in order. With no chain: [(None, "")]."""
    ms, h = models(cfg), holds(cfg)
    if not ms:
        return [(None, "")]
    return [(m, (h[m]["why"] + " until " + time.strftime("%H:%M", time.localtime(h[m]["until"]))) if m in h else "") for m in ms]


def with_model(cmd, model, flag="-m"):
    """`cmd` for one model: a `{model}` placeholder is filled in; otherwise an existing -m/--model option is replaced (or `flag model` is
    inserted right after the program name)."""
    if model is None:
        return list(cmd)
    if any("{model}" in a for a in cmd):
        return [a.replace("{model}", model) for a in cmd]
    out, skip = [], False
    for a in cmd[1:]:
        if skip:
            skip = False
        elif a in ("-m", "--model"):
            skip = True
        elif a.startswith("--model="):
            continue
        else:
            out.append(a)
    return [cmd[0], flag or "-m", model] + out


def _head(cfg):
    return gitx.git(cfg.root, "rev-parse", "HEAD").stdout.strip()


def session(cfg, rel, instruction, say=print, produced=None, timeout=None, cmd=None):
    """Run the agent CLI on the task file `rel` through the model chain. Returns a dict:
         code, out        of the last session that ran (out = every session's output, labelled, when there were several)
         limit            '' | 'exhausted' | 'transient' - set when NO model could do the work
         model            the model that produced the result ('' without a chain)
         notes            what happened on the way ("gemini-2.5-pro: quota exhausted (held until 14:05) -> gemini-2.5-flash")
    `produced(out, before)` says whether the output is a real result even though it looks like a limit message (an advice that talks about
    HTTP 429, a tree that changed); default: the working tree changed. A model on hold is skipped; a limit moves on to the next model.
    `cmd` replaces escalation.cmd (the advisor may run the CLI in a read-only mode)."""
    cmd = cmd or command(cfg)
    timeout = int(timeout or cfg.get("escalation.timeout_sec", 1500))
    flag = cfg.get("escalation.model_flag", "-m")
    retries = int(cfg.get("escalation.quota_retries", 2))

    def tree_state():
        return hashlib.sha1(gitx.snapshot_patch(cfg.root)).hexdigest()

    def pulse(what):
        """A long chain (several models, retries after a provider limit) writes nothing else into tmp/flow for a long time: this file tells
        `flow wait` / the watcher that the session is alive (they judge a hang by the newest file there)."""
        try:
            cfg.tmp.mkdir(parents=True, exist_ok=True)
            (cfg.tmp / "agent-activity.json").write_text(json.dumps({"t": now(), "what": what, "task": rel}), encoding="utf-8")
        except OSError:
            pass

    def launch(argv_cmd):
        pulse("launching " + " ".join(argv_cmd[:1]))
        if cfg.get("escalation.prompt_via", "arg") == "stdin":
            from . import llm
            argv = [a.replace("{task_file}", rel) for a in argv_cmd]
            return llm._cli_stdin({"timeout_sec": timeout}, argv, instruction, cwd=cfg.root, env=proc.make_env(cfg.env()))
        argv = [a.replace("{prompt}", instruction).replace("{task_file}", rel) for a in argv_cmd]
        bad = proc.cmd_wrapper_problem(argv)
        if bad:
            return 126, bad
        return proc.run(argv, cfg.root, timeout, proc.make_env(cfg.env()))

    produced = produced or (lambda out, before: tree_state() != before)
    order, notes, logs = chain(cfg), [], []
    usable = [(m, why) for m, why in order if not why]
    for m, why in order:
        if why:
            notes.append(f"{m}: on hold ({why}) - skipped")
    code, out, limit, used = 0, "", "exhausted" if not usable else "", ""
    for i, (m, _) in enumerate(usable):
        last = i == len(usable) - 1
        label = m or cmd[0]
        for attempt in range(retries + 1):
            before = tree_state()
            code, out = launch(with_model(cmd, m, flag))
            logs.append(f"=== session {len(logs) + 1}" + (f" [{m}]" if m else "") + f"\n{out}")
            bad = code not in (0, 124, 126, 127) or not produced(out, before)
            gone = bad and m is not None and model_missing(out)
            limit = "" if (not bad or gone) else provider_limit(out)
            if gone:
                limit = "missing"
            if limit != "transient" or attempt == retries or not last and attempt >= 1:
                break  # (with a weaker model still waiting, one retry is enough: a different model beats a long pause)
            pause = retry_pause(cfg, out)
            say(f"agent CLI: {label}: provider limit (503/429) - retry {attempt + 1}/{retries} after {pause}s")
            time.sleep(pause)
        if not limit:
            used = m or ""
            break
        why = {"exhausted": "quota exhausted", "transient": "provider limit (503/429)", "missing": "model not available"}[limit]
        secs = {"exhausted": reset_after(out) or int(cfg.get("escalation.exhausted_hold_sec", 3600)),
                "transient": int(cfg.get("escalation.transient_hold_sec", 600)),
                "missing": 6 * 3600}[limit]
        if m is not None:
            hold(cfg, m, min(secs, 24 * 3600), why)
            notes.append(f"{m}: {why} (held {int(min(secs, 24 * 3600) // 60)} min)" + (" -> " + usable[i + 1][0] if not last else ""))
            if not last:
                say(f"agent CLI: model {m}: {why}; falling back to {usable[i + 1][0]}")
    text = "\n".join(logs) if len(logs) > 1 else out
    if limit == "missing":
        limit = "exhausted"  # every model of the chain is unusable: the same ending as an exhausted quota
    return {"code": code, "out": out, "text": text, "limit": limit, "model": used, "notes": notes, "sessions": len(logs)}


def run(cfg, step, note, say=print):
    """One escalation session. Returns (status, report, turns) like worker.work_step."""
    cmd = command(cfg)
    if not cmd:
        return "FAIL", "escalation.backend is agent_cli but escalation.cmd is empty (AGENT/flow.json)", 0
    sid = step.id
    task = cfg.tmp / f"{sid}-escalation-task.md"
    cfg.tmp.mkdir(parents=True, exist_ok=True)
    task.write_text(task_text(cfg, step, note), encoding="utf-8")
    rel = task.relative_to(cfg.root).as_posix()
    instruction = f"Read the file {rel} and carry out the task it describes completely. Then stop."
    base = _head(cfg)
    timeout = int(cfg.get("escalation.timeout_sec", 1500))
    ms = [m for m, why in chain(cfg) if m and not why]
    say(f"agent CLI: {cmd[0]} on {sid} (task file {rel}, limit {timeout}s" + (f", models {' > '.join(ms)}" if ms else "") + ")")
    res = session(cfg, rel, instruction, say)
    code, out, limit = res["code"], res["out"], res["limit"]
    out = res["text"]
    (cfg.tmp / f"{sid}-escalation.log").write_text(out, encoding="utf-8")
    trail = ("\nmodels: " + "; ".join(res["notes"])) if res["notes"] else ""
    if limit:
        what = (f"quota exhausted on every model ({'; '.join(res['notes']) or 'a daily limit'}) - wait for the reset or add a model/account in "
                f"escalation.models / escalation.cmd, then `flow start`"
                if limit == "exhausted" else
                f"provider limit (503/429) persisted after {int(cfg.get('escalation.quota_retries', 2))} retries - pace the steps or use a model with more "
                f"quota, then `flow start`")
        if base and _head(cfg) != base:
            gitx.git(cfg.root, "reset", "-q", "--mixed", base)
        # the diagnosis is the LAST line: it is what `RUNNER: ...` and the stop report show
        return "LLM_DOWN", f"{clip(out.strip(), 300, 700)}\nagent CLI {cmd[0]}: {what}", 1
    moved = bool(base) and _head(cfg) != base
    if moved:  # keep the agent's work, drop its commit: the gates must see an ordinary working-tree diff
        gitx.git(cfg.root, "reset", "-q", "--mixed", base)
        say("WARN: the agent created a commit although it was told not to; it was un-committed (work kept in the tree)")
    tail = clip(res["out"].strip(), 400, 1400)
    who = f"{cmd[0]}" + (f" [{res['model']}]" if res["model"] else "")
    if code == 124:
        return "FAIL", f"agent CLI exceeded escalation.timeout_sec={timeout}{trail}", 1
    if code in (126, 127):
        return "FAIL", f"agent CLI could not be started: {tail}", 0
    if code != 0:
        return "FAIL", f"agent CLI exited with {code}:\n{tail}{trail}", 1
    return "PASS", f"agent CLI {who} finished" + ("; WARN it had committed (un-committed by the runner)" if moved else "") + f"{trail}\n{tail}", 1
