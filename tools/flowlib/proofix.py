"""GUI proof-of-done, part 3: a failed scenario becomes a fix step; the worker repairs it; the proof reruns - until it passes.

For every FAILED scenario (never for ERROR: that is the environment, not the product) this module writes
  AGENT/proof/evidence/<Pxx>-r<k>.md   the failure as TEXT: failed action, expected vs observed, the actions before it, a dump of the
                                       UI tree (the local model cannot look at screenshots)
  AGENT/STEPS.md                       a new step 'Kind: fix' appended to the plan, built from the facts only (no model involved):
                                       Depends = the steps responsible for the control (steps that mention its AutomationId, then the
                                       scenario's own `steps`), Files = their files (one test file first), Tests = what must hold,
                                       Guard = the scenario id and the expected value, Proof: Pxx rK sig=<failure fingerprint>
and approves the extended plan like `auto_split` does (the user approved the plan with its scenarios; a fix step only
restates one of their expectations), then commits both. The normal pipeline runs the step (worker, gates, mutation, review, commit);
when the plan is complete again the autopilot reruns ALL scenarios.

Limits that turn the loop into a stop with a diagnosis instead of an endless spin (proof.max_fix_steps, proof.suspect_after):
  - a scenario that still fails after N fix steps;
  - PROOF SUSPECT: the same failure (same fingerprint) after `suspect_after` fix steps: either the scenario is wrong (a wrong id or
    expected value) or the fix cannot work from the listed files. The supervisor decides; it never guesses on the worker's behalf.
"""
import hashlib
import re

from . import amend, gitx, proofspec, state
from .lint import is_test_path, lint
from .steps import Steps
from .util import clip, read_text_or, write_bytes_text

OPS = {"equals": "==", "not_equals": "!=", "contains": "contains", "matches": "matches"}


class FixError(Exception):
    def __init__(self, reason, evidence=""):
        super().__init__(reason)
        self.reason, self.evidence = reason, evidence


def clean(s, n=80):
    """One line without backticks or sentence-ending dots (it is embedded in a step field)."""
    s = re.sub(r"[\r\n]+", " ", str(s).replace("`", "'"))
    s = re.sub(r"\.(\s|$)", r";\1", s).strip()
    return s if len(s) <= n else s[: n - 3] + "..."


def signature(o):
    msg = re.sub(r"\d{5,}", "#", o.get("message", ""))
    return hashlib.sha1(f"{o.get('kind')}|{o.get('failed_action')}|{msg}".encode("utf-8")).hexdigest()[:8]


def expect_text(a):
    t = proofspec.target_label(a.get("target"))
    prop = a.get("property", "exists")
    for key, op in OPS.items():
        if key in a:
            v = a[key]
            v = str(v).lower() if isinstance(v, bool) else f"'{clean(v, 40)}'"
            return f"`{t}` {prop} {op} {v}"
    return f"`{t}` {prop} == true"


def act_text(a):
    do, t = a.get("do", "?"), (proofspec.target_label(a["target"]) if a.get("target") else "")
    if do == "type":
        return f"type '{clean(a.get('text'), 30)}' into `{t}`"
    if do == "select":
        return f"select '{clean(a.get('item'), 30)}' in `{t}`"
    if do == "key":
        return f"press {clean(a.get('keys'), 20)}"
    if do == "expect":
        return "expect " + expect_text(a)
    if do == "expect_window":
        return f"expect window '{clean(a.get('title'), 30)}'"
    return f"{do.replace('_', ' ')} `{t}`" if t else do.replace("_", " ")


def failed_action(sc, o):
    n, acts = o.get("failed_action"), sc.actions
    return acts[n - 1] if isinstance(n, int) and 1 <= n <= len(acts) else {}


def _observed(message):
    m = re.search(r"\bgot\s+(['\"])(.*?)\1", message or "")
    return m.group(2) if m else ""


