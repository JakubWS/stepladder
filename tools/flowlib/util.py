"""Small shared helpers: time, clipping, glob matching, text IO with EOL/BOM rules."""
import datetime
import hashlib
import os
import re
from pathlib import Path

# Windows: a console program started by a process WITHOUT a console (the detached autopilot) opens a visible window of its own, on top of whatever the
# user (or a GUI scenario of `flow proof`) is doing. CREATE_NO_WINDOW prevents it. Splat it into the subprocess calls: `**NO_WINDOW`.
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}

# How a plan calls the flow: `flow check ...`, `python AGENT/tools/flow.py check ...`, `py -3 AGENT\\tools\\flow.py check ...` (the Windows launcher is often
# the only working interpreter), a quoted interpreter or script path (`"C:\\Program Files\\Python311\\python.exe"`, a project under `C:\\Users\\First Last`).
# Group 1 = what follows the call.
PY_INTERPRETER = r"""(?:python\S*|py|"[^"]+"|'[^']+')(?:\s+-\d+(?:\.\d+)?)?"""
FLOW_RX = re.compile(rf"""^(?:{PY_INTERPRETER}\s+)?(?:\S*[\\/]|"[^"]*[\\/]|'[^']*[\\/])?flow(?:\.py)?["']?\s+(.*)$""")


def now(fmt="%Y-%m-%d %H:%M:%S"):
    return datetime.datetime.now().strftime(fmt)


def clip(text, head=1500, tail=2800):
    if len(text) <= head + tail:
        return text
    if tail <= 0:  # text[-0:] is the WHOLE text: a head-only clip must not grow the text it was meant to shorten
        return text[:head] + "\n...[cut]..."
    return text[:head] + "\n...[cut]...\n" + text[-tail:]


def est_tokens(text):
    return len(text) // 3


def sha(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def read_text(path):
    """Read UTF-8 text, dropping a BOM. Never raises on bad bytes."""
    data = Path(path).read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.decode("utf-8", errors="replace")


def read_text_or(path, default=""):
    try:
        return read_text(path)
    except OSError:
        return default


def detect_eol(data):
    return "\r\n" if b"\r\n" in data else "\n"


def write_bytes_text(path, text, eol="\n", bom=False):
    """Write text with the given EOL ('\\n' or '\\r\\n') and optional UTF-8 BOM."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    if eol == "\r\n":
        norm = norm.replace("\n", "\r\n")
    raw = norm.encode("utf-8")
    if bom:
        raw = b"\xef\xbb\xbf" + raw
    p.write_bytes(raw)


def append_line(path, line):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    existing = p.read_bytes() if p.exists() else b""
    eol = detect_eol(existing)
    pre = "" if (not existing or existing.endswith(b"\n")) else eol
    with open(p, "ab") as f:
        f.write((pre + line + eol).encode("utf-8"))


def _glob_rx(pat):
    out, i = "", 0
    while i < len(pat):
        c = pat[i]
        if c == "*":
            if pat[i:i + 2] == "**":
                i += 2
                if pat[i:i + 1] == "/":
                    i += 1
                    out += "(?:.*/)?"
                else:
                    out += ".*"
                continue
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        else:
            out += re.escape(c)
        i += 1
    return re.compile("^" + out + "$")


def norm_rel(rel):
    rel = str(rel).replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    return rel


def glob_match(rel, pat):
    """Match a posix relative path against a pattern.

    'dir/' = prefix; no slash = basename at any depth; otherwise full-path glob
    where '*' stays inside one segment and '**' crosses segments.
    """
    rel, pat = norm_rel(rel), norm_rel(pat)
    if pat.endswith("/"):
        return rel.startswith(pat)
    if "/" not in pat:
        return bool(_glob_rx(pat).match(rel.rsplit("/", 1)[-1]))
    return bool(_glob_rx(pat).match(rel))


def any_match(rel, patterns):
    return any(glob_match(rel, p) for p in patterns)


def file_style(rules, rel, existing=None):
    """Return (eol, bom) for writing rel. Existing files keep their EOL/BOM."""
    if existing is not None:
        return detect_eol(existing), existing.startswith(b"\xef\xbb\xbf")
    for pat, style in rules.items():
        if glob_match(rel, pat):
            return ("\r\n" if "crlf" in style else "\n"), ("bom" in style)
    return "\n", False


_GENERIC_LINE = re.compile(r"^(RUNNER\b|RESULT:|=== |\$ |verification failed repeatedly|same check failure repeated|RUNNER VERIFICATION FAILED|"
                           r"changed files:|repeated the same|worker returned|attempt time limit)", re.I)


def first_error_fingerprint(text, specific=False):
    """Stable short id of the first error-looking line (digits stripped).

    specific=True (what the circuit breaker needs: "the same cause in different steps") skips the runner's own boilerplate lines
    ("verification failed repeatedly:", "RUNNER: STUCK ...") that every stuck step starts with, and returns "" when no concrete error line
    is left - a fingerprint of boilerplate would make unrelated failures look like one systematic cause."""
    for ln in text.splitlines():
        if specific and _GENERIC_LINE.match(ln.strip()):
            continue
        if re.search(r"error|FAIL|assert|Exception|Traceback|panic", ln, re.I):
            return sha(re.sub(r"\d+", "N", ln.strip())[:200])
    return "" if specific else sha(text[-200:])
