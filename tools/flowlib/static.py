"""Static-analysis gate: an optional per-stack linter / syntax checker run on the files a step changed.

Profile keys: static_cmd (argv; placeholders {python}, {files} = all changed files at once, {file} = one run per file),
static_probe (argv that must exit 0, else the gate is skipped with a warning), static_fallback (argv used when the probe
fails), static_ext (extensions to check; default src_ext). A command WITHOUT {files}/{file} checks the whole project
(go vet ./..., cargo clippy): it runs when any source file changed, and its baseline must be clean (autopilot preflight).
Override per project: check.static_cmd / check.static_probe; disable: check.static = false.
"""
import sys

from . import proc
from .check import first_errors
from .util import norm_rel


def _sub(argv, files=None, one=None):
    out = []
    for a in argv:
        if a == "{files}":
            out.extend(files or [])
        elif a == "{file}":
            out.append(one)
        else:
            out.append(a.replace("{python}", sys.executable))
    return out


def _tool(cfg):
    """(cmd, probe, fallback) or None when no static gate applies."""
    if cfg.get("check.static") is False:
        return None
    cmd = cfg.get("check.static_cmd")
    if cmd:
        return cmd, cfg.get("check.static_probe"), None
    cmd = cfg.prof("static_cmd")
    return (cmd, cfg.prof("static_probe"), cfg.prof("static_fallback")) if cmd else None


def whole_project(cfg):
    t = _tool(cfg)
    return bool(t) and not any(a in ("{files}", "{file}") for a in t[0])


def _files(cfg, changed):
    exts = tuple(cfg.prof("static_ext") or cfg.src_ext() or [])
    out = []
    for rel in changed:
        rel = norm_rel(rel)
        if rel.startswith(("tmp/", "AGENT/")) or not (cfg.root / rel).is_file():
            continue
        if exts and not rel.endswith(exts):
            continue
        out.append(rel)
    return out


def run_static(cfg, changed, all_files=False):
    """Returns (status, lines): status 'ok' | 'fail' | 'skipped' | 'none' (no static gate configured / nothing to check)."""
    tool = _tool(cfg)
    if not tool:
        return "none", []
    cmd, probe, fallback = tool
    files = _files(cfg, changed)
    whole = whole_project(cfg)
    if not files and not (whole and all_files):
        return "none", []
    env = proc.make_env(cfg.env())
    timeout = int(cfg.get("check.static_timeout_sec", 300))
    if probe and proc.run(_sub(probe), cfg.root, 60, env)[0] != 0:
        if not fallback:
            name = " ".join(probe[:3]).replace("{python}", "python")
            return "skipped", [f"static: '{name}' is not available - gate skipped (install the tool to enable it)"]
        cmd = fallback
    runs = [_sub(cmd, files=files)] if "{files}" in cmd or whole else [_sub(cmd, one=f) for f in files]
    lines = []
    for argv in runs:
        code, out = proc.run(argv, cfg.root, timeout, env)
        if code != 0:
            lines.append("static analysis failed: " + " ".join(argv)[:160])
            lines.extend(first_errors(out, 15))
            return "fail", lines
    return "ok", [f"static: ok ({len(files)} file(s))"]
