"""Step gates. verify_step() is used by the worker (self-check on `finish`) and by the autopilot (independent re-check)."""
import re
import shlex
import sys
from pathlib import Path

from . import gitx, mutate, proc, runstate, sizes, specs, static, testgate
from .steps import Steps
from .util import FLOW_RX, any_match, clip, glob_match, norm_rel, read_text_or

STRONG_SECRETS = [r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----", r"\bAKIA[0-9A-Z]{16}\b",
                  r"\bghp_[A-Za-z0-9]{30,}\b", r"\bxox[baprs]-[A-Za-z0-9-]{10,}"]
WEAK_SECRET = re.compile(r"(?i)\b(api[_-]?key|secret|passwd|password|token)\b\s*[:=]\s*[\"'][^\"'\s]{16,}[\"']")


BARE_RX = re.compile(r"^((?:check|sizes|lint|gates)\b.*)$")


def flow_argv(cfg, cmd):
    """`flow check ...` / `python AGENT/tools/flow.py check ...` / `check ...` -> argv of our CLI; None otherwise."""
    cmd = cmd.strip()
    m = FLOW_RX.match(cmd) or BARE_RX.match(cmd)
    if not m:
        return None
    toks = shlex.split(m.group(1), posix=not proc.IS_WIN)
    toks = [t[1:-1] if len(t) > 1 and t[0] == t[-1] and t[0] in "\"'" else t for t in toks]
    return [sys.executable, str(cfg.tools / "flow.py"), *toks]


FAIL_COUNTS = re.compile(r"tests=(\d+) failures=(\d+)")


def retryable(out):
    """A genuine test failure (tests ran, some failed) may be flaky; build errors and zero tests never are."""
    m = FAIL_COUNTS.search(out or "")
    return bool(m and int(m.group(1)) > 0 and int(m.group(2)) > 0)


def flaky_log(cfg, who, what, first_out):
    from .util import append_line, now
    first = next((l for l in (first_out or "").splitlines() if re.search(r"FAIL|Error|assert", l)), "")
    append_line(cfg.tmp / "flaky.log", f"{now()} {who} {what}: {first.strip()[:160]}")


def flaky_retries(cfg):
    try:
        return max(0, int(cfg.get("gates.flaky_retries", 1)))
    except (TypeError, ValueError):
        return 1


def check_with_retry(cfg, who, flt="", build=False, release=False):
    """run_check, repeated up to `gates.flaky_retries` times while it fails like a flaky test (some tests ran, some failed).
    Returns (result, flaky_flag); a genuine failure still fails after the last retry."""
    from .check import run_check
    r = run_check(cfg, flt, build, release)
    first = r
    for _ in range(flaky_retries(cfg)):
        if r.passed or not retryable(r.text()):
            break
        r = run_check(cfg, flt, build, release)
        if r.passed:
            flaky_log(cfg, who, f"check {flt or '(all)'}", first.text())
            return r, True
    return first if not r.passed else r, False


def run_command(cfg, cmd, timeout=1800):
    argv = flow_argv(cfg, cmd)
    env = proc.make_env(cfg.env())
    if argv:
        return proc.run(argv, cfg.root, timeout, env)
    return proc.run(cmd, cfg.root, timeout, env, shell=True)


