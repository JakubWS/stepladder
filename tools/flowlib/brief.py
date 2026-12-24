"""Token economy for the supervisor: bounded, machine-built digests so the expensive model never reads raw logs/diffs.

  flow brief  [Sxx]   why did the step fail: class, first errors, source windows, last diff stat, next action
  flow digest [Sxx]   review packet of a finished step: files +/-, tests, attempts, gates, review, RISK, ATTENTION
  flow resume         handoff packet for a FRESH supervisor session (phase, progress, blocker, spending)
  flow manual [topic] only the part of SUPERVISOR.md that matters now (instead of the whole file)

Everything here is deterministic (no model call) and size-capped. `attention()` is also the policy that decides
whether the autopilot spends reviewer tokens on a step (reviewer.when = "risk").
"""
import re

from . import gitx, llm, triage
from .steps import Steps
from .util import read_text_or

def cut(text, n):
    """Hard cap at n characters (keeps the head, marks the cut)."""
    return text if len(text) <= n else text[:max(0, n - 12)] + " ...[cut]"


CLASS_ACTION = {
    "mutation": "the tests do not notice small bugs: add exact-value asserts for the surviving mutants (listed in the report)",
    "context": "the step needs too much context: split it, or point Read to smaller pattern files (raise worker.num_ctx only if VRAM allows)",
    "turn_limit": "split the step (flow split) and add the exact pattern path to Read",
    "stuck": "split the step; put the exact failing signature/value into the step text",
    "compile": "read the real API/signature and write it into the step (or into AGENT/spec/)",
    "test_fail": "compare the failing assert with the step's Tests values; fix the step text or the code (1-10 lines yourself)",
    "weak_tests": "check the test diff; keep Guard tokens; HINTS gets the standard line automatically",
    "outside_files": "the plan lacks a file: add it to Files (if legitimate) or tell the worker to stay in scope",
    "protected": "the step needs a build/config change: do it yourself, then resume",
    "no_tests": "the step must name the test file in Files and list >= 3 numbered cases",
    "sizes": "split the file/function; refactor step first if the file is already long",
    "no_tool_calls": "check the worker model template (flow doctor --probe)",
    "timeout": "look for an infinite loop / blocking call in the new code",
    "review": "read the MUST finding (file:line) and fix it yourself if it is 1-10 lines",
    "acceptance": "run the Accept script by hand; the step or the script is wrong",
    "other": "read the first error in the attempt log",
}

# a path of a log line: relative, or absolute with a Windows drive (`C:\Users\jan\proj\src\Foo.cs(12,5): error CS1061` of dotnet/MSBuild; spaces are
# allowed there because the drive anchors the start of the path)
_PATH = r"(?:[A-Za-z]:[\\/][\w .\\/-]+?|[\w./\\-]+)"
_REFS = [re.compile(rf"({_PATH}\.\w{{1,5}}):(\d+)"), re.compile(r'File "([^"]+)", line (\d+)'),
         re.compile(rf"({_PATH}\.\w{{1,5}})\((\d+)[,)]")]
_ERR = re.compile(r"error|FAIL|assert|Exception|Traceback|panic|TOO LONG|GATE", re.I)


# ------------------------------------------------------------------ diff helpers
def diff_stats(diff):
    """{path: {"add": n, "del": n, "new": bool}} from unified diff text."""
    stats, cur = {}, None
    for ln in (diff or "").splitlines():
        m = re.match(r"^diff --git a/(.+?) b/(.+)$", ln)
        if m:
            cur = stats.setdefault(m.group(2), {"add": 0, "del": 0, "new": False})
        elif cur is None:
            continue
        elif ln.startswith("new file mode"):
            cur["new"] = True
        elif ln.startswith("+") and not ln.startswith("+++"):
            cur["add"] += 1
        elif ln.startswith("-") and not ln.startswith("---"):
            cur["del"] += 1
    return stats


