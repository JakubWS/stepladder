"""GUI proof-of-done, part 2: run the scenarios (AGENT/scenarios/*.json, see proofspec.py) through a UI-automation driver.

    flow proof                    run every scenario; last line 'PROOF: PASS|FAIL|ERROR ...' (exit 0 / 1 / 2)
    flow proof --scenario P01     one scenario (diagnosis only: it does not count as the proof of done)
    flow proof --fix              on FAIL turn every failed scenario into a fix step (see proofix.py), approve it, commit it
    flow proof --validate         only lint the scenario files
    flow proof --status           is there a fresh PASS record for the current commit?
    flow proof --selfcheck        run the built-in demo app + demo scenarios through the driver (proves the driver and the desktop work)

Outcomes (the distinction decides what happens next):
  PASS   every action and expectation held.
  FAIL   the application does not behave as the scenario says (wrong text, missing control, crash at start, hang): a defect, it goes
         back to the plan step that built that behaviour (autopilot: fix step -> worker -> rerun).
  ERROR  the proof itself could not run (no desktop session, driver or FlaUI missing, build output missing, bad scenario): NOT a defect
         of the product, so it never creates fix steps; the run stops and the supervisor/user repairs the environment.

Driver contract (any program may be a driver; the built-in one is tools/proof/flaui_driver.ps1 on top of FlaUI):
    <driver...> SCENARIO.json RESULT.json EVIDENCE_DIR        the scenario arrives with {root}/{work}/{evidence}/{tools} resolved and
                                                            `timeout_sec` filled in (the orchestrator kills the driver at that time;
                                                            a driver should stop a little earlier and report kind 'timeout' with evidence)
    <driver...> probe                                       prints 'PROBE: OK <detail>' or 'PROBE: FAIL <reason>' (exit 0 / 1)
RESULT.json: {"status": "PASS|FAIL|ERROR", "kind": "expectation|not_found|app_exited|window_not_found|action|timeout|environment|driver",
              "message": "...", "failed_action": 3, "actions": [{"n": 1, "do": "click", "target": "btnStart", "status": "PASS", "ms": 80}],
              "app_exit_code": 0, "evidence": ["tree-3.txt", "fail-3.png"]}
The driver always writes RESULT.json (exit code 0), starts the app itself, and kills it (with its children) before it returns.
Evidence must be TEXT the local model can read: a dump of the UI tree at the failure (the model cannot look at screenshots).
A failing scenario is run once more (proof.retries): a pass on the rerun counts as PASS and is logged as flaky (tmp/flow/flaky.log).
"""
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import gates, gitx, proc, proofspec, runstate
from .util import NO_WINDOW, append_line, clip, now, read_text_or, write_bytes_text

IS_WIN = proc.IS_WIN
STATUSES = ("PASS", "FAIL", "ERROR")
# launchers hosting other programs: never killed by image name (the autopilot / supervisor shell may be one of them)
STRAY_DENY = {"powershell.exe", "pwsh.exe", "cmd.exe", "python.exe", "pythonw.exe", "py.exe", "dotnet.exe", "wscript.exe", "cscript.exe",
              "java.exe", "node.exe", "explorer.exe", "conhost.exe", "git.exe", "bash.exe", "wsl.exe"}


# ---------------------------------------------------------------- configuration
def proof_dir(cfg):
    return cfg.tmp / "proof"


def required(cfg):
    """The product has a GUI proof to pass: the planner wrote scenarios. (Not switchable by config: removing them changes the approval.)"""
    return proofspec.present(cfg)


def mode(cfg):
    if not required(cfg):
        return "none"
    return "off" if str(cfg.get("proof.mode", "auto")).lower() == "off" else "run"


def custom_driver(cfg):
    d = cfg.get("proof.driver") or []
    return [str(x) for x in d] if isinstance(d, (list, tuple)) else []