def static_gates(cfg, step, changed, wide=False):
    """Protected files, Files-list discipline, file-count limit, secrets. Returns list of failure strings.
    wide: an escalation after a SPEC/ENV diagnosis may change files outside the Files list (no file-count limit); protected and
    hard-protected paths, Touch-not, the spec tests and the secret scan still apply."""
    fails = []
    allowed = list(step.files()) if step else []
    spec_paths = list(step.spec_tests()) if step else []
    allowed += spec_paths
    hard, prot = cfg.hard_protected(), cfg.protected()
    strict = cfg.data.get("strict_files", True) and bool(allowed) and not wide
    n_code = 0
    for rel in changed:
        if rel.startswith("tmp/"):
            continue
        in_files = any_match(rel, allowed)
        if any_match(rel, hard):
            fails.append(f"GATE FAIL: hard-protected path touched: {rel}")
        elif any_match(rel, prot) and not in_files:
            fails.append(f"GATE FAIL: protected file touched: {rel}")
        elif strict and not in_files:
            fails.append(f"GATE FAIL: file outside the step's Files list: {rel}")
        elif step and any(glob_match(rel, t) for t in step.touch_not()):
            fails.append(f"GATE FAIL: file listed in Touch-not changed: {rel}")
        if wide and not in_files and _is_test_path(cfg, rel):  # wide scope fixes code, never another step's tests (nor deletes them)
            fails.append(f"GATE FAIL: test file outside the step's Files changed or deleted (not allowed even in wide scope): {rel}")
        if rel not in spec_paths:
            n_code += 1
    if step:
        fails += [f"GATE FAIL: spec test modified or missing: {rel} (it is read-only; make the code pass it)"
                  for rel in specs.tampered(cfg, step)]
    limit = cfg.data["limits"]["max_files_per_step"]
    if step and n_code > limit and not wide:
        fails.append(f"GATE FAIL: {n_code} files changed > max {limit} per step")
    fails += secret_gate(cfg, changed)
    return fails


def _is_test_path(cfg, rel):
    from .lint import is_test_path  # lazy: lint imports this package's helpers
    return is_test_path(cfg, rel)


def secret_gate(cfg, changed):
    fails = []
    values = []
    for src in cfg.get("gates.secrets.values_from", []):
        m = re.search(src.get("regex", ""), read_text_or(cfg.root / src.get("file", "")), re.M) if src.get("regex") else None
        if m and m.groups() and m.group(1):
            values.append(m.group(1))
    files = list(changed)
    if values:
        files = sorted(set(files) | set(gitx.git(cfg.root, "ls-files").stdout.splitlines()))
    for rel in files:
        p = cfg.root / rel
        if not p.is_file() or p.stat().st_size > 1_000_000 or any_match(rel, ["**/bin/**", "**/obj/**", ".git/"]):
            continue
        text = read_text_or(p)
        if "\0" in text:
            continue
        if any(re.search(r, text) for r in STRONG_SECRETS) or any(v in text for v in values):
            fails.append(f"GATE FAIL: secret found in {rel} (value not shown)")
    return fails


# A comment in which the author admits the code is not the real thing ("simplified comparison ... we'll assume"): the stub-as-implementation
# failure of small models. Language-independent; shows up as a RISK so the review looks at it (a profile's risk_rx can add more).
STUB_ADMISSION = re.compile(r"(?://|#|/\*|--|<!--)[^\n]*\b(?:simplif(?:y|ied|ication)|for now|we'?ll assume|we assume|placeholder|stub(?:bed)?|"
                            r"not (?:yet )?implemented|temporary (?:fix|solution|implementation)|hack)\b", re.I)


def risk_warnings(cfg, changed, limit=15):
    rx = list(cfg.prof("risk_rx", [])) + list(cfg.get("gates.risk_rx", []))
    out = []
    for rel in changed:
        p = cfg.root / rel
        if not p.is_file() or rel.startswith(("tmp/", "AGENT/")):
            continue
        for n, ln in enumerate(read_text_or(p).splitlines(), 1):
            if any(re.search(r, ln) for r in rx):
                out.append(f"RISK: {rel}:{n}: {ln.strip()[:100]}")
            elif STUB_ADMISSION.search(ln):
                out.append(f"RISK: {rel}:{n}: stub admitted in a comment: {ln.strip()[:90]}")
            if len(out) >= limit:
                return out
        if WEAK_SECRET.search(read_text_or(p)):
            out.append(f"RISK: {rel}: possible hard-coded credential literal")
    return out


