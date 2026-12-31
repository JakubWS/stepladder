"""Blocker advisor: when the local coder is stuck, a STRONGER model reads the evidence and writes advice for the coder (not code).

Why: an unattended run used to die on the first blocker. A blocker is a step the small model cannot finish (the same error again and again,
a wrong value in the step, a test that cannot pass) or a precondition that fails before it starts (the red-check of the planner's tests, a red
baseline). Retrying the same model with the same prompt does not help; a second opinion from a stronger model does - and costs one call.

How it works (the autopilot drives it; `flow advise Sxx` is the manual twin):
  1. the runner builds a BLOCKER PACK, tmp/flow/Sxx-blocker.md: the rules of the game, the step, the contract files to read, the machine-built
     failure brief, the first errors of every attempt, where the coder's saved files are and what EARLIER advice led to. Bounded, deterministic;
     the advisor opens project files itself when it needs more (it runs in the project root) - nothing is pasted that it does not need;
  2. the agent CLI (Gemini by default, through the model chain of agentcli.py: a stronger model whose quota ran out hands over to a weaker one)
     answers with ONE block:  ADVICE-BEGIN / CLASS / CAUSE / FIX / DO-NOT / AMEND / ADVICE-END;
  3. CLASS decides what happens: HINT -> the advice leads the next prompt of the local coder (tmp/flow/Sxx-hint.md, never AGENT/HINTS.md) and
     the coder applies it himself, the gates judge as always; SPEC_DEFECT (a frozen test is wrong) and ENV (tools, platform) -> no worker can fix
     that: the run stops with the diagnosis and the exact next command, instead of burning attempts or dying without a word;
  4. up to advisor.rounds rounds per blocker; every round sees what the previous advice led to. The record goes to tmp/flow/blockers.jsonl, the run
     events, the run state and AGENT/AUTOPILOT_STOP.md.
The advisor is READ-ONLY by contract and by guard: whatever it changes in the tree is reverted (and kept under tmp/flow/Sxx-advisor-wrote/).
It sees project code: blocker packs go to the cloud provider of the agent CLI - that is why it only runs when an agent CLI is configured.
"""
import hashlib
import json
import platform
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import agentcli, gitx, recover
from .util import NO_WINDOW, clip, first_error_fingerprint, now, read_text_or

BEGIN, END = "ADVICE-BEGIN", "ADVICE-END"
PLAN_BEGIN, PLAN_END = "PLAN-BEGIN", "PLAN-END"
CLASSES = ("HINT", "SPEC_DEFECT", "ENV")
LABELS = ("CLASS", "CAUSE", "FIX", "DO-NOT", "AMEND")
KIND_TEXT = {
    "attempts": "the local coder failed every attempt of this step",
    "spec-suspect": "the same assertion failed with the same values in several attempts (the expected value in the plan may be wrong)",
    "preflight:red-check": "the planner's tests / acceptance scripts misbehave BEFORE any code is written (red-check)",
    "preflight:baseline": "the build or the tests fail on the clean tree, before the step starts",
    "preflight:static": "the static analysis fails on the clean tree, before the step starts",
    "manual": "a human asked for advice (`flow advise`)",
    "worker-blocked": "the local coder gave up (it called `blocked`) and asked for help",
}

ROLE = f"""You are the senior engineer behind an automated coding pipeline. A SMALL local model (Qwen3-coder, 32k context window) is blocked on
the step below. It edits files with replace_in_file / write_file, can run the step's check command, and can NOT ask questions. You do not write
the code and you must NOT change any file (no edits, no git, no installs): you read - the files named below and anything else you need in the
project tree - and you ANSWER. Your answer is pasted into the small model's next prompt, so it must be short, exact and actionable.

## Answer format (the LAST thing you print; nothing after it)
{BEGIN}
CLASS: HINT or SPEC_DEFECT or ENV   (exactly one word)
CAUSE: 1-3 sentences: the root cause, with file:line
FIX: for HINT: numbered, concrete changes - file, what to replace with what (short snippets), at most 1200 characters. For the other classes: what a human must do
DO-NOT: what the small model must not do (optional, one or two lines)
AMEND: only for SPEC_DEFECT: the path of the test/acceptance file, the corrected assertion, and why the old one is wrong
{END}

Classes:
- HINT: the small model can fix it - also when the STEP TEXT is wrong or incomplete (say what is true instead; your hint overrides the step).
- SPEC_DEFECT: a frozen test or acceptance script is itself wrong or impossible (contradicts the step, the real behaviour or itself): no change of
  the code can satisfy it. Quote the assertion and the evidence. Do not use this because the code is hard to write.
- ENV: tools, SDK, platform, network, permissions, a missing dependency: nothing the code can fix.
Be decisive: pick the class the evidence supports. Do not ask for more information.

## Optional plan change (printed BEFORE the {BEGIN} block)
An unattended supervisor applies this block AS IT IS, without a human. Add it only when you are CERTAIN that no code change can finish the step
until the plan itself is changed (the step text is wrong, or a frozen test is wrong) and you can give the COMPLETE new text. Otherwise leave it out.
{PLAN_BEGIN}
ACTION: REPLACE or SPEC   (REPLACE = new text of this step; SPEC = new content of one frozen test of this step)
PATH: only for SPEC: the test path as listed under Spec-tests
REASON: one or two sentences with the evidence
CONTENT:
for REPLACE: the whole step, starting with its "## Sxx Title" line, all fields; for SPEC: the whole new file
{PLAN_END}
Never weaken a test just to make the step pass: change an assertion only when the source of truth shows it is wrong."""


