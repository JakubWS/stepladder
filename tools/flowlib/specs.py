"""Spec tests: tests written by the PLANNER as code (AGENT/spec-tests/<step>/<project path>), copied into the project before
the worker starts, read-only for the worker, hash-checked by the gates. The worker's job is to make them pass.
Hidden/holdout checks stay in `Accept:` scripts (AGENT/acceptance/), which the worker never sees.
"""
import re
import shutil

from .util import norm_rel


def source(cfg, step, rel):
    return cfg.agent / "spec-tests" / step.id / rel


def install(cfg, step):
    """Copy the step's spec tests into the project. Returns the list of rel paths written."""
    done = []
    for rel in step.spec_tests():
        src = source(cfg, step, rel)
        if src.is_file():
            dst = cfg.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            done.append(rel)
    return done


def snapshot(cfg, step):
    """{rel: bytes or None} of the step's spec-test paths as they are now (None = absent): `restore` puts exactly this back."""
    out = {}
    for rel in step.spec_tests():
        p = cfg.root / rel
        out[rel] = p.read_bytes() if p.is_file() else None
    return out


def restore(cfg, snap):
    """Undo an `install`: files that existed (e.g. committed by a finished step) get their old bytes back, new ones are removed."""
    for rel, data in snap.items():
        p = cfg.root / rel
        try:
            if data is None:
                p.unlink()
            else:
                p.write_bytes(data)
        except OSError:
            pass


def remove(cfg, rels):
    for rel in rels:
        try:
            (cfg.root / rel).unlink()
        except OSError:
            pass


def tampered(cfg, step):
    """Spec tests that are missing or differ from their source."""
    bad = []
    for rel in step.spec_tests():
        src, dst = source(cfg, step, rel), cfg.root / rel
        if src.is_file() and (not dst.is_file() or dst.read_bytes() != src.read_bytes()):
            bad.append(rel)
    return bad


def is_spec_test(step, rel):
    return step is not None and norm_rel(rel) in [norm_rel(r) for r in step.spec_tests()]


def lint_step(cfg, step, files, is_test_path):
    """Errors for the Spec-tests field of one step."""
    errs = []
    for rel in step.spec_tests():
        if rel.startswith("/") or ".." in rel.split("/") or re.match(r"^[A-Za-z]:", rel):
            errs.append(f"{step.id}: Spec-tests path must be relative inside the project: {rel}")
            continue
        if not source(cfg, step, rel).is_file():
            errs.append(f"{step.id}: spec test source missing: AGENT/spec-tests/{step.id}/{rel}")
        if not is_test_path(cfg, rel):
            errs.append(f"{step.id}: Spec-tests entry {rel} is not a test path of the stack")
        if rel in files:
            errs.append(f"{step.id}: {rel} is in both Files and Spec-tests (spec tests are read-only for the worker)")
        errs.extend(_gate_errors(cfg, step, rel, is_test_path))
    return errs


def _gate_errors(cfg, step, rel, is_test_path):
    """The runner gate (testgate.analyze) refuses a test file with too few assertions per test, an assert-true decoy or a skipped test. A FROZEN
    spec test that breaks that rule can never pass: the worker cannot edit it, so the step ends in a blockade whose cause is the plan (field
    report the PowerShell/.NET field project: S30, S31 and S33 each lost a supervisor intervention to exactly this). Check it at plan time."""
    src = source(cfg, step, rel)
    if not src.is_file() or not is_test_path(cfg, rel) or not cfg.profile.get("test_case_rx"):
        return []
    from . import testgate
    from .util import read_text_or
    c = testgate.count(cfg.profile, read_text_or(src))
    per = cfg.get("gates.min_asserts_per_test") or cfg.profile.get("min_asserts_per_test") or 2
    out = []
    if c["cases"] and c["asserts"] < c["cases"] * per:
        out.append(f"{step.id}: spec test {rel} has {c['asserts']} assertions for {c['cases']} tests (the runner gate needs >= {per} per test): "
                   "add assertions to the weakest tests, or the step will block")
    if c["trivial"]:
        out.append(f"{step.id}: spec test {rel} has a trivial assertion (assert true): the runner gate rejects it")
    if c["skipped"]:
        out.append(f"{step.id}: spec test {rel} has a skipped/ignored test: the runner gate rejects it")
    return out
