"""flow change FILE: the entry point for changes that come AFTER the plan (typically after the project is finished).

You write what you want changed in a file. `flow change FILE` sends it - with the facts a planner needs, nothing more - to a stronger model (the
agent CLI: Gemini) that drafts NEW plan steps, the frozen tests for them and a REFERENCE solution. Nothing it produces is trusted: the machine checks
it in a sandbox copy of the project BEFORE anything touches the real tree, and sends the findings back for up to `change.rounds` rounds.

    flow change CHANGES.md              plan, validate, apply and commit the new steps; then YOU approve (`flow plan-approve`) and `flow start`
    flow change CHANGES.md --dry-run    plan and validate only; the result stays in tmp/flow/change/out/
    flow start --change CHANGES.md      the same (a switch on the entry point you already know); it never starts the autopilot loop

What is validated, in this order (each finding goes back to the planner):
  1. structure: only NEW steps with exactly the next ids, safe paths, every Spec-test declared AND present, every file a step lists under Files
     has a reference version (files nobody uses - leftovers of an earlier round - are ignored and never applied);
  2. the whole plan lints (`flow lint`: sizes, test cases with values, Covers / Definition of done, scenarios);
  3. in a sandbox copy (a git repo of its own), step by step as the autopilot will do it: the step's frozen tests / Accept scripts must FAIL before the
     step (`flow red-check`); then the reference files of the step are laid over the copy and `flow gates Sxx` runs - EVERY gate the autopilot applies
     (Files list, sizes, static analysis, the Command lines, assertion density and guard tokens, acceptance scripts, mutation if enabled, and the full
     regression: the old suite plus the new tests so far). A change that breaks old behaviour nobody planned for shows up here, not in the middle of an
     unattended run; so does a test the autopilot's own gates would reject.
The reference solution is only a proof; it never enters the project (tmp/flow/change/out/solution/). It runs on this machine like any generated
code, in a COPY of the project with the credentials dropped from the environment - but it is not an OS sandbox.
Approval stays with the human: the steps are appended and committed, `AGENT/DONE` is removed (the project is open again), the plan is NOT approved.
"""
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from . import advisor, agentcli, gates, gitx, greencheck, proc, reqs, specs, state
from .amend import _add, _title
from .lint import lint
from .steps import Steps
from .supervisor import extract_sections, tree_listing
from .util import clip, glob_match, now, read_text, read_text_or, write_bytes_text

BEGIN_FILE = re.compile(r"^=== FILE: (.+?) ===\s*$")
DEFAULT_ROUNDS = 3
OUT_REL = "tmp/flow/change/out"

CONTRACT = """You are the planner of an automated coding pipeline. The project is finished (or in progress); the CHANGE REQUEST below must become NEW plan
steps that a SMALL local model (Qwen3-coder, 32k context) will implement one by one, each verified by a machine. You write the steps, the tests that
define "done" and a reference solution. You do NOT change the project: write ONLY inside `tmp/flow/change/out/` (any other change is reverted).

## Read first (open them; your working directory is the project root)
- `AGENT/PLANNER.md`: the step template and its rules, enforced by `flow lint`. FOLLOW IT EXACTLY (field names, backticked paths, 3-8 numbered cases with exact values).
- `AGENT/RULES.md`, `AGENT/spec/*.md` (architecture, Definition of done), `AGENT/STEPS.md` (the plan so far: copy the style of the finished steps) and the source files your steps touch.

## Output: files under `tmp/flow/change/out/` (create the folders; paths inside are relative to the PROJECT ROOT)
- `STEPS.new.md`: the new steps only - for each `## Sxx Title` section in the exact format of PLANNER.md (the index lines are generated; omit them).
- `spec-tests/Sxx/<project path>`: the FROZEN tests of step Sxx, e.g. `spec-tests/S21/tests/test_x_spec.py` (declared in the step as `Spec-tests: `tests/test_x_spec.py``).
- `solution/Sxx/<project path>`: your REFERENCE version of EVERY file step Sxx lists under Files (including the step's own test files), complete files, not diffs.
- `acceptance/<name>`: optional end-to-end `Accept:` scripts (declared in the step as `Accept: `python AGENT/acceptance/<name>``; exit code 1 on failure).
- `dod.add.md`: optional new Definition-of-done lines (`- D12: text`, `- D13 (ui): text`), ids continuing after the last one; steps cover them with `Covers:`.
- `scenarios/<Pxx-slug>.json`: optional GUI scenarios (format: `AGENT/tools/proof/README.md`) for `(ui)` items.
- `NOTES.md` (max 40 lines): `Assumptions` (every value the request left open and you decided), `Risks`, `Questions for the human`.
If you cannot write files, print each file instead as a block `=== FILE: <path under out/> ===` followed by the content; the runner stores them.

## Rules for a change
1. Only ADD steps, with exactly the ids given below, in that order. Never edit, split or renumber a finished step.
2. One responsibility per step, within the limits below; order bottom-up; a step depends only on files and earlier steps.
3. Independent tests: every `code`, `data`, `refactor` or `ui` step has `Spec-tests` (frozen, you write them now) or an `Accept` script. Expected values come from the REQUEST
   and the source of truth, never from the implementation you imagine. They must FAIL before the step for the right reason (missing code) and PASS with your reference.
4. The machine lays your reference files over a COPY of the project step by step: the spec tests must fail before the step and pass after it, and at the end the WHOLE
   existing suite plus all new tests must pass. So: the reference of a step is cumulative with the earlier steps' references and complete.
5. If the change contradicts behaviour that EXISTING tests assert, find those tests (search the test sources for the old behaviour) and plan a step that updates them: the test
   file goes under `Files`, the step says `Allow-test-change: yes`, and your reference holds the updated file. Do not leave old tests failing.
6. No placeholders (TBD, TODO, ???), no new dependency unless the request demands it (then a first step that adds it, and a note), no network.
7. A step whose result only a human can judge (taste, layout) is not a machine step: put it under Questions in NOTES.md."""


