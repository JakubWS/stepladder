"""Mutation gate: do the step's tests notice when the new code is wrong?

For the source lines a step added/changed, the gate builds small deterministic mutants (== <-> !=, < <-> <=, + <-> -, and <-> or,
True <-> False, n -> n+1, ...), runs the step's test command against each one and counts:
  killed   - the tests failed            (good: the tests check something)
  survived - the tests still passed      (bad: the tests would not notice that bug)
  invalid  - the mutant does not compile / parse (ignored)
score = killed / (killed + survived). Surviving mutants are printed as exact file:line patches, which is also the best possible
hint for the worker ("a test must tell `a + b` from `a - b`").

Modes (mutation.mode): off | warn (RISK line -> ATTENTION in digest/review policy) | fail (GATE FAIL below min_score) | auto
(= profile default: warn for interpreted stacks, off for compiled ones, where every mutant costs a build).
Safety: originals are backed up to tmp/flow/mutate/ before the first mutation and restored after every mutant;
restore_leftovers() undoes an interrupted run (autopilot recovery and the next `flow mutate` call it first).
"""
import hashlib
import json
import re
import time

from . import gitx
from .check import run_check
from .lint import is_test_path
from .util import norm_rel

COMMENT_STARTS = ("#", "//", "/*", "*", "--", ";")
INVALID_RX = re.compile(r"SyntaxError|IndentationError|TabError|error CS\d+|error\[E\d+\]|error TS\d+|cannot find symbol|"
                        r"compilation failed|does not compile|build failed|parse error", re.I)
