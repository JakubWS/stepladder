"""sizes: file/function length limits and forbidden patterns. Output: 'SIZES: OK' or 'SIZES: FAIL n'."""
import ast
import os
import re

from .util import norm_rel, read_text_or

SKIP = {".git", "node_modules", ".venv", "venv", "build", "bin", "obj", "target", ".gradle", "dist",
        "__pycache__", "AGENT", "tmp", "TestResults", ".idea", ".vs", ".mypy_cache", ".pytest_cache"}


def _legacy_rules(cfg):
    out = []
    for ln in read_text_or(cfg.agent / "forbidden.txt").splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#") and "|" in ln:
            p, t = ln.split("|", 1)
            out.append({"path": p, "text": t, "msg": "forbidden.txt"})
    return out


def iter_sources(cfg):
    exts = tuple(cfg.src_ext())
    skip = SKIP | set(cfg.data.get("skip_dirs", []))
    for dp, dns, fns in os.walk(cfg.root):
        dns[:] = [d for d in dns if d not in skip]
        for fn in fns:
            if exts and fn.endswith(exts):
                full = os.path.join(dp, fn)
                yield full, norm_rel(os.path.relpath(full, cfg.root))


def py_long_functions(text, limit):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    out = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and getattr(n, "end_lineno", None):
            ln = n.end_lineno - n.lineno + 1
            if ln > limit:
                out.append((n.name, n.lineno, ln))
    return out


def run_sizes(cfg, say=print):
    L = cfg.data["limits"]
    rules = list(cfg.data.get("forbidden", [])) + list(cfg.prof("forbidden_defaults", [])) + _legacy_rules(cfg)
    bad = 0
    for full, rel in iter_sources(cfg):
        text = read_text_or(full)
        ext = os.path.splitext(rel)[1]
        limit = L["by_ext"].get(ext, L["max_file_lines"])
        n = len(text.splitlines())
        if n > limit:
            say(f"TOO LONG: {rel} {n} lines (max {limit}) - split it")
            bad += 1
        if ext == ".py" and L.get("max_func_lines"):
            for name, ln, size in py_long_functions(text, L["max_func_lines"]):
                say(f"TOO LONG: {rel}:{ln} function {name} is {size} lines (max {L['max_func_lines']})")
                bad += 1
        for r in rules:
            try:
                if re.search(r["path"], rel) and re.search(r["text"], text, re.M):
                    say(f"FORBIDDEN in {rel}: {r.get('msg') or r['text']}")
                    bad += 1
            except re.error as e:
                say(f"SIZES: bad forbidden regex {r!r}: {e}")
                bad += 1
    say("SIZES: OK" if bad == 0 else f"SIZES: FAIL {bad}")
    return 0 if bad == 0 else 1


def sizes_main(cfg, args):
    return run_sizes(cfg)