# ---------------------------------------------------------------- preconditions and small helpers
def work_dir(cfg):
    return cfg.tmp / "change"


def planner_cmd(cfg):
    c = cfg.get("change.cmd")
    if isinstance(c, list) and c:
        return [str(x) for x in c]
    # NOT advisor.cmd: that one may be a read-only mode of the CLI, and the planner has to write its files
    return agentcli.command(cfg) if agentcli.configured(cfg) else []


def planner_status(cfg):
    cmd = planner_cmd(cfg)
    if not cmd:
        return False, ("no agent CLI configured (set escalation.backend = agent_cli and escalation.cmd, or change.cmd): `flow change` sends the request "
                       "to a stronger model; `flow preset one-card` sets it up")
    if not shutil.which(cmd[0]):
        return False, f"the agent CLI '{cmd[0]}' is not in PATH"
    return True, cmd[0]


def doctor_checks(cfg, add):
    ok, why = planner_status(cfg)
    if ok:
        add("OK", "change planner", f"{why} (`flow change FILE` plans a change request into new steps)")
    elif not planner_cmd(cfg):
        # nothing configured: `flow change` is an optional extra (the `remote` preset has no agent CLI on purpose), not a defect of the setup
        add("OK", "change planner", f"not configured - `flow change` is unavailable (optional): {why}")
    else:
        add("WARN", "change planner", f"`flow change` cannot run: {why}")


def new_ids(steps, k):
    nums = [int(m.group(1)) for s in steps.order for m in [re.match(r"S(\d+)", s)] if m]
    width = max([2] + [len(m.group(1)) for s in steps.order for m in [re.match(r"S(\d+)", s)] if m])
    top = max(nums) if nums else 0
    return [f"S{top + i:0{width}d}" for i in range(1, k + 1)]


def slug(text, n=40):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:n].strip("-")) or "change"


def request_title(text):
    for ln in text.splitlines():
        t = ln.strip().lstrip("#").strip()
        if t:
            return clip(t, 80, 0)
    return "change request"


def safe_rel(rel):
    """A project-relative path a planner may name: no absolute paths, no `..`, nothing inside AGENT/, .git/ or tmp/."""
    r = rel.replace("\\", "/").strip()
    if not r or r.startswith("/") or re.match(r"^[A-Za-z]:", r) or ".." in r.split("/"):
        return False
    return not r.startswith(("AGENT/", ".git/", "tmp/"))


def dirty_except(cfg, rel_request):
    out = []
    # -uall: an untracked DIRECTORY is listed file by file (`?? changes/fix.md`), not as `?? changes/`: the request in a new folder is still found
    for ln in gitx.git(cfg.root, "status", "--porcelain", "-uall").stdout.splitlines():
        path = ln[3:].strip().strip('"')
        if rel_request and path == rel_request:
            continue
        out.append(ln)
    return out


# ---------------------------------------------------------------- the pack
def dod_next(cfg):
    ids = [int(i[1:]) for i, _, _ in reqs.dod_items(cfg)]
    return f"D{(max(ids) if ids else 0) + 1}"


def plan_so_far(steps, limit=4500):
    rows, done = [], steps.done_ids()
    last = steps.order[-25:]
    for sid in steps.order:
        s = steps.sections[sid]
        mark = "x" if sid in done else " "
        extra = f" - Files: {', '.join(s.files())}" if sid in last else ""
        rows.append(f"- [{mark}] {sid} {s.title}{extra}")
    return clip("\n".join(rows), limit, 600)


def build_pack(cfg, request, steps, round_no, rounds, findings):
    L = cfg.data["limits"]
    ids = new_ids(steps, 3)
    test_cmd = cfg.get("check.test_cmd") or cfg.prof("test_cmd") or "(see AGENT/flow.json)"
    if isinstance(test_cmd, list):
        test_cmd = " ".join(str(x) for x in test_cmd)
    parts = [f"# Change request pack (round {round_no} of {rounds})", CONTRACT,
             "## The change request (verbatim)", clip(request.strip(), int(cfg.get("change.max_request_chars", 20000)), 0),
             "## Ids and limits",
             f"- New step ids start at {ids[0]} (then {ids[1]}, {ids[2]}, ... contiguous, in order; at most {int(cfg.get('change.max_new_steps', 12))} steps).",
             f"- Next free Definition-of-done id: {dod_next(cfg)}.",
             f"- Limits (`flow lint` enforces them): max {L.get('max_files_per_step')} files per step, {L.get('min_tests_per_step')}-{L.get('max_tests_per_step')} test cases per step, "
             f"files up to {L.get('max_file_lines')} lines, functions up to {L.get('max_func_lines')} lines, a step text up to {L.get('max_step_chars')} characters.",
             f"- Project: {cfg.data.get('project')}; stack: {cfg.stack}; test command behind `flow check`: {test_cmd}. Writable areas: {', '.join(cfg.writable())}.",
             "## The plan so far", plan_so_far(steps),
             "## Project files (depth 3)", tree_listing(cfg, 120)]
    if findings:
        parts += ["## FINDINGS of the machine on your previous output (the files are still in tmp/flow/change/out/: fix them IN PLACE, rewrite only what must change)", findings]
    return "\n\n".join(parts) + "\n"