# ---------------------------------------------------------------- is the advisor really available?
def mode(cfg):
    return str(cfg.get("advisor.mode", "auto")).strip().lower()


def required(cfg):
    return bool(cfg.get("advisor.required", False))


def rounds(cfg):
    return max(1, int(cfg.get("advisor.rounds", 3)))


def per_round(cfg):
    return max(1, int(cfg.get("advisor.worker_attempts", 1)))


def agent_cmd(cfg):
    """The command the advisor runs: advisor.cmd, else the escalation agent CLI (escalation.backend = agent_cli)."""
    c = cfg.get("advisor.cmd")
    if isinstance(c, list) and c:
        return [str(x) for x in c]
    return agentcli.command(cfg) if agentcli.configured(cfg) else []


def status(cfg):
    """(effective, one honest line). Effective = the advisor WILL be consulted at a blocker. Never guess, never silent: callers print this."""
    if mode(cfg) == "off":
        return False, "off (advisor.mode = off): a blocker stops the run without a second opinion"
    cmd = agent_cmd(cfg)
    if not cmd:
        return False, ("no agent CLI configured: a blocker stops the run without a second opinion "
                       "(set escalation.backend = agent_cli and escalation.cmd, or advisor.cmd; `flow preset one-card` does it)")
    if not shutil.which(cmd[0]):
        return False, f"the agent CLI '{cmd[0]}' is not in PATH: a blocker stops the run without a second opinion (install it, or fix escalation.cmd / advisor.cmd)"
    ms = agentcli.models(cfg)
    return True, (f"{cmd[0]}, models {' > '.join(ms) if ms else '(the CLI default)'}, up to {rounds(cfg)} round(s) per blocker; "
                  f"blocker packs (the step, failing output, code excerpts) are sent to the CLI's cloud provider")


# ---------------------------------------------------------------- the record of blockers (tmp/flow/blockers.jsonl)
def log_path(cfg):
    return cfg.tmp / "blockers.jsonl"


def records(cfg, sid=None):
    out = []
    for ln in read_text_or(log_path(cfg)).splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and (sid is None or r.get("step") == sid):
            out.append(r)
    return out


def append(cfg, rec):
    cfg.tmp.mkdir(parents=True, exist_ok=True)
    with open(log_path(cfg), "ab") as f:
        f.write((json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))


def step_hash(cfg, step):
    """Identity of the step AS IT IS NOW (text + frozen tests): advice given for another text must not be reused."""
    h = hashlib.sha1(step.raw.encode("utf-8"))
    for rel in sorted(step.spec_tests()):
        p = cfg.agent / "spec-tests" / step.id / rel
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


def mine(cfg, step, run_id=None):
    """Advice records of THIS step text (optionally of one run), oldest first, tried-markers resolved."""
    sh = step_hash(cfg, step)
    recs = [r for r in records(cfg, step.id) if r.get("stephash") == sh and "tried" not in r]
    tried = {r["tried"] for r in records(cfg, step.id) if "tried" in r}
    for r in recs:
        r["_tried"] = r.get("id") in tried
    return [r for r in recs if run_id is None or r.get("run") == run_id]


def mark_tried(cfg, rec):
    append(cfg, {"t": now(), "step": rec.get("step"), "tried": rec.get("id")})