def cases_and_guard(sc, o):
    """(headline for the Goal, numbered test cases, extra guard tokens) from the failure facts."""
    a, kind, msg, pid = failed_action(sc, o), o.get("kind", ""), o.get("message", ""), sc.id
    n = o.get("failed_action") or 0
    lead = [act_text(x) for x in sc.actions[: max(0, n - 1)] if x.get("do") not in ("expect", "expect_window", "screenshot", "close_app")][-3:]
    path = ", then ".join(lead) or "starting the application"
    t = proofspec.target_label(a.get("target")) if a.get("target") else ""
    guard = []
    if kind == "expectation" and a.get("do") == "expect":
        exp = expect_text(a)
        got = _observed(msg)
        cases = [f"after {path}: {exp} (test the logic behind the UI, no real window); the scenario observed: {clean(msg, 100)}"]
        if got and any(k in a for k in ("equals", "contains")):
            op = "!=" if "equals" in a else "does not contain"
            cases.append(f"the wrong value is gone: `{t}` {a.get('property')} {op} '{clean(got, 40)}'")
        exp_val = next((str(a[k]) for k in ("equals", "contains") if k in a and not isinstance(a[k], bool)), "")
        if exp_val and len(exp_val) <= 40 and "`" not in exp_val:
            guard.append(exp_val)
        return f"{exp} after {path}, but the scenario observed: {clean(msg, 80)}", cases, guard
    if kind in ("not_found", "window_not_found"):
        what = f"AutomationId '{t}'" if t else f"the window titled '{clean((sc.app.get('window') or {}).get('title', ''), 40)}'"
        return f"{what} must exist, the scenario could not find it", [f"after {path}: a control or window with {what} exists -> == true"], ([t] if t else [])
    if kind == "app_exited":
        return (f"the application must keep running, it exited at start: {clean(msg, 90)}",
                [f"the startup path (as scenario {pid} runs it) creates the main window without an unhandled exception -> == true"], [])
    if kind == "exit_code":
        want = re.search(r"expects\s+(-?\d+)", msg)
        code = want.group(1) if want else "0"
        return (f"closing the application must end the process with exit code {code}",
                [f"closing the main window ends the process with exit code == {code}"], [])
    if kind == "timeout":
        return ("the application must not hang during the scenario",
                [f"the handler behind `{t or 'the last action'}` returns without blocking the UI thread within 2 seconds -> == true"], [])
    if kind == "action" and t:
        return (f"`{t}` must be usable: {clean(msg, 90)}", [f"after {path}: `{t}` is enabled and visible -> == true"], [t])
    return (f"action {n} ({act_text(a)}) must work: {clean(msg, 100)}",
            [f"after {path}: {act_text(a)} succeeds as scenario {pid} expects -> == true"], [t] if t else [])


def pick_files(cfg, steps, resp, limit):
    """Files of the responsible steps that still exist: one test file first, then sources, then other tests (at most `limit`)."""
    tests, srcs = [], []
    for sid in resp:
        for rel in steps.sections[sid].files():
            if "*" in rel or not (cfg.root / rel).is_file():
                continue
            bucket = tests if is_test_path(cfg, rel) else srcs
            if rel not in bucket:
                bucket.append(rel)
    chosen = []
    for rel in tests[:1] + srcs + tests[1:]:
        if rel not in chosen:
            chosen.append(rel)
    chosen = chosen[:limit]  # the first test file survives the cut; sources are listed before tests
    return [f for f in chosen if not is_test_path(cfg, f)] + [f for f in chosen if is_test_path(cfg, f)], bool(tests)


def tree_excerpt(cfg, o, lines=90, chars=3500):
    for name in o.get("evidence", []):
        if re.match(r"tree.*\.txt$", name):
            text = read_text_or(cfg.root / o["dir"] / "evidence" / name)
            if text.strip():
                return clip("\n".join(text.splitlines()[:lines]), chars, 0)
    return "(the driver produced no UI-tree dump)"


def write_evidence(cfg, sc, o, k, resp):
    rows = []
    for x in o.get("actions") or []:
        if isinstance(x, dict):
            rows.append(f"{x.get('n', '?')}. {x.get('do', '')} {x.get('target', '')} - {x.get('status', '')}"
                        + (f": {clean(x['message'], 120)}" if x.get("message") else ""))
    a = failed_action(sc, o)
    body = [f"# Proof failure {sc.id} (fix round {k})", "",
            f"Scenario: {sc.id} {sc.title} ({sc.rel(cfg)})",
            f"Failed action {o.get('failed_action')}: {act_text(a) if a else '(no single action)'}",
            f"Failure kind: {o.get('kind')}",
            f"Observed: {clean(o.get('message', ''), 500)}",
            f"Responsible steps: {', '.join(resp)}", "",
            "## Actions that ran", *(rows or ["(the driver reported no action log)"]), "",
            "## UI tree at the failure (UI Automation dump; Name / AutomationId / state)", "```", tree_excerpt(cfg, o), "```", ""]
    rel = f"AGENT/proof/evidence/{sc.id}-r{k}.md"
    write_bytes_text(cfg.root / rel, clip("\n".join(body), 5200, 0))
    return rel


def step_text(cfg, sid, sc, o, k, resp, files, evidence_rel):
    headline, cases, extra = cases_and_guard(sc, o)
    goal = f"Make scenario {sc.id} pass: {headline}; name the regression test {sc.id}."
    goal = goal if len(goal) <= 255 else goal[:250].rstrip() + "...; name the regression test " + sc.id + "."
    test_file = next(f for f in files if is_test_path(cfg, f))
    tests = "\n".join(f"{i}. {c}" for i, c in enumerate(cases, 1))
    guard = [sc.id] + [g for g in extra if g in tests and "`" not in g]
    return "\n".join([
        f"## {sid} Fix proof {sc.id} (action {o.get('failed_action') or '-'})",
        "Kind: fix",
        f"Proof: {sc.id} r{k} sig={signature(o)}",
        f"Goal: {goal}",
        f"Depends: {', '.join(resp[:3])}",
        f"Read: `{evidence_rel}` (the failure, the actions before it and the UI tree), `{sc.rel(cfg)}` (the scenario, read-only)",
        "Files: " + ", ".join(f"`{f}`" for f in files),
        "Tests:", tests,
        "Success: PASS, tests >= 1",
        f"Command: `flow check --filter {test_file}`",
        "Guard: " + ", ".join(f"`{g}`" for g in guard),
        "",
        "Restructure the code behind the control if that is the cause; use replace_in_file for edits.",
    ])