# ---------------------------------------------------------------- what the planner left in out/
def parse_blocks(text):
    """{path: content} from `=== FILE: path ===` blocks printed on stdout (a code fence around a whole block is dropped)."""
    out, cur, buf = {}, None, []
    for ln in (text or "").splitlines():
        m = BEGIN_FILE.match(ln.strip())
        if m:
            if cur is not None:
                out[cur] = buf
            cur, buf = m.group(1).strip().strip("`"), []
        elif cur is not None:
            buf.append(ln)
    if cur is not None:
        out[cur] = buf
    clean = {}
    for path, lines in out.items():
        while lines and not lines[-1].strip():
            lines.pop()
        if lines and lines[0].strip().startswith("```") and lines[-1].strip() == "```":
            lines = lines[1:-1]
        clean[path] = "\n".join(lines) + "\n"
    return clean


def store_blocks(out_dir, blocks):
    stored = []
    for path, text in blocks.items():
        rel = path.replace("\\", "/").strip()
        if rel.startswith(("tmp/flow/change/out/", "out/")):
            rel = rel.split("out/", 1)[1]
        if not safe_rel(rel):
            continue
        p = out_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        stored.append(rel)
    return stored


def staged(out_dir):
    """What is in out/: {'steps': text, 'spec': {sid: {rel: bytes}}, 'solution': {sid: {rel: bytes}}, 'accept': {name: bytes}, 'dod': text,
    'scenarios': {name: bytes}, 'notes': text}."""
    root, bad = out_dir.resolve(), []

    def inside(p):
        """A file that really lives under out/: a symlink to somewhere else would copy foreign content (a key, a config) into the project."""
        try:
            p.resolve().relative_to(root)
        except ValueError:
            bad.append(p.relative_to(out_dir).as_posix())
            return False
        return p.is_file()

    def tree(sub):
        res = {}
        base = out_dir / sub
        for p in sorted(base.rglob("*")) if base.is_dir() else []:
            if (p.is_file() or p.is_symlink()) and inside(p):
                parts = p.relative_to(base).parts
                res.setdefault(parts[0], {})["/".join(parts[1:])] = p.read_bytes()
        return {k: {r: b for r, b in v.items() if r} for k, v in res.items()}

    def flat(sub):
        base = out_dir / sub
        return {p.name: p.read_bytes() for p in sorted(base.glob("*")) if inside(p)} if base.is_dir() else {}

    def ages(sub):
        base = out_dir / sub
        return {p.name: p.stat().st_mtime for p in base.glob("*") if p.is_file()} if base.is_dir() else {}

    return {"scenario_age": ages("scenarios"), "steps": read_text_or(out_dir / "STEPS.new.md"), "spec": tree("spec-tests"), "solution": tree("solution"), "accept": flat("acceptance"),
            "dod": read_text_or(out_dir / "dod.add.md"), "scenarios": flat("scenarios"), "notes": read_text_or(out_dir / "NOTES.md"), "bad": bad}


# ---------------------------------------------------------------- 1. structure
def split_steps(cfg, st):
    """(Steps of the new sections only, {id: section text}); (None, {}) when there are none."""
    secs = extract_sections(st["steps"])
    if not secs:
        return None, {}
    idx = "\n".join(f"- [ ] {i} {_title(t)}" for i, t in secs.items())
    return Steps(f"# STEPS\n\n{idx}\n\n---\n\n" + "\n\n".join(secs.values()) + "\n"), secs


