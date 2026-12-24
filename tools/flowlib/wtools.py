"""Worker tools + path/command policy. Everything the worker can touch goes through here."""
import os
import re
from pathlib import Path

from . import proc, sandbox
from .check import run_check
from .lint import DIRECT_TOOLS
from .sizes import SKIP, run_sizes
from .util import any_match, clip, detect_eol, file_style, norm_rel, write_bytes_text

PLACEHOLDERS = ("[old output removed]", "[long text removed]", "[cut]")
DENY_READ = [".env", ".env.*", "*.pem", "*.key", "*.pfx", "id_rsa*", "*.kdbx", ".git/"]
BLOCK = [
    r"\bgit\s+(push|commit|reset|checkout|switch|show|restore|clean|rebase|merge|stash|pull|fetch|remote|config|tag|am|apply|rm|mv|add)\b",
    r"\brm\s+-[a-z]*[rf]", r"\brmdir\s+/s", r"\brd\s+/s", r"\bdel\s+/[sfq]", r"format-volume", r"\bmkfs", r"\bdd\s+if=",
    r"\bshutdown\b", r"\breboot\b", r"Stop-Computer", r"Restart-Computer",
    r"Invoke-WebRequest", r"\biwr\b", r"\bcurl\b", r"\bwget\b", r"Invoke-RestMethod", r"\birm\b",
    r"\bssh\b", r"\bscp\b", r"\bsftp\b", r"\bftp\b", r"\bnc\b", r"\bnetcat\b",
    r"reg(\.exe)?\s+(add|delete)", r"schtasks", r"Register-ScheduledTask", r"net\s+(use|user)", r"cmdkey",
    r"\bsudo\b", r"\bchmod\s+-R", r"\bchown\b", r"\bsystemctl\b", r"\bcrontab\b",
    r"\bpip3?\s+(install|uninstall)", r"\bnpm\s+(install|i|add|ci|uninstall)\b", r"\byarn\s+add", r"\bpnpm\s+(add|install)",
    r"\bgo\s+(get|install)\b", r"\bcargo\s+(add|install)\b", r"\bdotnet\s+(add|new|remove|nuget|tool)\b",
    r"\bnuget\b", r"\bapt(-get)?\b", r"\bbrew\b", r"\bwinget\b", r"\bchoco\b", r"\bgem\s+install",
    r"\bflow(\.py)?\s+(autopilot|commit|release|plan|split|approve|plan-accept)", r"autopilot", r"release\.py",
]


# Commands that remove or move files. They are allowed only on the step's own files and under tmp/: a worker once spent ten turns deleting a
# supervisor's document (del, then `git rm`) so that `git status` looked clean.
FILE_OPS = re.compile(r"^\s*(?:rm|del|erase|rmdir|rd|remove-item|ri|mv|move|ren|rename|move-item|mi)\b", re.I)
_TOKEN = re.compile(r""""[^"]*"|'[^']*'|\S+""")


class Policy:
    """Path and command policy for one worker session."""

    def __init__(self, cfg, step, allow=()):
        self.cfg, self.step = cfg, step
        self.allow = [norm_rel(a).strip("/") if not a.endswith("/") else norm_rel(a) for a in allow if a.strip()]
        self.written = set()
        self.reads = 0
        self.checks = 0
        self.shown = {}  # looked-up text -> the check number it was last shown at

    def safe(self, p):
        root = self.cfg.root
        q = Path(p.replace("\\", "/"))
        q = (q if q.is_absolute() else root / q).resolve()
        if q != root and root not in q.parents:
            raise ValueError("path outside the project")
        return q

    def rel(self, q):
        return norm_rel(q.relative_to(self.cfg.root))

    def check_read(self, q):
        rel = self.rel(q)
        if any_match(rel, DENY_READ):
            raise ValueError("reading secrets/VCS internals is not allowed")

    def step_files(self):
        return self.step.files() if self.step else []

    def check_write(self, q):
        cfg = self.cfg
        rel = self.rel(q)
        if any_match(rel, cfg.hard_protected()):
            raise ValueError("AGENT/, .git/ and tmp/flow/ are read-only for the worker")
        if self.step and rel in [norm_rel(r) for r in self.step.spec_tests()]:
            raise ValueError("spec test of this step: read-only (make the code pass it; do not edit it)")
        if any_match(rel, self.allow) or any_match(rel, self.step_files()):
            self._count(rel)
            return
        if rel.startswith("tmp/"):
            return
        if any_match(rel, cfg.protected()):
            raise ValueError("protected file (owned by the supervisor); it is not in this step's Files list")
        files = self.step_files()
        if cfg.data.get("strict_files", True) and files:
            raise ValueError("not in this step's Files list. Writable here: " + ", ".join(files))
        if not any_match(rel, cfg.writable()):
            raise ValueError("writes allowed only under " + ", ".join(cfg.writable()))
        self._count(rel)

    def _count(self, rel):
        limit = self.cfg.data["limits"]["max_files_per_step"]
        if rel not in self.written and len(self.written) >= limit:
            raise ValueError(f"step file limit reached ({limit} files)")
        self.written.add(rel)

    def check_command(self, cmd):
        low = cmd.strip()
        if DIRECT_TOOLS.match(low):
            return "BLOCKED: do not call test/build tools directly. Use the check tool (filter = the step's test file or class)."
        for rx in BLOCK + list(self.cfg.get("worker.block", [])):
            if re.search(rx, cmd, re.I):
                return f"BLOCKED by safety policy: {rx}"
        if re.search(r"Remove-Item[^\n]*-Recurse", cmd, re.I) and not re.search(r"Remove-Item\s+[^\n]*\btmp[\\/]", cmd, re.I):
            return "BLOCKED: Remove-Item -Recurse is allowed only under tmp/"
        return self.file_op_violation(cmd)

    def file_op_violation(self, cmd):
        """BLOCKED text when a delete/move command touches a path that is neither in the step's Files list nor under tmp/."""
        for seg in re.split(r"[;&|\n]+", cmd):
            if not FILE_OPS.match(seg):
                continue
            toks = [t.strip("\"'") for t in _TOKEN.findall(seg)][1:]
            for t in toks:
                if not t or t.startswith("-") or re.fullmatch(r"/[a-zA-Z]", t):
                    continue
                try:
                    rel = self.rel(self.safe(t))
                except ValueError:
                    return f"BLOCKED: {t} is outside the project"
                if rel.startswith("tmp/") or any_match(rel, self.allow) or any_match(rel, self.step_files()):
                    continue
                return (f"BLOCKED: removing or moving {rel} is not part of this step (allowed: the step's Files list and tmp/). Files that are "
                        "not yours, and a dirty `git status`, are the supervisor's concern: finish as soon as check and sizes pass.")
        return None


