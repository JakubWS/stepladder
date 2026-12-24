"""release: version bump + full check + commit + push. Only on explicit user request (--i-understand)."""
import glob
import os
import shutil
from pathlib import Path

from . import gitx
from .check import run_check
from .util import read_text, write_bytes_text


def bump(version, scheme="semver"):
    """semver: X.Y.Z -> X.Y.(Z+1) (integer math, NOT decimal). minor2: X.NN -> X.(NN+1), NN=99 rolls the major."""
    parts = version.strip().split(".")
    if scheme == "minor2":
        major, minor = int(parts[0]), int(parts[1]) + 1
        if minor > 99:
            major, minor = major + 1, 0
        return f"{major}.{minor:02d}"
    while len(parts) < 3:
        parts.append("0")
    parts[2] = str(int(parts[2]) + 1)
    return ".".join(parts[:3])


def release_main(cfg, args):
    if not args.i_understand:
        print("PUSH: REFUSED (run only on explicit user request, flag --i-understand)")
        return 2
    R = cfg.data["release"]
    if not gitx.has_remote(cfg.root):
        print("PUSH: FAIL no git remote configured")
        return 1
    if not gitx.is_clean(cfg.root):
        print("PUSH: FAIL working tree not clean - commit or discard first")
        return 1
    vfile = cfg.root / R["version_file"]
    cur = read_text(vfile).strip() if vfile.exists() else "0.0.0"
    new = bump(cur, R["scheme"])
    write_bytes_text(vfile, new + "\n")
    r = run_check(cfg, "", build=bool(R.get("build", True)), release=bool(R.get("build", True)))
    print("\n".join(r.lines[-5:]))
    if not r.passed:
        write_bytes_text(vfile, cur + "\n")
        print(f"PUSH: FAIL check failed, version restored to {cur}")
        return 1
    art = R.get("artifact") or ""
    if art:
        hits = glob.glob(str(cfg.root / art), recursive=True)
        if not hits:
            write_bytes_text(vfile, cur + "\n")
            print(f"PUSH: FAIL artifact not found: {art}, version restored to {cur}")
            return 1
        ext = Path(hits[0]).suffix
        if ext:
            for old in glob.glob(str(cfg.root / f"{R['name']}-*{ext}")):
                if os.path.abspath(old) != os.path.abspath(hits[0]):
                    os.remove(old)
        shutil.copy2(hits[0], cfg.root / f"{R['name']}-{new}{ext}")
    ok, out = gitx.commit_all(cfg.root, f"{R['commit_prefix']} {new}")
    if not ok:
        print(f"PUSH: FAIL commit: {out[:200]}")
        return 1
    rc = gitx.git(cfg.root, "push").returncode
    # git's output may echo remote URLs (possibly with credentials): never print it.
    print(f"PUSH: {'OK' if rc == 0 else 'FAIL'} version={new} rc={rc}" + ("" if rc == 0 else " (output suppressed; run 'git push' by hand to see details)"))
    return 0 if rc == 0 else 1
