"""Subprocess helpers: timeout with process-tree kill, env scrubbing, pid check, file lock."""
import os
import re
import shutil
import signal
import subprocess
import sys
import time

IS_WIN = os.name == "nt"
SECRET_ENV_RX = re.compile(r"(KEY|TOKEN|SECRET|PASSW|CRED|AUTH|COOKIE|SESSION)", re.I)
MAX_OUT = 5 * 1024 * 1024


def make_env(extra=None, drop_secrets=False):
    env = dict(os.environ)
    if drop_secrets:
        for k in list(env):
            if SECRET_ENV_RX.search(k):
                del env[k]
    for k, v in (extra or {}).items():
        env[str(k)] = str(v)
    return env


def sandbox_env(env, sb):
    """The environment for running a project's tests in a COPY of it (`flow change`, `flow green-check`): a nested `flow` finds the copy as its
    project, and the copy's code is imported BEFORE anything installed elsewhere. Without it a `pip install -e` of the original project (or its
    `src/` layout) is imported from the ORIGINAL directory: the proof would be about code it did not run."""
    env["FLOW_ROOT"] = str(sb)
    parts = [str(sb)] + ([os.path.join(str(sb), "src")] if os.path.isdir(os.path.join(str(sb), "src")) else [])
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def kill_tree(p):
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=CREATE_NO_WINDOW)
        else:
            os.killpg(os.getpgid(p.pid), signal.SIGKILL)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def _die_with_parent():
    """Linux only (runs in the child before exec): SIGKILL the child when its parent dies, so a killed autopilot leaves no worker behind."""
    try:
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
    except Exception:
        pass


NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def win_flags():
    """Windows creation flags of every child: its own process group (a Ctrl-Break aimed at it spares us) and NO console window (the detached autopilot
    has no console: a console child would otherwise open a visible window, e.g. over the application a GUI scenario is clicking)."""
    return NEW_PROCESS_GROUP | CREATE_NO_WINDOW


CMD_EXE_LIMIT = 7500  # cmd.exe refuses a command line over 8191 characters (CreateProcess itself allows 32767)
CMD_EXE_HOSTILE_RX = re.compile(r'[\r\n&|<>^%"]')  # cmd.exe acts on these inside the arguments of a .cmd/.bat wrapper: an argv is NOT passed through as is


def is_cmd_wrapper(argv0):
    """True on Windows when `argv0` is (or resolves to) a .cmd/.bat file: npm installs CLIs such as `gemini` that way, so they run through cmd.exe."""
    if not IS_WIN:
        return False
    exe = shutil.which(argv0) or argv0
    return str(exe).lower().endswith((".cmd", ".bat"))


def cmd_wrapper_problem(argv):
    """Why `argv` must not be started as it is (else ''): its program is a .cmd/.bat wrapper (cmd.exe) and an argument is long or holds a character
    cmd.exe interprets (`&`, `|`, `%VAR%`, a quote, a newline ...). Code text in such an argument is cut off, expanded or even executed."""
    if not argv or not is_cmd_wrapper(argv[0]):
        return ""
    bad = [a for a in argv[1:] if len(a) > CMD_EXE_LIMIT or CMD_EXE_HOSTILE_RX.search(a)]
    return (f"{argv[0]} is a .cmd wrapper (cmd.exe) and an argument of {max(len(a) for a in bad)} characters is long or holds & | < > ^ % \" or a newline: "
            f"such a prompt must not travel on the command line; set prompt_via to \"stdin\" for this CLI") if bad else ""


def run(cmd, cwd, timeout=600, env=None, shell=False, on_start=None, die_with_parent=False, input_text=None):
    """Run cmd (list, or str with shell=True). Returns (exit_code, combined_output).

    Exit 124 = timeout (tree killed), 127 = executable not found. stdin is closed, or fed with `input_text` (a prompt for a CLI that reads
    stdin) and then closed. `on_start(popen)` is called right after the
    spawn (the autopilot records the child's pid there). Any exception while waiting (Ctrl-C, a signal turned into an
    exception) kills the child's process tree before it propagates: no orphaned workers.
    """
    kw = {}
    if IS_WIN:
        kw["creationflags"] = win_flags()
    else:
        kw["start_new_session"] = True
        if die_with_parent and sys.platform.startswith("linux"):
            kw["preexec_fn"] = _die_with_parent
    if not shell and isinstance(cmd, list) and cmd:
        exe = shutil.which(cmd[0])
        if exe:
            cmd = [exe] + cmd[1:]
    try:
        p = subprocess.Popen(cmd, cwd=str(cwd), env=env, shell=shell, stdin=subprocess.DEVNULL if input_text is None else subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)
    except OSError as e:
        return (127 if isinstance(e, FileNotFoundError) else 126), f"cannot start {cmd!r}: {e}"
    if on_start:
        try:
            on_start(p)
        except Exception:
            pass
    try:
        out, _ = p.communicate(input=None if input_text is None else input_text.encode("utf-8", errors="replace"), timeout=timeout)
        code = p.returncode
    except subprocess.TimeoutExpired:
        kill_tree(p)
        try:
            out, _ = p.communicate(timeout=15)
        except Exception:
            out = b""
        code = 124
        out += f"\nTIMEOUT after {timeout}s (process tree killed)".encode()
    except BaseException:
        kill_tree(p)
        try:
            p.wait(timeout=15)
        except Exception:
            pass
        for pipe in (p.stdout, p.stderr, p.stdin):
            try:
                pipe.close()
            except Exception:
                pass
        raise
    text = out[-MAX_OUT:].decode("utf-8", errors="replace")
    return code, text


