"""Run state of the autopilot: the single source of truth for `flow start | wait | stop | watch | status | resume`.

Files (tmp/flow/):
  run-state.json   one JSON object, replaced atomically: run_id, state (starting|running|done|stopped|crashed|died), pid, step, attempt,
                   phase, reason, report, started/ended. The autopilot writes it; a terminal state is written on EVERY way out
                   (done, STOP with a report, uncaught exception, SIGTERM/SIGHUP/Ctrl-C). Only an uncatchable kill (SIGKILL, OOM, power
                   loss) leaves 'running' behind - `classify` detects that from the dead pid and the observer records state 'died'.
  events.jsonl     append-only log {seq, t, run, event, ...}: run_start, attempt_start, attempt_end, step_done, halt, done, crash.
  autopilot.lock   {pid, run_id, started} single-instance guard.
`classify(cfg)` decides what is going on from these files plus the process table; it never trusts a state file alone.
"""
import json
import os
import time

from . import gitx, proc
from .util import now

TERMINAL = ("done", "stopped", "crashed", "died")
MARKER = "flow.py"  # the autopilot's command line always contains this (used to avoid trusting a reused pid)


def state_path(cfg):
    return cfg.tmp / "run-state.json"


def events_path(cfg):
    return cfg.tmp / "events.jsonl"


def lock_path(cfg):
    return cfg.tmp / "autopilot.lock"


def attempt_state_path(cfg):
    return cfg.tmp / "attempt-state.json"


def worker_session_path(cfg):
    return cfg.tmp / "worker-session.json"


def worker_session_start(cfg, step, role):
    """A manual `flow run` (no autopilot) announces itself, so `flow wait` / `flow discard` know that someone is writing into the tree."""
    try:
        baseline = gitx.dirty_hashes(cfg.root)  # what is already dirty (the supervisor's notes, HINTS.md, a docs edit): not the worker's
    except OSError:
        baseline = {}
    atomic_write(worker_session_path(cfg), json.dumps({"pid": os.getpid(), "step": step, "role": role, "started": now(),
                                                       "started_epoch": time.time(), "baseline": baseline}))


def preexisting(cfg, step_id, changed):
    """The paths of `changed` that were already dirty when the last MANUAL worker session of `step_id` started and still have exactly that
    content. `flow gates` after a manual `flow run` must not blame the worker for the supervisor's uncommitted edits (a docs commit, a
    HINTS.md line, a hand fix next to the step); a path the worker touched, or that nobody listed before, is still judged. Under the
    autopilot (clean tree by construction) there is no baseline and nothing is carried over."""
    if os.environ.get("FLOW_UNDER_AUTOPILOT") == "1":
        return []
    d = worker_session(cfg, raw=True) or {}
    if d.get("step") != step_id or not d.get("baseline"):
        return []
    return gitx.carried_over(cfg.root, changed, d["baseline"])


def worker_session_end(cfg, status, summary=""):
    d = worker_session(cfg, raw=True) or {}
    d.update({"ended": now(), "ended_epoch": time.time(), "status": status, "summary": summary[:300], "reported": False})
    atomic_write(worker_session_path(cfg), json.dumps(d))


def worker_session_reported(cfg):
    d = worker_session(cfg, raw=True)
    if d:
        d["reported"] = True
        atomic_write(worker_session_path(cfg), json.dumps(d))