def filter_targets_new_file(cfg, step, cmd):
    """True when `cmd` filters on a file the step is about to CREATE (listed in Files, absent now): zero tests is then the correct red state,
    not a wrong-reason failure (e.g. `dotnet test` says "No test matches the given testcase filter")."""
    m = re.search(r"--filter\s+(\S+)", cmd)
    if not m or not step:
        return False
    flt = m.group(1).strip("\"'").replace("\\", "/")
    base = flt.rsplit("/", 1)[-1]
    # a path (tests/FooTests.cs), a file stem (FooTests), a qualified class (Acme.Tests.FooTests) or a dotnet expression (FullyQualifiedName~FooTests)
    names = {base, base.rsplit(".", 1)[0], base.split("~")[-1], base.split("=")[-1]}
    names |= {n.rsplit(".", 1)[-1] for n in names}
    for f in step.files():
        if "*" in f:
            continue
        fname = f.replace("\\", "/").rsplit("/", 1)[-1]
        same = norm_rel(f) == norm_rel(flt) or fname in names or fname.rsplit(".", 1)[0] in names
        if same and not (cfg.root / f).exists():
            return True
    return False


VACUOUS = ("spec tests already PASS before implementation", "all Accept commands already PASS before implementation")


def only_vacuous(msg):
    """True when a failed red-check (its message) only says that the tests already PASS - no broken / wrongly failing test among them."""
    problems = [p.strip() for p in str(msg).split(": ", 1)[-1].split("; ") if p.strip()]
    return bool(problems) and all(p.startswith(VACUOUS) for p in problems)


def run_vacuous(cfg, steps):
    """autopilot.vacuous_red_check = "run" (any case) AND at least one step is done: only then can an earlier step have implemented it
    (before the first step a test that already passes is a planner error, never "done elsewhere")."""
    return str(cfg.get("autopilot.vacuous_red_check", "stop") or "").strip().lower() == "run" and bool(steps.done_ids())


def red_check(cfg, step):
    """Acceptance commands and spec tests must FAIL on the tree before the worker starts (else they are vacuous)."""
    problems, notes = [], []
    cmds = step.accept()
    if cmds:
        codes = [run_command(cfg, c, 600)[0] for c in cmds]
        if all(c == 0 for c in codes):
            problems.append(f"all Accept commands already PASS before implementation ({step.id}) - the acceptance test is vacuous")
        else:
            notes.append(f"acceptance fails before implementation ({codes})")
    if step.spec_tests():
        before = specs.snapshot(cfg, step)  # a finished step's spec tests are committed files: they must survive the check
        try:
            specs.install(cfg, step)
            for c in step.commands():
                if flow_argv(cfg, c) is None or not re.search(r"\bcheck\b", c):
                    continue
                code, out = run_command(cfg, c, 600)
                legit = retryable(out) or re.search(r"build/setup failed|cannot find symbol|error CS\d+|error\[E\d+\]|SyntaxError|undefined: ", out) \
                    or ("zero tests executed" in out and filter_targets_new_file(cfg, step, c))
                if code == 0:
                    problems.append(f"spec tests already PASS before implementation ({step.id}): they check nothing new")
                elif not legit:
                    problems.append(f"spec tests fail for the wrong reason ({step.id}): " + (out.strip().splitlines() or ["no output"])[-1][:140])
                else:
                    notes.append("spec tests fail before implementation")
        finally:
            specs.restore(cfg, before)
    if not cmds and not step.spec_tests():
        return True, "red-check: step has no Accept command and no Spec-tests"
    if problems:
        return False, "red-check: " + "; ".join(problems)
    return True, "red-check ok: " + "; ".join(notes)


