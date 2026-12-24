"""init.ps1: the project-root script that verifies everything before the plan is approved and before `flow start`.

The architect adds it to every project (template: tools/templates/init.ps1, copied by install.py). Here: is it there, and did it pass
for the commit that is checked out now? The script itself writes tmp/flow/init-ok.json (HEAD + clean flag) when it passes.
"""
import json

from . import gitx

NAME = "init.ps1"
MARKER = "init-ok.json"


def path(cfg):
    return cfg.root / NAME


def status(cfg):
    """Return (level, detail): OK only when init.ps1 exists and passed for the current HEAD on a clean tree."""
    if not path(cfg).exists():
        return "WARN", (f"{NAME} is missing in the project root: the architect must add it (copy AGENT/tools/templates/{NAME}, fill its "
                        "PROJECT CHECKS block, run it until it passes, commit it); it verifies everything before the plan approval and `flow start`")
    marker = cfg.tmp / MARKER
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        return "WARN", (f"{NAME} has not passed on this machine yet: run `.\\{NAME}` (PowerShell, project root; if the execution policy refuses it: "
                        f"`powershell -NoProfile -ExecutionPolicy Bypass -File .\\{NAME}`) before the plan approval and before `flow start`")
    head = gitx.git(cfg.root, "rev-parse", "HEAD").stdout.strip() if gitx.is_repo(cfg.root) else ""
    if data.get("head") != head:
        return "WARN", f"{NAME} passed for another commit: run `.\\{NAME}` again"
    if not data.get("clean"):
        return "WARN", f"{NAME} passed with uncommitted changes: commit them and run `.\\{NAME}` again"
    return "OK", f"passed for the current commit ({data.get('time', '?')})"