def pending(cfg, step):
    """The newest usable advice nobody has tried yet (e.g. from `flow advise` after a stop), else None. Used as the FIRST hint of a step."""
    for r in reversed(mine(cfg, step)):
        if r.get("ok") and r.get("class") == "HINT" and not r["_tried"]:
            return r
    return None


def blocker_key(cfg, kind, reason, evidence):
    """Identity of a blocker: the same kind, the same reason, the same first error on the same commit. A blocker that is still there after a
    restart must not cost another cloud call; the advice that was given for it is shown again."""
    head = gitx.git(cfg.root, "rev-parse", "HEAD").stdout.strip()
    return hashlib.sha1(f"{kind}|{reason[:200]}|{first_error_fingerprint(evidence)}|{head}".encode("utf-8")).hexdigest()[:12]


def cached(cfg, step, key):
    """The newest successful advice for exactly this blocker (see blocker_key), else None."""
    for r in reversed(mine(cfg, step)):
        if r.get("ok") and key and r.get("key") == key:
            return r
    return None


# ---------------------------------------------------------------- the pack
def _attempt_rows(cfg, sid):
    from .state import read_attempts
    return [r for r in read_attempts(cfg) if r.get("step") == sid]


def _first_error(text):
    for ln in (text or "").splitlines():
        if re.search(r"error|FAIL|assert|Exception|Traceback|panic", ln, re.I):
            return ln.strip()[:200]
    return (text or "").strip().splitlines()[-1][:200] if (text or "").strip() else ""


def _history(cfg, step):
    """What the earlier advice of this step was and what the coder did with it (facts from the attempt reports)."""
    recs = [r for r in mine(cfg, step) if r.get("ok")]
    if not recs:
        return ""
    out = []
    for i, r in enumerate(recs):
        a0 = int(r.get("after_attempt", 0))
        a1 = int(recs[i + 1].get("after_attempt", 10 ** 6)) if i + 1 < len(recs) else 10 ** 6
        later = []
        for n in range(a0 + 1, min(a1, a0 + 6) + 1):
            rep = read_text_or(cfg.tmp / f"{step.id}-attempt{n}.report.txt")
            if rep:
                later.append(f"  - attempt {n} afterwards failed: {_first_error(rep)}")
        out.append(f"- advice #{i + 1} [{r.get('class')}] ({r.get('model') or 'default model'}): CAUSE {clip((r.get('cause') or '').replace(chr(10), ' '), 240, 0)}"
                   f"\n  FIX given: {clip((r.get('fix') or '').replace(chr(10), ' '), 360, 0)}" + ("\n" + "\n".join(later) if later else "\n  (no attempt followed it)"))
    return "\n".join(out)


def build_pack(cfg, step, kind, reason, evidence, round_no, total_rounds, note=""):
    """The blocker pack (markdown). Everything is bounded; the advisor reads further files itself."""
    sid, limit = step.id, int(cfg.get("advisor.max_chars", 12000))
    test_cmd = cfg.get("check.test_cmd") or cfg.prof("test_cmd") or "(see AGENT/flow.json)"
    parts = [f"# Blocker pack: step {sid} (advice round {round_no} of {total_rounds})", ROLE,
             "## Facts",
             f"- project: {cfg.data.get('project')}; stack: {cfg.stack}; platform of the runner: {platform.system()}",
             f"- test command: {test_cmd}",
             f"- blocker: {KIND_TEXT.get(kind, kind)}",
             f"- reason: {clip(reason, 400, 0)}",
             "- project rules for the coder: AGENT/RULES.md and AGENT/HINTS.md (open them if relevant)",
             "## Step (verbatim; this is what the coder was asked to do)", clip(step.raw, 3500, 0)]
    contract = [f"- AGENT/spec-tests/{sid}/{rel}   (frozen test; the coder may not change it; it is copied to {rel})" for rel in step.spec_tests()]
    contract += [f"- acceptance: {c}" for c in step.accept()]
    if contract:
        parts += ["## Contract files (READ the failing ones; they are the definition of done)", "\n".join(contract)]
    rows = _attempt_rows(cfg, sid)
    reports = sorted(cfg.tmp.glob(f"{sid}-attempt*.report.txt"), key=lambda p: int(re.search(r"attempt(\d+)", p.name).group(1)))
    ev = []
    if evidence.strip():
        ev.append("### Evidence of the blocker\n" + clip(evidence.strip(), 1800, 600))
    if reports:
        ev.append("### The attempts (newest last)")
        for p in reports[-4:]:
            n = int(re.search(r"attempt(\d+)", p.name).group(1))
            row = next((r for r in rows if int(r.get("attempt", 0)) == n), {})
            body = clip(read_text_or(p).strip(), 1400, 600) if p is reports[-1] else _first_error(read_text_or(p))
            ev.append(f"- attempt {n} [{row.get('role', '?')}] class={row.get('class') or '?'}: {body}")
        last = reports[-1]
        n = int(re.search(r"attempt(\d+)", last.name).group(1))
        if (cfg.tmp / f"{sid}-attempt{n}-work" / "files").is_dir():
            ev.append(f"- the coder's COMPLETE files of attempt {n} (rolled back since): tmp/flow/{sid}-attempt{n}-work/files/ (MANIFEST.txt lists them)")
        try:
            from . import brief
            ev.append("### Machine-built brief\n" + clip("\n".join(brief.failure_brief(cfg, sid, 2500)), 2500, 0))
        except Exception:  # the brief is an extra; never let it break the consult
            pass
    if note.strip():
        ev.append("### A human adds\n" + clip(note.strip(), 1200, 0))
    try:
        from . import context
        ctx = context.inject(cfg, step, evidence + "\n" + "\n".join(read_text_or(p) for p in reports[-1:]))
        if ctx:
            ev.append("### Facts looked up by the runner\n" + clip(ctx, 1500, 0))
    except Exception:
        pass
    parts += ["## Evidence"] + ev if ev else []
    hist = _history(cfg, step)
    if hist:
        parts += ["## Earlier advice for this step and what came of it (do not repeat what did not work)", hist]
    text = "\n\n".join(parts) + "\n"
    return text if len(text) <= limit else clip(text, limit - 1500, 1400)