def driver_argv(cfg):
    d = custom_driver(cfg)
    if d:
        return d
    if IS_WIN:
        return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(cfg.tools / "proof" / "flaui_driver.ps1")]
    return []


def driver_env(cfg):
    env = proc.make_env(cfg.env())
    env["FLOW_PROOF_ROOT"] = str(cfg.root)
    if cfg.get("proof.flaui_dir"):
        env["FLOW_FLAUI_DIR"] = str(cfg.get("proof.flaui_dir"))
    return env


def fix_count(steps):
    return sum(1 for s in steps.order if steps.sections[s].kind() == "fix")


# ---------------------------------------------------------------- one scenario, one execution
def _outcome(sc, status, kind="", message="", **kw):
    o = {"id": sc.id, "title": sc.title, "status": status, "kind": kind, "message": message, "failed_action": None, "target": "",
         "actions": [], "evidence": [], "dir": "", "flaky": False, "attempts": 1, "sec": 0.0, "app_exit_code": None}
    o.update(kw)
    return o


def _read_result(path):
    try:
        d = json.loads(read_text_or(path))
    except ValueError:
        return None
    if not isinstance(d, dict) or str(d.get("status", "")).upper() not in STATUSES:
        return None
    d["status"] = str(d["status"]).upper()
    return d


def _write_setup(cfg, data):
    """Files the scenario wants in place before the app starts. Returns an error text or ''."""
    for f in (data.get("setup") or {}).get("files", []) or []:
        if not isinstance(f, dict) or not str(f.get("path", "")).strip():
            return "setup.files entries need a 'path'"
        p = Path(str(f["path"]))
        p = p if p.is_absolute() else cfg.root / p
        try:
            p.resolve().relative_to(cfg.root)
        except ValueError:
            return f"setup file outside the project: {p}"
        write_bytes_text(p, str(f.get("content", "")))
    return ""