def check_structure(cfg, st, steps):
    f = [f"out/{p} is a symlink or points outside out/: write regular files only" for p in st.get("bad", [])]
    new, secs = split_steps(cfg, st)
    if new is None:
        return ["STEPS.new.md has no '## Sxx Title' sections (or the file is missing): write the new steps there, in the format of AGENT/PLANNER.md"], None, {}
    cap = int(cfg.get("change.max_new_steps", 12))
    want = new_ids(steps, len(secs))
    if list(secs) != want:
        f.append(f"step ids must be exactly {', '.join(want)} in this order (found: {', '.join(secs)}); finished steps cannot be changed or renumbered")
    if len(secs) > cap:
        f.append(f"{len(secs)} new steps: at most {cap} per change request (split the request into two)")
    for sid, sec in secs.items():
        step = new.get(sid)
        have_spec = st["spec"].get(sid, {})
        declared = list(step.spec_tests())
        for rel in declared:
            if rel not in have_spec:
                f.append(f"{sid}: Spec-tests lists {rel} but out/spec-tests/{sid}/{rel} does not exist")
        for rel in have_spec:
            if not safe_rel(rel):
                f.append(f"{sid}: unsafe spec test path {rel}")
        for name in step.accept():
            m = re.search(r"AGENT/acceptance/(\S+)", name)
            if m and m.group(1).strip("`'\"") not in st["accept"]:
                f.append(f"{sid}: Accept uses AGENT/acceptance/{m.group(1)} but out/acceptance/{m.group(1)} does not exist")
        kind = step.kind()
        if kind in ("code", "data", "refactor", "ui") and not declared and not step.accept() and cfg.get("change.require_independent_tests", True):
            f.append(f"{sid}: a {kind} step needs Spec-tests or an Accept script (tests the local worker writes itself prove little; see PLANNER.md)")
        sol = st["solution"].get(sid, {})
        if kind not in ("doc", "spike"):
            for rel in step.files():
                if "*" not in rel and rel not in sol and rel not in declared:
                    f.append(f"{sid}: out/solution/{sid}/{rel} is missing: give the reference version of every file the step lists under Files")
            for rel in sol:
                if not safe_rel(rel):
                    f.append(f"{sid}: unsafe reference path {rel}")
    if st["dod"].strip():
        items = [ln for ln in st["dod"].splitlines() if ln.strip()]
        bad = [ln for ln in items if not reqs.ITEM.match(ln)]
        if bad:
            f.append(f"dod.add.md: lines must look like '- D12: text' / '- D13 (ui): text'; got: {clip(bad[0], 80, 0)}")
        known = {i for i, _, _ in reqs.dod_items(cfg)}
        clash = sorted({m.group(1).upper() for m in map(reqs.ITEM.match, items) if m and m.group(1).upper() in known})
        if clash:
            f.append(f"dod.add.md: {', '.join(clash)} already exist in the Definition of done; continue with {dod_next(cfg)}")
    return f, new, secs


def scenario_id(name, data):
    """The id of a GUI scenario: its `id` field, else the `P02` in front of the file name."""
    try:
        sid = json.loads(data.decode("utf-8")).get("id")
        if isinstance(sid, str) and sid:
            return sid
    except (ValueError, AttributeError, UnicodeDecodeError):
        pass
    return re.split(r"[-_.]", name, 1)[0]


def prune_scenarios(st):
    """One file per scenario id: a planner that renamed `P02-old.json` to `P02-new.json` in a later round left BOTH in out/, and both would be applied
    (two scenarios with the same id). The newest file wins; the older ones are dropped and reported."""
    by_id, ignored = {}, []
    for name, data in st["scenarios"].items():
        by_id.setdefault(scenario_id(name, data), []).append(name)
    age = st.get("scenario_age", {})
    for sid, names in by_id.items():
        if len(names) < 2:
            continue
        keep = max(names, key=lambda n: (age.get(n, 0), n))
        for n in names:
            if n != keep:
                ignored.append(f"out/scenarios/{n} (scenario {sid} is also written as {keep}, which is newer)")
                del st["scenarios"][n]
    return ignored


def prune(st, secs, new):
    """Drop what the plan does not use, IN PLACE, and say what: files of an earlier round (a step id that no longer exists, a test the step stopped listing,
    a reference file the step may not write, an Accept script no step runs). They are never applied and never laid over the sandbox - the proof holds exactly
    what a worker could produce. A reference that really needed such a file fails in the sandbox, with a concrete failure the planner can act on."""
    ignored = []
    for sid in [k for k in st["spec"] if k not in secs]:
        ignored.append(f"out/spec-tests/{sid}/ (no such new step)")
        del st["spec"][sid]
    for sid in [k for k in st["solution"] if k not in secs]:
        ignored.append(f"out/solution/{sid}/ (no such new step)")
        del st["solution"][sid]
    for sid in secs:
        step = new.get(sid)
        declared = set(step.spec_tests())
        for rel in [r for r in st["spec"].get(sid, {}) if r not in declared]:
            ignored.append(f"out/spec-tests/{sid}/{rel} (the step does not list it under Spec-tests)")
            del st["spec"][sid][rel]
        if step.kind() in ("doc", "spike"):
            continue
        for rel in [r for r in st["solution"].get(sid, {}) if r not in declared and not any(glob_match(r, g) or r == g for g in step.files())]:
            ignored.append(f"out/solution/{sid}/{rel} (the step does not list it under Files: the worker could not write it)")
            del st["solution"][sid][rel]
    ignored += prune_scenarios(st)
    used = {m.group(1).strip("`'\"") for sid in secs for c in new.get(sid).accept() for m in [re.search(r"AGENT/acceptance/(\S+)", c)] if m}
    for name in [n for n in st["accept"] if n not in used]:
        ignored.append(f"out/acceptance/{name} (no step runs it)")
        del st["accept"][name]
    return ignored


