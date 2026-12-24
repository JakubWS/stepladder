"""`flow recover` and `flow discard`: what to do with the work of an attempt that is gone (rolled back) or interrupted.

Every failed autopilot attempt is saved COMPLETE before the rollback: tmp/flow/<step>-attempt<N>-work/
    work.patch    a real unified patch (`git apply`-able, includes new files and deletions, binary-safe)
    files/<rel>   verbatim copies of the changed / new files
    MANIFEST.txt  what changed (M = modified or new, D = deleted)
(The older tmp/flow/<step>-attempt<N>.diff is a clipped summary for humans and notes: new files are cut at 200 lines. Never recover from it.)

    flow recover S12                  list what the latest attempt of S12 saved
    flow recover S12 --apply          copy those files back into the tree (then: flow gates S12, review, flow commit S12)
    flow recover S12 --attempt 2 --only src/Foo.cs --apply
    flow discard                      show what an interrupted / unwanted dirty tree holds; --yes throws it away (a copy is kept)
"""
import re
import shutil
import time

from . import gitx
from .util import any_match, now, norm_rel

WORK = "{sid}-attempt{n}-work"


def work_dir(cfg, sid, n):
    return cfg.tmp / WORK.format(sid=sid, n=n)


def attempts_saved(cfg, sid):
    out = []
    for p in cfg.tmp.glob(f"{sid}-attempt*-work"):
        m = re.fullmatch(rf"{re.escape(sid)}-attempt(\d+)-work", p.name)
        if m and ((p / "files").is_dir() or (p / "work.patch").is_file()):
            out.append(int(m.group(1)))
    return sorted(out)


def _autopilot_pid(cfg):
    from .autopilot import lock_owner
    return lock_owner(cfg)


def recover_main(cfg, a):
    sid = a.id
    saved = attempts_saved(cfg, sid)
    if not saved:
        print(f"RECOVER: nothing saved for {sid} (tmp/flow/{sid}-attempt*-work/ is written by the autopilot when an attempt fails)")
        return 1
    n = a.attempt or saved[-1]
    if n not in saved:
        print(f"RECOVER: attempt {n} of {sid} was not saved (saved: {', '.join(map(str, saved))})")
        return 1
    src = work_dir(cfg, sid, n) / "files"
    files = sorted(norm_rel(p.relative_to(src)) for p in src.rglob("*") if p.is_file())
    if not files:
        print(f"RECOVER: attempt {n} of {sid} has no file copies (it only deleted files, or its files were over the size limit): "
              f"see tmp/flow/{sid}-attempt{n}-work/MANIFEST.txt and work.patch (`git apply` it on a clean tree)")
        return 1
    only = [norm_rel(o) for o in (a.only or [])]
    if only:
        files = [f for f in files if any_match(f, only)]
    print(f"RECOVER: {sid} attempt {n}: {len(files)} saved file(s) in tmp/flow/{sid}-attempt{n}-work/files/")
    hard = cfg.hard_protected()
    plan, skipped = [], []
    for rel in files:
        dst = cfg.root / rel
        if any_match(rel, hard):
            skipped.append(f"{rel}: AGENT/ and .git/ are not restored from an attempt")
        elif dst.exists() and dst.read_bytes() == (src / rel).read_bytes():
            skipped.append(f"{rel}: already identical")
        elif dst.exists() and not a.force and not _pristine(cfg, rel):
            skipped.append(f"{rel}: exists with other uncommitted changes (use --force to overwrite)")
        else:
            plan.append(rel)
    for rel in plan:
        print(f"  {'restore' if a.apply else 'would restore'}: {rel}")
    for msg in skipped:
        print(f"  skip: {msg}")
    if not a.apply:
        print(f"RECOVER: preview only; add --apply to copy {len(plan)} file(s) into the tree")
        return 0
    pid = _autopilot_pid(cfg)
    if pid:
        print(f"RECOVER: ERROR the autopilot is running (pid {pid}); stop it first (flow stop)")
        return 2
    for rel in plan:
        dst = cfg.root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / rel, dst)
    print(f"RECOVER: restored {len(plan)} file(s). They are UNREVIEWED output of a failed attempt: read them, then `flow gates {sid}`.")
    return 0


def _pristine(cfg, rel):
    """True when the tracked file has no uncommitted changes (overwriting it loses nothing)."""
    return gitx.is_tracked(cfg.root, rel) and gitx.git(cfg.root, "diff", "--quiet", "HEAD", "--", rel).returncode == 0


def discard_main(cfg, a):
    pid = _autopilot_pid(cfg)
    if pid:
        print(f"DISCARD: ERROR the autopilot is running (pid {pid}); stop it first (flow stop)")
        return 2
    from . import runstate
    ws = runstate.worker_session(cfg)
    if ws and ws.get("alive"):
        print(f"DISCARD: ERROR a manual `flow run` of {ws.get('step', '?')} is still running (pid {ws.get('pid')})")
        return 2
    state_file = cfg.tmp / "attempt-state.json"
    dirty = gitx.dirty_summary(cfg.root, limit=40)
    if not dirty:
        if state_file.exists():
            state_file.unlink()
            print("DISCARD: the tree is clean; the stale record of an interrupted attempt was removed")
        else:
            print("DISCARD: the tree is clean, nothing to discard")
        return 0
    print(f"DISCARD: {len(dirty)} uncommitted path(s):")
    for ln in dirty[:15]:
        print(f"  {ln}")
    if not a.yes:
        print("DISCARD: nothing changed. This is the work of an interrupted attempt or something you do not want: `flow discard --yes` "
              "deletes it (a full copy is kept in tmp/flow/discarded-*). To KEEP it instead: review it, `flow gates <Sxx>`, `flow commit <Sxx>`.")
        return 2
    dest = cfg.tmp / ("discarded-" + time.strftime("%Y%m%d-%H%M%S"))
    saved = gitx.save_work(cfg.root, dest)
    if not gitx.rollback(cfg.root):
        print("DISCARD: ERROR the rollback left the tree dirty:\n  " + "\n  ".join(gitx.dirty_summary(cfg.root)))
        return 1
    if state_file.exists():
        state_file.unlink()
    print(f"DISCARD: tree is clean again; {len(saved)} file(s) kept in {dest.relative_to(cfg.root).as_posix()}/ (files/, work.patch) at {now()}")
    return 0