def kill_stray(cfg, exe):
    """Windows: leftovers of an earlier run would answer the next scenario's clicks. Never for generic launchers (STRAY_DENY)."""
    name = os.path.basename(str(exe).replace("\\", "/")).lower()
    if not IS_WIN or not cfg.get("proof.kill_stray", True) or not name.endswith(".exe") or name in STRAY_DENY:
        return
    try:
        subprocess.run(["taskkill", "/F", "/T", "/IM", name], capture_output=True, timeout=30, **NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        pass


def _file_checks(cfg, data):
    """`final.files`: [{path, exists (default true), contains, matches}] evaluated after the app has closed."""
    for f in (data.get("final") or {}).get("files", []) or []:
        p = Path(str(f["path"]))
        p = p if p.is_absolute() else cfg.root / p
        want = f.get("exists", True)
        if bool(p.exists()) != bool(want):
            return f"file {f['path']} {'does not exist' if want else 'exists'} (the scenario expects the opposite)"
        text = read_text_or(p) if p.is_file() else ""
        if "contains" in f and str(f["contains"]) not in text:
            return f"file {f['path']} does not contain {f['contains']!r}"
        if "matches" in f and not re.search(str(f["matches"]), text, re.M):
            return f"file {f['path']} does not match /{f['matches']}/"
    return ""


def _run_once(cfg, sc, out_dir, on_child=None):
    for d in (out_dir / "work", out_dir / "evidence"):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True, exist_ok=True)
    work, ev = out_dir / "work", out_dir / "evidence"
    rel = out_dir.relative_to(cfg.root).as_posix()
    data = proofspec.resolve(sc.data, {"root": cfg.root, "work": work, "evidence": ev, "tools": cfg.tools})
    timeout = int(data.get("timeout_sec") or cfg.get("proof.scenario_timeout_sec", 180))
    data["timeout_sec"] = timeout  # the copy the driver reads: it sets its own deadline a little earlier, so a hang ends with evidence
    scn, res_path = out_dir / "scenario.json", out_dir / "result.json"
    scn.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    if res_path.exists():
        res_path.unlink()
    drv = driver_argv(cfg)
    if not drv:
        return _outcome(sc, "ERROR", "environment", "no proof driver for this OS: the built-in FlaUI driver is Windows-only; set proof.driver in AGENT/flow.json", dir=rel)
    err = _write_setup(cfg, data)
    if err:
        return _outcome(sc, "ERROR", "environment", err, dir=rel)
    app = data.get("app") or {}
    exe = str(app.get("exe", ""))
    if re.search(r"[\\/]", exe):
        p = Path(exe)
        p = p if p.is_absolute() else Path(str(app.get("cwd") or cfg.root)) / p
        if not p.exists():
            return _outcome(sc, "ERROR", "environment", f"app.exe not found: {p} (build output missing? wrong path in the scenario? see proof.prepare)", dir=rel)
    kill_stray(cfg, exe)
    argv = drv + [str(scn), str(res_path), str(ev)]
    t0 = time.time()
    code, text = proc.run(argv, cfg.root, timeout, driver_env(cfg), on_start=on_child(argv) if on_child else None, die_with_parent=True)
    sec = round(time.time() - t0, 1)
    (out_dir / "driver.log").write_text(text, encoding="utf-8")
    kill_stray(cfg, exe)
    res = _read_result(res_path)
    if res is None:
        if code == 124:
            return _outcome(sc, "FAIL", "timeout", f"the scenario did not finish within {timeout}s (the application or a dialog hangs)", dir=rel, sec=sec)
        tail = " | ".join(l.strip() for l in text.strip().splitlines()[-3:])[:300]
        return _outcome(sc, "ERROR", "driver", f"the driver exited with code {code} without a valid RESULT.json: {tail}", dir=rel, sec=sec)
    n = res.get("failed_action")
    acts = data.get("actions") or []
    target = proofspec.target_label(acts[n - 1].get("target")) if isinstance(n, int) and 1 <= n <= len(acts) and acts[n - 1].get("target") else ""
    o = _outcome(sc, res["status"], str(res.get("kind") or ("expectation" if res["status"] == "FAIL" else "driver")), str(res.get("message", ""))[:600],
                 failed_action=n if isinstance(n, int) else None, target=target, actions=res.get("actions") if isinstance(res.get("actions"), list) else [],
                 evidence=[str(x) for x in res.get("evidence", []) if isinstance(x, str)][:12], dir=rel, sec=sec, app_exit_code=res.get("app_exit_code"))
    if o["status"] == "PASS":
        want = (data.get("final") or {}).get("exit_code")
        if want is not None and o["app_exit_code"] is not None and int(o["app_exit_code"]) != int(want):
            return {**o, "status": "FAIL", "kind": "exit_code", "message": f"the application exited with code {o['app_exit_code']}, the scenario expects {want}"}
        bad = _file_checks(cfg, data)
        if bad:
            return {**o, "status": "FAIL", "kind": "file", "message": bad}
    return o


def run_scenario(cfg, sc, base, say=print, on_child=None):
    """Run with the configured retries: FAIL is repeated, PASS on a repeat is flaky, ERROR is final at once."""
    tries = 1 + max(0, int(cfg.get("proof.retries", 1)))
    out = None
    for k in range(1, tries + 1):
        out = _run_once(cfg, sc, base / sc.id / f"a{k}", on_child)
        out["attempts"] = k
        if out["status"] == "PASS":
            if k > 1:
                out["flaky"] = True
                append_line(cfg.tmp / "flaky.log", f"{now()} proof {sc.id}: failed once, passed on rerun")
            return out
        if out["status"] == "ERROR":
            return out
        if k < tries:
            say(f"PROOF: {sc.id} FAIL ({out['message'][:90]}); running it once more")
    return out