# ---------------------------------------------------------------- applying a plan (to the sandbox AND to the real tree: the same code)
def append_dod(cfg, text):
    path = cfg.agent / "spec" / "00-assumptions.md"
    body = read_text_or(path)
    add = "\n".join(ln.rstrip() for ln in text.splitlines() if ln.strip()) + "\n"
    m = re.search(r"^##\s+Definition of done[^\n]*\n(.*?)(?=^##\s|\Z)", body, re.M | re.S | re.I)
    if m:
        end = m.end(1)
        head = body[:end].rstrip("\n") + "\n" + add + ("\n" if body[end:].strip() else "")
        new = head + body[end:].lstrip("\n")
    else:
        new = body.rstrip("\n") + "\n\n## Definition of done\n" + add
    write_bytes_text(path, new)


def apply_plan(cfg, st, secs):
    """Append the new steps and lay the planner's frozen files into AGENT/. Returns (the paths written, an error text)."""
    steps = Steps.load(cfg.steps_file)
    old, err = _add(cfg, steps, secs)
    if old is None:
        return [], err
    paths = ["AGENT/STEPS.md"]
    for sid, files in st["spec"].items():
        for rel, data in files.items():
            dst = cfg.agent / "spec-tests" / sid / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        paths.append(f"AGENT/spec-tests/{sid}")
    for name, data in st["accept"].items():
        dst = cfg.agent / "acceptance" / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        paths.append(f"AGENT/acceptance/{name}")
    for name, data in st["scenarios"].items():
        dst = cfg.agent / "scenarios" / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        paths.append(f"AGENT/scenarios/{name}")
    if st["dod"].strip():
        append_dod(cfg, st["dod"])
        paths.append("AGENT/spec/00-assumptions.md")
    return paths, ""


# ---------------------------------------------------------------- 2 + 3 + 4: lint, red/green step by step, regression - in a COPY
def _env(cfg, sb):
    """The environment of everything that runs in the sandbox: no credentials, and every nested `flow` finds the SANDBOX as its project."""
    return proc.sandbox_env(proc.make_env(cfg.env(), drop_secrets=True), sb)


def _flow(cfg, sb, *args, timeout=1800):
    return proc.run([sys.executable, str(cfg.tools / "flow.py"), "--root", str(sb), *args], sb, timeout, _env(cfg, sb))


def _tail(out, n=900):
    return clip((out or "").strip(), 250, n - 250)


def _sb_git(sb, *args):
    ident = {"GIT_AUTHOR_NAME": "flow-change", "GIT_AUTHOR_EMAIL": "flow-change@localhost", "GIT_COMMITTER_NAME": "flow-change",
             "GIT_COMMITTER_EMAIL": "flow-change@localhost"}
    return gitx.git(sb, *args, env=dict(os.environ, **ident))


def sandbox_validate(cfg, st, secs, say, keep=False):
    """Replay the new steps in a COPY of the project exactly as the autopilot will run them, with the planner's reference as the "worker":
    per step the red-check (the frozen tests / Accept scripts FAIL before the step), then the reference files and the frozen tests are laid over the
    copy and `flow gates Sxx` runs - every gate the autopilot applies (Files list, sizes, static analysis, the Command lines, assertion density and
    guard tokens of the tests, acceptance scripts, mutation if enabled, the FULL regression of the old suite plus the earlier new tests) - and the step is
    committed, so the next step starts from it. Returns (findings, report lines). The real tree is never touched."""
    from .config import Cfg
    findings, report = [], []
    sb = Path(tempfile.mkdtemp(prefix="change_"))
    try:
        n = greencheck._copy_project(cfg, sb)
        sbc = Cfg(sb)
        paths, err = apply_plan(sbc, st, secs)
        if err:
            return [f"could not apply the new steps: {err}"], report
        steps = Steps.load(sbc.steps_file)
        errs, warns = lint(sbc, steps)
        if errs:
            return [f"plan lint: {e}" for e in errs[:15]], report
        _sb_git(sb, "init", "-q")
        _sb_git(sb, "add", "-A")
        r = _sb_git(sb, "commit", "-q", "-m", "baseline")
        if r.returncode != 0:
            return [f"the sandbox could not be prepared (git commit: {(r.stdout + r.stderr).strip()[:200]})"], report
        say(f"CHANGE: sandbox {sb} ({n} project files); plan lint OK ({len(warns)} warning(s)); replaying {len(secs)} step(s): red-check, then the reference through all gates")
        for sid in secs:
            step = steps.get(sid)
            if step.spec_tests() or step.accept():
                code, out = _flow(cfg, sb, "red-check", sid)
                if code != 0:
                    findings.append(f"{sid}: red-check FAILED on the project as it is before this step (a test that cannot fail checks nothing; a test that fails for the "
                                    f"wrong reason is a typo): {_tail(out)}")
                    report.append(f"{sid}: red-check FAIL")
                else:
                    report.append(f"{sid}: red-check ok (the frozen tests fail before the step)")
            for rel, data in st["solution"].get(sid, {}).items():
                p = sb / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
            specs.install(sbc, step)  # the FROZEN tests win over anything the reference brought along (as in `flow green-check`)
            code, out = _flow(cfg, sb, "gates", sid)
            if code != 0:
                report.append(f"{sid}: gates FAIL with the reference solution")
                if "full regression failed" in out:
                    findings.append(f"{sid}: regression: with the reference of this step the WHOLE suite (the old tests and the new ones so far) fails. A step changes behaviour that "
                                    f"old tests still assert - plan a step that updates them (Allow-test-change: yes, the test under Files, the updated file in the reference), "
                                    f"or fix the reference: {_tail(out, 1500)}")
                else:
                    findings.append(f"{sid}: the autopilot's gates FAIL with the reference solution laid over the project (the reference is incomplete, a test asserts something "
                                    f"impossible/wrong, or the step breaks a rule of the flow such as the assertion density of the tests): {_tail(out, 1500)}")
                break  # the later steps start from this one: their results would only repeat this failure
            report.append(f"{sid}: gates ok (every gate of the autopilot passes with the reference, full regression included)")
            _sb_git(sb, "add", "-A")
            _sb_git(sb, "commit", "-q", "-m", f"{sid} reference")
        return findings, report
    finally:
        if keep:
            say(f"CHANGE: sandbox kept: {sb}")
        else:
            shutil.rmtree(sb, ignore_errors=True)


