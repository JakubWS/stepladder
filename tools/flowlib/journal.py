"""The flow-issues journal: ONE append-only Markdown file with everything that went wrong during a run, and what was done about it.

Why: after a long unattended run the questions are "what happened, why, and what should the template do better?". The answers used to be spread
over AUTOPILOT_STOP.md (overwritten at every stop), attempts.jsonl, autopilot.log and the supervisor's memory. This file is the one place:
tmp/flow/flow-issues.md (gitignored: it never dirties the tree and a rollback does not touch it). Hand it back together with the project;
`flow issues` prints a bounded summary, `flow issues --export FILE` copies it, `flow issue "text"` adds a human note (cause, fix, lesson).

Written by the machine (never by the model): failed and passed attempts, every stop with its brief, model holds, the supervisor's commands
(recover, amend, commit, plan-approve, preset, start, stop, final, publish...) with their exit code, init.ps1 failures. Entry kinds:
ATTEMPT PASS STOP MODEL CMD INIT NOTE. Nothing here may break a run: every function swallows its own errors. Credentials in URLs are redacted.
"""
import re
import shutil

from .util import now

NAME = "flow-issues.md"
ENTRY_LIMIT = 1500
STOP_LIMIT = 3500
COMMANDS = {"recover", "discard", "amend", "commit", "plan-approve", "plan-accept", "preset", "split", "start", "stop", "resume", "autopilot",
            "final", "release", "publish", "advise", "change", "green-check", "red-check"}
SKIP_ARGS = {"cmd", "root", "help"}


def path(cfg):
    return cfg.tmp / NAME


def _redact(text):
    """Credentials in URLs, `name=secret` pairs and bearer tokens never reach the journal (it is handed around with the project)."""
    text = re.sub(r"(\w+://)[^/@\s]+@", r"\1***@", text or "")
    text = re.sub(r"(?i)\b(api[_-]?key|access[_-]?token|token|passw(?:or)?d|pwd|secret)=[^\s&;,'\"]+", r"\1=***", text)
    text = re.sub(r"(?i)\bauthorization:\s*\S+(\s+\S+)?", "Authorization: ***", text)
    return re.sub(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}", "Bearer ***", text)


def _one_line(value):
    return re.sub(r"[\r\n|]+", " ", str(value or "")).strip()[:40]


def _header(cfg):
    from . import __version__, presets
    try:
        mode = presets.detect(cfg)
    except Exception:
        mode = "?"
    return (f"# Flow issues journal\n\n"
            f"- project: {cfg.get('project', cfg.root.name)} | stack: {cfg.stack} | preset: {mode} | tools: {__version__} | started: {now()}\n"
            f"- append-only, written by the flow itself; kinds: ATTEMPT (a failed attempt), PASS (a passed step), STOP (the autopilot stopped, with its brief), "
            f"MODEL (a cloud model put on hold), CMD (a supervisor command and its exit code), INIT (init.ps1 failed), NOTE (a human note: cause / fix / lesson)\n"
            f"- read it top to bottom to reconstruct the run; send it back with the project so the template can learn from it\n\n")


def log(cfg, kind, text, step="", attempt=None, cause="", fix="", limit=ENTRY_LIMIT):
    """Append one entry. Never raises."""
    try:
        p = path(cfg)
        p.parent.mkdir(parents=True, exist_ok=True)
        new = not p.exists()
        text = re.sub(r"(?m)^(#{1,6}) ", r"\\\1 ", _redact(str(text)).strip())  # a body line must never look like an entry heading
        if len(text) > limit:
            text = text[:limit].rstrip() + f" ...[+{len(text) - limit} chars]"
        kind, step = _one_line(kind), _one_line(step)
        head = f"### {now()} | {kind}" + (f" | {step}" if step else "") + (f" | attempt {attempt}" if attempt not in (None, "") else "")
        body = head + "\n" + text + "\n"
        if cause:
            body += f"- cause: {_redact(str(cause))[:400]}\n"
        if fix:
            body += f"- fix: {_redact(str(fix))[:600]}\n"
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            if new:
                f.write(_header(cfg))
            f.write(body + "\n")
    except Exception:
        pass


def command(cfg, args, rc):
    """One CMD entry for a command that changes something (read-only commands are not journaled)."""
    try:
        c = getattr(args, "cmd", "")
        if c not in COMMANDS or (c == "preset" and not getattr(args, "apply", False)):
            return
        bits = []
        for k, v in sorted(vars(args).items()):
            if k in SKIP_ARGS or v in (None, False, "", []):
                continue
            bits.append(f"--{k.replace('_', '-')}" if v is True else f"{k}={v}")
        log(cfg, "CMD", f"flow {c} {' '.join(bits)} -> exit {rc}".replace("  ", " "), step=str(getattr(args, "id", "") or ""))
    except Exception:
        pass


def entries(cfg):
    try:
        text = path(cfg).read_text(encoding="utf-8")
    except OSError:
        return []
    return [m.group(1) for m in re.finditer(r"^### (.+)$", text, re.M)]


def summary(cfg, tail=12):
    """Bounded text: counts by kind and by step, the last entries' headings."""
    heads = entries(cfg)
    if not heads:
        return [f"ISSUES: none yet ({path(cfg)} is created at the first event)"]
    kinds, steps = {}, {}
    for h in heads:
        parts = [x.strip() for x in h.split("|")]
        if len(parts) < 2:
            continue
        kinds[parts[1]] = kinds.get(parts[1], 0) + 1
        if len(parts) > 2 and re.fullmatch(r"S\d+[a-z]*", parts[2]) and parts[1] in ("ATTEMPT", "STOP"):
            steps[parts[2]] = steps.get(parts[2], 0) + 1
    out = [f"ISSUES: {len(heads)} entries in {path(cfg)} (" + ", ".join(f"{k}={v}" for k, v in sorted(kinds.items())) + ")"]
    if steps:
        out.append("ISSUES: failures by step: " + ", ".join(f"{k}={v}" for k, v in sorted(steps.items(), key=lambda kv: -kv[1])[:8]))
    out += [f"  {h}" for h in heads[-max(1, int(tail)):]]
    return out


def issue_main(cfg, a):
    """flow issue TEXT [--kind K] [--step Sxx] [--cause C] [--fix F]: a human note in the journal."""
    kind = (a.kind or "NOTE").upper()
    if not re.fullmatch(r"[A-Z]{2,12}", kind):
        print("ISSUE: FAIL --kind must be 2-12 capital letters (NOTE, INIT, ...)")
        return 1
    log(cfg, kind, a.text, step=a.step or "", cause=a.cause or "", fix=a.fix or "", limit=STOP_LIMIT)
    print(f"ISSUE: logged to {path(cfg)}")
    return 0


def issues_main(cfg, a):
    p = path(cfg)
    if a.path:
        print(p)
        return 0
    if a.export:
        if not p.exists():
            print("ISSUES: nothing to export yet")
            return 1
        try:
            shutil.copyfile(p, a.export)
        except OSError as e:
            print(f"ISSUES: FAIL cannot write {a.export}: {e}")
            return 1
        print(f"ISSUES: copied to {a.export}")
        return 0
    print("\n".join(summary(cfg, a.tail)))
    return 0
