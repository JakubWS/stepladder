"""Project state: LOG.md, STATE.md, attempt records, plan approval, phase detection ('what do I do now?'), stats."""
import json
import re
from collections import Counter, defaultdict

from . import gitx
from .lint import lint
from .steps import Steps, mark_done
from .util import append_line, now, read_text_or, sha, write_bytes_text

CMD = "python AGENT/tools/flow.py"


def attempts_path(cfg):
    return cfg.tmp / "attempts.jsonl"


def record_attempt(cfg, step, attempt, role, status, turns, seconds, cls, detail="", extra=None):
    rec = {"t": now(), "step": step, "attempt": attempt, "role": role, "status": status, "turns": turns,
           "sec": int(seconds), "class": cls, "detail": detail[:300]}
    rec.update(extra or {})
    append_line(attempts_path(cfg), json.dumps(rec, ensure_ascii=False))
    from . import journal
    journal.log(cfg, "PASS" if status == "PASS" else "ATTEMPT",
                f"{role}: {status}/{cls} turns={turns} {int(seconds)}s" + (f" fp={rec['fp']}" if rec.get("fp") else "") + (f"\n{detail[:300]}" if detail and status != "PASS" else ""),
                step=step, attempt=attempt)


def last_attempt(cfg, sid):
    """The highest attempt number step `sid` has already used: the attempt files of tmp/flow/ and the rows of attempts.jsonl. A restarted
    run (`flow start` after a stop) continues from it, so the evidence of an earlier run (`Sxx-attemptN.*`, `-work/`) is never overwritten and
    never mixed with the new attempts (the advisor reads "the newest attempt"; `flow recover` restores a numbered attempt)."""
    top = 0
    for p in cfg.tmp.glob(f"{sid}-attempt*"):
        m = re.match(rf"{re.escape(sid)}-attempt(\d+)[.-]", p.name)
        if m:
            top = max(top, int(m.group(1)))
    for r in read_attempts(cfg):
        if r.get("step") == sid:
            try:
                top = max(top, int(r.get("attempt") or 0))
            except (TypeError, ValueError):
                continue
    return top


def read_attempts(cfg):
    out = []
    for ln in read_text_or(attempts_path(cfg)).splitlines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def write_state(cfg, steps=None, last=""):
    steps = steps or Steps.load(cfg.steps_file)
    done, total = len(steps.done_ids()), len(steps.index)
    stop = cfg.agent / "AUTOPILOT_STOP.md"
    last = last or (read_text_or(cfg.agent / "LOG.md").strip().splitlines() or ["-"])[-1]
    text = (f"# State\n\n- Updated: {now('%Y-%m-%d %H:%M')}\n- Phase: {phase(cfg)['phase']}\n"
            f"- Current step: {steps.next_id() or 'none - index complete'}\n- Progress: {done}/{total}\n"
            f"- Last result: {last}\n- Blocker: {'see AGENT/AUTOPILOT_STOP.md' if stop.exists() else 'none'}\n")
    write_bytes_text(cfg.agent / "STATE.md", text)


def commit_step(cfg, sid, who="autopilot", note="", force_git=False):
    """Tick the index, append LOG, refresh STATE, git commit. Returns (ok, message)."""
    steps = Steps.load(cfg.steps_file)
    step = steps.get(sid)
    if not step or not mark_done(cfg.steps_file, sid):
        return False, f"STEP: FAIL {sid} not in index or already done"
    line = f"{now('%Y-%m-%d %H:%M')} | {sid} | PASS | {who} | {step.title}" + (f"; {note}" if note else "")
    append_line(cfg.agent / "LOG.md", line)
    write_state(cfg, last=line)
    if not force_git and not cfg.get("autopilot.commit", True):
        return True, f"STEP: DONE {sid} (commit disabled)"
    ok, out = gitx.commit_all(cfg.root, f"{sid}: {step.title}")
    if not ok:
        return False, f"STEP: FAIL git commit: {out}"
    return True, f"STEP: COMMITTED {sid} {gitx.short_head(cfg.root)}"


def approval_path(cfg):
    return cfg.agent / "PLAN_APPROVED"


