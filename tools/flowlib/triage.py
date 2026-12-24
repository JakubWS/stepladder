"""Failure triage: classify a failed attempt, build the note for the next attempt, learn HINTS.md lines.

The rule-based path needs no LLM. When a supervisor model is configured it writes a sharper note, but its
output is only ever used as TEXT for the next attempt - it never changes files or gates.
"""
import re

from . import llm
from .util import append_line, clip, read_text_or

HINT_LINES = {
    "mutation": "Tests must FAIL when the code is wrong: for each surviving mutant add an assertion with exact values that tells the original from the mutant.",
    "context": "Read files in ranges (start_line/end_line) or with search_text; never read a large file whole; keep replies short.",
    "turn_limit": "Steps must be small: finish within ~40 tool calls; do not re-read files you already read.",
    "stuck": "If the same error appears twice, read the real API/signature (read_file) before changing code again.",
    "outside_files": "Write ONLY files listed under Files in the step. Never create helper/debug files.",
    "protected": "Protected files belong to the supervisor; never edit build files, lock files or AGENT/.",
    "weak_tests": "Never weaken, delete or skip tests; assert exact expected values from the step.",
    "no_tests": "Every step creates or extends a test file with the cases listed in the step.",
    "compile": "Fix the FIRST compiler error only; do not guess APIs - read the definition.",
    "sizes": "Keep files under the line limit and functions short; split into small files.",
    "no_tool_calls": "Always answer with tool calls; never paste code into chat.",
    "timeout": "A check that times out usually means an infinite loop or a blocking call in the code.",
}

RULES = [
    ("context", r"context overflow"),
    ("turn_limit", r"turn limit reached"),
    ("timeout", r"TIMEOUT|step time limit"),
    ("no_tool_calls", r"no tool calls"),
    ("stuck", r"STUCK|repeated the same|same check failure"),
    ("protected", r"protected file touched|hard-protected"),
    ("outside_files", r"outside the step's Files|Touch-not|files changed >"),
    ("weak_tests", r"test weakened|trivial assertion|skipped/ignored"),
    ("mutation", r"mutation score|MUTANT SURVIVED"),
    ("no_tests", r"no test file|zero tests executed|test cases, step requires|only \d+ tests were executed"),
    ("sizes", r"TOO LONG|FORBIDDEN in|SIZES: FAIL"),
    ("compile", r"build/setup failed|error CS\d+|SyntaxError|cannot find symbol|Unresolved reference|undefined reference|^e: |error\[E\d+\]"),
    ("review", r"REVIEW: MUST"),
    ("acceptance", r"acceptance command failed"),
    ("test_fail", r"FAILED|AssertionError|--- FAIL|failures=[1-9]|RESULT: FAIL"),
]


# Classes whose rule-based note is already complete and exact; a model call would only burn tokens.
LLM_CLASSES = {"compile", "test_fail", "stuck", "turn_limit", "review", "acceptance", "other"}


def wants_llm(cfg, cls):
    mode = cfg.get("autopilot.llm_triage", "auto")
    return mode == "always" or (mode == "auto" and cls in LLM_CLASSES)


def classify(text):
    for cls, rx in RULES:
        if re.search(rx, text or "", re.M):
            return cls
    return "other"


def rule_note(cls, report):
    lines = [l for l in (report or "").splitlines() if re.search(r"error|FAIL|assert|GATE|TOO LONG|Exception|MUTANT", l, re.I)][:12]
    head = HINT_LINES.get(cls, "Read the first error carefully and fix only that.")
    return f"Previous attempt failed ({cls}). {head}\nFirst errors:\n" + "\n".join(lines)