# ---------------------------------------------------------------- the planner session
def out_stamp(out_dir):
    """Newest modification time (ns) of anything in out/; 0 when it is empty. A planner that answers a round must change something here."""
    return max([p.stat().st_mtime_ns for p in out_dir.rglob("*") if p.is_file()] or [0]) if out_dir.is_dir() else 0


def ask_planner(cfg, rel_pack, out_dir, say):
    """One session through the model chain. Returns (ok, error text, model, limit, changed). `limit` is '' | 'exhausted' | 'transient' | 'tree'."""
    cmd = planner_cmd(cfg)
    instruction = (f"Read the file {rel_pack} and carry out the task it describes completely. Write ONLY inside {OUT_REL}/ (create it); no other path of the project. "
                   f"Then stop.")
    stamp = out_stamp(out_dir)

    def produced(out, before):  # a real result even if the text looks like a limit message
        return out_stamp(out_dir) > stamp or "=== FILE:" in out

    before = advisor.tree_snapshot(cfg)
    res = agentcli.session(cfg, rel_pack, instruction, say, produced=produced, timeout=int(cfg.get("change.timeout_sec", 1500)), cmd=cmd)
    after = advisor.tree_snapshot(cfg)
    work_dir(cfg).mkdir(parents=True, exist_ok=True)
    n = len(list(work_dir(cfg).glob("planner-*.log"))) + 1
    (work_dir(cfg) / f"planner-{n}.log").write_text(res["text"], encoding="utf-8")  # one log per round: what the model said
    if before != after:
        gitx.save_work(cfg.root, work_dir(cfg) / "planner-wrote")
        ok = advisor.tree_restore(cfg, before)
        say(f"WARN: the planner changed project files although it was told to write only in {OUT_REL}/; reverted ({'tree restored' if ok else 'THE TREE COULD NOT BE RESTORED'}); "
            f"what it wrote is kept in tmp/flow/change/planner-wrote/")
        if not ok:
            return False, "the planner changed the working tree and it could not be restored", res["model"], "tree", False
    if res["limit"]:
        what = ("quota exhausted on every model (" + "; ".join(res["notes"]) + ")") if res["limit"] == "exhausted" else "provider limit (503/429) persisted"
        return False, what, res["model"], res["limit"], False
    blocks = parse_blocks(res["out"])
    if blocks:
        say(f"CHANGE: the planner printed {len(blocks)} file(s); stored: {', '.join(store_blocks(out_dir, blocks)) or 'none'}")
    changed = out_stamp(out_dir) > stamp
    if not (out_dir / "STEPS.new.md").is_file():
        why = "timed out" if res["code"] == 124 else f"exited with {res['code']}" if res["code"] else "wrote no STEPS.new.md"
        return False, f"the planner {why}: {clip(res['out'].strip(), 200, 300)}", res["model"], "", changed
    return True, "", res["model"], "", changed


# ---------------------------------------------------------------- the record and the summary
def next_number(cfg):
    d = cfg.agent / "CHANGES"
    nums = [int(m.group(1)) for p in (d.glob("*.md") if d.is_dir() else []) for m in [re.match(r"(\d+)-", p.name)] if m]
    return (max(nums) if nums else 0) + 1


def write_record(cfg, num, title, request, request_name, st, secs, steps_new, report, rounds_used, model):
    d = cfg.agent / "CHANGES"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{num:03d}-{slug(title)}.md"
    rows = "\n".join(f"| {sid} | {steps_new.get(sid).kind()} | {steps_new.get(sid).title} | {', '.join(steps_new.get(sid).files())} | "
                     f"{len(steps_new.get(sid).spec_tests())} |" for sid in secs)
    body = (f"# Change request {num:03d}: {title}\n\n- Planned: {now()} by {model or 'the agent CLI'} in {rounds_used} round(s)\n- Request file: {request_name}\n"
            f"- Status: planned and machine-validated; NOT approved (the human runs `flow plan-approve`)\n\n## Request (verbatim)\n\n{request.strip()}\n\n"
            f"## New steps\n\n| id | kind | title | files | spec tests |\n|---|---|---|---|---|\n{rows}\n\n## What the machine checked (in a sandbox copy)\n\n"
            + "\n".join(f"- {r}" for r in report) + "\n\n## Planner notes\n\n" + (st["notes"].strip() or "(none)") + "\n\n"
            f"The reference solution was only a proof and is not part of the project (tmp/flow/change/out/solution/).\n")
    write_bytes_text(path, body)
    dev = cfg.agent / "DEVIATIONS.md"
    entry = f"- {now()} CHANGE REQUEST {num:03d} ({title}): steps {', '.join(secs)} added to the plan (AGENT/CHANGES/{path.name})\n"
    write_bytes_text(dev, read_text_or(dev).rstrip("\n") + "\n" + entry if read_text_or(dev).strip() else "# DEVIATIONS\n\n" + entry)
    return path


