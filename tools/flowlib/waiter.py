"""flow start | wait | stop: the supervisor's way to run the autopilot and to KNOW how it ended.

  flow start   spawn the autopilot detached (survives the caller), return only when it is confirmed running (or already ended).
  flow wait    block until the run ends, breaks or hangs; ONE compact result per call, a distinct exit code per outcome:
                 0 DONE   1 STOPPED (report in AGENT/AUTOPILOT_STOP.md)   2 NONE (nothing was started)   3 CRASHED | DIED
                 4 STALLED (alive but nothing changed for too long)   5 TIMEOUT (healthy, still running: call again)
                 6 EVENT (with --on)   7 ERROR (the watcher itself failed: never silent)
                 8 WORKER_DONE (a MANUAL `flow run` ended; the previous autopilot verdict is not returned for it)
  flow stop    graceful (AGENT/STOP) or --kill (SIGTERM, then SIGKILL, worker tree included).
The verdict comes from run-state.json + the process table (runstate.classify), never from the state file alone.
"""
import os
import signal
import sys
import time

from . import proc, runstate
from .util import now

EXIT = {"DONE": 0, "STOPPED": 1, "NONE": 2, "CRASHED": 3, "DIED": 3, "STALLED": 4, "TIMEOUT": 5, "EVENT": 6, "ERROR": 7, "WORKER_DONE": 8}
FINAL = ("DONE", "STOPPED", "CRASHED", "DIED", "STALLED", "NONE")