# ---------------------------------------------------------------- all scenarios
def _prepare(cfg, say):
    """proof.prepare: commands that build the application before the first scenario. Returns an error text or ''."""
    for c in cfg.get("proof.prepare", []) or []:
        say(f"PROOF: prepare: {c if isinstance(c, str) else ' '.join(c)}")
        timeout = int(cfg.get("check.timeout_sec", 1800))
        if isinstance(c, str):
            code, out = gates.run_command(cfg, c, timeout)
        else:
            code, out = proc.run([str(x) for x in c], cfg.root, timeout, proc.make_env(cfg.env()))
        if code != 0:
            return f"prepare command failed (exit {code}): {c}: " + " | ".join(l.strip() for l in out.strip().splitlines()[-3:])[:300]
    return ""


def run_all(cfg, scens, label, only=None, say=print, beat=None, on_child=None):
    """Run the scenarios; returns the report dict {status, outcomes, head, digest, at, label, partial}."""
    base = proof_dir(cfg) / label
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    outcomes = []
    err = _prepare(cfg, say)
    if err:
        outcomes.append({"id": "-", "title": "prepare", "status": "ERROR", "kind": "environment", "message": err, "failed_action": None,
                         "target": "", "actions": [], "evidence": [], "dir": "", "flaky": False, "attempts": 1, "sec": 0.0, "app_exit_code": None})
        say(describe(outcomes[-1]))
    else:
        for sc in scens:
            if only and sc.id not in only:
                continue
            if beat:
                beat(sc.id)
            o = run_scenario(cfg, sc, base, say, on_child)
            outcomes.append(o)
            say(describe(o))
            if o["status"] == "ERROR":
                break  # an environment problem repeats for every scenario: do not burn time
    statuses = {o["status"] for o in outcomes}
    status = "ERROR" if "ERROR" in statuses or not outcomes else ("FAIL" if "FAIL" in statuses else "PASS")
    rep = {"status": status, "label": label, "outcomes": outcomes, "at": now(), "head": gitx.git(cfg.root, "rev-parse", "HEAD").stdout.strip(),
           "digest": proofspec.digest(cfg), "partial": bool(only)}
    write_bytes_text(proof_dir(cfg) / "latest.md", render(rep))
    if not only:
        record = {k: rep[k] for k in ("status", "label", "at", "head", "digest")}
        record["scenarios"] = {o["id"]: {"status": o["status"], "kind": o["kind"], "message": o["message"][:200], "flaky": o["flaky"]}
                               for o in outcomes}
        runstate.atomic_write(proof_dir(cfg) / "latest.json", json.dumps(record, ensure_ascii=False))
    return rep


def describe(o):
    bits = [f"PROOF: {o['id']} {o['status']}"]
    if o["status"] != "PASS":
        bits.append(f"action {o['failed_action']}" if o["failed_action"] else "")
        bits.append(f"({o['kind']}): {o['message'][:200]}")
    elif o["flaky"]:
        bits.append("(flaky: passed on the rerun)")
    bits.append(f"[{o['sec']}s]" if o["sec"] else "")
    return " ".join(b for b in bits if b)


def render(rep):
    lines = [f"# GUI proof {rep['status']} ({rep['at']}, commit {rep['head'][:8]}, run '{rep['label']}')", ""]
    for o in rep["outcomes"]:
        lines.append("- " + describe(o).replace("PROOF: ", "", 1))
        if o["status"] != "PASS" and o["dir"]:
            lines.append(f"  evidence: {o['dir']}/evidence/ (driver.log, result.json next to it)")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the record `flow final` relies on