def print_summary(secs, steps_new, notes, say=print):
    for sid in secs:
        s = steps_new.get(sid)
        say(f"  {sid} [{s.kind()}] {s.title}  files: {', '.join(s.files()) or '-'}  spec tests: {len(s.spec_tests())}  accept: {len(s.accept())}")
    if notes.strip():
        say("NOTES from the planner (assumptions / risks / questions - read them before you approve):")
        for ln in clip(notes.strip(), 1800, 0).splitlines():
            say("  " + ln)


# ---------------------------------------------------------------- the command
def preconditions(cfg, a, req_path):
    """(request text, project-relative request path, error). Everything that must hold BEFORE the planner is asked (and paid for)."""
    from .autopilot import lock_owner
    if not req_path.is_file():
        return None, "", f"the request file does not exist: {req_path}"
    request = read_text(req_path)
    if len(request.strip()) < 20:
        return None, "", "the request file is (almost) empty: describe what you want changed, what must stay as it is and how you will recognise success"
    pid = lock_owner(cfg)
    if pid:
        return None, "", f"the autopilot is running (pid {pid}); `flow stop` first"
    ok, why = planner_status(cfg)
    if not ok:
        return None, "", why
    if not gitx.is_repo(cfg.root) or not gitx.has_head(cfg.root):
        return None, "", "the project is not a git repository with at least one commit"
    try:
        rel_req = req_path.resolve().relative_to(cfg.root).as_posix()
    except ValueError:
        rel_req = ""
    dirty = dirty_except(cfg, rel_req)
    if dirty:
        return None, "", "the working tree is not clean (the new steps are committed on their own):\n" + "\n".join(dirty[:8])
    steps = Steps.load(cfg.steps_file)
    errs, _ = lint(cfg, steps)
    if errs:
        return None, "", "the existing plan does not lint, fix it first (`flow lint`):\n" + "\n".join("  " + e for e in errs[:5])
    open_steps = [i for i in steps.order if i not in steps.done_ids()]
    if open_steps:
        return None, "", (f"{len(open_steps)} step(s) are still open ({', '.join(open_steps[:5])}): the sandbox replays only the NEW steps, so it cannot hold the code of unfinished ones. "
                          f"Finish them (`flow start`) or change the plan with `flow amend`; `flow change` plans on top of a finished plan")
    return request, rel_req, ""


def plan_rounds(cfg, a, request, steps, say, keep=False):
    """The planner <-> machine loop. Returns (status, details): status 'ok' (details = dict with st, secs, steps_new, report, rounds, model),
    'failed' (details = [findings of the last round]), 'stopped' (details = (limit, text))."""
    rounds = int(getattr(a, "rounds", None) or cfg.get("change.rounds", DEFAULT_ROUNDS))
    wd, out_dir = work_dir(cfg), cfg.root / OUT_REL
    out_dir.mkdir(parents=True, exist_ok=True)
    findings, model, history = [], "", []
    for r in range(1, rounds + 1):
        pack = wd / "pack.md"
        pack.write_text(build_pack(cfg, request, steps, r, rounds, "\n".join(f"{i}. {x}" for i, x in enumerate(findings, 1))[:6000]), encoding="utf-8")
        okp, err, model, limit, changed = ask_planner(cfg, pack.relative_to(cfg.root).as_posix(), out_dir, say)
        if limit:
            return "stopped", (limit, err)
        st = secs = steps_new = None
        report = []
        if not okp:
            findings = [err]
        elif r > 1 and not changed:
            findings = ["you changed nothing in tmp/flow/change/out/ since the previous round, so these findings still stand:"] + findings
        else:
            st = staged(out_dir)
            findings, steps_new, secs = check_structure(cfg, st, steps)
            if not findings:
                ignored = prune(st, secs, steps_new)
                if ignored:
                    say("CHANGE: WARN ignored (not part of the plan): " + "; ".join(ignored))
                findings, report = sandbox_validate(cfg, st, secs, say, keep=keep)
                report = ([f"ignored (not part of the plan): {'; '.join(ignored)}"] if ignored else []) + report
        wd.joinpath(f"findings-{r}.md").write_text("\n".join(f"- {x}" for x in findings) or "(none)", encoding="utf-8")
        history.append(len(findings))
        if not findings:
            return "ok", {"st": st, "secs": secs, "steps_new": steps_new, "report": report, "rounds": r, "model": model}
        say(f"CHANGE: round {r}/{rounds}: {len(findings)} finding(s) from the machine:")
        for x in findings[:6]:
            say("  - " + clip(x, 300, 0).replace("\n", " "))
    return "failed", findings