def fmt_dur(sec):
    sec = int(max(0, sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _progress(cfg, st):
    try:
        from .steps import Steps
        steps = Steps.load(cfg.steps_file)
        done = len(steps.done_ids())
        total = len(steps.index)
    except Exception:
        return ""
    committed = [e["step"] for e in runstate.read_events(cfg, 0) if e.get("run") == st.get("run_id") and e.get("event") == "step_done"]
    return f"PROGRESS: {done}/{total} steps done" + (f"; committed in this run: {', '.join(committed[-8:])}" if committed else "")


def _report_head(cfg):
    """Reason/Evidence lines of AGENT/AUTOPILOT_STOP.md (the brief below them stays in the file)."""
    from .util import read_text_or
    lines = [l for l in read_text_or(cfg.agent / "AUTOPILOT_STOP.md").splitlines() if l.startswith(("- Reason:", "- Evidence:"))]
    return [("  " + l)[:230] for l in lines[:2]]


def _advisor_line(cfg, st):
    """What the advisor said about the step this run stopped on - or that nobody was asked (the reason is in the stop report)."""
    try:
        from . import advisor
        recs = [r for r in advisor.records(cfg, st.get("step")) if "tried" not in r and r.get("run") == st.get("run_id")]
        if not recs:
            return "ADVISOR: not consulted for this stop (why: section Advisor of AGENT/AUTOPILOT_STOP.md)"
        return "ADVISOR: " + advisor.summary(recs[-1]) + (f" [{recs[-1]['file']}]" if recs[-1].get("file") else "")
    except Exception:
        return ""


def describe(cfg, info, started=None):
    """(label, [lines]) for a classification result. The first line is the contract: 'WAIT: <LABEL> key=value ...'."""
    st, cls = info["state"], info["cls"]
    step, attempt = st.get("step", "-"), st.get("attempt", 0)
    t_end = st.get("ended_epoch") or time.time()
    elapsed = fmt_dur(t_end - float(st.get("started_epoch") or t_end))
    at = f"at={runstate.clock()}"
    span = (f"started={runstate.clock(st['started_epoch'])} " if st.get("started_epoch") else "") + \
           (f"ended={runstate.clock(st['ended_epoch'])} " if st.get("ended_epoch") else "")
    prog = _progress(cfg, st)
    reason = str(st.get("reason", "")).replace("\n", " ")[:200]
    out = []
    if cls == "DONE":
        complete = st.get("complete", True)
        out = [f"WAIT: DONE complete={'yes' if complete else 'no'} steps={st.get('steps_done', '?')}/{st.get('steps_total', '?')} elapsed={elapsed} {span}{at}", prog]
        out.append("ACTION: python AGENT/tools/flow.py final" if complete else "ACTION: the run was --once; python AGENT/tools/flow.py start to continue")
    elif cls == "STOPPED":
        out = [f'WAIT: STOPPED step={step} reason="{reason}" elapsed={elapsed} {span}{at}', prog, "REPORT: AGENT/AUTOPILOT_STOP.md (contains the failure brief)"]
        out += _report_head(cfg)
        if not st.get("user_stop"):
            out.append(_advisor_line(cfg, st))
        if st.get("user_stop"):
            out.append("ACTION: stopped on request (AGENT/STOP). Remove AGENT/STOP, then: python AGENT/tools/flow.py start")
        else:
            out.append("ACTION: read AGENT/AUTOPILOT_STOP.md (do not read raw logs), then: python AGENT/tools/flow.py manual blockade-procedure")
    elif cls == "CRASHED":
        out = [f'WAIT: CRASHED step={step} reason="{reason}" elapsed={elapsed} {span}{at}', prog, "REPORT: AGENT/AUTOPILOT_STOP.md (traceback tail inside)",
               "ACTION: this is a failure of the tools or the environment, not of the plan. Read the report; after fixing the cause: "
               "python AGENT/tools/flow.py start (recovery rolls back the interrupted attempt)"]
    elif cls == "DIED":
        out = [f'WAIT: DIED step={step} attempt={attempt} phase={st.get("phase", "-")} reason="{reason or "the autopilot process vanished without a final state (killed, out of memory, reboot)"}" last_seen={runstate.clock(st.get("t_epoch")) if st.get("t_epoch") else "?"} {at}', prog]
        if info.get("orphan"):
            out.append(f"ORPHAN: worker process {info['orphan']} is still running; `flow stop --kill` or the next `flow start` reaps it")
        out.append("ACTION: nothing is lost. python AGENT/tools/flow.py start runs recovery (rolls back the interrupted attempt) and continues; "
                   "if it keeps dying, look at tmp/flow/autopilot.out and `flow doctor`")
    elif cls == "STALLED":
        name, mt = runstate.newest_file(cfg)
        out = [f"WAIT: STALLED step={step} attempt={attempt} phase={st.get('phase', '-')} idle={info['idle']}s limit={info['stall']}s pid={info['pid']} "
               f"last_activity={runstate.clock(mt) if mt else '-'} {at}", prog,
               f"LAST ACTIVITY: {name} at {runstate.clock(mt)} ({int(time.time() - mt)}s ago)" if mt else "LAST ACTIVITY: none",
               "ACTION: the process is alive but nothing has changed for too long (model server hung? build stuck?). "
               "python AGENT/tools/flow.py stop --kill, check `flow doctor`, then `flow start`"]
    elif cls == "NONE":
        out = [f"WAIT: NONE {at} (no autopilot has been started in this project)", "ACTION: python AGENT/tools/flow.py start"]
    return cls, [l for l in out if l]


def wait_main(cfg, a):
    try:
        return _wait(cfg, a)
    except KeyboardInterrupt:
        print(f"WAIT: ERROR at={runstate.clock()} interrupted (the autopilot is NOT affected; call flow wait again)")
        return EXIT["ERROR"]
    except Exception as e:  # the watcher must never fail silently
        print(f"WAIT: ERROR at={runstate.clock()} the watcher itself failed: {type(e).__name__}: {e}")
        return EXIT["ERROR"]


def _wait(cfg, a):
    timeout = a.timeout if a.timeout is not None else int(cfg.get("watch.wait_sec") or 300)
    poll = max(0.2, float(a.poll if a.poll is not None else (cfg.get("watch.poll_sec") or 2)))
    on = {x for x in (a.on or "").replace(" ", "").split(",") if x}
    bad = on - {"step", "fail", "attempt", "proof"}
    if bad:
        print(f"WAIT: ERROR at={runstate.clock()} unknown --on value(s): {', '.join(sorted(bad))} (use step, fail, attempt, proof)")
        return EXIT["ERROR"]
    since = a.since if a.since is not None else runstate.last_seq(cfg)
    confirm = float(cfg.get("watch.stall_confirm_sec") if cfg.get("watch.stall_confirm_sec") is not None else 20)
    t0, errors, last_err = time.time(), 0, ""
    stall_first, stall_act = None, 0.0
    while True:
        try:
            info = runstate.classify(cfg)
            errors = 0
        except Exception as e:
            errors, last_err = errors + 1, f"{type(e).__name__}: {e}"
            if errors >= 5:
                print(f"WAIT: ERROR at={runstate.clock()} cannot read the run state ({last_err})")
                return EXIT["ERROR"]
            time.sleep(poll)
            continue
        cls = info["cls"]
        if cls == "STALLED":
            # Hung = nothing changed for the whole limit AND for `confirm` more seconds of OUR monotonic clock (which does not count
            # suspend), restarted by any change. A laptop that slept for an hour wakes up with a stale mtime but makes progress at once.
            act = runstate.last_activity(cfg)
            if stall_first is None or act != stall_act:
                stall_first, stall_act = time.monotonic(), act
            if time.monotonic() - stall_first < confirm:
                cls = info["cls"] = "RUNNING"
        else:
            stall_first = None
        if cls == "DIED":
            runstate.mark_died(cfg, info, "the autopilot process vanished without a final state")
            info["state"] = runstate.read(cfg)
            runstate.notify_once(cfg, f"{info['state'].get('run_id', '?')}:died", "died", info["state"].get("step", "-"),
                                 "the autopilot process vanished without a final state", log=lambda m: None)
        elif cls == "STALLED":
            runstate.notify_once(cfg, f"{info['state'].get('run_id', '?')}:stalled", "stalled", info["state"].get("step", "-"),
                                 f"no activity for {info['idle']}s", log=lambda m: None)
        if cls in FINAL:
            # A manual `flow run` is not an autopilot run: the run state still holds the PREVIOUS run's terminal verdict, which must not be
            # returned as if it were about this session. Wait for the session, then report ITS result.
            sess = runstate.worker_session(cfg)
            if sess and sess["alive"]:
                cls = info["cls"] = "WORKER"
                info["session"] = sess
            elif sess and not sess.get("reported") and float(sess.get("ended_epoch") or sess.get("started_epoch") or 0) > float(
                    info["state"].get("ended_epoch") or info["state"].get("t_epoch") or 0):
                runstate.worker_session_reported(cfg)
                step = sess.get("step", "?")
                if "ended_epoch" in sess:
                    print(f"WAIT: WORKER_DONE step={step} role={sess.get('role', '?')} status={sess.get('status', '?')} "
                          f"started={sess.get('started', '-')} ended={sess.get('ended', '-')} at={runstate.clock()} (a manual `flow run`, not the autopilot)")
                    if sess.get("summary"):
                        print(f"RESULT: {sess['summary']}")
                    print(f"ACTION: python AGENT/tools/flow.py gates {step}   (the worker's own verdict is not the gates' verdict)")
                    return EXIT["WORKER_DONE"]
                print(f"WAIT: DIED at={runstate.clock()} the manual worker of {step} (pid {sess.get('pid')}) vanished without a result")
                print(f"ACTION: python AGENT/tools/flow.py brief {step} ; the tree may hold half-written files (`flow discard`, or `flow recover` nothing: no attempt was saved)")
                return EXIT["DIED"]
        if cls in FINAL:
            label, lines = describe(cfg, info)
            print("\n".join(lines))
            return EXIT[label]
        if on:
            hits = [e for e in runstate.read_events(cfg, since) if _matches(e, on)]
            if hits:
                return _print_event(cfg, info, hits)
        if time.time() - t0 >= timeout:
            if cls == "WORKER":
                sess = info["session"]
                print(f"WAIT: TIMEOUT a manual worker is still running step={sess.get('step', '-')} role={sess.get('role', '-')} "
                      f"since={sess.get('started', '-')} waited={fmt_dur(time.time() - t0)} at={runstate.clock()}")
                print("ACTION: healthy; call `python AGENT/tools/flow.py wait` again (no other polling)")
                return EXIT["TIMEOUT"]
            st = info["state"]
            act = runstate.last_activity(cfg)
            print(f"WAIT: TIMEOUT still running step={st.get('step', '-')} attempt={st.get('attempt', 0)} phase={st.get('phase', '-')} "
                  f"idle={info['idle']}s waited={fmt_dur(time.time() - t0)} last_activity={runstate.clock(act) if act else '-'} at={runstate.clock()}")
            prog = _progress(cfg, st)
            if prog:
                print(prog)
            if on:
                print(f"SEQ: {runstate.last_seq(cfg)}")
            print("ACTION: healthy; call `python AGENT/tools/flow.py wait` again (no other polling)")
            return EXIT["TIMEOUT"]
        time.sleep(poll)


def _matches(e, on):
    ev = e.get("event")
    return (("step" in on and ev == "step_done") or ("attempt" in on and ev == "attempt_end") or ("proof" in on and ev == "proof_end")
            or ("fail" in on and ev == "attempt_end" and e.get("status") != "PASS"))


def _print_event(cfg, info, hits):
    last = hits[0]
    print(f"WAIT: EVENT {last['event']} step={last.get('step', '-')}" + (f" attempt={last['attempt']} status={last.get('status')} class={last.get('cls')}"
                                                                          if last["event"] == "attempt_end" else
                                                                          f" status={last.get('status')} failed={last.get('failed') or '-'}" if last["event"] == "proof_end" else "")
          + f" event_at={runstate.clock_str(last.get('t'))} at={runstate.clock()}")
    for e in hits[1:6]:
        print(f"  also: {e['event']} step={e.get('step', '-')}" + (f" status={e.get('status')}" if e.get("status") else "")
              + f" event_at={runstate.clock_str(e.get('t'))}")
    prog = _progress(cfg, info["state"])
    if prog:
        print(prog)
    print(f"SEQ: {hits[-1]['seq']}   (pass --since {hits[-1]['seq']} to the next wait so that no event is missed)")
    return EXIT["EVENT"]


# ---------------------------------------------------------------- start
def start_main(cfg, a):
    info = runstate.classify(cfg)
    if info["cls"] in ("RUNNING", "STARTING", "STALLED"):
        print(f"START: ALREADY RUNNING pid={info['pid']} step={info['state'].get('step', '-')} ({info['cls']}) at={runstate.clock()}; follow it with: python AGENT/tools/flow.py wait"
              + ("; it looks hung: flow stop --kill" if info["cls"] == "STALLED" else ""))
        return 2
    if (cfg.agent / "STOP").exists():
        print(f"START: FAIL at={runstate.clock()} AGENT/STOP exists (someone asked the autopilot to stop). Remove it first, then start again")
        return 1
    from . import advisor
    if getattr(a, "hard", False):
        from .autopilot import apply_hard
        apply_hard(cfg)  # the child applies it too; the parent must judge the advisor the way the child will
    eff, why = advisor.status(cfg)  # the supervisor must KNOW before the run begins whether a blocker will meet a second opinion
    print(f"ADVISOR: {'ON' if eff else 'OFF'} - {why}")
    if not eff and advisor.required(cfg):
        print(f"START: FAIL at={runstate.clock()} advisor.required is set but the advisor is not effective (see above). Fix it (`flow doctor`) "
              f"or set advisor.required to false to run without a second opinion")
        return 1
    cfg.tmp.mkdir(parents=True, exist_ok=True)
    run_id = runstate.new_run_id()
    previous = runstate.read(cfg)
    argv = [sys.executable, str(cfg.tools / "flow.py"), "--root", str(cfg.root), "autopilot"]
    if a.once:
        argv.append("--once")
    if a.max_attempts:
        argv += ["--max-attempts", str(a.max_attempts)]
    if getattr(a, "hard", False):
        argv.append("--hard")
    env = proc.make_env(cfg.env())
    env["FLOW_RUN_ID"] = run_id
    runstate.write(cfg, {"run_id": run_id, "state": "starting", "pid": 0, "step": "-", "attempt": 0, "phase": "spawn", "started": now(),
                         "t": now(), "t_epoch": time.time()})
    p = proc.spawn_detached(argv, cfg.root, env, cfg.tmp / "autopilot.out")
    try:
        return _confirm_start(cfg, a, p, run_id, previous)
    finally:
        if p.returncode is None:
            p.returncode = 0  # the child is meant to outlive us; silence Popen's 'still running' warning


def _confirm_start(cfg, a, p, run_id, previous):
    deadline = time.time() + int(a.startup_timeout)
    while time.time() < deadline:
        cur = runstate.read(cfg)
        mine = cur.get("run_id") == run_id
        if mine and cur.get("state") == "running":
            print(f"START: OK pid={p.pid} run={run_id} at={runstate.clock()} (follow it with: python AGENT/tools/flow.py wait)")
            if getattr(p, "breakaway", None) is False:
                print("WARN: the autopilot could not break away from the job object of this session (the host refuses it): closing or restarting this terminal / "
                      "editor / agent session ends the autopilot too (`flow wait` then says DIED). Start it from a session that allows breakaway, or keep this one open.")
            return 0
        if mine and cur.get("state") in runstate.TERMINAL:  # ended before we looked (e.g. plan not approved)
            info = runstate.classify(cfg)
            label, lines = describe(cfg, info)
            print(f"START: ended immediately at={runstate.clock()}\n" + "\n".join(lines).replace("WAIT:", "RESULT:", 1))
            return EXIT.get(label, 1)
        rc = p.poll()
        if rc is not None:
            cur = runstate.read(cfg)
            if cur.get("run_id") == run_id and cur.get("state") == "running":
                continue
            tail = _out_tail(cfg)
            if rc == 2:  # lost the race against another start: put the other run's state back
                if cur.get("run_id") == run_id and previous:
                    runstate.write(cfg, previous)
                print(f"START: ALREADY RUNNING at={runstate.clock()} (another autopilot took the lock first)\n{tail}")
                return 2
            if cur.get("run_id") == run_id and cur.get("state") == "starting":
                runstate.mark_died(cfg, {}, f"the autopilot exited with code {rc} before it started")
            print(f"START: FAIL at={runstate.clock()} the autopilot exited with code {rc} before it started\nOUTPUT (tail):\n{tail}")
            return 1
        time.sleep(0.2)
    print(f"START: UNCONFIRMED pid={p.pid} at={runstate.clock()}: no 'running' state within {a.startup_timeout}s (still starting? `flow wait` will say)\nOUTPUT (tail):\n{_out_tail(cfg)}")
    return 1


def _out_tail(cfg, n=8):
    from .util import read_text_or
    return "\n".join("  " + l[:200] for l in read_text_or(cfg.tmp / "autopilot.out").splitlines()[-n:])


# ---------------------------------------------------------------- stop
def stop_main(cfg, a):
    info = runstate.classify(cfg)
    if info["cls"] not in ("RUNNING", "STARTING", "STALLED"):
        orphan = info.get("orphan") or 0
        if orphan and a.kill:
            ok = proc.kill_pid_tree(orphan)
            print(f"STOP: no autopilot is running; orphaned worker {orphan} {'killed' if ok else 'could not be killed'} at={runstate.clock()}")
            return 0 if ok else 1
        print(f"STOP: nothing is running (state={info['cls']}) at={runstate.clock()}")
        return 0
    if not a.kill:
        (cfg.agent / "STOP").write_text(f"requested by flow stop at {now()}\n", encoding="utf-8")
        print(f"STOP: requested at={runstate.clock()} (AGENT/STOP). The autopilot ends BEFORE its next attempt; the attempt in progress finishes first. "
              "`flow wait` shows the end; `flow stop --kill` ends it now. Remove AGENT/STOP before the next `flow start`.")
        return 0
    pid = info["pid"]
    ours = proc.is_ours(pid, runstate.MARKER)
    if ours is not True and not a.force:
        print(f"STOP: REFUSED at={runstate.clock()} to kill pid {pid}: cannot verify that it is the autopilot ({'its command line differs' if ours is False else 'command line unknown'}). "
              "Check the process yourself (ps / Task Manager). If no autopilot is running, delete tmp/flow/autopilot.lock and tmp/flow/run-state.json; "
              "--force kills the pid anyway (dangerous if the pid now belongs to something else)")
        return 1
    if not proc.IS_WIN:
        try:
            os.kill(pid, signal.SIGTERM)  # graceful: the autopilot kills its worker and records the terminal state
        except OSError:
            pass
        for _ in range(100):
            if not runstate.alive(pid):
                break
            time.sleep(0.2)
    if runstate.alive(pid):
        proc.kill_pid_tree(pid)
    orphan = runstate.orphan_pid(cfg)
    if orphan:
        proc.kill_pid_tree(orphan)
    st = runstate.read(cfg)
    if st.get("state") not in runstate.TERMINAL:
        st.update({"state": "stopped", "reason": "killed by flow stop --kill", "user_stop": True, "ended": now(), "ended_epoch": time.time()})
        runstate.write(cfg, st)
        runstate.Run(cfg, st.get("run_id", "")).event("stopped", step=st.get("step", "-"), reason="killed by flow stop --kill")
    try:
        runstate.lock_path(cfg).unlink()
    except OSError:
        pass
    print(f"STOP: killed pid {pid}" + (f" and worker {orphan}" if orphan else "") + f" at={runstate.clock()}; the interrupted attempt (if any) is rolled back by the next `flow start`")
    return 0