def _has_placeholder(text):
    return any(p in text for p in PLACEHOLDERS)


def t_read_file(pol, a):
    q = pol.safe(a["path"])
    pol.check_read(q)
    lines = q.read_text(encoding="utf-8-sig", errors="replace").split("\n")
    s = max(1, int(a.get("start_line") or 1))
    e = min(int(a.get("end_line") or 0) or s + 199, s + 249, len(lines))
    body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))
    return clip(body, 3000, 3500) + f"\n[lines {s}-{e} of {len(lines)}]"


def _iter_text_files(root):
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP and d != ".git"]
        for fn in fns:
            p = Path(dp) / fn
            try:
                if p.stat().st_size < 500_000:
                    yield p
            except OSError:
                continue


def t_search_text(pol, a):
    q = pol.safe(a.get("path") or ".")
    rx = re.compile(a["pattern"], re.I)
    ctx = min(int(a.get("context") or 0), 15)
    out, n = [], 0
    files = [q] if q.is_file() else list(_iter_text_files(q))
    for f in files:
        rel = pol.rel(f)
        if any_match(rel, DENY_READ):
            continue
        lines = f.read_text(encoding="utf-8-sig", errors="replace").split("\n")
        for i, ln in enumerate(lines):
            if rx.search(ln):
                n += 1
                if n > 25:
                    break
                lo, hi = max(0, i - ctx), min(len(lines), i + ctx + 1)
                out.append("\n".join(f"{rel}:{j + 1}: {lines[j]}" for j in range(lo, hi)))
                if ctx:
                    out.append("--")
        if n > 25:
            break
    return clip("\n".join(out) or "no matches", 3000, 3000)


def t_write_file(pol, a):
    q = pol.safe(a["path"])
    pol.check_write(q)
    content = a["content"]
    if _has_placeholder(content):
        return "ERROR: content contains a history placeholder ('[... removed]'). Re-read the file and write the real text."
    cfg = pol.cfg
    old = q.read_bytes() if q.exists() else None
    if old is not None:
        n_old = old.count(b"\n") + 1
        n_new = content.count("\n") + 1
        if n_old > cfg.data["limits"]["big_file_lines"]:
            return f"ERROR: {pol.rel(q)} has {n_old} lines; use replace_in_file, not write_file."
        if n_old > 60 and n_new < n_old * 0.4:
            return f"ERROR: write_file would cut {pol.rel(q)} from {n_old} to {n_new} lines (looks like truncation). Use replace_in_file."
    eol, bom = file_style(cfg.data["eol_rules"], pol.rel(q), old)
    write_bytes_text(q, content, eol, bom)
    return f"written to {pol.rel(q)}: {content.count(chr(10)) + 1} lines"


def t_replace_in_file(pol, a):
    q = pol.safe(a["path"])
    pol.check_write(q)
    if not q.exists():
        return "ERROR: file does not exist (use write_file to create it)"
    if not a.get("old"):
        return "ERROR: 'old' must not be empty"
    if _has_placeholder(a.get("new", "")):
        return "ERROR: 'new' contains a history placeholder. Re-read the file and use the real text."
    raw = q.read_bytes()
    eol = detect_eol(raw)
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
    old = a["old"].replace("\r\n", "\n")
    n = text.count(old)
    if n != 1:
        return f"ERROR: old text found {n} times, must be exactly 1 (include more surrounding lines)"
    write_bytes_text(q, text.replace(old, a.get("new", "").replace("\r\n", "\n"), 1), eol, bom)
    return "replaced"