def step_assets(cfg, step):
    """Supervisor-owned files that define a step beyond its text: spec tests and Accept scripts under AGENT/."""
    paths = [cfg.agent / "spec-tests" / step.id / rel for rel in step.spec_tests()]
    for cmd in step.accept():
        paths += [cfg.root / m for m in re.findall(r"AGENT/[\w./\\-]+", cmd)]
    return [p for p in paths if p.is_file()]


def plan_digest(cfg, steps, through=None):
    """What the user approves: step texts plus the spec tests / acceptance scripts of those steps (and, for the approval of the
    whole plan, the GUI scenarios: they define what 'done' means at the end)."""
    parts = []
    for sid in steps.ids_through(through):
        for p in step_assets(cfg, steps.sections[sid]):
            text = p.read_bytes().decode('utf-8', errors='replace').replace('\r\n', '\n')  # same digest for a CRLF checkout
            parts.append(f"{p.relative_to(cfg.root).as_posix()}:{sha(text)}")
    if through is None or (steps.order and through == steps.order[-1]):
        from . import proofspec
        if proofspec.digest(cfg):
            parts.append("scenarios:" + proofspec.digest(cfg))
    base = steps.plan_hash(through)
    return sha(base + "\n".join(parts)) if parts else base


def approval_through(cfg):
    for ln in read_text_or(approval_path(cfg)).split("\n")[1:]:
        if ln.startswith("through="):
            return ln.split("=", 1)[1].strip() or None
    return None


def approve_plan(cfg, steps=None, through=None):
    """Record the user's approval of the whole plan, or of the steps up to `through` (later steps need a new approval)."""
    steps = steps or Steps.load(cfg.steps_file)
    text = f"{plan_digest(cfg, steps, through)}\napproved {now()}\n" + (f"through={through}\n" if through else "")
    write_bytes_text(approval_path(cfg), text)


def plan_approved(cfg, steps, sid=None):
    """Is the plan (or, with `sid`, that step) approved and unchanged since?"""
    got = read_text_or(approval_path(cfg)).split("\n")[0].strip()
    through = approval_through(cfg)
    if not through:
        return got == plan_digest(cfg, steps)
    if through not in steps.order or got != plan_digest(cfg, steps, through):
        return False
    return sid is None or (sid in steps.order and steps.order.index(sid) <= steps.order.index(through))


def _unfilled(path):
    t = read_text_or(path)
    return (not t.strip()) or "<<" in t


def phase(cfg):
    """Deterministic 'where are we / what next' pointer (the supervisor follows it instead of improvising)."""
    P = lambda ph, doc, do, cmd="": {"phase": ph, "read": doc, "do": do, "cmd": cmd}  # noqa: E731
    if not (cfg.agent / "SUPERVISOR.md").exists():
        return P("INIT", "", "AGENT/ is not installed. Run install.py from the template.")
    if (cfg.agent / "DONE").exists():
        return P("DONE", "", "Project finished. Report to the user (see SUPERVISOR.md section Reporting).")
    if _unfilled(cfg.agent / "spec" / "00-assumptions.md"):
        return P("REQUIREMENTS", "AGENT/SUPERVISOR.md#phase-requirements",
                 "Ask the user ONE round of blocking questions, then fill AGENT/spec/00-assumptions.md (no <<...>> left).", f"{CMD} doctor")
    if _unfilled(cfg.agent / "spec" / "01-architecture.md"):
        return P("ARCHITECTURE", "AGENT/SUPERVISOR.md#phase-architecture",
                 "Fill AGENT/spec/01-architecture.md, freeze versions, write the pattern files and the project skeleton.", f"{CMD} doctor")
    try:
        steps = Steps.load(cfg.steps_file)
    except FileNotFoundError:
        steps = None
    if not steps or not steps.order:
        return P("PLANNING", "AGENT/PLANNER.md", "Write the plan into AGENT/STEPS.md (or run: flow plan).", f"{CMD} lint")
    errs, _ = lint(cfg, steps)
    if errs:
        return P("PLANNING", "AGENT/PLANNER.md", f"Plan lint has {len(errs)} error(s). Fix them, then re-run lint.", f"{CMD} lint")
    if cfg.get("autopilot.require_plan_approval", True) and not plan_approved(cfg, steps, steps.next_id()):
        return P("PLAN_REVIEW", "AGENT/SUPERVISOR.md#phase-plan-review",
                 "Show the plan summary to the user. After their explicit OK run plan-approve.", f"{CMD} plan-approve")
    if (cfg.agent / "AUTOPILOT_STOP.md").exists():
        return P("BLOCKED", "AGENT/SUPERVISOR.md#blockade-procedure",
                 "Autopilot stopped. Read AGENT/AUTOPILOT_STOP.md and the attempt notes in tmp/flow/, follow the BLOCKADE procedure.", f"{CMD} triage")
    nxt = steps.next_id()
    if nxt:
        return P("EXECUTING", "AGENT/SUPERVISOR.md#execution-loop",
                 f"Next step: {nxt}. Run the autopilot (unattended) or one step: {CMD} run {nxt}", f"{CMD} autopilot")
    from . import proof
    if proof.required(cfg) and not proof.fresh(cfg)[0]:
        return P("PROOF", "AGENT/SUPERVISOR.md#gui-proof",
                 "All steps done, the GUI click-test proof has not passed for this commit. The autopilot runs it (and turns failures into fix steps): "
                 "start it again; or run `flow proof` yourself on the Windows desktop.", f"{CMD} start")
    return P("FINAL", "AGENT/SUPERVISOR.md#final-gate", "All steps done. Run the final gate (full build, e2e, release checks).", f"{CMD} final")