# ---------------------------------------------------------------- the answer
def parse(out):
    """The LAST complete ADVICE block of the CLI output as a dict (class, cause, fix, do_not, amend), or None when there is no usable one."""
    text = out or ""
    i = text.rfind(BEGIN)
    if i < 0:
        return None
    j = text.find(END, i)
    body = text[i + len(BEGIN): j if j >= 0 else len(text)]
    fields, cur = {}, None
    for ln in body.splitlines():
        m = re.match(r"^\s*\**(CLASS|CAUSE|FIX|DO[- ]NOT|AMEND)\**\s*:\s*\**\s*(.*)$", ln, re.I)
        if m:
            cur = m.group(1).upper().replace(" ", "-")
            fields[cur] = m.group(2)
        elif cur is not None:
            fields[cur] += "\n" + ln
    cls = re.sub(r"[^A-Z_]", " ", fields.get("CLASS", "").upper()).split()
    if len(cls) != 1 or cls[0] not in CLASSES:  # also rejects the pack's own template echoed back ("HINT or SPEC_DEFECT or ENV")
        return None
    rec = {"class": cls[0], "cause": fields.get("CAUSE", "").strip(), "fix": fields.get("FIX", "").strip(),
           "do_not": fields.get("DO-NOT", "").strip(), "amend": fields.get("AMEND", "").strip()}
    if not rec["fix"] and not rec["cause"]:
        return None
    if rec["class"] == "HINT" and not rec["fix"]:
        return None  # advice without a fix cannot be given to the coder
    plan = parse_plan(text)
    if plan and rec["class"] != "ENV":
        rec["plan"] = plan
    return rec


def parse_plans(out):
    """Every well-formed PLAN block as {action, path, reason, content}. Strict on purpose: supervisor.py applies them without a human, so a
    block that is not exactly the described format (or is the echoed template) changes nothing."""
    blocks = re.findall(rf"(?ms)^{PLAN_BEGIN}[ \t]*\n(.*?)^{PLAN_END}[ \t]*$", (out or "").replace("\r\n", "\n"))
    return [p for p in map(_plan_block, blocks) if p]


def parse_plan(out):
    """The last well-formed PLAN block, or None."""
    plans = parse_plans(out)
    return plans[-1] if plans else None


def _plan_block(block):
    head, sep, content = block.partition("\nCONTENT:\n")
    fields = dict(re.findall(r"(?m)^(ACTION|PATH|REASON):[ \t]*(.*?)[ \t]*$", head))
    action = fields.get("ACTION", "")
    fenced = re.fullmatch(r"\s*```[\w+-]*\n(.*?\n)```\s*", content, re.S)
    if fenced:
        content = fenced.group(1)
    if action not in ("REPLACE", "SPEC") or not sep or not content.strip():
        return None
    if action == "SPEC" and (not fields.get("PATH") or len(fields.get("REASON", "")) < 20):
        return None
    return {"action": action, "path": fields.get("PATH", ""), "reason": fields.get("REASON", ""), "content": content}