STR_RX = re.compile(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`")

# (name, regex on the string-masked line, replacement)
OPS = [
    ("== -> !=", r"(?<![=!<>+\-*/%&|^])==(?!=)", "!="),
    ("!= -> ==", r"!=(?!=)", "=="),
    ("<= -> <", r"<=", "<"),
    (">= -> >", r">=", ">"),
    ("< -> <=", r"(?<![<\-=])<(?![<=\-])", "<="),
    ("> -> >=", r"(?<![>\-=])>(?![>=])", ">="),
    ("+ -> -", r"(?<=\S) \+ (?=\S)", " - "),
    ("- -> +", r"(?<=\S) - (?=\S)", " + "),
    ("* -> /", r"(?<=\S) \* (?=\S)", " / "),
    ("and -> or", r"\band\b", "or"),
    ("or -> and", r"\bor\b", "and"),
    ("&& -> ||", r"&&", "||"),
    ("|| -> &&", r"\|\|", "&&"),
    ("True -> False", r"\bTrue\b", "False"),
    ("False -> True", r"\bFalse\b", "True"),
    ("true -> false", r"\btrue\b", "false"),
    ("false -> true", r"\bfalse\b", "true"),
]
NUM_RX = re.compile(r"(?<![\w.])(\d+)(?![\w.])")


class Result:
    def __init__(self):
        self.lines, self.failed, self.skipped = [], False, ""
        self.killed = self.survived = self.invalid = 0

    @property
    def valid(self):
        return self.killed + self.survived

    @property
    def score(self):
        return self.killed / self.valid if self.valid else 1.0


def mode_of(cfg):
    mode = cfg.get("mutation.mode", "auto")
    if mode == "auto":
        mode = cfg.prof("mutation_default") or "off"
    return mode


# ---------------------------------------------------------------- backup / restore
def _dir(cfg):
    d = cfg.tmp / "mutate"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _backup(cfg, rel, data):
    d = _dir(cfg)
    name = hashlib.sha1(rel.encode()).hexdigest()[:12] + ".orig"
    (d / name).write_bytes(data)
    man = d / "manifest.json"
    cur = json.loads(man.read_text(encoding="utf-8")) if man.exists() else {}
    cur[rel] = name
    man.write_text(json.dumps(cur), encoding="utf-8")


def restore_leftovers(cfg, say=print):
    """Undo an interrupted mutation run (a mutant may still be on disk). Returns the number of restored files."""
    d = cfg.tmp / "mutate"
    man = d / "manifest.json"
    if not man.exists():
        return 0
    n = 0
    try:
        for rel, name in json.loads(man.read_text(encoding="utf-8")).items():
            src = d / name
            if src.exists():
                (cfg.root / rel).write_bytes(src.read_bytes())
                src.unlink()
                n += 1
    except (OSError, ValueError):
        pass
    try:
        man.unlink()
    except OSError:
        pass
    if n:
        say(f"RECOVERY: restored {n} file(s) from an interrupted mutation run")
    return n


# ---------------------------------------------------------------- candidates
def changed_line_numbers(cfg, rel, n_lines):
    tracked = rel in gitx.git(cfg.root, "ls-files", "--", rel).stdout.splitlines()
    if not tracked or not gitx.has_head(cfg.root):
        return set(range(1, n_lines + 1))
    out = set()
    for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", gitx.git(cfg.root, "diff", "-U0", "HEAD", "--", rel).stdout, re.M):
        start, cnt = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
        out.update(range(start, start + cnt))
    return out


def _mask(line):
    return STR_RX.sub(lambda m: " " * len(m.group(0)), line)


def _code_part(masked, raw):
    """Cut an inline comment off (works on the string-masked text)."""
    cut = len(masked)
    for tok in ("#", "//"):
        i = masked.find(tok)
        if i != -1:
            cut = min(cut, i)
    return masked[:cut]


def mutants_of_line(cfg, line, extra_ops=()):
    """[(op_name, start, end, replacement)] for one source line."""
    if line.lstrip().startswith(COMMENT_STARTS):
        return []
    masked = _code_part(_mask(line), line)
    out = []
    for name, rx, repl in list(OPS) + [(f"custom {r}", r, rep) for r, rep in extra_ops]:
        for m in re.finditer(rx, masked):
            out.append((name, m.start(), m.end(), repl))
    for m in NUM_RX.finditer(masked):
        n = int(m.group(1))
        out.append((f"{n} -> {n + 1}", m.start(1), m.end(1), str(n + 1)))
    return out[:6]


def collect(cfg, files):
    extra = [tuple(x) for x in (cfg.prof("mutation_ops", []) + cfg.get("mutation.ops", []))]
    cands = []
    for rel in files:
        raw = (cfg.root / rel).read_bytes().decode("utf-8", errors="surrogateescape")
        lines = raw.splitlines(keepends=True)
        want = changed_line_numbers(cfg, rel, len(lines))
        for no in sorted(want):
            if not 1 <= no <= len(lines):
                continue
            for name, s, e, repl in mutants_of_line(cfg, lines[no - 1], extra):
                key = hashlib.sha1(f"{rel}:{no}:{s}:{name}".encode()).hexdigest()
                cands.append((key, rel, no, name, s, e, repl))
    cands.sort()
    return cands


def source_files(cfg, step, changed):
    exts = tuple(cfg.src_ext() or [])
    allowed = step.files() if step else None
    out = []
    for rel in changed:
        rel = norm_rel(rel)
        if rel.startswith(("tmp/", "AGENT/")) or not (cfg.root / rel).is_file() or is_test_path(cfg, rel):
            continue
        if exts and not rel.endswith(exts):
            continue
        if allowed and not any(rel == a or rel.startswith(a) for a in allowed):
            continue
        out.append(rel)
    return out


def step_filters(step):
    """The `--filter` of every command of the step, in order, without repeats (a step with its own tests AND Spec-tests has one per file)."""
    out = []
    for c in (step.commands() if step else []):
        m = re.search(r"--filter[ =]\s*(?:\"([^\"]+)\"|'([^']+)'|(\S+))", c)
        f = next((g for g in m.groups() if g), "") if m else ""
        if f and f not in out:
            out.append(f)
    return out


def step_filter(step):
    return (step_filters(step) or [""])[0]


def _run_filters(cfg, filters):
    """The check of every filter in turn; stops at the first one that does not pass (a mutant is killed by ANY of the step's test files).
    Returns that result, or the last one when all passed."""
    r = None
    for f in filters or [""]:
        r = run_check(cfg, f, drop_secrets=True)
        if not r.passed:
            break
    return r


# ---------------------------------------------------------------- the gate
def run(cfg, step, changed, mode=None, limit=None):
    res = Result()
    mode = mode or mode_of(cfg)
    if mode == "off":
        res.skipped = "mutation: off for this stack"
        return res
    if step is not None and step.kind() in ("doc", "spike", "ui"):
        res.skipped = f"mutation: skipped (kind={step.kind()})"
        return res
    files = source_files(cfg, step, changed)
    if not files:
        res.skipped = "mutation: no changed source files"
        return res
    restore_leftovers(cfg, lambda m: None)
    cands = collect(cfg, files)
    max_n = int(limit or cfg.get("mutation.max_mutants", 12))
    if not cands:
        res.skipped = "mutation: no mutable operators in the changed lines"
        return res
    flts = step_filters(step)
    base = _run_filters(cfg, flts)
    if not base.passed:
        res.skipped = "mutation: skipped (the step's tests do not pass unmutated)"
        return res
    deadline = time.time() + int(cfg.get("mutation.max_seconds", 240))
    old_timeout = cfg.data["check"].get("timeout_sec")
    cfg.data["check"]["timeout_sec"] = int(cfg.get("mutation.mutant_timeout_sec", 120))
    survivors, tried, originals = [], 0, {}
    try:
        for key, rel, no, name, s, e, repl in cands:
            if tried >= max_n or time.time() > deadline:
                break
            path = cfg.root / rel
            if rel not in originals:
                originals[rel] = path.read_bytes()
                _backup(cfg, rel, originals[rel])
            lines = originals[rel].decode("utf-8", errors="surrogateescape").splitlines(keepends=True)
            orig_line = lines[no - 1]
            new_line = orig_line[:s] + repl + orig_line[e:]
            if new_line == orig_line:
                continue
            tried += 1
            lines[no - 1] = new_line
            path.write_bytes("".join(lines).encode("utf-8", errors="surrogateescape"))
            try:
                r = _run_filters(cfg, flts)
            finally:
                path.write_bytes(originals[rel])
            text = r.text()
            if r.passed:
                res.survived += 1
                survivors.append((rel, no, name, orig_line.strip(), new_line.strip()))
            elif INVALID_RX.search(text) or (r.tests == 0 and r.failures == 0 and "TIMEOUT" not in text):
                res.invalid += 1
            else:
                res.killed += 1
    finally:
        cfg.data["check"]["timeout_sec"] = old_timeout
        for rel, data in originals.items():
            (cfg.root / rel).write_bytes(data)
        restore_leftovers(cfg, lambda m: None)
    min_score, min_valid = float(cfg.get("mutation.min_score", 0.6)), int(cfg.get("mutation.min_valid", 5))
    head = (f"mutation score {res.score:.2f} (killed {res.killed}, survived {res.survived}, invalid {res.invalid}, "
            f"tried {tried} of {len(cands)})")
    bad = res.valid >= min_valid and res.score < min_score
    detail = [f"MUTANT SURVIVED {rel}:{no} [{name}]  {o[:70]}  =>  {n[:70]}" for rel, no, name, o, n in survivors[:6]]
    if bad and mode == "fail":
        res.failed = True
        res.lines = [f"GATE: {head} < min {min_score}: the tests do not notice these bugs. "
                     "Add assertions with exact values that distinguish the original from each mutant."] + detail
    elif survivors:
        res.lines = ([f"RISK: {head}"] if bad else [f"mutation: {head}"]) + detail
    else:
        res.lines = [f"mutation: {head}"]
    return res


def mutate_main(cfg, args):
    from .steps import Steps
    steps = Steps.load(cfg.steps_file)
    sid = args.id or steps.next_id()
    step = steps.get(sid) if sid else None
    res = run(cfg, step, gitx.changed_files(cfg.root), "fail", args.max)  # asked explicitly: always strict
    if res.skipped:
        print(res.skipped)
        print("MUTATION: SKIP")
        return 0
    print("\n".join(res.lines))
    print(f"MUTATION: {'FAIL' if res.failed else 'PASS'} score={res.score:.2f} killed={res.killed} survived={res.survived} invalid={res.invalid}")
    return 1 if res.failed else 0
