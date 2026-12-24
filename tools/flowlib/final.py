"""final: product-level gate after the last step. Writes AGENT/DONE only when everything holds."""
import re

from . import gates, gitx, proof, sizes, state
from .check import run_check
from .lint import lint
from .steps import Steps
from .util import now, read_text_or, write_bytes_text


def final_main(cfg, args):
    problems, notes = [], []
    steps = Steps.load(cfg.steps_file)
    if steps.next_id():
        problems.append(f"steps not finished (next: {steps.next_id()})")
    errs, _ = lint(cfg, steps)
    problems += [f"plan lint: {e}" for e in errs[:3]]
    from . import reqs
    cov = reqs.coverage(cfg, steps)
    for i, text, human in reqs.dod_items(cfg):
        if human:
            notes.append(f"HUMAN ACCEPTANCE NEEDED {i}: {text[:80]}")
        else:
            notes.append(f"{i} <- {', '.join(cov.get(i, [])) or 'NOT COVERED'}")
    for name in ("00-assumptions.md", "01-architecture.md"):
        if "<<" in read_text_or(cfg.agent / "spec" / name):
            problems.append(f"AGENT/spec/{name} still has <<placeholders>>")
    if proof.required(cfg):
        ok, msg = proof.fresh(cfg)
        (notes if ok else problems).append(msg)
    if not (cfg.agent / "DEVIATIONS.md").exists():
        problems.append("AGENT/DEVIATIONS.md missing (record deliberate deviations from the spec, or state 'none')")
    if not gitx.is_clean(cfg.root):
        problems.append("working tree not clean")
    buf = []
    if sizes.run_sizes(cfg, say=buf.append) != 0:
        problems.append("sizes: " + "; ".join(buf[:3]))
    r = run_check(cfg, "", build=True, release=True)
    notes.append(r.lines[-1])
    if not r.passed:
        problems.append("full build+regression failed")
    for c in cfg.get("verify.e2e", []) + cfg.get("verify.final", []):
        code, out = gates.run_command(cfg, c)
        notes.append(f"{c} -> exit {code}")
        if code != 0:
            problems.append(f"final command failed: {c}")
    if not problems and cfg.data["release"].get("publish_on_final", True):  # never publish the binaries of a project that failed its gate
        from . import publish
        import contextlib
        import io
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            prc = publish.publish_main(cfg)
        line = (buf2.getvalue().strip().splitlines() or ["PUBLISH: ?"])[0]
        notes.append(line)
        if prc != 0:
            problems.append("publish to RELEASE/ failed: " + line[:200])
    risks = gates.risk_warnings(cfg, sorted(set(gitx.git(cfg.root, "ls-files").stdout.splitlines())), limit=10)
    todo = [x for x in risks if re.search(r"TODO|FIXME", x)]
    if todo:
        notes.append(f"{len(todo)}+ TODO/FIXME markers remain (review): {todo[0]}")
    for n in notes:
        print(f"FINAL: note {n}")
    if problems:
        for p in problems:
            print(f"FINAL: PROBLEM {p}")
        print(f"FINAL: FAIL problems={len(problems)}")
        return 1
    write_bytes_text(cfg.agent / "DONE", f"final gate passed {now()}\n")
    state.write_state(cfg, steps)
    print("FINAL: PASS - product-level gate OK. Remaining human acceptance (visual/UX/store) is NOT covered by this gate.")
    return 0