def hint_text(rec, total_rounds):
    """The advice as it leads the coder's next prompt (bounded: the worker prompt keeps about 4600 characters of a hint)."""
    if rec.get("class") in ("SPEC_DEFECT", "ENV"):  # only the editing escalation gets these (autopilot.run_step)
        lines = [f"SUPERVISOR DIAGNOSIS: {rec['class']} (round {rec.get('round')}/{total_rounds}) - a stronger model judged that the small coder "
                 f"cannot fix this. You are the last try before the run stops for a human.",
                 "CAUSE: " + clip(" ".join((rec.get("cause") or "").split()), 400, 0),
                 "WHAT A HUMAN WOULD DO:\n" + clip(rec.get("fix") or "", 1000, 0)]
        if rec["class"] == "SPEC_DEFECT":
            if rec.get("amend"):
                lines.append("PROPOSED TEST AMENDMENT (for the human, NOT for you): " + clip(" ".join(rec["amend"].split()), 400, 0))
            lines.append("The frozen tests and acceptance scripts are READ-ONLY for you. Look for a correct change of the CODE that satisfies "
                         "them; never special-case a test value. If no such change exists, stop at once and say why in a few lines.")
        else:
            lines.append("Fix the cause in the code (files outside the step's Files are allowed this time, tests are not). If it really is "
                         "outside the code (a tool, SDK, permission), stop at once and say why in a few lines.")
        return "\n".join(lines)
    lines = [f"SUPERVISOR ADVICE (round {rec.get('round')}/{total_rounds}, from a stronger model that read your failed attempts) - FOLLOW IT; "
             f"where it contradicts the step text, the advice wins:",
             "CAUSE: " + clip(" ".join((rec.get("cause") or "").split()), 300, 0),
             "DO THIS:\n" + clip(rec.get("fix") or "", 1200, 0)]
    if rec.get("do_not"):
        lines.append("DO NOT: " + clip(" ".join(rec["do_not"].split()), 250, 0))
    return "\n".join(lines)


# ---------------------------------------------------------------- the tree guard (the advisor must not edit)
def _patch(cfg):
    return gitx.snapshot_patch(cfg.root)


def _restore(cfg, before):
    """Put the tree back to `before` (a snapshot_patch against HEAD). True when it matches again."""
    gitx.rollback(cfg.root)
    if before.strip():
        subprocess.run(["git", "-C", str(cfg.root), "apply", "--binary", "--whitespace=nowarn", "-"], input=before, capture_output=True, **NO_WINDOW)
    return hashlib.sha1(_patch(cfg)).hexdigest() == hashlib.sha1(before).hexdigest()


def tree_snapshot(cfg):
    """The working tree as a patch against HEAD (what a read-only agent must leave unchanged); `tree_restore` puts it back."""
    return _patch(cfg)


def tree_restore(cfg, before):
    return _restore(cfg, before)