def next_id(steps):
    nums = [int(m.group(1)) for s in steps.order for m in [re.match(r"S(\d+)", s)] if m]
    return f"S{(max(nums) if nums else 0) + 1:02d}"


def _approve_extended(cfg, old, new):
    """The autopilot may extend the plan with fix steps only when the whole existing plan was approved."""
    if not cfg.get("autopilot.require_plan_approval", True):
        return
    if not state.plan_approved(cfg, old):
        raise FixError("the plan is not approved (or was changed after approval): fix steps cannot be added automatically",
                       "approve the plan first: flow plan-approve")
    through = state.approval_through(cfg)
    if through is None:
        state.approve_plan(cfg, new)
    elif through == old.order[-1]:
        state.approve_plan(cfg, new, new.order[-1])
    else:
        raise FixError(f"the plan is approved only through {through}: fix steps cannot be approved automatically",
                       "run flow plan-approve (the whole plan) after reviewing the new steps")


def _append_all(cfg, steps, failed, by_id, max_fix, suspect_after, written, made):
    cur = steps
    for o in failed:
        sc, pid = by_id[o["id"]], o["id"]
        prev = [s for s in steps.order if steps.sections[s].kind() == "fix" and steps.sections[s].proof_id() == pid]
        brief = f"{pid}: {o['kind']} at action {o['failed_action']}: {o['message'][:200]}"
        if len(prev) >= max_fix:
            raise FixError(f"scenario {pid} still fails after {len(prev)} fix steps ({', '.join(prev)})", brief)
        sig = signature(o)
        if len(prev) >= suspect_after and all(steps.sections[s].proof_sig() == sig for s in prev[-suspect_after:]):
            raise FixError(f"PROOF SUSPECT: scenario {pid} fails in exactly the same way after {suspect_after} fix steps "
                           f"({', '.join(prev[-suspect_after:])}): the scenario (wrong AutomationId or expected value) or the fix scope is wrong",
                           brief + "\nCheck the scenario against the UI tree in AGENT/proof/evidence/, or widen the fix step's Files (flow amend --replace).")
        resp = proofspec.responsible_steps(cur, sc, o.get("target", ""))
        if not resp:
            raise FixError(f"scenario {pid}: no plan step is responsible for the failure", brief)
        files, has_test = pick_files(cfg, cur, resp, int(cfg.data["limits"]["max_files_per_step"]))
        if not files or not has_test:
            raise FixError(f"scenario {pid}: the responsible steps ({', '.join(resp)}) have no existing test file to extend",
                           brief + "\nname a test file in the scenario's steps or amend the plan by hand")
        sid, k = next_id(cur), len(prev) + 1
        written.append(write_evidence(cfg, sc, o, k, resp))
        old, err = amend._add(cfg, cur, {sid: step_text(cfg, sid, sc, o, k, resp, files, written[-1])})
        if old is None:
            raise FixError(f"could not add the fix step for {pid}: {err}")
        cur = Steps.load(cfg.steps_file)
        made.append(sid)
    return cur


def add_fix_steps(cfg, steps, rep, scens, say=print):
    """Turn the failed scenarios of `rep` into approved, committed fix steps. Returns their ids; raises FixError when it must stop."""
    if steps.next_id():
        raise FixError(f"steps are still pending (next: {steps.next_id()}): finish them before adding fix steps")
    by_id = {s.id: s for s in scens}
    failed = [o for o in rep["outcomes"] if o["status"] == "FAIL"]
    if not failed:
        raise FixError("no failed scenario to fix")
    max_fix, suspect_after = int(cfg.get("proof.max_fix_steps", 4)), max(1, int(cfg.get("proof.suspect_after", 2)))
    old_text, written, made = read_text_or(cfg.steps_file), [], []
    try:
        cur = _append_all(cfg, steps, failed, by_id, max_fix, suspect_after, written, made)
        errs, _ = lint(cfg, cur)
        if errs:
            raise FixError("the generated fix step does not lint (STEPS.md restored): " + "; ".join(errs[:3]), "\n".join(errs[:8]))
        _approve_extended(cfg, steps, cur)
    except FixError:
        write_bytes_text(cfg.steps_file, old_text)  # all or nothing: a half-extended plan would be unapproved and confusing
        for rel in written:
            (cfg.root / rel).unlink(missing_ok=True)
        raise
    if gitx.has_head(cfg.root):
        ok, msg = gitx.commit_paths(cfg.root, ["AGENT/STEPS.md", "AGENT/PLAN_APPROVED", "AGENT/proof"], f"plan: proof fix {', '.join(made)}")
        if not ok:
            raise FixError("could not commit the fix steps", msg[:300])
    for sid in made:
        say(f"PROOF: fix step {sid} added: {cur.sections[sid].title}")
    return made
