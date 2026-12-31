#!/usr/bin/env python3
"""Install the project flow into a project directory.

    python install.py <target-dir> [--stack python|python-unittest|node|gradle|maven|dotnet|go|rust|c|c-make|php|ruby|bats|custom|auto]
                      [--project Name] [--preset remote|one-card|strata] [--force] [--update-tools] [--commit]

Creates <target>/AGENT/ (tools, manuals, config, spec templates), root supervisor.py (the unattended watchdog), AGENTS.md + QWEN.md + init.ps1 (the one-command verification), .gitignore entries,
and runs `git init` when the target is not a repository. Existing files are kept unless --force.
--update-tools refreshes only AGENT/tools/ and supervisor.py (use after improving the template).
--preset picks the supervisor setup written into AGENT/flow.json (tools/presets/): `remote` (default, the original three-role setup with a
remote supervisor), `one-card` (a second local model on the coder's card, swapped by the autopilot; Gemini CLI as the escalation) or `strata` (ONE model on a local
OpenAI-compatible engine serves both the coder and the supervisor role, no swapping; Gemini CLI as the advisor and the escalation).
Switch later with `python AGENT/tools/flow.py preset <name> --apply`.
"""
import argparse
import datetime
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
GITIGNORE = ["tmp/", "AGENT/screens/", "__pycache__/", "*.pyc", ".venv/", "venv/", "node_modules/", "build/", "bin/",
             "obj/", "target/", "dist/", "RELEASE/", "flow-issues.md", ".gradle/", ".idea/", ".vs/", ".pytest_cache/", "TestResults/",
             "AGENT/AUTOPILOT_STOP.md", "AGENT/STOP", "AGENT/STEPS.draft.md"]


def template_version():
    m = re.search(r'__version__\s*=\s*"([^"]+)"', (HERE / "tools" / "flowlib" / "__init__.py").read_text(encoding="utf-8"))
    return m.group(1) if m else "unknown"


def stamp_version(target, docs_too):
    """AGENT/.flow-version records which template the manuals (docs) and the tools came from; `flow doctor` compares them."""
    path = target / "AGENT" / ".flow-version"
    try:
        cur = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cur = {}
    v = template_version()
    cur["tools"] = v
    if docs_too or "docs" not in cur:
        cur["docs"] = v if docs_too else cur.get("docs", "unknown")
    cur["updated"] = datetime.date.today().isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cur, indent=1) + "\n", encoding="utf-8")
    print(f"stamp  {path} {cur}")