def latest(cfg):
    try:
        d = json.loads(read_text_or(proof_dir(cfg) / "latest.json"))
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def fresh(cfg):
    """(ok, message): does a PASS of ALL scenarios exist for the current commit and the current scenario files?"""
    if not required(cfg):
        return True, "GUI proof: no scenarios (not a GUI project, or none planned)"
    if mode(cfg) == "off":
        return False, "GUI proof skipped (proof.mode=off): the product is NOT proven; run it on the Windows machine with a desktop"
    rec = latest(cfg)
    if not rec:
        return False, "GUI proof has not been run for this plan: `flow proof` (the autopilot runs it after the last step)"
    if rec.get("status") != "PASS":
        return False, f"GUI proof is {rec.get('status')} (see tmp/flow/proof/latest.md): `flow proof --fix` or `flow start`"
    if rec.get("digest") != proofspec.digest(cfg):
        return False, "GUI proof is stale: the scenario files changed since it passed; run `flow proof`"
    if rec.get("head") != gitx.git(cfg.root, "rev-parse", "HEAD").stdout.strip():
        return False, "GUI proof is stale: the code changed since it passed; run `flow proof`"
    n = len(rec.get("scenarios", {}))
    flaky = [i for i, s in rec.get("scenarios", {}).items() if s.get("flaky")]
    return True, f"GUI proof PASS: {n} scenario(s) at commit {str(rec.get('head'))[:8]} ({rec.get('at')})" + (f"; flaky: {', '.join(flaky)}" if flaky else "")


def summary_line(cfg):
    """One line for `flow status` ('' when the project has no scenarios)."""
    if not required(cfg):
        return ""
    ok, msg = fresh(cfg)
    return f"PROOF: {'PASS (fresh)' if ok else 'NOT PROVEN'} - {msg}"


# ---------------------------------------------------------------- diagnostics
def probe(cfg):
    """(ok, detail) from the driver's probe, or a plain executable check for a custom driver without probe."""
    drv = driver_argv(cfg)
    if not drv:
        return False, "no driver for this OS (the built-in one needs Windows PowerShell + FlaUI); set proof.driver"
    code, out = proc.run(drv + ["probe"], cfg.root, 90, driver_env(cfg))
    line = next((l.strip() for l in out.splitlines() if l.startswith("PROBE:")), "")
    if line:
        return line.startswith("PROBE: OK"), line[len("PROBE:"):].strip()
    return code == 0, (out.strip().splitlines() or ["no output"])[-1][:200] + ("" if code == 0 else f" (exit {code})")


def doctor_checks(cfg, add):
    if not required(cfg):
        return
    scens = proofspec.load(cfg)
    add("OK", "gui proof", f"{len(scens)} scenario(s); proof.mode={cfg.get('proof.mode', 'auto')}")
    if mode(cfg) == "off":
        add("WARN", "gui proof", "proof.mode=off: `flow final` will refuse to finish (the product would be unproven)")
        return
    ok, detail = probe(cfg)
    add("OK" if ok else "FAIL", "proof driver", detail)
    if IS_WIN and not os.environ.get("SESSIONNAME"):
        add("WARN", "proof session", "SESSIONNAME is not set: this does not look like an interactive desktop session (Console/RDP); "
            "UI automation needs an unlocked interactive desktop")


def selfcheck(cfg):
    """Demo app + two demo scenarios (one must PASS, one must FAIL with a UI-tree dump): proves the driver, FlaUI and the desktop session."""
    d = cfg.tools / "proof"
    names = ("demo_scenario.json", "demo_scenario_fail.json")
    if not all((d / n).exists() for n in names):
        print("PROOF: SELFCHECK ERROR the demo files are missing in tools/proof/")
        return 2
    scens = [proofspec.Scenario(d / n, json.loads(read_text_or(d / n))) for n in names]
    old = cfg.data["proof"].get("retries", 1)
    cfg.data["proof"]["retries"] = 0
    try:
        rep = run_all(cfg, scens, "selfcheck", only={"P00", "P99"})
    finally:
        cfg.data["proof"]["retries"] = old
    by = {o["id"]: o for o in rep["outcomes"]}
    if rep["status"] == "ERROR" or len(by) < 2:
        print("PROOF: SELFCHECK ERROR the driver could not run (see above)")
        return 2
    problems = []
    if by["P00"]["status"] != "PASS":
        problems.append(f"the demo scenario P00 should PASS but is {by['P00']['status']}: {by['P00']['message'][:160]}")
    neg = by["P99"]
    if neg["status"] != "FAIL" or neg["kind"] != "expectation":
        problems.append(f"the deliberately wrong scenario P99 should FAIL with kind=expectation but is {neg['status']}/{neg['kind']}")
    elif not any(re.match(r"tree.*\.txt$", e) for e in neg["evidence"]):
        problems.append("the failing scenario produced no UI-tree dump (tree-*.txt): the fix loop would have no text evidence")
    if problems:
        for p in problems:
            print(f"PROOF: SELFCHECK PROBLEM {p}")
        print("PROOF: SELFCHECK FAIL")
        return 1
    print("PROOF: SELFCHECK PASS (driver passes a correct scenario, detects a wrong one and dumps the UI tree)")
    return 0


