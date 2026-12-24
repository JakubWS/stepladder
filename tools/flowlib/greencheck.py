"""`flow green-check Sxx --solution DIR`: prove that a step's frozen spec tests CAN be satisfied, before a worker is asked to satisfy them.

Why: a spec test is written by the planner from a specification, never executed against code. In a real run several of them turned out to be
impossible (a library that normalises newlines, `Assert.IsType<T>` on an interface, a guard token the language cannot spell) and a local
worker burned all its attempts on an assertion nobody could meet - until a human found out. `flow amend --spec` repairs that afterwards;
this proves it up front.

How: the project is copied to a sandbox (tracked + untracked files, never tmp/ or .git/), the files of DIR - a reference solution laid out
relative to the project root (DIR/src/tok.py -> src/tok.py), the planner's own sketch is enough - are copied over it, the step's spec tests
are installed from their frozen sources, and the step's `flow check ...` commands run THERE. Nothing in the real tree is touched.

    flow green-check S12 --solution /tmp/s12-solution
Exit: 0 the spec tests pass against the solution, 1 they do not (an incomplete solution, or an impossible assertion), 2 usage / nothing to prove.
"""
import re
import shutil
import tempfile
from pathlib import Path

from . import gitx, gates, proc, specs
from .steps import Steps
from .util import clip, norm_rel


def _copy_project(cfg, dest):
    names = gitx.git(cfg.root, "ls-files", "--cached", "--others", "--exclude-standard").stdout.splitlines()
    n = 0
    for rel in sorted({norm_rel(x) for x in names if x.strip()}):
        if rel.startswith(("tmp/", ".git/")):
            continue
        src = cfg.root / rel
        if src.is_file():
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, out)
            n += 1
    return n


def _overlay(solution, dest):
    done = []
    for p in sorted(solution.rglob("*")):
        if p.is_file() and ".git" not in p.relative_to(solution).parts:
            rel = norm_rel(p.relative_to(solution))
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, out)
            done.append(rel)
    return done


def green_check_main(cfg, a):
    step = Steps.load(cfg.steps_file).get(a.id)
    if not step:
        print(f"GREEN-CHECK: FAIL no step {a.id}")
        return 2
    if not step.spec_tests():
        print(f"GREEN-CHECK: {a.id} has no Spec-tests: nothing to prove (the worker writes its own tests there)")
        return 2
    sol = Path(a.solution).resolve()
    if not sol.is_dir():
        print(f"GREEN-CHECK: FAIL --solution must be a directory with the reference files laid out relative to the project root: {sol}")
        return 2
    missing = [r for r in step.spec_tests() if not specs.source(cfg, step, r).is_file()]
    if missing:
        print(f"GREEN-CHECK: FAIL the frozen spec test source is missing: {', '.join(missing)}")
        return 2
    cmds = [c for c in step.commands() if gates.flow_argv(cfg, c) is not None and re.search(r"\bcheck\b", c)]
    if not cmds:
        print(f"GREEN-CHECK: FAIL {a.id} has no `flow check ...` command to run the spec tests with")
        return 2
    sandbox = Path(tempfile.mkdtemp(prefix="greencheck_"))
    try:
        copied = _copy_project(cfg, sandbox)
        laid = _overlay(sol, sandbox)
        if not laid:
            print(f"GREEN-CHECK: FAIL {sol} holds no files")
            return 2
        from .config import Cfg
        sb = Cfg(sandbox)
        specs.install(sb, step)  # the FROZEN sources win over anything the solution brought along
        print(f"GREEN-CHECK: {a.id}: sandbox {sandbox} ({copied} project files + {len(laid)} solution files: {', '.join(laid[:6])}"
              f"{' ...' if len(laid) > 6 else ''})")
        env = proc.sandbox_env(proc.make_env(cfg.env(), drop_secrets=True), sandbox)
        failed = False
        for c in cmds:
            code, out = proc.run(gates.flow_argv(cfg, c), sandbox, int(getattr(a, "timeout", 0) or 900), env)
            last = next((ln for ln in reversed(out.strip().splitlines()) if ln.strip()), "")
            print(f"  {'PASS' if code == 0 else 'FAIL'}: {c}  ({last[:120]})")
            if code != 0:
                failed = True
                print(clip(out.strip(), 600, 1800))
        if failed:
            print(f"GREEN-CHECK: FAIL {a.id} - the spec tests do not pass against this solution: either it is incomplete, or an assertion is "
                  f"impossible/wrong (then `flow amend --spec {a.id} PATH --reason ...` BEFORE the autopilot starts)")
            return 1
        print(f"GREEN-CHECK: PASS {a.id} - the spec tests can be satisfied (the tree was not touched)")
        return 0
    finally:
        if getattr(a, "keep", False):
            print(f"GREEN-CHECK: sandbox kept: {sandbox}")
        else:
            shutil.rmtree(sandbox, ignore_errors=True)
