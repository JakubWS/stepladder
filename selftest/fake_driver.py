"""Stand-in for the UI-automation driver (the real one is tools/proof/flaui_driver.ps1, Windows only).

Speaks the driver contract (see tools/flowlib/proof.py):  fake_driver.py SCENARIO RESULT EVIDENCE   |   fake_driver.py probe
The "application" is the project's own code: lblStatus shows "Idle"; after `click btnStart` it shows STATUS_AFTER_START from src/status.py.
FAKE_DRIVER selects a misbehaviour: env_error | no_result | hang | flaky | dirty | selfcheck | selfcheck_blind | selfcheck_notree.
FAKE_EXIT = exit code the fake application reports; FAKE_DRIVER_LOG = file that gets one line per run.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

IDS = {"btnStart", "lblStatus"}


def write(path, **d):
    Path(path).write_text(json.dumps(d), encoding="utf-8")


def tree(ev, n, state):
    name = f"tree-{n}.txt"
    Path(ev, name).write_text("Window 'Fake' id=''\n  Button id='btnStart' name='Start' enabled\n"
                              f"  Text id='lblStatus' name='{state['lblStatus']}' enabled\n", encoding="utf-8")
    return name


def matches(a, actual):
    if "equals" in a:
        return str(actual) == str(a["equals"]), "equals", a["equals"]
    if "not_equals" in a:
        return str(actual) != str(a["not_equals"]), "not_equals", a["not_equals"]
    if "contains" in a:
        return str(a["contains"]) in str(actual), "contains", a["contains"]
    if "matches" in a:
        return re.search(str(a["matches"]), str(actual)) is not None, "matches", a["matches"]
    return bool(actual), "exists", True


def main():
    if sys.argv[1] == "probe":
        print("PROBE: OK fake driver")
        return 0
    scn, res, ev = sys.argv[1:4]
    mode, data = os.environ.get("FAKE_DRIVER", ""), json.loads(Path(scn).read_text(encoding="utf-8"))
    root = Path(os.environ["FLOW_PROOF_ROOT"])
    if os.environ.get("FAKE_DRIVER_LOG"):
        with open(os.environ["FAKE_DRIVER_LOG"], "a", encoding="utf-8") as f:
            f.write(data.get("id", "?") + "\n")
    if mode == "env_error":
        write(res, status="ERROR", kind="environment", message="no interactive desktop session (fake)")
        return 0
    if mode == "no_result":
        print("driver blew up before writing a result")
        return 3
    if mode == "hang":
        time.sleep(600)
    if mode.startswith("selfcheck"):
        if data.get("id") == "P99" and mode != "selfcheck_blind":
            files = [] if mode == "selfcheck_notree" else [tree(ev, 2, {"lblStatus": "Hello"})]
            write(res, status="FAIL", kind="expectation", message="expected `lblGreeting` text equals 'Nope', got 'Hello'", failed_action=2, evidence=files)
        else:
            write(res, status="PASS", actions=[])
        return 0
    if mode == "dirty":  # a careless application writing its data into the project tree
        (root / "src" / "runtime_junk.txt").write_text("written by the application", encoding="utf-8")
    state = {"lblStatus": "Idle"}
    code = (root / "src" / "status.py").read_text(encoding="utf-8") if (root / "src" / "status.py").exists() else ""
    m = re.search(r'STATUS_AFTER_START\s*=\s*"([^"]*)"', code)
    log = []
    for n, a in enumerate(data.get("actions", []), 1):
        t = a.get("target")
        tid = t if isinstance(t, str) else (t or {}).get("id", (t or {}).get("name", ""))
        if a["do"] in ("click", "expect") and tid not in IDS:
            write(res, status="FAIL", kind="not_found", message=f"no element with AutomationId '{tid}'", failed_action=n, actions=log,
                  evidence=[tree(ev, n, state)])
            return 0
        if a["do"] == "click" and tid == "btnStart":
            state["lblStatus"] = m.group(1) if m else "Idle"
        if a["do"] == "expect":
            if mode == "flaky":
                marker = root / "tmp" / "flaky_driver.marker"
                first = not marker.exists()
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text("x", encoding="utf-8")
                if first:
                    write(res, status="FAIL", kind="expectation", message="expected something, got 'flaky'", failed_action=n, actions=log)
                    return 0
            ok, cmp_, want = matches(a, state.get(tid, ""))
            if not ok:
                write(res, status="FAIL", kind="expectation", failed_action=n, actions=log, evidence=[tree(ev, n, state)],
                      message=f"expected `{tid}` {a.get('property')} {cmp_} '{want}', got '{state.get(tid, '')}'")
                return 0
        log.append({"n": n, "do": a["do"], "target": tid, "status": "PASS"})
    write(res, status="PASS", actions=log, app_exit_code=int(os.environ.get("FAKE_EXIT", "0")))
    return 0


sys.exit(main())