def stats_line(stats, limit=8):
    items = [f"{p} +{s['add']} -{s['del']}{' new' if s['new'] else ''}" for p, s in sorted(stats.items())]
    more = f" (+{len(items) - limit} more)" if len(items) > limit else ""
    return " | ".join(items[:limit]) + more if items else "(no changes)"


def attention(cfg, step, stats, risks, attempt_no=1, role="worker", checkpoint=False):
    """Reasons why a finished step deserves a reviewer/supervisor look. Empty list = mechanically clean."""
    rc = cfg.data["reviewer"]
    out = []
    if role == "escalation":
        out.append("written by the escalation model (a fixer must not be its own reviewer)")
    if attempt_no > 1:
        out.append(f"needed {attempt_no} attempts")
    if risks:
        out.append(f"{len(risks)} RISK line(s)")
    add, rem = sum(s["add"] for s in stats.values()), sum(s["del"] for s in stats.values())
    if add > int(rc.get("risk_added_lines", 80)):
        out.append(f"large change: +{add} lines")
    if rem > int(rc.get("risk_removed_lines", 15)):
        out.append(f"removes existing code: -{rem} lines")
    if len(stats) > int(rc.get("risk_files", 4)):
        out.append(f"{len(stats)} files changed")
    if checkpoint:
        out.append("checkpoint step")
    if step is not None and step.kind() in ("refactor", "ui", "fix"):
        out.append(f"kind={step.kind()}")
    return out


def should_review(cfg, step, stats, risks, attempt_no, role, checkpoint):
    """(bool, reason) - the autopilot's policy for spending reviewer tokens."""
    when = cfg.get("reviewer.when", "risk")
    if cfg.get("reviewer.mode") == "none" or when == "never":
        return False, "reviewer disabled"
    if when == "always":
        return True, "policy=always"
    why = attention(cfg, step, stats, risks, attempt_no, role, checkpoint)
    return (True, "; ".join(why)) if why else (False, "no risk signals")


# ------------------------------------------------------------------ failure brief
def rel_in_root(path, root):
    """The project-relative path (forward slashes) that a path of a log line names, or None when it names something outside `root`: another
    directory, a `..` escape. A Windows path (drive letter) is compared without regard to case (`c:\\Users\\Jan` is `C:\\Users\\jan`)."""
    p, r = str(path).replace("\\", "/"), str(root).replace("\\", "/").rstrip("/")
    windows = bool(re.match(r"[A-Za-z]:/", p) or re.match(r"[A-Za-z]:/", r))
    if re.match(r"[A-Za-z]:/", p) or p.startswith("/"):  # absolute: it must lie under the root
        a, b = (p.lower(), r.lower()) if windows else (p, r)
        if not a.startswith(b + "/"):
            return None
        p = p[len(r) + 1:]
    parts = [x for x in p.split("/") if x not in ("", ".")]
    return None if ".." in parts or not parts else "/".join(parts)


def _window(cfg, rel, line, radius=4):
    p = cfg.root / rel
    try:
        p.resolve().relative_to(cfg.root.resolve())  # a symlink must not lead out of the project either
    except (ValueError, OSError):
        return None
    if not p.is_file():
        return None
    lines = read_text_or(p).splitlines()
    if not 1 <= line <= len(lines):
        return None
    lo, hi = max(1, line - radius), min(len(lines), line + radius)
    body = "\n".join(f"{'>' if n == line else ' '}{n:>4}: {lines[n - 1][:140]}" for n in range(lo, hi + 1))
    return f"--- {rel}:{line}\n{body}"


def code_windows(cfg, text, limit=3):
    seen, out = set(), []
    for rx in _REFS:
        for path, line in rx.findall(text or ""):
            rel = rel_in_root(path, cfg.root)
            if not rel or rel.startswith(("tmp/", "AGENT/")) or (rel, line) in seen:
                continue
            w = _window(cfg, rel, int(line))
            if w:
                seen.add((rel, line))
                out.append(w)
            if len(out) >= limit:
                return out
    return out


