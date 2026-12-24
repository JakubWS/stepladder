"""check: the single verification gate. Output contract: last line 'RESULT: PASS|FAIL ...', exit 0/1/2."""
import glob
import json
import os
import re
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from . import proc
from .util import clip

ERR_RX = re.compile(r"^e: |error[: \[]|FAILED|FAIL\b|What went wrong|Unresolved|AssertionError|\bassert|Exception|"
                    r"Traceback|panic:|--- FAIL|not ok |cannot find|undefined reference", re.I)


class CheckResult:
    def __init__(self):
        self.code, self.tests, self.failures, self.skipped = 0, 0, 0, 0
        self.stack, self.build, self.lines, self.note = "", False, [], ""

    @property
    def passed(self):
        return self.code == 0

    def text(self):
        return "\n".join(self.lines)


def _wrapper(root, unix, win, fallback):
    name = win if os.name == "nt" else unix
    return str(root / name) if (root / name).exists() else fallback


def _subst(cfg, arg, junit, flt=""):
    fp = Path(flt) if flt else Path("")
    root = cfg.root
    reps = {"{python}": sys.executable or "python", "{junit}": str(junit), "{build}": str(root / "build"),
            "{gradlew}": _wrapper(root, "gradlew", "gradlew.bat", "gradle"),
            "{mvn}": _wrapper(root, "mvnw", "mvnw.cmd", "mvn"), "{filter_stem}": fp.stem,
            "{filter_name}": fp.name, "{filter}": flt}
    for k, v in reps.items():
        arg = arg.replace(k, v)
    return arg


def _argv(cfg, tmpl, junit, flt=""):
    return [_subst(cfg, a, junit, flt) for a in tmpl]


def _is_path_filter(cfg, flt):
    if "/" in flt or "\\" in flt:
        return True
    try:
        return (cfg.root / flt).exists()
    except (OSError, ValueError):
        return False


def _sum_junit(patterns, root, since):
    tot = {"total": 0, "failed": 0, "skipped": 0}
    seen = set()
    for pat in patterns:
        for f in glob.glob(pat if os.path.isabs(pat) else str(root / pat), recursive=True):
            if f in seen or not f.endswith(".xml") or os.path.getmtime(f) < since - 2:
                continue
            seen.add(f)
            try:
                r = ET.parse(f).getroot()
            except ET.ParseError:
                continue
            suites = list(r) if r.tag == "testsuites" else [r]
            for s in suites:
                if s.tag != "testsuite":
                    continue
                tot["total"] += int(s.get("tests", 0))
                tot["failed"] += int(s.get("failures", 0)) + int(s.get("errors", 0))
                tot["skipped"] += int(s.get("skipped", 0))
    return tot


def _sum_regex(patterns, text):
    tot = {"total": 0, "failed": 0, "skipped": 0}
    for pat in patterns:
        counter = re.match(r"^COUNT_(FAILED|SKIPPED):(.*)$", pat, re.S)
        if counter:
            key = counter.group(1).lower()
            tot[key] += len(re.findall(counter.group(2), text, re.M))
            continue
        for m in re.finditer(pat, text, re.M):
            g = {k: int(v) for k, v in m.groupdict().items() if v}
            tot["failed"] += g.get("failed", 0) + g.get("errors", 0)
            tot["skipped"] += g.get("skipped", 0)
            if "total" in g:
                tot["total"] += g["total"]
            elif "passed" in g:
                tot["total"] += g["passed"] + g.get("failed", 0) + g.get("skipped", 0)
    return tot


def _sum_go_json(text):
    tot = {"total": 0, "failed": 0, "skipped": 0}
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            ev = json.loads(ln)
        except ValueError:
            continue
        if not ev.get("Test"):
            continue
        a = ev.get("Action")
        if a in ("pass", "fail", "skip"):
            tot["total"] += 1
            tot["failed"] += a == "fail"
            tot["skipped"] += a == "skip"
    return tot


def parse_results(cfg, text, junit, since):
    spec = cfg.prof("results", {"type": "exit_only"})
    kind = spec.get("type")
    root = cfg.root
    if kind == "junit":
        return _sum_junit([_subst(cfg, d, junit) for d in spec.get("dirs", [])], root, since)
    if kind == "regex":
        return _sum_regex(spec.get("patterns", []), text)
    if kind == "go_json":
        return _sum_go_json(text)
    return None