def unblock_lines(cfg):
    """PHASE BLOCKED: the concrete ways out for the stopped step (status / resume print them; [] in any other phase). Never raises."""
    try:
        return _unblock_lines(cfg)
    except Exception as e:  # a pointer must never break `flow status` (e.g. git missing from PATH)
        return [f"UNBLOCK: (hints unavailable: {type(e).__name__})"]


def _unblock_lines(cfg):
    stop = read_text_or(cfg.agent / "AUTOPILOT_STOP.md")
    if not stop.strip():
        return []
    m = re.search(r"^- Step: (\S+)", stop, re.M)
    sid = m.group(1) if m else ""
    is_step = bool(re.fullmatch(r"S\d+[a-z]*", sid))
    out = [f"UNBLOCK ({sid or 'run'}):"]
    if (cfg.agent / "STOP").exists() or "stopped by AGENT/STOP file" in stop:
        out.append("  stopped on request: delete the file AGENT/STOP (PowerShell: Remove-Item AGENT\\STOP), then: " + f"{CMD} start")
    if gitx.is_repo(cfg.root) and not gitx.is_clean(cfg.root):
        keep = f"keep it with {CMD} gates {sid} and {CMD} commit {sid}, " if is_step else ""
        out.append(f"  the tree is dirty: {keep}drop it with {CMD} discard --yes (a full copy is kept) - before anything else")
    done = set()
    try:
        done = set(Steps.load(cfg.steps_file).done_ids())
    except (OSError, ValueError):
        pass
    if not is_step or sid in done:
        out.append(f"  fix the cause named in AGENT/AUTOPILOT_STOP.md, then: {CMD} start")
        return out
    from . import advisor, agentcli
    advice = sorted(cfg.tmp.glob(f"{sid}-advice-*.md"), key=lambda p: int(re.sub(r"\D", "", p.stem.rsplit("-", 1)[-1]) or 0))
    out.append(f"  ALL AT ONCE:   {CMD} advise {sid} --hard   (advice, escalations, gates, commit; then only: {CMD} start)")
    out.append(f"  1. why:        {CMD} triage {sid}   |   {CMD} brief {sid}   |   AGENT/AUTOPILOT_STOP.md (section Advisor)")
    eff, why = advisor.status(cfg)
    if eff:
        out += [f"  2. hint:       {CMD} advise {sid} --note \"what you observed\"",
                f"                 HINT -> {CMD} start (the next attempt begins with it); SPEC_DEFECT -> fix the frozen test: "
                f"{CMD} amend --spec {sid} PATH --reason \"...\"; ENV -> fix the environment"]
    else:
        out.append(f"  2. hint:       not available ({' '.join(why.split())[:120]})")
    if not (agentcli.configured(cfg) and agentcli.available(cfg)):
        out.append("  3. apply it:   not available (no agent CLI: escalation.backend / escalation.cmd)")
    elif advice:
        note = advice[-1].relative_to(cfg.root).as_posix()
        out += [f"  3. apply it:   {CMD} run {sid} --role escalation --note {note}   (latest advice)",
                f"                 then {CMD} gates {sid}: PASS -> {CMD} commit {sid} --note \"...\" and {CMD} start; FAIL -> {CMD} discard --yes"]
    else:
        out.append(f"  3. apply it:   after step 2: {CMD} run {sid} --role escalation --note <the advice file it names>")
    out.append(f"  or simply:     {CMD} start   (a fresh ladder for {sid}: worker attempts, advice rounds, then the escalation attempts)")
    return out


