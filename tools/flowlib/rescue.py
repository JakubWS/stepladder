"""The catch-all of supervisor.py: a situation no rule solves is handed to the editing agent CLI (escalation.cmd, normally Claude), which may
change the project to get the run going again. The machine does not trust it: afterwards `violations` compares the tree with the commit it
started from, and anything that breaks a rule is thrown away as a whole. It never gets `flow release`, and it cannot push or commit by itself
(a commit it makes anyway is checked with the rest)."""
import time
from pathlib import Path

from . import agentcli, gitx, testgate
from .steps import Steps
from .util import read_text_or

PACK = """# Rescue pack
An unattended coding pipeline is stuck and no rule of its watchdog can solve it. You are its supervisor now: find the cause and REMOVE it, so
that `python AGENT/tools/flow.py start` can go on. Read AGENT/SUPERVISOR.md (section "Blockade procedure"), AGENT/AUTOPILOT_STOP.md, the logs
in tmp/flow/ and whatever else you need. You may edit project files, the plan (AGENT/STEPS.md, preferably through `flow amend`), the frozen
tests and the scenarios, and run `python AGENT/tools/flow.py` commands.

## The problem
{problem}

## Rules (the machine checks them; breaking one throws ALL your changes away)
- never remove or weaken a test: no test file may lose cases or assertions or be deleted, nothing may be skipped
- a finished step stays finished; do not tick a step yourself
- do not touch AGENT/tools/, supervisor.py or AGENT/flow.json; do not commit, push or release; do not run `flow start` (the watchdog does)

## What `flow status` says
{status}

## End of the stop report
{stop}
"""

PROTECTED = ("AGENT/tools/", "supervisor.py", "AGENT/flow.json")


def command(cfg):
    """The editing CLI, or [] when there is none."""
    if not agentcli.configured(cfg) or not agentcli.available(cfg):
        return []
    cmd = list(agentcli.command(cfg))
    if Path(cmd[0]).stem.lower() == "claude":
        cmd[1:1] = ["--disallowedTools", "Bash(python AGENT/tools/flow.py release*),Bash(git push*)"]
    return cmd


def _lines(cfg, *args):
    return [ln for ln in gitx.git(cfg.root, *args).stdout.splitlines() if ln]


def violations(cfg, base, done_before):
    """Why the work since commit `base` must not be kept ([] = it may)."""
    out = []
    if gitx.git(cfg.root, "merge-base", "--is-ancestor", base, "HEAD").returncode != 0:
        out.append("the history was rewritten")
    changed = set(_lines(cfg, "diff", "--name-only", "--no-renames", base)) | set(_lines(cfg, "ls-files", "--others", "--exclude-standard"))
    for rel in sorted(changed):
        if rel.startswith(PROTECTED):
            out.append(f"{rel} is protected")
            continue
        old = gitx.git(cfg.root, "show", f"{base}:{rel}")
        if old.returncode != 0 or rel.startswith("tmp/"):
            continue
        before = testgate.count(cfg.profile, old.stdout)
        if not before["cases"]:
            continue
        after = testgate.count(cfg.profile, read_text_or(cfg.root / rel))
        if after["cases"] < before["cases"] or after["asserts"] < before["asserts"] or (after["skipped"] and not before["skipped"]):
            out.append(f"{rel} lost tests or assertions")
    lost = set(done_before) - set(Steps.load(cfg.steps_file).done_ids())
    if lost:
        out.append("finished steps are no longer finished: " + ", ".join(sorted(lost)))
    return out


def _state(cfg):
    """What a session can change in the repository: the commit, the list of changes and their content."""
    return "".join(gitx.git(cfg.root, *a).stdout for a in (("rev-parse", "HEAD"), ("status", "--porcelain"), ("diff", "HEAD")))


def run(cfg, problem, status, say):
    """One rescue session. Returns (kept, what happened, provider limit)."""
    cmd = command(cfg)
    if not cmd:
        return False, "no editing agent CLI (escalation.backend = agent_cli)", ""
    base = gitx.git(cfg.root, "rev-parse", "HEAD").stdout.strip()
    done = list(Steps.load(cfg.steps_file).done_ids())
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if not gitx.is_clean(cfg.root):  # what was lying in the tree survives whatever happens next
        gitx.save_work(cfg.root, cfg.tmp / f"rescue-{stamp}-before")
    cfg.tmp.mkdir(parents=True, exist_ok=True)
    pack = cfg.tmp / f"rescue-{stamp}.md"
    stop = read_text_or(cfg.agent / "AUTOPILOT_STOP.md")[-4000:]
    pack.write_text(PACK.format(problem=problem, status=status.strip(), stop=stop or "(none)"), encoding="utf-8")
    rel = pack.relative_to(cfg.root).as_posix()
    before = _state(cfg)
    res = agentcli.session(cfg, rel, f"Read the file {rel} and follow it exactly.", say, timeout=int(cfg.get("escalation.timeout_sec", 1500)), cmd=cmd)
    (cfg.tmp / f"rescue-{stamp}.log").write_text(res["text"], encoding="utf-8")
    if res["limit"]:
        return False, "the model provider is at its limit", res["limit"]
    bad = violations(cfg, base, done)
    if bad:
        gitx.save_work(cfg.root, cfg.tmp / f"rescue-{stamp}-rejected")
        gitx.git(cfg.root, "reset", "-q", "--hard", base)
        gitx.git(cfg.root, "clean", "-fdq")
        return False, "thrown away: " + "; ".join(bad), ""
    if _state(cfg) == before:  # leftovers nobody looked at are not committed
        return False, "it changed nothing (tmp/flow/rescue-*.log)", ""
    if not gitx.is_clean(cfg.root):
        ok, msg = gitx.commit_all(cfg.root, f"supervisor.py rescue: {problem.splitlines()[0][:80]}")
        if not ok:
            return False, f"the commit failed: {msg[:200]}", ""
    return True, f"kept (git log {base[:7]}..HEAD)", ""