def _latest(cfg, pattern):
    files = sorted(cfg.tmp.glob(pattern), key=lambda p: p.stat().st_mtime) if cfg.tmp.exists() else []
    return files[-1] if files else None


def failure_brief(cfg, sid, max_chars=3500):
    from .state import read_attempts
    log, gates = _latest(cfg, f"{sid}-attempt*.log"), cfg.tmp / f"{sid}-gates.txt"
    text = ""
    if gates.exists() and (not log or gates.stat().st_mtime >= log.stat().st_mtime - 1):
        text += read_text_or(gates) + "\n"
    if log:
        text += read_text_or(log)[-2500:]
    if not text.strip():
        return [f"BRIEF {sid}: nothing recorded yet (no attempt log / gates report in tmp/flow/)"]
    cls = triage.classify(text)
    rows = [r for r in read_attempts(cfg) if r["step"] == sid][-4:]
    out = [f"BRIEF {sid}: class={cls}"]
    if rows:
        out.append("ATTEMPTS: " + "; ".join(f"#{r['attempt']} {r['role']} {r['status']}/{r['class'] or '-'} {r['turns']}t" for r in rows))
    errs = [cut(l.strip(), 160) for l in text.splitlines() if _ERR.search(l)][:8]
    if errs:
        out.append("FIRST ERRORS:\n" + "\n".join("  " + e for e in errs))
    wins = code_windows(cfg, text)
    if wins:
        out.append("CODE:\n" + "\n".join(wins))
    diff = _latest(cfg, f"{sid}-attempt*.diff")
    if diff:
        out.append("LAST ATTEMPT TOUCHED: " + stats_line(diff_stats(read_text_or(diff))))
        n = re.search(r"attempt(\d+)\.diff$", diff.name)
        if n and (cfg.tmp / f"{sid}-attempt{n.group(1)}-work" / "files").is_dir():
            out.append(f"FULL WORK SAVED: tmp/flow/{sid}-attempt{n.group(1)}-work/ (files/, work.patch); restore with `flow recover {sid} --apply` "
                       f"(the .diff is clipped: never recover from it)")
    note = _latest(cfg, f"{sid}-attempt*.note.md")
    if note:
        out.append("NOTE GIVEN TO THE WORKER: " + cut(read_text_or(note).replace("\n", " "), 400))
    out.append(f"ACTION: {CLASS_ACTION.get(cls, CLASS_ACTION['other'])}")
    if log:
        out.append(f"RAW (only if the above is not enough): {log.relative_to(cfg.root).as_posix()}")
    return cut("\n".join(out), max_chars).split("\n")


def brief_main(cfg, args):
    sid = args.id or (Steps.load(cfg.steps_file).next_id() if cfg.steps_file.exists() else None)
    if not sid:
        print("BRIEF: no step")
        return 1
    print("\n".join(failure_brief(cfg, sid, args.max_chars)))
    return 0


# ------------------------------------------------------------------ digest of a finished step
def step_diff(cfg, sid):
    """(diff_text, source): working tree if dirty, else the commit 'Sxx: ...'."""
    if gitx.has_head(cfg.root) and not gitx.is_clean(cfg.root):
        return gitx.full_diff(cfg.root, "HEAD"), "working tree vs HEAD"
    r = gitx.git(cfg.root, "log", "-n1", "--format=%H", "--extended-regexp", f"--grep=^{re.escape(sid)}: ")
    h = r.stdout.strip()
    if not h:
        return "", "no changes and no commit for this step"
    parent = gitx.git(cfg.root, "rev-parse", "--verify", "-q", f"{h}^").returncode == 0
    d = gitx.git(cfg.root, "diff", f"{h}^", h).stdout if parent else gitx.git(cfg.root, "show", "--format=", h).stdout
    return d, f"commit {h[:8]}"