def llm_note(cfg, step, report, diff="", role_name="supervisor"):
    diff = clip(diff, 3500, 2500)
    system = ("You are the supervisor of a small local coding model. Write a NOTE (max 1200 characters, plain text) "
              "for its next attempt: the exact errors with file:line, the root cause in one sentence, and a concrete "
              "fix (short snippet). Do not restate the task. Do not invite questions.")
    user = (f"STEP:\n{step.raw}\n\nVERIFICATION REPORT (tail):\n{clip(report, 800, 3000)}\n\n"
            f"DIFF OF THE FAILED ATTEMPT (before rollback):\n{diff}\n\nNOTE:")
    return llm.ask(cfg, role_name, system, user, purpose="triage")[:1500]


def make_note(cfg, step, report, cls, use_llm=True, diff=""):
    base = rule_note(cls, report)
    try:
        from . import context
        ctx = context.inject(cfg, step, report)
    except Exception:  # an optional helper must never break the retry
        ctx = ""
    if ctx:
        base += "\nCONTEXT (looked up by the runner):\n" + ctx
    if use_llm and wants_llm(cfg, cls) and llm.configured(llm.role_cfg(cfg, "supervisor")):
        try:
            return llm_note(cfg, step, report, diff) + "\n\n" + base
        except llm.LLMError as e:
            return base + f"\n(supervisor triage unavailable: {e})"
    return base


def missing_deliverables(cfg, step):
    """Note for files the step lists under Files that do not exist in the tree after a failed attempt ("" when all are there). Must be
    computed BEFORE the rollback. This is the plainest cause of "zero tests executed", "file not found" and a test filter that matches
    nothing - and a worker that never created the file does not see it from the error text alone."""
    gone = [f for f in step.files() if "*" not in f and not (cfg.root / f).exists()]
    if not gone:
        return ""
    return ("DELIVERABLE MISSING: " + ", ".join(gone[:4]) + (" ... " if len(gone) > 4 else " ") +
            "listed under Files but NOT created by the last attempt. Create it first with write_file (a test filter naming a file that does "
            "not exist runs zero tests); do not edit other files until it exists.")


def combine_notes(notes, newest_chars=1600, older_chars=150, total=2100):
    """ONE hint for the next attempt from ALL failed attempts of a step (tmp/flow/Sxx-hint.md): the newest note in full, each earlier one as a
    single line ("do not repeat these"). Bounded: the worker prompt clips a note at ~1800 chars and the context is only 32k.
    (Not AGENT/HINTS.md: that file is read by EVERY step and holds standing lines learned from repeated failure classes.)"""
    if not notes:
        return ""
    head = f"ATTEMPT {len(notes)} FAILED (newest, most important):\n" + clip(notes[-1].strip(), newest_chars, 0)
    one = lambda t: (t[:older_chars].rstrip() + "...") if len(t) > older_chars else t  # noqa: E731
    older = [f"- attempt {i}: " + one(" ".join(n.split())) for i, n in enumerate(notes[:-1], 1)]
    text = head + ("\n\nEARLIER FAILED ATTEMPTS (do not repeat these):\n" + "\n".join(older) if older else "")
    return clip(text, total, 0)


def learn_hint(cfg, cls, history):
    """Append the standard hint line to HINTS.md once a class has failed twice (any step)."""
    if not cfg.get("autopilot.auto_hints", True) or cls not in HINT_LINES:
        return False
    if sum(1 for r in history if r.get("class") == cls and r.get("status") != "PASS") < 2:
        return False
    path = cfg.agent / "HINTS.md"
    line = f"- {HINT_LINES[cls]}"
    if line in read_text_or(path):
        return False
    append_line(path, line)
    return True


def triage_main(cfg, args):
    """Manual: classify the last worker report/gates of a step and print the note."""
    sid = args.id
    if not sid:
        from .steps import Steps
        sid = Steps.load(cfg.steps_file).next_id()
    rep = read_text_or(cfg.tmp / f"{sid}-gates.txt") + "\n" + read_text_or(cfg.tmp / f"{sid}-worker-report.md")
    cls = classify(rep)
    print(f"CLASS: {cls}")
    print(rule_note(cls, rep))
    return 0
