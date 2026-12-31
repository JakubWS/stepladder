"""Repair of a plan that does not lint (supervisor.py, PHASE PLANNING): the agent CLI (Claude) proposes PLAN blocks, the machine applies ALL of
them together and keeps them only when the whole plan lints afterwards. Nothing the CLI writes is run; only `REPLACE` of a pending step and
`SPEC` (one frozen test of a pending step) exist, and a test never comes out with fewer cases or assertions than it had."""
import argparse

from . import advisor, agentcli, amend, gitx, specs, testgate
from .lint import lint
from .steps import Steps
from .util import clip, read_text_or

PACK = """# Plan repair pack
The plan AGENT/STEPS.md of an automated coding pipeline does not pass its mechanical lint, so nothing can run. Repair it with the SMALLEST
change that removes every error below without changing what the plan delivers. Read any project file you need. Do NOT change any file yourself:
answer with one or more blocks of exactly this form, nothing else is applied. All blocks are applied together.
{begin}
ACTION: REPLACE or SPEC   (REPLACE = new text of one not yet finished step; SPEC = new content of one of its frozen tests)
PATH: only for SPEC: the test path as listed under Spec-tests
REASON: one or two sentences with the evidence
CONTENT:
for REPLACE: the whole step, starting with its "## Sxx Title" line, all fields; for SPEC: the whole new file
{end}
Rules: never weaken or remove a test or an assertion (add real ones when a test has too few); never edit a finished step. If the errors cannot
be repaired this way, answer with one line saying why and no block.

## Lint errors
{errors}

## Steps named in the errors (and pending steps next to them)
{steps}

## Their frozen tests (source: AGENT/spec-tests/<step>/<path>)
{tests}
"""


def errors_of(cfg):
    """(steps, lint errors); no steps at all is not something this module repairs."""
    try:
        steps = Steps.load(cfg.steps_file)
    except FileNotFoundError:
        return None, []
    return steps, lint(cfg, steps)[0] if steps.order else []


def weakens(cfg, step, path, content):
    """Why `content` must not replace the frozen test `path` ('' = it may)."""
    old = testgate.count(cfg.profile, read_text_or(specs.source(cfg, step, path)))
    new = testgate.count(cfg.profile, content)
    if new["cases"] < old["cases"] or new["asserts"] < old["asserts"]:
        return f"{path}: {old['cases']} tests / {old['asserts']} assertions would become {new['cases']} / {new['asserts']}"
    if (new["trivial"] and not old["trivial"]) or (new["skipped"] and not old["skipped"]):
        return f"{path}: a trivial or skipped test would appear"
    return ""


def _named(steps, errors):
    pending = [i for i in steps.order if i not in steps.done_ids()]
    named = [i for i in pending if any(i in e for e in errors)]
    near = [pending[j] for i in named for j in (pending.index(i) - 1, pending.index(i) + 1) if 0 <= j < len(pending)]
    return sorted(set(named + near), key=pending.index) or pending[:4]


def build_pack(cfg, steps, errors):
    ids = _named(steps, errors)
    tests = [f"### {i}: {rel}\n{clip(read_text_or(specs.source(cfg, steps.get(i), rel)), 5000, 1000)}"
             for i in ids if any(i in e for e in errors) for rel in steps.get(i).spec_tests()]
    return PACK.format(begin=advisor.PLAN_BEGIN, end=advisor.PLAN_END, errors="\n".join(errors),
                       steps=clip("\n\n".join(steps.get(i).raw for i in ids), 14000, 2000), tests=clip("\n\n".join(tests), 20000, 2000) or "-")


def ask(cfg, steps, errors, say):
    """(plan blocks, '' | provider limit)."""
    pack = cfg.tmp / "planfix.md"
    cfg.tmp.mkdir(parents=True, exist_ok=True)
    pack.write_text(build_pack(cfg, steps, errors), encoding="utf-8")
    rel = pack.relative_to(cfg.root).as_posix()
    cmd = advisor.agent_cmd(cfg)
    res = agentcli.session(cfg, rel, f"Read the file {rel} and follow it exactly. Do not modify any file.", say,
                           produced=lambda out, before: bool(advisor.parse_plans(out)),
                           timeout=int(cfg.get("advisor.timeout_sec", 600)), cmd=cmd)
    (cfg.tmp / "planfix-answer.log").write_text(res["text"], encoding="utf-8")
    if not gitx.is_clean(cfg.root):  # the tree was clean before (checked by the caller), so this is the CLI's doing
        say("the CLI changed files although it is read-only; reverted")
        gitx.rollback(cfg.root)
    return advisor.parse_plans(res["text"]), res["limit"]


def _apply_one(cfg, block, number):
    """Apply one block to the working tree (no commit). Returns '' or why it was refused."""
    steps = Steps.load(cfg.steps_file)
    if block["action"] == "REPLACE":
        new = cfg.tmp / f"planfix-{number}.md"
        new.write_text(block["content"], encoding="utf-8")
        secs, why = amend._sections_of(new)
        if secs is None or len(secs) != 1:
            return why or "a REPLACE block must hold exactly one step"
        old, why = amend._replace(cfg, steps, next(iter(secs)), secs)
        return "" if old is not None else why
    path = block["path"]
    sid = next((i for i in steps.order if i not in steps.done_ids() and path in steps.get(i).spec_tests()), "")
    if not sid:
        return f"{path} is not a frozen test of a pending step"
    why = weakens(cfg, steps.get(sid), path, block["content"])
    if why:
        return "it weakens a test: " + why
    new = cfg.tmp / f"planfix-{number}.txt"
    new.write_bytes(block["content"].encode("utf-8"))
    code = amend._amend_spec(cfg, argparse.Namespace(spec=[sid, path], reason=block["reason"], from_file=str(new), no_commit=True))
    if code == 0 and not gitx.is_tracked(cfg.root, path):
        (cfg.root / path).unlink(missing_ok=True)  # the autopilot copies it in again
    return "" if code == 0 else f"the spec amendment of {path} was refused"


def apply_all(cfg, blocks):
    """All blocks or nothing. Returns the reasons it was not kept ([] = committed)."""
    why = [w for w in (_apply_one(cfg, b, n) for n, b in enumerate(blocks)) if w]
    why += errors_of(cfg)[1]
    if why:
        gitx.rollback(cfg.root)
        return why
    paths = [p for p in ("AGENT/STEPS.md", "AGENT/spec-tests", "AGENT/DEVIATIONS.md") if (cfg.root / p).exists()]
    ok, msg = gitx.commit_paths(cfg.root, paths, "plan: lint errors repaired by supervisor.py")
    if ok:
        gitx.rollback(cfg.root)  # the tree was clean before: what the commit left out (the tree copy of a later step's test) is undone
        return []
    gitx.rollback(cfg.root)
    return [f"the commit failed: {msg[:200]}"]
