"""Context injection for failure notes: what a supervisor does when it reads a compiler error and pastes the real
signature into the step - done mechanically. Finds the symbols named in an error, shows where (and whether) they are defined,
suggests close names for typos, and adds the code window around the failing line. For a type missing from scope it names the namespace/
package/module to import (the usual cause of CS0246 / "cannot find symbol" / NameError); for a misused type (wrong member, wrong
constructor arguments) it shows the type's real public surface - the "read its definition" step a supervisor would do by hand."""
import difflib
import re

from . import gitx
from .util import read_text_or

# Symbols that are TYPES missing from scope (a missing using/import is the usual cause): CS0246/CS0234, Java "symbol: class X", Kotlin, Python.
TYPE_RXS = [re.compile(x) for x in (
    r"error CS0246: The type or namespace name '(\w+)", r"error CS0234: The type or namespace name '(\w+)'",
    r"symbol:\s+class\s+(\w+)", r"Unresolved reference:? (\w+)", r"NameError: name '(\w+)' is not defined",
    r"ImportError: cannot import name '(\w+)'",
)]
# Types whose members/constructors the worker got wrong (hallucinated member, wrong argument list): show their real surface.
OWNER_RXS = [re.compile(x) for x in (
    r"error CS(?:1061|0117): '([\w.]+)' does not contain a definition for", r"error CS1729: '([\w.]+)' does not contain a constructor",
    r"error CS7036: There is no argument given that corresponds to the required parameter '\w+' of '(?:[\w.<>]+\.)?(\w+)\.\1\(",
    r"error CS7036: There is no argument given that corresponds to the required parameter '\w+' of '(?:[\w.<>]+\.)?(\w+)\(",
    r"error CS1501: No overload for method '\w+' takes \d+ arguments[\s\S]{0,80}?'(\w+)'",
    r"error CS0200: Property or indexer '(?:[\w.]+\.)?(\w+)\.\w+' cannot be assigned",
    r"error CS8852: Init-only property or indexer '(?:[\w.]+\.)?(\w+)\.\w+'",
    r"AttributeError: '(\w+)' object has no attribute", r"AttributeError: type object '(\w+)' has no attribute",
    r"TypeError: (\w+)\.__init__\(\) (?:got an unexpected|missing)",
)]
MEMBER_RX = {".cs": r"^\s*(?:public|internal|protected)\b", ".java": r"^\s*(?:public|protected)\b",
             ".kt": r"^\s*(?:public\s+|override\s+|open\s+|abstract\s+)*(?:fun|val|var|class|data class|object)\b",
             ".py": r"^\s*(?:def|class|async def)\s+\w+"}

SYMBOL_RXS = [re.compile(x) for x in (
    r"AttributeError: .*? has no attribute '(\w+)'", r"NameError: name '(\w+)' is not defined",
    r"ImportError: cannot import name '(\w+)'", r"TypeError: (\w+)\(\) (?:got an unexpected|missing)",
    r"cannot find symbol[\s\S]{0,160}?symbol:\s+(?:method|variable|class)\s+(\w+)", r"Unresolved reference:? (\w+)",
    r"error CS0103: The name '(\w+)'", r"does not contain a definition for '(\w+)'",
    r"undefined: (\w+)", r"cannot find (?:function|value|type|struct|macro) `(\w+)`", r"no (?:method|field) named `(\w+)`",
    r"ReferenceError: (\w+) is not defined", r"TypeError: [\w.]*?\.(\w+) is not a function",
)]
DEF_KW = r"(?:def|class|function|fn|func|fun|const|let|var|val|interface|struct|enum|type|trait|module|object)"


def symbols(report, limit=3):
    seen = []
    for rx in SYMBOL_RXS:
        for m in rx.finditer(report or ""):
            if m.group(1) not in seen:
                seen.append(m.group(1))
    return seen[:limit]


def owners(report, limit=2):
    seen = []
    for rx in OWNER_RXS:
        for m in rx.finditer(report or ""):
            name = m.group(1).rsplit(".", 1)[-1]
            if name not in seen:
                seen.append(name)
    return seen[:limit]


def missing_types(report, limit=3):
    seen = []
    for rx in TYPE_RXS:
        for m in rx.finditer(report or ""):
            if m.group(1) not in seen:
                seen.append(m.group(1))
    return seen[:limit]


def _scope_hint(rel, lines, upto, sym):
    """How to bring `sym`, declared in `rel`, into scope: the namespace/package/module it lives in."""
    if rel.endswith(".cs"):
        for ln in reversed(lines[:upto]):
            m = re.match(r"\s*namespace\s+([\w.]+)", ln)
            if m:
                return f"namespace `{m.group(1)}`: add `using {m.group(1)};` (or fully qualify)"
    elif rel.endswith((".java", ".kt")):
        for ln in lines[:upto]:
            m = re.match(r"\s*package\s+([\w.]+)", ln)
            if m:
                return f"package `{m.group(1)}`: `import {m.group(1)}.{sym}`"
    elif rel.endswith(".py"):
        mod = rel[:-3].replace("/", ".")
        for pre in ("src.", "lib."):
            if mod.startswith(pre):
                mod = mod[len(pre):]
        return f"module `{mod}`: `from {mod} import {sym}`"
    return ""