# ---------------------------------------------------------------- CLI
def _say_errors(errs, warns):
    for w in warns:
        print(f"PROOF: WARN {w}")
    for e in errs:
        print(f"PROOF: ERROR {e}")


def busy(cfg):
    """An autopilot is alive: it owns the desktop (and the project tree); a second proof would click into its application."""
    info = runstate.classify(cfg)
    return info["cls"] in ("RUNNING", "STARTING", "STALLED")


def proof_main(cfg, a):
    if (a.selfcheck or not (a.validate or a.status)) and busy(cfg):
        print("PROOF: ERROR the autopilot is running (it runs the proof itself and owns the desktop); `flow wait` for it or `flow stop` it first")
        return 2
    if a.selfcheck:
        return selfcheck(cfg)
    from .steps import Steps
    steps = Steps.load(cfg.steps_file)
    scens = proofspec.load(cfg)
    if not scens:
        print("PROOF: SKIP no scenarios in AGENT/scenarios/ (a GUI project needs them: see AGENT/PLANNER.md)")
        return 0
    errs, warns = proofspec.validate(cfg, steps, scens)
    _say_errors(errs, warns)
    if errs:
        print(f"PROOF: ERROR the scenario files do not validate ({len(errs)} problem(s)); nothing was run")
        return 2
    if a.validate:
        print(f"PROOF: VALID scenarios={len(scens)} warnings={len(warns)}")
        return 0
    if a.status:
        ok, msg = fresh(cfg)
        print(f"PROOF: {'PASS' if ok else 'NOT PROVEN'} {msg}")
        return 0 if ok else 1
    if mode(cfg) == "off":
        print("PROOF: SKIP proof.mode=off (flow final will report the product as unproven)")
        return 1
    only = None
    if a.scenario:
        only = {a.scenario.upper()}
        if only - {s.id for s in scens}:
            print(f"PROOF: ERROR no scenario {a.scenario}; have: {', '.join(s.id for s in scens)}")
            return 2
    rep = run_all(cfg, scens, "manual", only=only)
    n_bad = sum(1 for o in rep["outcomes"] if o["status"] != "PASS")
    if rep["status"] == "FAIL" and a.fix and not only:
        from . import proofix
        try:
            ids = proofix.add_fix_steps(cfg, steps, rep, scens, print)
            print(f"PROOF: fix steps added and approved: {', '.join(ids)} (run `flow start` to execute them; the proof reruns after the last one)")
        except proofix.FixError as e:
            print(f"PROOF: STOP {e.reason}")
            if e.evidence:
                print(clip(e.evidence, 600, 900))
    print(f"PROOF: {rep['status']} scenarios={len(rep['outcomes'])} not_passed={n_bad} commit={rep['head'][:8]}"
          + ("" if rep["status"] == "PASS" else "  details: tmp/flow/proof/latest.md")
          + ("  (partial run: does not count as the proof of done)" if only else ""))
    return {"PASS": 0, "FAIL": 1}.get(rep["status"], 2)