def digest(cfg, sid, max_chars=3000):
    from .state import read_attempts
    steps = Steps.load(cfg.steps_file)
    step = steps.get(sid)
    if not step:
        return [f"DIGEST: no such step {sid}"], 1
    diff, source = step_diff(cfg, sid)
    stats = {k: v for k, v in diff_stats(diff).items() if not k.startswith(("AGENT/", "tmp/"))}  # bookkeeping is noise
    gates_txt = read_text_or(cfg.tmp / f"{sid}-gates.txt")
    risks = [l for l in gates_txt.splitlines() if l.startswith("RISK:")]
    rows = [r for r in read_attempts(cfg) if r["step"] == sid]
    last = rows[-1] if rows else None
    m = re.findall(r"RESULT: PASS .*?tests=(\d+)", gates_txt)
    out = [f"DIGEST {sid} {step.title} [{source}]", "FILES: " + stats_line(stats)]
    out.append(f"TESTS: executed={m[0] if m else '?'} required>={step.need_tests()} cases_listed={step.test_cases()}")
    if rows:
        out.append("ATTEMPTS: " + ", ".join(f"{r['role']}:{r['status']}" + (f"/{r['class']}" if r["class"] else "") for r in rows[-4:])
                   + f" turns={sum(r['turns'] for r in rows)}")
    failed_gate = re.search(r"^GATE(?!S: PASS)", gates_txt, re.M)
    out.append("GATES: " + ("FAIL" if failed_gate else ("PASS" if gates_txt else "no report")))
    rev = read_text_or(cfg.tmp / f"{sid}-review.txt").splitlines()
    out.append("REVIEW: " + (cut("; ".join(rev[:4]), 300) if rev else "not run"))
    out += [cut(r, 160) for r in risks[:5]]
    why = attention(cfg, step, stats, risks, last["attempt"] if last else 1, last["role"] if last else "worker")
    out += [f"ATTENTION: {w}" for w in why]
    out.append(f"DIGEST: {'ATTENTION ' + str(len(why)) if why else 'CLEAN (no need to read the diff)'}")
    return cut("\n".join(out), max_chars).split("\n"), 0


def digest_main(cfg, args):
    sid = args.id
    if not sid:
        steps = Steps.load(cfg.steps_file)
        done = steps.done_ids()
        dirty = gitx.has_head(cfg.root) and not gitx.is_clean(cfg.root)
        sid = steps.next_id() if dirty else (done[-1] if done else steps.next_id())
    lines, code = digest(cfg, sid, args.max_chars)
    print("\n".join(lines))
    return code


# ------------------------------------------------------------------ token meter
def usage_lines(cfg):
    rows = llm.read_usage(cfg.tmp / "llm-usage.jsonl")
    if not rows:
        return []
    agg = {}
    for r in rows:
        k = (r.get("role", "?"), r.get("purpose") or "-")
        a = agg.setdefault(k, [0, 0, 0, True])
        a[0] += 1
        a[1] += r["in"]
        a[2] += r["out"]
        a[3] = a[3] and r.get("exact", False)
    out = ["LLM TOKENS (role/purpose):"]
    for (role, purpose), (n, i, o, exact) in sorted(agg.items()):
        out.append(f"  {role}/{purpose}: {n} calls, in={i} out={o}{'' if exact else ' (estimated)'}")
    sup = sum(r["in"] + r["out"] for r in rows if r.get("role") in llm.SUPERVISOR_ROLES)
    budget = int(cfg.get("supervisor.budget_tokens") or 0)
    out.append(f"SUPERVISOR TOKENS (headless): {sup}" + (f" of budget {budget}" if budget else " (no budget set)"))
    return out