def pid_alive(pid):
    if pid <= 0:
        return False
    if IS_WIN:
        try:
            import ctypes
            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x1000, False, pid)
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = k.GetExitCodeProcess(h, ctypes.byref(code))
            k.CloseHandle(h)
            return bool(ok) and code.value == 259
        except Exception:
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return not _zombie(pid)


def _zombie(pid):
    """A zombie (exited, not yet reaped) still answers kill(pid, 0); it must count as dead."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            return f.read().rsplit(b")", 1)[1].split()[0] == b"Z"
    except (OSError, IndexError):
        pass
    if sys.platform == "darwin":
        try:
            r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
            return r.stdout.strip().startswith("Z")
        except Exception:
            return False
    return False


_CMDLINES = {}  # Windows: pid -> (time, command line)
CMDLINE_TTL = 30


def cmdline(pid):
    """Command line of a process, or None when it cannot be determined (best effort, used to avoid killing a reused pid).
    Windows has no cheap way to ask: it starts a PowerShell (about a second of CPU, and a scan by the antivirus). `flow wait` asks every 2 seconds for
    hours, so the answer is remembered for CMDLINE_TTL seconds - while the process is still alive (a dead pid is forgotten at once)."""
    try:
        if IS_WIN:
            hit = _CMDLINES.get(int(pid))
            if hit and time.time() - hit[0] < CMDLINE_TTL and pid_alive(int(pid)):
                return hit[1]
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
                               capture_output=True, text=True, timeout=20, creationflags=CREATE_NO_WINDOW)
            text = r.stdout.strip() or None
            if text:
                _CMDLINES[int(pid)] = (time.time(), text)
            else:
                _CMDLINES.pop(int(pid), None)
            return text
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                return f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip() or None
        except OSError:
            pass
        r = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or None
    except Exception:
        return None


def is_ours(pid, marker):
    """True: the process at `pid` is the one we started (its command line contains `marker`); False: it is something else
    (pid reused); None: cannot tell."""
    if not marker:
        return None
    cl = cmdline(pid)
    if cl is None:
        return None
    return marker.lower() in cl.lower()


def kill_pid_tree(pid):
    """Kill the process `pid` and its process group / tree. Returns True when it is gone afterwards."""
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)
        else:
            try:
                os.killpg(pid, signal.SIGKILL)  # children of ours are session leaders: pgid == pid
            except (ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)
    except Exception:
        pass
    for _ in range(50):
        if not pid_alive(pid):
            return True
        time.sleep(0.1)
    return not pid_alive(pid)


def _tell(p, breakaway):
    try:
        p.breakaway = breakaway
    except AttributeError:  # not a Popen (a stand-in): there is nobody to tell
        pass


def spawn_detached(argv, cwd, env, out_path):
    """Start a process that survives the death of its parent and of the parent's terminal/session (the autopilot).

    Windows: a new process group is not enough - the child stays in the parent's JOB OBJECT, and a host that closes its job (an editor / agent
    session that is restarted) kills everything in it: a field run saw `RUN: DIED` on every session restart. So first try to break away from
    the job (CREATE_BREAKAWAY_FROM_JOB); that is refused (access denied) when the job does not allow breakaway, and then the plain flags are
    used, as before. (Not verifiable on Linux: see todo.md B4.)"""
    out = open(out_path, "ab")
    try:
        common = dict(cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, close_fds=True)
        if not IS_WIN:
            return subprocess.Popen(argv, start_new_session=True, **common)
        base = win_flags()
        try:
            p = subprocess.Popen(argv, creationflags=base | CREATE_BREAKAWAY_FROM_JOB, **common)
            _tell(p, True)
        except OSError:
            p = subprocess.Popen(argv, creationflags=base, **common)
            _tell(p, False)  # the host's job does not allow it: closing the host session kills the autopilot (`flow start` says so)
        return p
    finally:
        out.close()


class LockBusy(Exception):
    pass


class FileLock:
    """Cross-process mutex (O_EXCL file with pid). Stale locks (dead pid / too old) are stolen."""

    def __init__(self, path, wait=0, stale=7200):
        self.path, self.wait, self.stale, self.mine = str(path), wait, stale, False

    def _stale(self):
        try:
            with open(self.path) as fh:
                pid = int(fh.read().split()[0])
        except Exception:
            try:
                return time.time() - os.path.getmtime(self.path) > 5
            except OSError:
                return True
        if not pid_alive(pid):
            return True
        return time.time() - os.path.getmtime(self.path) > self.stale

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        t0 = time.time()
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, f"{os.getpid()} {int(time.time())}\n".encode())
                os.close(fd)
                self.mine = True
                return self
            except FileExistsError:
                if self._stale():
                    try:
                        os.remove(self.path)
                    except OSError:
                        pass
                    continue
                if time.time() - t0 >= self.wait:
                    raise LockBusy(f"lock busy: {self.path}")
                time.sleep(2)

    def __exit__(self, *a):
        if self.mine:
            try:
                os.remove(self.path)
            except OSError:
                pass