def copy_tools(dst):
    out = dst / "AGENT" / "tools"
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(HERE / "tools", out, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    print(f"tools -> {out}")
    shutil.copyfile(HERE / "supervisor.py", dst / "supervisor.py")  # the watchdog lives in the project root; refreshed with the tools
    print(f"write  {dst / 'supervisor.py'}")


def put(src, dst, force, subst=None):
    if dst.exists() and not force:
        print(f"keep   {dst}")
        return
    text = src.read_text(encoding="utf-8")
    for k, v in (subst or {}).items():
        text = text.replace(k, v)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
    print(f"write  {dst}")


def stack_rules(stack):
    p = HERE / "tools" / "profiles" / f"{stack}.json"
    if not p.exists():
        return ""
    rules = json.loads(p.read_text(encoding="utf-8")).get("worker_rules", [])
    return "\n".join(f"- {r}" for r in rules)


def ensure_gitignore(target):
    gi = target / ".gitignore"
    have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    add = [l for l in GITIGNORE if l not in have]
    if add:
        with open(gi, "a", encoding="utf-8", newline="\n") as f:
            f.write(("\n" if have and have[-1] != "" else "") + "\n".join(add) + "\n")
        print(f"update {gi} (+{len(add)} lines)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target")
    ap.add_argument("--stack", default="auto")
    ap.add_argument("--project", default="")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--update-tools", action="store_true")
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--preset", default=None,
                    help="supervisor setup (see tools/presets/): remote (default) | one-card | strata; applied to a NEW AGENT/flow.json only")
    ap.add_argument("--context-files", default="AGENTS.md,QWEN.md",
                    help="root files that point the supervisor CLI at AGENT/SUPERVISOR.md (e.g. add GEMINI.md,CLAUDE.md)")
    a = ap.parse_args()
    target = Path(a.target).resolve()
    avail = sorted(p.stem for p in (HERE / "tools" / "profiles").glob("*.json"))
    if a.stack != "auto" and a.stack not in avail:
        sys.exit(f"unknown stack '{a.stack}'. Available: {', '.join(avail)} (or 'auto')")
    sys.dont_write_bytecode = True  # importing flowlib must not leave __pycache__ in the template
    sys.path.insert(0, str(HERE / "tools"))
    from flowlib import presets
    preset_name = a.preset or presets.DEFAULT
    try:
        preset = presets.get(preset_name, HERE / "tools" / "presets")
    except presets.PresetError as e:
        sys.exit(str(e))
    target.mkdir(parents=True, exist_ok=True)
    copy_tools(target)
    put(HERE / "tools" / "templates" / "init.ps1", target / "init.ps1", a.force)  # project root; the architect owns it (kept unless --force)
    if a.update_tools:
        stamp_version(target, docs_too=False)
        print("note: manuals in AGENT/*.md were NOT touched; see CHANGELOG.md for what changed there (flow doctor shows the gap)")
        return 0
    name = a.project or target.name
    agent = target / "AGENT"
    for src in sorted((HERE / "agent").rglob("*")):
        if not src.is_file() or src.name == "ROOT_AGENTS.md" or src.stem.endswith("_pl"):  # *_pl.md = Polish copies of the manuals, for humans only
            continue
        rel = src.relative_to(HERE / "agent")
        subst = {}
        is_new_config = src.name == "flow.json" and (a.force or not (agent / rel).exists())
        if src.name == "flow.json":
            subst = {"{{PROJECT}}": name, "{{STACK}}": a.stack}
        put(src, agent / rel, a.force, subst)
        if is_new_config:
            presets.apply_to_file(agent / rel, preset_name, HERE / "tools" / "presets")
            print(f"preset {preset_name}: {preset.get('title', '')}")
        elif src.name == "flow.json" and a.preset:
            print(f"keep   AGENT/flow.json was not changed; switch with: python AGENT/tools/flow.py preset {preset_name} --apply")
    rules = agent / "RULES.md"
    text = rules.read_text(encoding="utf-8")
    block = stack_rules(a.stack)
    if block and "<!-- STACK-RULES-BEGIN -->\n<!-- STACK-RULES-END -->" in text:
        rules.write_text(text.replace("<!-- STACK-RULES-BEGIN -->\n<!-- STACK-RULES-END -->",
                                      f"<!-- STACK-RULES-BEGIN -->\n{block}\n<!-- STACK-RULES-END -->"), encoding="utf-8")
        print(f"rules  stack rules for '{a.stack}' inserted into RULES.md")
    (agent / "acceptance").mkdir(exist_ok=True)
    stamp_version(target, docs_too=a.force or not (agent / ".flow-version").exists())
    for fn in [f.strip() for f in a.context_files.split(",") if f.strip()]:
        put(HERE / "agent" / "ROOT_AGENTS.md", target / fn, a.force)
    ensure_gitignore(target)
    git = shutil.which("git")
    if git and not (target / ".git").exists():
        subprocess.run([git, "init", "-q"], cwd=str(target))
        print("git    initialised repository")
    if git and a.commit:
        subprocess.run([git, "add", "-A"], cwd=str(target))
        r = subprocess.run([git, "commit", "-q", "-m", "Install project flow"], cwd=str(target), capture_output=True, text=True)
        print("git    committed" if r.returncode == 0 else f"git    commit failed: {r.stderr.strip()[:200]}")
    print("\nNext:\n  cd " + str(target) + "\n  python AGENT/tools/flow.py doctor\n  python AGENT/tools/flow.py status")
    print("Edit AGENT/flow.json (models, supervisor endpoint). Create the worker model: ollama create <name> -f AGENT/Modelfile.qwen")
    print(f"Supervisor setup: {preset_name} (change it with: python AGENT/tools/flow.py preset <name> --apply). To prepare:")
    for line in preset.get("needs", []):
        print(f"  - {line}")
    if not a.preset:
        print("  (no --preset given: the default 'remote' was used; local supervisor on the same card: --preset one-card; one local engine for both roles: --preset strata)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