# ---------------------------------------------------------------- one consultation
def consult(cfg, step, kind, reason, evidence="", round_no=1, total_rounds=None, say=print, run_id="", after_attempt=0, note="", manual=False, key=""):
    """Ask the advisor. Returns a record dict (also appended to tmp/flow/blockers.jsonl):
         ok=True  class/cause/fix/do_not/amend/model/file       advice was given
         ok=False error, limit ('' | 'exhausted' | 'transient' | 'unavailable' | 'tree')   no advice (the caller decides what that means)"""
    sid, total_rounds = step.id, total_rounds or rounds(cfg)
    idx = len([r for r in records(cfg, sid) if "tried" not in r]) + 1
    rec = {"id": f"{sid}-{int(time.time())}-{idx}", "t": now(), "run": run_id, "step": sid, "kind": kind, "round": round_no, "rounds": total_rounds,
           "after_attempt": after_attempt, "stephash": step_hash(cfg, step), "reason": reason[:300], "manual": manual, "key": key, "ok": False}
    eff, why = status(cfg)
    if not eff:
        rec.update(error="advisor not available: " + why, limit="unavailable")
        append(cfg, rec)
        return rec
    cmd = agent_cmd(cfg)
    cfg.tmp.mkdir(parents=True, exist_ok=True)
    pack = cfg.tmp / f"{sid}-blocker.md"
    pack.write_text(build_pack(cfg, step, kind, reason, evidence, round_no, total_rounds, note), encoding="utf-8")
    rel = pack.relative_to(cfg.root).as_posix()
    instruction = (f"Read the file {rel} and follow it exactly. Answer ONLY with the {BEGIN} ... {END} block it describes "
                   f"(preceded by the optional plan change block, only when the file's conditions for it are met). "
                   f"Do not modify any file.")
    say(f"advisor: {sid} round {round_no}/{total_rounds} ({KIND_TEXT.get(kind, kind)}): asking {cmd[0]} (pack {rel})")
    before = _patch(cfg)
    res = agentcli.session(cfg, rel, instruction, say, produced=lambda out, b: parse(out) is not None,
                           timeout=int(cfg.get("advisor.timeout_sec", 600)), cmd=cmd)
    after = _patch(cfg)
    out = res["text"]
    (cfg.tmp / f"{sid}-advisor-{idx}.log").write_text(out, encoding="utf-8")
    rec["model"] = res["model"]
    if res["notes"]:
        rec["models_note"] = "; ".join(res["notes"])
    if hashlib.sha1(after).hexdigest() != hashlib.sha1(before).hexdigest():
        gitx.save_work(cfg.root, cfg.tmp / f"{sid}-advisor-wrote-{idx}")
        ok = _restore(cfg, before)
        say(f"WARN: the advisor changed files although it is read-only; reverted ({'tree restored' if ok else 'THE TREE COULD NOT BE RESTORED'}); "
            f"what it wrote: tmp/flow/{sid}-advisor-wrote-{idx}/")
        rec["tree_touched"] = True
        if not ok:
            rec.update(error="the advisor changed the working tree and it could not be restored", limit="tree")
            append(cfg, rec)
            return rec
    if res["limit"]:
        rec.update(error=f"agent CLI: {'quota exhausted on every model' if res['limit'] == 'exhausted' else 'provider limit (503/429) persisted'}"
                         + (f" ({'; '.join(res['notes'])})" if res["notes"] else ""), limit=res["limit"])
        append(cfg, rec)
        return rec
    got = parse(out)
    if not got:
        why = ("timed out" if res["code"] == 124 else f"could not be started: {clip(out.strip(), 150, 150)}" if res["code"] in (126, 127)
               else f"exited with {res['code']}" if res["code"] else "answered without a usable ADVICE block")
        rec.update(error=f"the advisor {why}: {clip(out.strip(), 200, 300)}", limit="")
        append(cfg, rec)
        return rec
    rec.update(got, ok=True, limit="")
    afile = cfg.tmp / f"{sid}-advice-{idx}.md"
    afile.write_text(f"# Advice {idx} for {sid} (round {round_no}/{total_rounds}, {rec['model'] or 'default model'}, {kind})\n\n"
                     f"CLASS: {got['class']}\nCAUSE: {got['cause']}\nFIX:\n{got['fix']}\nDO-NOT: {got['do_not']}\nAMEND: {got['amend']}\n", encoding="utf-8")
    rec["file"] = afile.relative_to(cfg.root).as_posix()
    append(cfg, rec)
    return rec


def summary(rec):
    """One line for logs and events."""
    if not rec.get("ok"):
        return f"no advice ({rec.get('error', '?')[:160]})"
    return f"{rec['class']} ({rec.get('model') or 'default model'}): {' '.join((rec.get('cause') or '').split())[:200]}"


# ---------------------------------------------------------------- what the stop report says
def stop_section(cfg, step_id, run_id, not_consulted=""):
    """'## Advisor' of AUTOPILOT_STOP.md: what was asked and answered in this run - or WHY nothing was, so a silent stop cannot happen."""
    recs = [r for r in records(cfg, step_id) if "tried" not in r and r.get("run") == run_id]
    if not recs:
        return "## Advisor\n\nNOT consulted for this stop: " + (not_consulted or "it is not a blocker of the code or the tests") + "\n"
    out = ["## Advisor", ""]
    for r in recs:
        head = f"- round {r.get('round')}/{r.get('rounds')} ({r.get('kind')}): "
        if r.get("ok"):
            out.append(head + f"{r['class']} by {r.get('model') or 'the default model'} - {' '.join((r.get('cause') or '').split())[:300]}  [{r.get('file')}]")
        else:
            out.append(head + f"NO ADVICE - {r.get('error', '?')[:300]}")
    last = next((r for r in reversed(recs) if r.get("ok")), None)
    if last:
        out += ["", f"Latest advice ({last['class']}):", "", clip(last.get("fix") or "", 1500, 0)]
        if last.get("do_not"):
            out += ["", "DO NOT: " + clip(last["do_not"], 300, 0)]
        if last["class"] == "SPEC_DEFECT":
            out += ["", "PROPOSED AMENDMENT of the frozen test (the advisor's text; check it against the step before you apply it):", "",
                    clip(last.get("amend") or "(none given)", 1200, 0), "",
                    f"Apply it: edit the test, then `python AGENT/tools/flow.py amend --spec {step_id} <path> --reason \"<why>\"` and `flow start`. "
                    f"Another opinion: `flow advise {step_id} --note \"...\"`."]
        elif last["class"] == "ENV":
            out += ["", f"This is an environment problem: fix it by hand, then `flow start` (the step resumes). Another opinion: `flow advise {step_id}`."]
        else:
            out += ["", f"The local coder had this advice and still failed: read the attempts' notes (`flow brief {step_id}`), or ask again with "
                        f"your own observation: `flow advise {step_id} --note \"...\"`; then `flow start`."]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- doctor / start