def worker_session(cfg, raw=False):
    """The last manual worker session or None; `alive` = it has not ended and its process exists (and is a flow.py process)."""
    try:
        d = json.loads(worker_session_path(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if raw:
        return d
    d["alive"] = "ended_epoch" not in d and alive(int(d.get("pid") or 0))
    return d


def clock(epoch=None):
    """Local time as HH:MM:SS (MM-DDTHH:MM:SS when the moment is not from today, so a run across midnight stays unambiguous)."""
    t = time.time() if epoch is None else float(epoch)
    lt, today = time.localtime(t), time.localtime()
    s = time.strftime("%H:%M:%S", lt)
    return s if (lt.tm_year, lt.tm_yday) == (today.tm_year, today.tm_yday) else time.strftime("%m-%dT", lt) + s


def clock_str(ts):
    """clock() for a 'YYYY-MM-DD HH:MM:SS' string as written by util.now() (the string itself when it cannot be parsed)."""
    try:
        return clock(time.mktime(time.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S")))
    except (ValueError, OverflowError):
        return str(ts)


def new_run_id():
    return time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}"


# ---------------------------------------------------------------- files
def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    for _ in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: a reader holds the file for a moment
            time.sleep(0.05)
    os.replace(tmp, path)


def read(cfg):
    """The run-state dict ({} when missing or unreadable; a half-written file cannot happen, the write is atomic)."""
    for _ in range(5):
        try:
            d = json.loads(state_path(cfg).read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            time.sleep(0.05)
    return {}


def write(cfg, data):
    atomic_write(state_path(cfg), json.dumps(data, ensure_ascii=False))


def last_seq(cfg):
    try:
        with open(events_path(cfg), "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 8192))
            lines = f.read().splitlines()
    except OSError:
        return 0
    for ln in reversed(lines):
        try:
            return int(json.loads(ln)["seq"])
        except (ValueError, KeyError, TypeError):
            continue
    return 0


def read_events(cfg, after=0):
    out = []
    try:
        with open(events_path(cfg), "r", encoding="utf-8", errors="replace") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue  # a half-written last line
                if isinstance(r, dict) and int(r.get("seq", 0)) > after:
                    out.append(r)
    except OSError:
        pass
    return out


class Run:
    """Writer side (the autopilot process). Single writer, so read-modify-write needs no lock."""

    def __init__(self, cfg, run_id=""):
        self.cfg = cfg
        self.run_id = run_id or new_run_id()
        self.data = {}
        self.seq = last_seq(cfg)

    def begin(self):
        t = time.time()
        self.data = {"run_id": self.run_id, "state": "running", "pid": os.getpid(), "started": now(), "started_epoch": t,
                     "step": "-", "attempt": 0, "phase": "start", "t": now(), "t_epoch": t}
        write(self.cfg, self.data)
        self.event("run_start")

    def update(self, **fields):
        if self.data.get("state") in TERMINAL:
            return
        self.data.update(fields, t=now(), t_epoch=time.time())
        try:
            write(self.cfg, self.data)
        except OSError:
            pass  # observability must not kill the run; a missing state shows up as 'died' only if the process really dies

    def finish(self, state, **fields):
        """Write the terminal state (the first one wins: a later error must not rewrite the true outcome)."""
        if self.data.get("state") in TERMINAL:
            return
        try:
            from .steps import Steps
            steps = Steps.load(self.cfg.steps_file)
            fields.setdefault("steps_done", len(steps.done_ids()))
            fields.setdefault("steps_total", len(steps.index))
        except Exception:
            pass
        self.data.update(fields, state=state, ended=now(), ended_epoch=time.time())
        for attempt in range(3):
            try:
                write(self.cfg, self.data)
                break
            except OSError:
                time.sleep(0.2 * (attempt + 1))
        self.event(state, **{k: v for k, v in fields.items() if k in ("step", "reason")})

    def event(self, name, **fields):
        self.seq += 1
        rec = {"seq": self.seq, "t": now(), "run": self.run_id, "event": name}
        rec.update(fields)
        try:
            events_path(self.cfg).parent.mkdir(parents=True, exist_ok=True)
            with open(events_path(self.cfg), "ab") as f:
                f.write((json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))
        except OSError:
            pass


# ---------------------------------------------------------------- process facts
def lock_info(cfg):
    """(pid, run_id) from the lock file, (0, '') when there is none."""
    try:
        d = json.loads(lock_path(cfg).read_text(encoding="utf-8"))
        return int(d["pid"]), str(d.get("run_id", ""))
    except (OSError, ValueError, KeyError, TypeError):
        return 0, ""


def alive(pid):
    """A live autopilot-like process: exists, is not a zombie and (when it can be told) really is a flow.py process."""
    return bool(pid) and proc.pid_alive(int(pid)) and proc.is_ours(int(pid), MARKER) is not False


def stall_sec(cfg):
    """How long NOTHING may change in tmp/flow before a live autopilot counts as hung: longer than any single legitimate wait
    (one model request, one build/test run) plus a margin. watch.stall_sec overrides."""
    v = int(cfg.get("watch.stall_sec") or 0)
    if v > 0:
        return v
    longest = max(int(cfg.get("worker.request_timeout_sec") or 1500), int(cfg.get("check.timeout_sec") or 1800),
                  int(cfg.get("escalation.timeout_sec") or 1500), int(cfg.get("advisor.timeout_sec") or 600), 900)  # an agent CLI session is one wait too
    return longest + 180


def last_activity(cfg):
    """Newest modification time of any file directly in tmp/flow (transcripts, usage log, logs, state, heartbeat)."""
    best = 0.0
    try:
        for e in os.scandir(cfg.tmp):
            if e.is_file() and not e.name.endswith(".tmp") and e.name != "notified.json":
                best = max(best, e.stat().st_mtime)
    except OSError:
        pass
    return best


def child_info(cfg):
    """(pid, marker) of the worker process the autopilot recorded for the running attempt."""
    try:
        d = json.loads(attempt_state_path(cfg).read_text(encoding="utf-8"))
        return int(d.get("child_pid") or 0), str(d.get("child_marker") or ""), d
    except (OSError, ValueError, TypeError):
        return 0, "", {}


def orphan_pid(cfg):
    """pid of a worker that outlived a dead autopilot (0 when none or when the pid now belongs to something else)."""
    pid, marker, _ = child_info(cfg)
    if pid and proc.pid_alive(pid) and proc.is_ours(pid, marker) is not False:
        return pid
    return 0


def classify(cfg, now_epoch=None):
    """What is the autopilot doing? Returns a dict with 'cls' in
    RUNNING | STARTING | DONE | STOPPED | CRASHED | DIED | STALLED | NONE, plus pid, idle (s), stall (s), orphan, state (raw)."""
    now_e = now_epoch or time.time()
    st = read(cfg)
    lpid, lrun = lock_info(cfg)
    state = st.get("state", "")
    pids = [p for p in (lpid, int(st.get("pid") or 0)) if p]
    live = next((p for p in pids if alive(p)), 0)
    out = {"cls": "NONE", "state": st, "pid": live or (pids[0] if pids else 0), "idle": 0, "stall": stall_sec(cfg), "orphan": 0}
    if live:
        if state in TERMINAL and lrun in ("", st.get("run_id")):
            out["cls"] = state.upper()  # finishing: the state is final, the process is just exiting
            return out
        if lrun and st.get("run_id") != lrun:
            state = "starting"  # a new run holds the lock but has not written its state yet
        act = last_activity(cfg)
        out["idle"] = max(0, int(now_e - act)) if act else 0
        if state == "starting":
            out["cls"] = "STARTING" if out["idle"] < 120 else "STALLED"
        else:
            out["cls"] = "RUNNING" if out["idle"] <= out["stall"] else "STALLED"
        return out
    if state == "starting" and now_e - float(st.get("t_epoch") or 0) < 30:
        out["cls"] = "STARTING"  # `flow start` has just spawned the process; it has not taken the lock yet
    elif state in TERMINAL:
        out["cls"] = state.upper()
    elif state in ("starting", "running") or lpid:
        out["cls"] = "DIED"
        out["orphan"] = orphan_pid(cfg)
    return out


def mark_died(cfg, info, reason):
    """The observer records an inferred terminal state for a run whose process vanished (kill -9, OOM, power loss, failed start)."""
    st = read(cfg)
    if st.get("state") in TERMINAL:
        return st
    st.update({"state": "died", "inferred": True, "reason": reason, "ended": now(), "ended_epoch": time.time()})
    st.setdefault("run_id", lock_info(cfg)[1] or new_run_id())
    write(cfg, st)
    try:
        r = Run(cfg, st["run_id"])
        r.event("died", step=st.get("step", "-"), reason=reason)
    except Exception:
        pass
    return st


# ---------------------------------------------------------------- notifications
def notify(cfg, event, step, reason="", log=print):
    """Run autopilot.on_<event>_cmd (argv list or shell string); context only via FLOW_* env vars. Never raises."""
    cmd = cfg.get(f"autopilot.on_{'stop' if event in ('stop', 'died', 'stalled', 'crashed') else event}_cmd")
    if not cmd:
        return
    env = proc.make_env(cfg.env())
    env.update({"FLOW_EVENT": event, "FLOW_STEP": str(step), "FLOW_REASON": str(reason)[:300], "FLOW_PROJECT": str(cfg.get("project", ""))})
    try:
        code, _ = proc.run(cmd, cfg.root, 30, env, shell=isinstance(cmd, str))
        log(f"notify {event}: exit {code}")
    except Exception as e:  # a broken notifier must never change the outcome
        log(f"notify {event} failed: {e}")


def notify_once(cfg, key, event, step, reason="", log=print):
    """For observers (flow wait): the same problem is announced once, however many times the supervisor asks."""
    path = cfg.tmp / "notified.json"
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = []
    if key in seen:
        return False
    atomic_write(path, json.dumps((seen + [key])[-50:]))
    notify(cfg, event, step, reason, log)
    return True


def newest_file(cfg):
    """(name, mtime) of the most recently touched file in tmp/flow."""
    best = ("-", 0.0)
    try:
        for e in os.scandir(cfg.tmp):
            if e.is_file() and not e.name.endswith(".tmp") and e.name != "notified.json" and e.stat().st_mtime > best[1]:
                best = (e.name, e.stat().st_mtime)
    except OSError:
        pass
    return best


def summary_line(cfg):
    """One line for status/resume/watch: what the autopilot is doing right now."""
    info = classify(cfg)
    st, cls = info["state"], info["cls"]
    if cls == "NONE":
        return f"RUN: NONE at={clock()} (no autopilot has been started; `flow start` runs it unattended)"
    bits = [f"RUN: {cls}", f"step={st.get('step', '-')}", f"attempt={st.get('attempt', 0)}"]
    if cls in ("RUNNING", "STARTING", "STALLED"):
        bits += [f"phase={st.get('phase', '-')}", f"pid={info['pid']}", f"idle={info['idle']}s", f"last_activity={clock(last_activity(cfg))}"]
    elif st.get("reason"):
        bits.append("reason=" + str(st["reason"])[:100])
    bits.append(f"at={clock()}")
    if cls in ("RUNNING", "STARTING", "STALLED"):
        bits.append("-> `flow wait` blocks until it ends")
    elif cls != "DONE":
        bits.append("-> see AGENT/AUTOPILOT_STOP.md / `flow wait`")
    return " ".join(bits)