def apply_real(cfg, a, request, rel_req, title, req_name, res, say):
    """Append the validated plan to the real tree and commit it. On any failure the tree is put back exactly as it was."""
    st, secs, steps_new = res["st"], res["secs"], res["steps_new"]
    before = advisor.tree_snapshot(cfg)
    try:
        paths, err = apply_plan(cfg, st, secs)
        if err:
            raise RuntimeError(err)
        errs, _ = lint(cfg, Steps.load(cfg.steps_file))
        if errs:  # cannot happen after the sandbox passed
            raise RuntimeError("the plan does not lint in the real tree: " + "; ".join(errs[:3]))
        num = next_number(cfg)
        rec = write_record(cfg, num, title, request, req_name, st, secs, steps_new, res["report"], res["rounds"], res["model"])
        paths += [rec.relative_to(cfg.root).as_posix(), "AGENT/DEVIATIONS.md"]
        done = cfg.agent / "DONE"
        if done.exists():
            done.unlink()
            paths.append("AGENT/DONE")
        state.write_state(cfg, Steps.load(cfg.steps_file))
        paths.append("AGENT/STATE.md")
    except Exception as e:  # noqa: BLE001 - whatever went wrong, nothing half-applied may stay in the project
        ok = advisor.tree_restore(cfg, before)
        print(f"CHANGE: FAIL could not apply the plan ({type(e).__name__}: {e}); the tree was {'restored' if ok else 'NOT fully restored: check `git status`'}")
        return None
    if rel_req:
        paths.append(rel_req)  # the request is committed with the plan: the tree stays clean for `flow start`
    keep = []
    for p in dict.fromkeys(paths):
        tracked = gitx.is_tracked(cfg.root, p)
        if (cfg.root / p).exists() or tracked:
            if tracked or gitx.git(cfg.root, "check-ignore", "-q", p).returncode != 0:
                keep.append(p)
    ids = list(secs)
    msg = f"plan: change request {num:03d} {slug(title, 50)} ({ids[0] if len(ids) == 1 else ids[0] + '-' + ids[-1]})"
    okc, why = gitx.commit_paths(cfg.root, keep, msg)
    say(f"CHANGE: OK {num:03d} '{title}' -> {len(secs)} new step(s) {', '.join(secs)}; "
        + (f"committed {gitx.short_head(cfg.root)}" if okc else f"NOT committed ({why[:120]}): commit AGENT/ and the request file before `flow start`"))
    return rec


def change_main(cfg, a):
    req_path = Path(getattr(a, "file", None) or getattr(a, "change", None) or "")
    if not req_path.is_absolute():
        req_path = Path.cwd() / req_path
    request, rel_req, err = preconditions(cfg, a, req_path)
    if err:
        print(f"CHANGE: FAIL {err}")
        return 2
    steps = Steps.load(cfg.steps_file)
    if not getattr(a, "no_baseline", False):
        base, _flaky = gates.check_with_retry(cfg, "baseline")
        if not base.passed:
            print("CHANGE: FAIL the build/tests are not green on the project as it is: a change cannot be planned against a red baseline "
                  "(fix it, or --no-baseline)\n" + base.text()[-600:])
            return 2
    wd = work_dir(cfg)
    if wd.exists():
        shutil.rmtree(wd, ignore_errors=True)
    wd.mkdir(parents=True, exist_ok=True)
    title = request_title(request)
    say = lambda m: print(m, flush=True)  # noqa: E731
    say(f"CHANGE: '{title}' - asking {planner_cmd(cfg)[0]} (up to {int(getattr(a, 'rounds', None) or cfg.get('change.rounds', DEFAULT_ROUNDS))} round(s)); "
        f"the pack and the answers stay in tmp/flow/change/")
    status, det = plan_rounds(cfg, a, request, steps, say, keep=getattr(a, "keep", False))
    if status == "stopped":
        limit, text = det
        if limit == "tree":
            print(f"CHANGE: STOPPED {text}. See `git status`; what the planner wrote is in tmp/flow/change/planner-wrote/")
        else:
            print(f"CHANGE: STOPPED {text}. Nothing was changed in the project; run the same command again when the CLI works")
        return 3
    if status == "failed":
        print(f"CHANGE: FAIL the planner's output still has {len(det)} finding(s) after the last round. NOTHING was changed in the project. "
              f"The findings are in tmp/flow/change/findings-*.md and the files in tmp/flow/change/out/ (for inspection: the next `flow change` starts from scratch). "
              f"Make the request more precise (what exactly, which files, what must stay) and run it again.")
        return 1
    say(f"CHANGE: validated in round {det['rounds']}: {len(det['secs'])} new step(s) ({', '.join(det['secs'])})")
    for line in det["report"]:
        say("  " + line)
    if getattr(a, "dry_run", False):
        print_summary(det["secs"], det["steps_new"], det["st"]["notes"], say)
        print("CHANGE: DRY RUN - nothing was applied; the result is in tmp/flow/change/out/")
        return 0
    rec = apply_real(cfg, a, request, rel_req, title, req_path.name, det, say)
    if rec is None:
        return 1
    print_summary(det["secs"], det["steps_new"], det["st"]["notes"], say)
    print(f"CHANGE: record AGENT/CHANGES/{rec.name}. The plan is NOT approved: read the steps and the notes, then `flow plan-approve`, then `flow start`.")
    return 0