def doctor_checks(cfg, add):
    eff, why = status(cfg)
    if eff:
        add("OK", "advisor", why)
    else:
        add("FAIL" if required(cfg) else "WARN", "advisor", why + ("  [advisor.required is set: the autopilot will refuse to start]" if required(cfg) else ""))
    if agentcli.configured(cfg) or agentcli.models(cfg):
        ch = agentcli.chain(cfg)
        shown = " > ".join(m + (f" (on hold: {w})" if w else "") for m, w in ch if m)
        if shown:
            add("OK" if any(m and not w for m, w in ch) else "WARN", "agent models", shown + ("" if agentcli.models(cfg) else ""))
        elif cfg.get("escalation.enabled"):
            cmd = agentcli.command(cfg)
            flags = {"--model", str(cfg.get("escalation.model_flag", "-m"))}
            pinned = next((cmd[i + 1] for i, a in enumerate(cmd[:-1]) if i and a in flags and not Path(cmd[0]).name.lower().startswith("python")), "")
            pinned = pinned or next((a.split("=", 1)[1] for a in cmd if a.startswith("--model=")), "")
            if pinned:  # e.g. Abacus.AI `--model CLAUDE_V5_5_SONNET`: one fixed model, no chain to fall back on
                add("OK", "agent models", f"{pinned} (fixed in escalation.cmd; no fallback chain: a quota limit stops the run)")
            else:
                add("WARN", "agent models", "escalation.models is not set: the CLI runs with its default model and a quota limit stops it (list the models of "
                    "your plan, strongest first, to let it fall back to a weaker one automatically)")
    plan = cfg.get("autopilot.attempt_plan", [])
    if "escalation" in plan:
        if not cfg.get("escalation.enabled"):
            add("WARN", "escalation", "attempt_plan lists 'escalation' but escalation.enabled is false: that attempt runs with the LOCAL worker")
        elif agentcli.configured(cfg) and not agentcli.available(cfg):
            add("FAIL", "escalation", "attempt_plan lists 'escalation' but the agent CLI is not in PATH: that attempt would run with the LOCAL worker")


