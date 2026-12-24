"""Test-quality gate: counts test cases/assertions in changed test files, rejects decoys and weakened tests."""
import re

from . import gitx
from .lint import is_test_path
from .util import read_text_or


def count(prof, text):
    rx_case, rx_assert = prof.get("test_case_rx"), prof.get("assert_rx")
    return {
        "cases": len(re.findall(rx_case, text, re.M)) if rx_case else 0,
        "asserts": len(re.findall(rx_assert, text, re.M)) if rx_assert else 0,
        "trivial": any(re.search(r, text, re.M) for r in prof.get("trivial_rx", [])),
        "skipped": any(re.search(r, text, re.M) for r in prof.get("skip_rx", [])),
    }


def literal_views(text):
    """The same source text as the literals it contains once its quoting is undone, because a guard token is written in the plan as the
    TEXT it must produce (`"sensors":`) while source code can only spell it with escapes (C#/Java/JS `\\"sensors\\":`, VB/C# verbatim `""sensors"":`).
    Without this a token holding a quote character could never be present, and a correct step failed every attempt on the guard alone."""
    unescaped = text.replace('\\"', '"').replace("\\'", "'").replace("\\\\", "\\")
    return [text, unescaped, text.replace('""', '"'), unescaped.replace('""', '"')]


def missing_guard_tokens(tokens, text):
    views = literal_views(text)
    return [t for t in tokens if not any(t in v for v in views)]


def test_files(cfg, changed):
    return [r for r in changed if (cfg.root / r).is_file() and is_test_path(cfg, r)]


def analyze(cfg, step, changed, executed, base="HEAD"):
    """Return (ok, messages). `executed` = tests run by the step's check (None if unknown)."""
    prof = cfg.profile
    msgs = []
    if not prof.get("test_case_rx"):
        return True, ["testgate: skipped (profile has no test_case_rx)"]
    kind = step.kind() if step else "code"
    files = test_files(cfg, changed)
    if not files:
        if kind in ("doc", "spike"):
            return True, [f"testgate: no test files (kind={kind})"]
        return False, ["GATE: no test file was created or changed (a step without tests is not done)"]
    need = step.need_tests() if step else 1
    per = cfg.get("gates.min_asserts_per_test") or prof.get("min_asserts_per_test") or 2
    tot_cases = tot_asserts = 0
    for rel in files:
        text = read_text_or(cfg.root / rel)
        c = count(prof, text)
        tot_cases += c["cases"]
        tot_asserts += c["asserts"]
        if c["trivial"]:
            return False, [f"GATE: trivial assertion pattern in {rel} (e.g. assert true)"]
        if c["skipped"]:
            return False, [f"GATE: skipped/ignored tests in {rel}"]
        if c["cases"] and c["asserts"] < c["cases"] * per:
            return False, [f"GATE: {rel} has {c['asserts']} assertions for {c['cases']} tests (need >= {per} per test)"]
        allow = step is not None and step.f("allow_test_change").lower() in ("yes", "true", "1")
        old = gitx.file_at(cfg.root, base, rel) if gitx.has_head(cfg.root) else None
        if old is not None and not allow:
            oc = count(prof, old)
            if c["cases"] < oc["cases"] or c["asserts"] < oc["asserts"]:
                return False, [f"GATE: test weakened in {rel}: cases {oc['cases']}->{c['cases']}, "
                               f"asserts {oc['asserts']}->{c['asserts']} (existing tests must not shrink)"]
    if tot_cases < need:
        return False, [f"GATE: changed test files have {tot_cases} test cases, step requires at least {need}"]
    if executed is not None and executed < need:
        return False, [f"GATE: only {executed} tests were executed for the step command, need at least {need}"]
    msgs.append(f"gate ok: {tot_cases} tests, {tot_asserts} assertions in {len(files)} file(s)"
                + (f", {executed} executed" if executed is not None else ""))
    return True, msgs
