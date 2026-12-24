"""publish: build the binaries and put them in ./RELEASE/<name>-<version>/ of the project. ALWAYS there, never anywhere else.

`flow final` runs it after the product-level gate (release.publish_on_final, default true); `flow publish` runs it by hand. The folder name carries the
version (release.version_file, release.name); a second publish of the same version replaces the folder (stale files must not survive). The
command is the profile's `publish_cmd` (dotnet: `dotnet publish <app project> -c Release -o {out}`) or release.publish_cmd of AGENT/flow.json;
placeholders {out} {version} {name} {project}. A stack without a publish command is SKIPPED (not an error): a library or a script has no binaries.
RELEASE/ is gitignored (install.py): published files never dirty the tree the autopilot needs clean.
"""
import re
import shutil
from pathlib import Path

from . import proc
from .util import read_text_or

ROOT_DIR = "RELEASE"


def version(cfg):
    R = cfg.data["release"]
    v = read_text_or(cfg.root / R["version_file"]).strip().splitlines()
    return (v[0].strip() if v else "") or "0.0.0"


def safe(name):
    return re.sub(r"[^\w.+-]+", "_", str(name)).strip("_") or "App"


def out_dir(cfg):
    """(path, error): RELEASE/<publish_dir pattern>; the first component must be RELEASE and nothing may climb out of it."""
    R = cfg.data["release"]
    pattern = R.get("publish_dir") or f"{ROOT_DIR}/{{name}}-{{version}}"
    try:
        rel = pattern.format(name=safe(R["name"]), version=safe(version(cfg)))
    except (KeyError, IndexError, ValueError) as e:
        return None, f"release.publish_dir '{pattern}' is not valid (only {{name}} and {{version}} are known): {e!r}"
    parts = Path(rel.replace("\\", "/")).parts
    if (not parts or parts[0] != ROOT_DIR or len(parts) < 2 or ".." in parts or Path(rel).is_absolute()
            or any(":" in p for p in parts)):
        return None, f"release.publish_dir must be {ROOT_DIR}/<something with the version> inside the project, got '{pattern}'"
    out = cfg.root.joinpath(*parts)
    top = cfg.root / ROOT_DIR
    # a symlink / junction named RELEASE (or the version folder) would let the clean-up below delete a folder elsewhere
    if top.is_symlink() or out.is_symlink() or not out.resolve().is_relative_to(top.resolve()):
        return None, f"{ROOT_DIR}/ (or its version folder) is a link that leaves the project; refusing to publish there"
    return out, ""


def detect_project(cfg):
    """The one executable project of a dotnet solution (WinExe/Exe, not under tests/), else ''."""
    if cfg.stack != "dotnet":
        return ""
    hits = []
    for p in sorted(cfg.root.rglob("*.csproj")):
        rel = p.relative_to(cfg.root).as_posix()
        if re.search(r"(^|/)(tests?|obj|bin|AGENT|RELEASE)(/|$)", rel, re.I):
            continue
        if re.search(r"<OutputType>\s*(Win)?Exe\s*</OutputType>", read_text_or(p), re.I):
            hits.append(rel)
    return hits[0] if len(hits) == 1 else ""


def command(cfg):
    """(argv or None, why-not)."""
    R = cfg.data["release"]
    cmd = R.get("publish_cmd") or cfg.prof("publish_cmd")
    if not cmd:
        return None, f"stack '{cfg.stack}' has no publish command (set release.publish_cmd in AGENT/flow.json; placeholders {{out}} {{version}} {{name}} {{project}})"
    if not isinstance(cmd, list) or not all(isinstance(a, str) for a in cmd):
        raise ValueError("release.publish_cmd must be a list of strings (an argument vector), not a single string")
    project = R.get("publish_project") or ""
    if any("{project}" in a for a in cmd) and not project:
        project = detect_project(cfg)
        if not project:
            return None, "no single executable project found (set release.publish_project in AGENT/flow.json); nothing to publish"
    return list(cmd), project


def publish_main(cfg, args=None):
    """Returns 0 (published or skipped) or 1 (failed). Prints one `PUBLISH:` verdict line. Never raises."""
    try:
        return _publish(cfg, args)
    except Exception as e:  # a configuration or file-system problem is a verdict, not a traceback (and `flow final` must still report)
        print(f"PUBLISH: FAIL {type(e).__name__}: {str(e)[:300]}")
        return 1


def _publish(cfg, args):
    out, err = out_dir(cfg)
    if err:
        print(f"PUBLISH: FAIL {err}")
        return 1
    cmd, project = command(cfg)
    if cmd is None:
        print(f"PUBLISH: SKIP {project}")
        return 0
    R = cfg.data["release"]
    ver = version(cfg)
    stage = out.parent / f".{out.name}.tmp"  # the command writes here; the previous release is replaced only after a success
    try:
        argv = [a.format(out=str(stage), version=ver, name=safe(R["name"]), project=project) for a in cmd]
    except (KeyError, IndexError, ValueError) as e:
        print(f"PUBLISH: FAIL release.publish_cmd has an unknown placeholder ({e!r}); known: {{out}} {{version}} {{name}} {{project}}")
        return 1
    if getattr(args, "dry_run", False):
        print(f"PUBLISH: DRY-RUN {' '.join(argv)} -> {out}")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    if stage.exists():
        shutil.rmtree(stage)
    code, text = proc.run(argv, cfg.root, int(R.get("publish_timeout_sec", 1800)), proc.make_env(cfg.env()))
    files = [p for p in stage.rglob("*") if p.is_file()] if stage.exists() else []
    if code != 0 or not files:
        tail = "\n".join((text or "").splitlines()[-8:])
        shutil.rmtree(stage, ignore_errors=True)
        print(f"PUBLISH: FAIL exit={code} files={len(files)} cmd={' '.join(argv)} (the previous release of this version, if any, is untouched)\n{tail}")
        return 1
    if out.exists():
        shutil.rmtree(out)  # inside RELEASE/ (out_dir checked the links): the folder of this version is replaced, no stale files
    stage.rename(out)
    files = [p for p in out.rglob("*") if p.is_file()]
    gi = read_text_or(cfg.root / ".gitignore").splitlines()
    if not any(l.strip().rstrip("/") in (ROOT_DIR, "/" + ROOT_DIR) for l in gi):
        print(f"PUBLISH: WARN {ROOT_DIR}/ is not in .gitignore: the working tree is dirty now (add the line, then commit)")
    size = sum(p.stat().st_size for p in files)
    print(f"PUBLISH: OK dir={out.relative_to(cfg.root).as_posix()} version={ver} files={len(files)} bytes={size}")
    return 0