def type_declaration(cfg, sym):
    """(rel, line_no, lines, scope_hint) of the first declaration of the TYPE `sym` (class/record/struct/enum/interface), or None."""
    rx = re.compile(rf"\b(?:class|record|struct|enum|interface)\s+{re.escape(sym)}\b|^\s*(?:data\s+)?class\s+{re.escape(sym)}\b", re.M)
    for rel in _source_files(cfg):
        lines = read_text_or(cfg.root / rel).splitlines()
        for i, ln in enumerate(lines):
            if rx.search(ln) and not ln.lstrip().startswith(("//", "#", "*")):
                return rel, i, lines, _scope_hint(rel, lines, i, sym)
    return None


def type_surface(cfg, sym, cap=18):
    """The declaration line plus the member-looking lines that follow: what the worker should have read instead of guessing."""
    found = type_declaration(cfg, sym)
    if not found:
        return ""
    rel, i, lines, _ = found
    ext = "." + rel.rsplit(".", 1)[-1]
    member = re.compile(MEMBER_RX.get(ext, r"^\s*(?:public|def|fun)\b"))
    indent = len(lines[i]) - len(lines[i].lstrip())
    out = [lines[i].strip()[:150]]
    for ln in lines[i + 1:i + 260]:
        stripped = ln.strip()
        if stripped and len(ln) - len(ln.lstrip()) <= indent and re.match(r"(?:public |internal |sealed |abstract |static |partial |data )*(?:class|record|struct|enum|interface)\b", stripped):
            break
        if member.match(ln):
            out.append(stripped[:150])
            if len(out) > cap:
                break
    return f"`{sym}` ({rel}:{i + 1}) declares:\n" + "\n".join("    " + l for l in out)


def _source_files(cfg):
    exts = tuple(cfg.src_ext() or [])
    # tracked files AND the new, not yet tracked ones (the worker's own files of the running attempt): the declaration of a type it just wrote
    for rel in gitx.git(cfg.root, "ls-files", "--cached", "--others", "--exclude-standard").stdout.splitlines():
        if not exts or rel.endswith(exts):
            yield rel


def find_definitions(cfg, sym, limit=2):
    """['path:line + 3-line window'] where `sym` is defined in tracked source files."""
    rx = re.compile(rf"\b{DEF_KW}\s+(?:[\w<>\[\],.*&]+\s+)*{re.escape(sym)}\b|^\s*{re.escape(sym)}\s*[:=(]", re.M)
    out = []
    for rel in _source_files(cfg):
        lines = read_text_or(cfg.root / rel).splitlines()
        for i, ln in enumerate(lines):
            if rx.search(ln):
                lo, hi = max(0, i - 0), min(len(lines), i + 4)
                out.append(f"{rel}:{i + 1}\n" + "\n".join("    " + l[:120] for l in lines[lo:hi]))
                break
        if len(out) >= limit:
            break
    return out


def defined_names(cfg, cap=3000):
    names = {}
    rx = re.compile(rf"\b{DEF_KW}\s+(\w+)")
    for rel in _source_files(cfg):
        for i, ln in enumerate(read_text_or(cfg.root / rel).splitlines(), 1):
            m = rx.search(ln)
            if m:
                names.setdefault(m.group(1), f"{rel}:{i}")
        if len(names) >= cap:
            break
    return names


def profile_hints(cfg, report, limit=3):
    """One-line remedies the stack profile attaches to known error signatures (profile key `output_hints`: [{"rx": ..., "hint": ...}]):
    the typical mistakes of the stack that a note or a rule alone did not prevent (a field run saw the same relative-path test failure three times)."""
    prof = getattr(cfg, "prof", None)
    out = []
    for h in (prof("output_hints", []) if prof else []) or []:
        try:
            if re.search(h["rx"], report or "", re.M) and h["hint"] not in out:
                out.append(h["hint"])
        except (re.error, KeyError, TypeError):
            continue
    return out[:limit]


def inject(cfg, step, report, max_chars=1800):
    """Extra text for a failure note (may be empty). Facts only: where a symbol is defined, in which namespace/package/module (the missing
    using/import), the real members and constructors of a type the worker misused, close names for typos, the code at the failing lines."""
    parts = list(profile_hints(cfg, report))
    for sym in missing_types(report):
        found = type_declaration(cfg, sym)
        if found and found[3]:
            parts.append(f"`{sym}` is declared in {found[0]}:{found[1] + 1}, {found[3]}")
    surfaces = []
    for sym in owners(report):
        surface = type_surface(cfg, sym)
        if surface:
            surfaces.append(surface)
            parts.append(surface)
    for sym in symbols(report):
        if any(p.startswith(f"`{sym}` is declared") or p.startswith(f"`{sym}` (") for p in parts):
            continue
        defs = find_definitions(cfg, sym)
        if defs:
            parts.append(f"`{sym}` is defined at:\n" + "\n".join(defs))
        else:
            close = difflib.get_close_matches(sym, list(defined_names(cfg)), n=2, cutoff=0.7)
            names = defined_names(cfg) if close else {}
            where = "is not among the members listed above and not defined anywhere else in the project" if surfaces \
                else "is not defined anywhere in the project"
            parts.append(f"`{sym}` {where}." + (" Similar names: " + ", ".join(f"{c} ({names[c]})" for c in close) if close else ""))
    from .brief import code_windows
    wins = code_windows(cfg, report, limit=2)
    if wins:
        parts.append("Code at the reported lines:\n" + "\n".join(wins))
    text = "\n".join(parts)
    return text if len(text) <= max_chars else text[:max_chars] + "\n...[cut]"