def status_main(cfg, args):
    ph = phase(cfg)
    print(f"PHASE: {ph['phase']}")
    if ph["read"]:
        print(f"READ: {ph['read']}")
        if "SUPERVISOR.md#" in ph["read"]:
            print("MANUAL: python AGENT/tools/flow.py manual   (prints just that section; do not read the whole file)")
    print(f"DO: {ph['do']}")
    if ph["cmd"]:
        print(f"CMD: {ph['cmd']}")
    try:
        steps = Steps.load(cfg.steps_file)
        print(f"PROGRESS: {len(steps.done_ids())}/{len(steps.index)} steps, next={steps.next_id() or '-'}")
    except FileNotFoundError:
        pass
    from .runstate import summary_line
    print(summary_line(cfg))
    lines = unblock_lines(cfg) if ph["phase"] == "BLOCKED" else []
    if lines:
        print("\n".join(lines))
    from . import proof
    line = proof.summary_line(cfg)
    if line:
        print(line)
    return 0


def stats_main(cfg, args):
    from .brief import usage_lines
    rows = read_attempts(cfg)
    if not rows:
        print("STATS: no attempts recorded yet")
        print("\n".join(usage_lines(cfg)))
        return 0
    by = defaultdict(list)
    for r in rows:
        by[r["step"]].append(r)
    print("step   attempts  turns  last-status  classes")
    for sid in sorted(by):
        rs = by[sid]
        cls = ",".join(sorted({r["class"] for r in rs if r["status"] != "PASS"})) or "-"
        print(f"{sid:<6} {len(rs):<9} {sum(r['turns'] for r in rs):<6} {rs[-1]['status']:<12} {cls}")
    ok = [r for r in rows if r["status"] == "PASS"]
    if ok:
        print(f"STATS: PASS attempts={len(ok)} avg_turns={sum(r['turns'] for r in ok) / len(ok):.0f}")
    big = [r["step"] for r in rows if r["turns"] > 60]
    if big:
        print("ADVICE: steps over 60 turns were too big - split them smaller: " + ", ".join(sorted(set(big))))
    hist = Counter(r["class"] for r in rows if r["status"] != "PASS")
    if hist:
        print("FAIL CLASSES: " + ", ".join(f"{k}={v}" for k, v in hist.most_common()))
    lines = usage_lines(cfg)
    if lines:
        print("\n".join(lines))
    return 0


def replay_main(cfg, args):
    """Print the last worker session of a step as a compact timeline (calls and clipped results)."""
    sid = args.id
    if not sid:
        files = sorted(cfg.tmp.glob("*-transcript.jsonl"), key=lambda p: p.stat().st_mtime) if cfg.tmp.exists() else []
        if not files:
            print("REPLAY: no transcripts yet")
            return 1
        sid = files[-1].name.split("-transcript")[0]
    text = read_text_or(cfg.tmp / f"{sid}-transcript.jsonl")
    if not text.strip():
        print(f"REPLAY: no transcript for {sid}")
        return 1
    for ln in text.splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if "calls" in r:
            if r["say"]:
                print(f"[{r['turn']}] says: {r['say']}")
            for c in r["calls"]:
                print(f"[{r['turn']}] CALL {c['name']} {json.dumps(c['args'], ensure_ascii=False)}")
        else:
            print(f"[{r['turn']}]   -> {r['result']}")
    return 0