def verify_step(cfg, step, base="HEAD", build=False, release=False, regression=True, wide=False):
    """Run every gate for a step. Returns (ok, report_text)."""
    rep, ok = [], True
    changed = gitx.changed_files(cfg.root, base)
    carried = runstate.preexisting(cfg, step.id, changed) if step else []
    if carried:
        changed = [c for c in changed if c not in carried]
    rep.append(f"changed files: {len(changed)}")
    if carried:
        rep.append(f"not judged (already modified before the worker session started, unchanged since): {', '.join(carried[:6])}"
                   + (" ..." if len(carried) > 6 else "") + " - commit them separately")

    def fail(msg):
        nonlocal ok
        ok = False
        rep.append(msg)

    if wide:
        rep.append("scope: wide (escalation after a SPEC/ENV blocker): files outside the step's Files list are allowed")
    for f in static_gates(cfg, step, changed, wide):
        fail(f)
    if not ok:
        return False, "\n".join(rep)

    buf = []
    if sizes.run_sizes(cfg, say=buf.append) != 0:
        fail("\n".join(buf[-8:]))
        return False, "\n".join(rep)

    st, lines = static.run_static(cfg, changed)
    if st == "fail":
        fail("GATE: " + "\n".join(lines[:12]))
        return False, "\n".join(rep)
    rep.extend(lines)

    executed, per_cmd = None, {}  # tests run by each (distinct) check command: a step may have one `flow check --filter` per test file
    for c in (step.commands() if step else []):
        code, out = run_command(cfg, c)
        is_check = flow_argv(cfg, c) is not None and re.search(r"\bcheck\b", c) is not None
        if is_check:
            first_out = out
            for _ in range(flaky_retries(cfg)):
                if not (code != 0 or "RESULT: PASS" not in out) or not retryable(out):
                    break
                code2, out2 = run_command(cfg, c)
                if code2 == 0 and "RESULT: PASS" in out2:
                    flaky_log(cfg, step.id if step else "adhoc", c, first_out)
                    rep.append(f"RISK: flaky: `{c}` failed and passed on a rerun (tmp/flow/flaky.log)")
                    code, out = code2, out2
                    break
                out = out2 if retryable(out2) else out
        rep.append(f"$ {c}\n{clip(out, 800, 2200)}")
        if code != 0 or (is_check and "RESULT: PASS" not in out):
            fail(f"GATE: verification command failed: {c}")
            return False, "\n".join(rep)
        if is_check:
            m = re.search(r"RESULT: PASS .*?tests=(\d+)", out)
            if m:
                per_cmd[c] = int(m.group(1))
    if per_cmd:
        executed = sum(per_cmd.values())  # `testgate.analyze` adds up the cases of ALL changed test files: the executed tests are added up too
    good, msgs = testgate.analyze(cfg, step, changed, executed, base)
    rep.extend(msgs)
    if not good:
        return False, "\n".join(rep)

    if step:
        tests_txt = "\n".join(read_text_or(cfg.root / r) for r in testgate.test_files(cfg, changed))
        miss = testgate.missing_guard_tokens(step.guard_tokens(), tests_txt)
        if miss:
            fail("GATE: changed test sources must contain guard tokens: " + ", ".join(miss))
            return False, "\n".join(rep)
        for c in step.accept():
            code, out = run_command(cfg, c, 600)
            rep.append(f"$ {c}\n{clip(out, 600, 1500)}")
            if code != 0:
                fail(f"GATE: acceptance command failed: {c}")
                return False, "\n".join(rep)

    if mutate.mode_of(cfg) != "off":
        mres = mutate.run(cfg, step, changed)
        if mres.failed:
            fail("\n".join(mres.lines))
            return False, "\n".join(rep)
        rep.extend(mres.lines or ([mres.skipped] if mres.skipped else []))

    if regression:
        r, flaky = check_with_retry(cfg, step.id if step else "adhoc", "", build, release)
        if flaky:
            rep.append("RISK: flaky: full regression failed once and passed on rerun (tmp/flow/flaky.log)")
        rep.append("$ full regression\n" + clip(r.text(), 600, 1800))
        if not r.passed:
            fail("GATE: full regression failed (earlier tests broke)")
            return False, "\n".join(rep)
    rep.extend(risk_warnings(cfg, changed))
    return ok, "\n".join(rep)


def gates_main(cfg, args):
    steps = Steps.load(cfg.steps_file)
    sid = args.id or steps.next_id()
    step = steps.get(sid) if sid else None
    ok, rep = verify_step(cfg, step, args.since, args.build, args.release)
    print(rep)
    out = cfg.tmp / f"{sid or 'adhoc'}-gates.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(rep, encoding="utf-8")
    print("GATES: PASS" if ok else "GATES: FAIL")
    return 0 if ok else 1