# ---------------------------------------------------------------- flow advise
def advise_main(cfg, a):
    """flow advise Sxx [--note TEXT]: ask the advisor about a blocked step now. A HINT is kept and leads the first attempt of the next start."""
    from .autopilot import lock_owner
    from .steps import Steps
    pid = lock_owner(cfg)
    if pid:
        print(f"ADVISE: ERROR the autopilot is running (pid {pid}); `flow stop` first (the advisor must not run next to a worker)")
        return 2
    steps = Steps.load(cfg.steps_file)
    if getattr(a, "hard", False):
        return hard_main(cfg, steps, a)
    if not a.id:
        print("ADVISE: ERROR give the step: flow advise Sxx (or add --hard for the whole procedure)")
        return 2
    step = steps.get(a.id)
    if not step:
        print(f"ADVISE: ERROR no step {a.id}")
        return 2
    eff, why = status(cfg)
    if not eff:
        print(f"ADVISE: UNAVAILABLE {why}")
        return 2
    rows = _attempt_rows(cfg, a.id)
    n = max([int(r.get("attempt", 0)) for r in rows] or [0])
    stop = read_text_or(cfg.agent / "AUTOPILOT_STOP.md")
    reason = (re.search(r"^- Reason: (.*)$", stop, re.M).group(1) if f"- Step: {a.id}" in stop and re.search(r"^- Reason: (.*)$", stop, re.M)
              else "asked by a human")
    prior = len([r for r in mine(cfg, step) if r.get("ok")])
    rec = consult(cfg, step, "manual", reason, evidence="", round_no=prior + 1, total_rounds=max(prior + 1, rounds(cfg)), say=print,
                  after_attempt=n, note=a.note or "", manual=True)
    if not rec.get("ok"):
        print(f"ADVISE: NO ADVICE {rec.get('error')}")
        return 3 if rec.get("limit") in ("exhausted", "transient") else 2
    print(f"ADVISE: {rec['class']} {a.id} ({rec.get('model') or 'default model'}) -> {rec['file']}")
    print("CAUSE: " + rec["cause"])
    print("FIX:\n" + rec["fix"])
    if rec.get("do_not"):
        print("DO-NOT: " + rec["do_not"])
    if rec["class"] == "SPEC_DEFECT":
        print("AMEND: " + (rec.get("amend") or "(none given)"))
        print(f"NEXT: check it, then `flow amend --spec {a.id} <path> --reason \"...\"` and `flow start`")
        return 1
    if rec["class"] == "ENV":
        print("NEXT: an environment problem: fix it by hand, then `flow start`")
        return 1
    print("NEXT: `flow start` - the advice leads the coder's first attempt of this step")
    return 0


def hard_main(cfg, steps, a):
    """flow advise [Sxx] --hard: the whole blockade procedure for the next pending step, in the foreground: leftovers in the tree are judged
    like an attempt (PASS = commit, FAIL = discard with a full copy), then the ladder (advice, coder, final advice, >= 5 escalations, gates,
    review, commit) runs for this ONE step and ends. Success = the step is committed and nothing stopped the run; then only `flow start`."""
    from .autopilot import Autopilot, apply_hard
    from .steps import Steps
    pending = steps.next_id()
    if not pending:
        print("ADVISE: nothing to do, every step is done")
        return 0
    if a.id and a.id != pending:
        print(f"ADVISE: ERROR {a.id} is not the next pending step ({pending}); the autopilot works in order")
        return 2
    if getattr(a, "note", ""):
        print("ADVISE: WARN --note is not used with --hard (the advisor reads the blocker pack and the attempt logs itself)")
    apply_hard(cfg)
    ap = Autopilot(cfg, once=True, hard=True)
    ok, why = ap.escalation_ok()
    if not ok:
        print(f"ADVISE: WARN no editing escalation is available ({why}): the ladder has no last rung")
    stop_md = cfg.agent / "AUTOPILOT_STOP.md"
    code = ap.run()
    after = Steps.load(cfg.steps_file)
    stopped = stop_md.exists()
    in_git = _ticked_in_head(cfg, pending)
    if pending in after.done_ids() and not in_git:
        print(f"ADVISE: HARD FAILED {pending} is ticked in AGENT/STEPS.md but NOT committed (the commit failed: a hook? see the log above); "
              f"nothing is lost: fix it, then `flow gates {pending}` and `flow commit {pending}`")
        return code or 1
    if in_git:
        from . import breakers
        breakers.acknowledge(cfg)  # the trend that stopped the run is answered by this very step: a plain `flow start` must not trip on it again
    if in_git and not stopped and code == 0:
        print(f"ADVISE: HARD DONE {pending} is committed; next: python AGENT/tools/flow.py start")
        return 0
    if in_git:
        print(f"ADVISE: HARD PARTIAL {pending} is committed but the run stopped afterwards; read AGENT/AUTOPILOT_STOP.md (exit {code})")
        return code or 1
    if pending not in after.order:
        print(f"ADVISE: HARD SPLIT {pending} was replaced by smaller steps; check the plan (`flow status`), approve it, then `flow start`")
        return 1
    print(f"ADVISE: HARD FAILED {pending} is still open after the whole ladder; see AGENT/AUTOPILOT_STOP.md (exit {code})")
    return code or 1


def _ticked_in_head(cfg, sid):
    """Is `- [x] Sxx` in the committed STEPS.md? (the working-tree tick alone proves nothing: a failed commit leaves it behind)"""
    from . import gitx
    rel = cfg.steps_file.relative_to(cfg.root).as_posix()
    r = gitx.git(cfg.root, "show", f"HEAD:{rel}")
    return r.returncode == 0 and re.search(rf"^- \[[xX]\] {re.escape(sid)}\b", r.stdout, re.M) is not None