# ------------------------------------------------------------------ resume (fresh-session handoff)
def resume_lines(cfg):
    from .state import phase
    ph = phase(cfg)
    out = [f"PHASE: {ph['phase']}", f"DO: {ph['do']}"]
    if ph["cmd"]:
        out.append(f"CMD: {ph['cmd']}")
    if cfg.steps_file.exists():
        steps = Steps.load(cfg.steps_file)
        nxt = steps.next_id()
        title = steps.get(nxt).title if nxt and steps.get(nxt) else "-"
        out.append(f"PROGRESS: {len(steps.done_ids())}/{len(steps.index)} done; next={nxt or '-'} {title}")
    from .runstate import summary_line
    out.append(summary_line(cfg))
    if ph["phase"] == "BLOCKED":
        from .state import unblock_lines
        out += unblock_lines(cfg)
    log = [l for l in read_text_or(cfg.agent / "LOG.md").splitlines() if l.strip()][-3:]
    if log:
        out.append("LOG (last 3):\n" + "\n".join("  " + cut(l, 160) for l in log))
    stop = read_text_or(cfg.agent / "AUTOPILOT_STOP.md")
    if stop.strip():
        out.append("BLOCKER:\n" + cut("\n".join("  " + l for l in stop.splitlines() if l.strip()), 900))
    dev = [l for l in read_text_or(cfg.agent / "DEVIATIONS.md").splitlines() if l.strip() and not l.startswith("#")][-3:]
    if dev:
        out.append("DEVIATIONS (last 3):\n" + "\n".join("  " + cut(l, 160) for l in dev))
    if gitx.is_repo(cfg.root) and gitx.has_head(cfg.root):
        dirty = gitx.dirty_summary(cfg.root, 5)
        out.append("TREE: clean" if not dirty else "TREE: dirty -> " + "; ".join(d.strip() for d in dirty))
    out += usage_lines(cfg)[-1:]
    out.append("MANUAL: flow manual   (only the sections you need now; do not read SUPERVISOR.md whole)")
    return out


def resume_main(cfg, args):
    print("\n".join(resume_lines(cfg)))
    return 0


# ------------------------------------------------------------------ manual (sections of SUPERVISOR.md)
def _slug(title):
    return re.sub(r"\s+", "-", re.sub(r"[^a-z0-9 ]+", "", title.lower()).strip())


def manual_sections(text):
    """[(slug, title, body)] split on '## ' headings; the part before the first heading is the preamble."""
    parts, cur = [], ["", "preamble", []]
    for ln in text.splitlines():
        if ln.startswith("## "):
            parts.append(cur)
            title = ln[3:].strip()
            cur = [_slug(title), title, [ln]]
        else:
            cur[2].append(ln)
    parts.append(cur)
    return [(s, t, "\n".join(b).rstrip()) for s, t, b in parts if "".join(b).strip()]


def manual_text(cfg, topic=""):
    from .state import phase
    secs = manual_sections(read_text_or(cfg.agent / "SUPERVISOR.md"))
    if not secs:
        return "MANUAL: AGENT/SUPERVISOR.md is missing"
    if not topic:
        ref = phase(cfg)["read"]
        topic = ref.split("#", 1)[1] if "SUPERVISOR.md#" in ref else ("planning" if "PLANNER" in ref else "")
    topic = topic.lower().lstrip("#")
    always = [b for s, t, b in secs if s.startswith("0-prime") or t == "preamble"]
    if not topic:
        return "\n\n".join(always) + "\n\nMANUAL topics: " + ", ".join(s for s, _, _ in secs if s and not s.startswith("0-"))
    hit = [b for s, t, b in secs if s == topic or s.startswith(topic) or topic in s]
    if not hit:
        return f"MANUAL: no section matches '{topic}'. Topics: " + ", ".join(s for s, _, _ in secs if s)
    extra = "\n\n(Write the plan following AGENT/PLANNER.md - read it now.)" if topic == "planning" else ""
    return "\n\n".join(always + hit) + extra


def manual_main(cfg, args):
    print(manual_text(cfg, args.topic or ""))
    return 0