def t_list_dir(pol, a):
    q = pol.safe(a.get("path") or ".")
    items = []
    for c in sorted(q.iterdir()):
        if c.name in SKIP or c.name == ".git":
            continue
        items.append(c.name + ("/" if c.is_dir() else ""))
    return "\n".join(items[:120]) or "(empty)"


def shell_invocation(cfg, cmd):
    sh = cfg.get("worker.shell", "default")
    if sh == "powershell":
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd], False
    if sh == "pwsh":
        return ["pwsh", "-NoProfile", "-NonInteractive", "-Command", cmd], False
    if sh == "bash":
        return ["bash", "-c", cmd], False
    return cmd, True


def t_run_command(pol, a):
    cmd = a["command"].strip()
    why = pol.check_command(cmd)
    if why:
        return why
    if sandbox.mode(pol.cfg) != "none":
        if not sandbox.available(pol.cfg):
            return f"ERROR: worker.sandbox='{sandbox.mode(pol.cfg)}' is configured but not installed; ask the supervisor"
        try:
            argv, use_shell = sandbox.argv(pol.cfg, cmd), False
        except ValueError as e:
            return f"ERROR: {e}"
    else:
        argv, use_shell = shell_invocation(pol.cfg, cmd)
    env = proc.make_env(pol.cfg.env(), drop_secrets=True)
    code, out = proc.run(argv, pol.cfg.root, 1500, env, shell=use_shell)
    return f"exit={code}\n" + clip(out)


def lookup(pol, report):
    """The supervisor's "read the definition" step, done in the turn where the error appears: the declaration / namespace / members of what the
    compiler or the tests complained about, plus the stack's known remedies (context.inject). The same text is not repeated for the next two
    checks (the model has just seen it); worker.inject_context: false turns it off."""
    if not pol.cfg.get("worker.inject_context", True):
        return ""
    try:
        from . import context
        text = context.inject(pol.cfg, pol.step, report, max_chars=int(pol.cfg.get("worker.inject_chars", 1100)))
    except Exception:  # an optional helper must never break the tool
        return ""
    if not text or pol.checks - pol.shown.get(text, -99) < 3:
        return ""
    pol.shown[text] = pol.checks
    return "\nCONTEXT (looked up by the runner, read it before the next edit):\n" + text


def t_check(pol, a):
    r = run_check(pol.cfg, (a.get("filter") or "").strip(), drop_secrets=True)
    pol.checks += 1
    text = clip(r.text(), 900, 2400)
    return text if r.passed else text + lookup(pol, r.text())


def t_sizes(pol, a):
    buf = []
    run_sizes(pol.cfg, say=buf.append)
    return clip("\n".join(buf), 800, 1600)


TOOLS = {"read_file": t_read_file, "search_text": t_search_text, "write_file": t_write_file,
         "replace_in_file": t_replace_in_file, "list_dir": t_list_dir, "run_command": t_run_command,
         "check": t_check, "sizes": t_sizes}
WRITE_TOOLS = ("write_file", "replace_in_file")
READ_TOOLS = ("read_file", "search_text", "list_dir")


def _schema(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc,
                                              "parameters": {"type": "object", "properties": props, "required": req}}}


S, I = {"type": "string"}, {"type": "integer"}


def tool_schemas(cfg):
    return [
        _schema("read_file", "Read a text file with line numbers (max 250 lines per call).", {"path": S, "start_line": I, "end_line": I}, ["path"]),
        _schema("search_text", "Regex search in a file or (recursively) in a directory; returns path:line: text.", {"path": S, "pattern": S, "context": I}, ["pattern"]),
        _schema("write_file", "Create or overwrite a file with the full content (new/small files only).", {"path": S, "content": S}, ["path", "content"]),
        _schema("replace_in_file", "Replace exactly one occurrence of old text with new text.", {"path": S, "old": S, "new": S}, ["path", "old", "new"]),
        _schema("list_dir", "List a directory.", {"path": S}, []),
        _schema("run_command", f"Run a command ({cfg.shell_name()}) in the project root. No network, no installs, no git.", {"command": S}, ["command"]),
        _schema("check", "Run the project's build+tests. 'filter' = the step's test file/class/name. Returns RESULT: PASS|FAIL and the first errors.", {"filter": S}, []),
        _schema("sizes", "Check file/function length limits and forbidden patterns.", {}, []),
        _schema("finish", "Call when the step is implemented and check passed; the runner then verifies independently.", {"summary": S}, ["summary"]),
        _schema("blocked", "Call when you cannot proceed after 3 attempts at the same error.", {"reason": S}, ["reason"]),
    ]