def first_errors(text, n=25):
    lines = text.splitlines()
    hit = [l for l in lines if ERR_RX.search(l)][:n]
    return hit or lines[-n:]


def run_check(cfg, flt="", build=False, release=False, drop_secrets=False):
    res = CheckResult()
    res.stack, res.build = cfg.stack, build
    L = res.lines
    prof = cfg.profile
    test_cmd = cfg.get("check.test_cmd") or prof.get("test_cmd")
    if not test_cmd:
        L.append(f"RESULT: FAIL stack={cfg.stack} no test command (set check.test_cmd in AGENT/flow.json)")
        res.code = 2
        return res
    junit = cfg.tmp / "junit"
    shutil.rmtree(junit, ignore_errors=True)
    junit.mkdir(parents=True, exist_ok=True)
    env = proc.make_env(cfg.env(), drop_secrets=drop_secrets)
    timeout = int(cfg.get("check.timeout_sec", 1800))
    log = cfg.tmp / "check-last.log"
    cfg.tmp.mkdir(parents=True, exist_ok=True)
    try:
        with proc.FileLock(cfg.tmp / "build.lock", wait=int(cfg.get("check.lock_wait_sec", 1800))):
            return _run_locked(cfg, res, prof, test_cmd, flt, build, release, junit, env, timeout, log)
    except proc.LockBusy:
        L.append(f"RESULT: FAIL stack={cfg.stack} another check/build holds tmp/flow/build.lock")
        res.code = 1
        return res


def _fail(res, log, out, why):
    res.code = 1
    res.lines.append(f"---- FIRST ERRORS (full log: {log}) ----")
    res.lines.extend(first_errors(out))
    res.lines.append(f"RESULT: FAIL stack={res.stack} {why} tests={res.tests} failures={res.failures} skipped={res.skipped}")
    return res


def _run_locked(cfg, res, prof, test_cmd, flt, build, release, junit, env, timeout, log):
    out_all = ""
    pre = [list(c) for c in prof.get("pre_cmds", [])]
    bcmd = cfg.get("check.build_cmd") or prof.get("build_cmd")
    if release:
        bcmd = cfg.get("check.build_release_cmd") or prof.get("build_release_cmd") or bcmd
    steps = pre + ([bcmd] if (build or release) and bcmd and bcmd not in pre else [])
    for tmpl in steps:
        code, out = proc.run(_argv(cfg, tmpl, junit), cfg.root, timeout, env)
        out_all += out
        if code != 0:
            Path(log).write_text(out_all, encoding="utf-8")
            return _fail(res, log, out, f"build/setup failed exit={code}")
    argv = list(test_cmd)
    if release:
        argv += prof.get("release_args", [])
    tail = list(prof.get("default_target", []))
    if flt:
        if _is_path_filter(cfg, flt) and prof.get("filter_path_args"):
            argv += prof["filter_path_args"]
            tail = []
        elif prof.get("filter_args"):
            argv += prof["filter_args"]
        else:
            res.note = "filter ignored: profile has no filter_args"
    argv += tail
    t0 = time.time()
    code, out = proc.run(_argv(cfg, argv, junit, flt), cfg.root, timeout, env)
    out_all += out
    Path(log).write_text(out_all, encoding="utf-8")
    counts = parse_results(cfg, out_all, junit, t0)
    if counts:
        res.tests, res.failures, res.skipped = counts["total"], counts["failed"], counts["skipped"]
    if code != 0 or res.failures > 0:
        return _fail(res, log, out, f"exit={code}")
    if counts is None:
        res.lines.append(f"RESULT: PASS stack={res.stack} tests=unknown (results.type=exit_only) failures=0 skipped=0 build={build}")
        return res
    if res.tests == 0:
        res.code = 1
        res.lines.append(f"RESULT: FAIL stack={res.stack} zero tests executed (a step without tests is not done)")
        return res
    if res.note:
        res.lines.append(f"NOTE: {res.note}")
    res.lines.append(f"RESULT: PASS stack={res.stack} tests={res.tests} failures=0 skipped={res.skipped} build={build}")
    return res


def check_main(cfg, args):
    r = run_check(cfg, args.filter or "", args.build, args.release)
    print(clip(r.text(), 4000, 4000) if len(r.text()) > 8000 else r.text())
    return r.code
