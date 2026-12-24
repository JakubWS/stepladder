"""STEPS.md model: index lines '- [ ] S01 Title' + sections '## S01 Title' with 'Field: value' lines.

Field names are accepted in English and in the Polish v1 spelling.
"""
import re
from pathlib import Path

from .util import detect_eol, read_text, sha

ID = r"S\d+[a-z]*"
INDEX_RX = re.compile(rf"^- \[( |x)\] ({ID}) (.*)$", re.M)
HEAD_RX = re.compile(rf"^## ({ID})\b[ \t]*(.*)$")
FIELD_RX = re.compile(r"^([^\s:#][^:\n]{0,40}):[ \t]?(.*)$")
ALIASES = {
    "goal": "goal", "cel": "goal",
    "depends": "depends", "zależy": "depends", "zalezy": "depends",
    "read": "read", "czytaj": "read",
    "files": "files", "pliki": "files",
    "touch-not": "touch_not", "do not touch": "touch_not", "nie ruszaj": "touch_not",
    "tests": "tests", "testy": "tests",
    "success": "success", "kryteria sukcesu": "success",
    "command": "command", "komenda": "command",
    "guard": "guard", "strażnik": "guard", "straznik": "guard",
    "accept": "accept", "akceptacja": "accept",
    "kind": "kind", "rodzaj": "kind",
    "covers": "covers", "pokrywa": "covers",
    "spec-tests": "spec_tests", "testy wzorcowe": "spec_tests",
    "allow-test-change": "allow_test_change",
    "proof": "proof",
}
REQUIRED = ("goal", "files", "tests", "success", "command")
KINDS = ("code", "ui", "data", "refactor", "doc", "spike", "fix")
BACKTICK = re.compile(r"`([^`\n]+)`")


def backticks(text):
    return [t.strip() for t in BACKTICK.findall(text or "")]


def looks_like_path(tok):
    return bool(tok) and " " not in tok and not tok.startswith("-") and ("/" in tok or "." in tok or "*" in tok)


class Step:
    def __init__(self, sid, title, lines):
        self.id, self.title, self.lines = sid, title, lines
        self.raw = "\n".join(lines).rstrip()
        self.fields = self._parse_fields(lines[1:])

    @staticmethod
    def _parse_fields(lines):
        fields, cur = {}, None
        for ln in lines:
            m = FIELD_RX.match(ln)
            key = ALIASES.get(m.group(1).strip().lower()) if m else None
            if key:
                cur = key
                fields[cur] = m.group(2)
            elif cur:
                fields[cur] += "\n" + ln
        return {k: v.strip() for k, v in fields.items()}

    def f(self, name, default=""):
        return self.fields.get(name, default)

    def kind(self):
        return (self.f("kind") or "code").strip().lower()

    def files(self):
        return [t for t in backticks(self.f("files")) if looks_like_path(t)]

    def reads(self):
        return [t for t in backticks(self.f("read")) if looks_like_path(t)]

    def touch_not(self):
        return [t for t in backticks(self.f("touch_not")) if looks_like_path(t)]

    def depends(self):
        return re.findall(ID, self.f("depends"))

    def commands(self):
        return backticks(self.f("command"))

    def accept(self):
        return backticks(self.f("accept"))

    def guard_tokens(self):
        raw = self.f("guard")
        return backticks(raw) or [t.strip() for t in raw.split(",") if t.strip()]

    def need_tests(self):
        m = re.search(r">=\s*(\d+)", self.f("success"))
        return int(m.group(1)) if m else 1

    def test_cases(self):
        return len(re.findall(r"^\s*\d+[.)]\s+\S", self.f("tests"), re.M))

    def case_texts(self):
        """Text of each numbered test case (continuation lines are joined to their case)."""
        out = []
        for ln in self.f("tests").splitlines():
            m = re.match(r"^\s*\d+[.)]\s+(\S.*)$", ln)
            if m:
                out.append(m.group(1).strip())
            elif out and ln.strip():
                out[-1] += " " + ln.strip()
        return out

    def covers(self):
        return [d.upper() for d in re.findall(r"\bD\d+\b", self.f("covers"), re.I)]

    def spec_tests(self):
        return [t for t in backticks(self.f("spec_tests")) if looks_like_path(t)]

    def proof_id(self):
        """Scenario id of a generated fix step (Kind: fix, 'Proof: P01 r2 sig=ab12cd34'), '' for every other step."""
        m = re.match(r"\s*(P\d+)\b", self.f("proof"))
        return m.group(1) if m else ""

    def proof_sig(self):
        m = re.search(r"\bsig=(\w+)", self.f("proof"))
        return m.group(1) if m else ""

    def spec_names(self):
        return re.findall(r"spec/([\w.\-]+\.md)", self.f("read"))


class Steps:
    def __init__(self, text, path=None):
        self.text, self.path = text, path
        self.index = [(d == "x", i, t.strip()) for d, i, t in INDEX_RX.findall(text)]
        self.sections, self.order = {}, []
        cur = None
        for line in text.split("\n"):
            m = HEAD_RX.match(line)
            if m:
                cur = m.group(1)
                self.sections[cur] = Step(cur, m.group(2).strip(), [line])
                self.order.append(cur)
                continue
            if line.startswith("## ") or line.strip() == "---":
                cur = None
                continue
            if cur:
                self.sections[cur].lines.append(line)
        for sid in self.order:
            s = self.sections[sid]
            self.sections[sid] = Step(sid, s.title, s.lines)

    @classmethod
    def load(cls, path):
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"steps file not found: {p}")
        return cls(read_text(p), p)

    def next_id(self):
        return next((i for done, i, _ in self.index if not done), None)

    def done_ids(self):
        return [i for done, i, _ in self.index if done]

    def get(self, sid):
        return self.sections.get(sid)

    def ids_through(self, through=None):
        if through is None:
            return list(self.order)
        if through not in self.order:
            raise ValueError(f"unknown step {through}")
        return self.order[: self.order.index(through) + 1]

    def plan_hash(self, through=None):
        """Hash of section bodies only (ticking a checkbox does not change it); optionally only up to a step."""
        # CRLF -> LF: a Windows checkout (core.autocrlf) must give the same hash as the LF file it was planned with
        return sha("\n".join(self.sections[i].raw for i in self.ids_through(through)).replace("\r\n", "\n"))


def mark_done(path, sid):
    p = Path(path)
    data = p.read_bytes()
    text = data.decode("utf-8")
    new, n = re.subn(rf"(?m)^- \[ \] ({re.escape(sid)}) ", r"- [x] \1 ", text, count=1)
    if n != 1:
        return False
    p.write_bytes(new.encode("utf-8"))
    return True


def retarget_depends(path, old_id, new_id):
    """Point 'Depends:' lines that name old_id at new_id (used after a split)."""
    p = Path(path)
    text = p.read_bytes().decode("utf-8")
    rx = re.compile(rf"(?<![\w]){re.escape(old_id)}(?![\w])")
    out = []
    for ln in text.split("\n"):
        if re.match(r"^(Depends|Zależy|Zalezy):", ln):
            ln = rx.sub(new_id, ln)
        out.append(ln)
    p.write_bytes("\n".join(out).encode("utf-8"))


def replace_step(path, sid, new_sections_text, new_index_lines):
    """Replace step sid (index line + section) with new content. Returns the previous text."""
    p = Path(path)
    old = p.read_bytes().decode("utf-8")
    eol = detect_eol(old.encode("utf-8"))
    text = old.replace("\r\n", "\n")
    idx_rx = re.compile(rf"(?m)^- \[ \] {re.escape(sid)} .*\n?")
    text, n = idx_rx.subn("\0IDX\0", text, count=1)
    if n != 1:
        raise ValueError(f"index line for {sid} not found (or already done)")
    text = text.replace("\0IDX\0", "".join(l + "\n" for l in new_index_lines), 1)
    sec_rx = re.compile(rf"(?ms)^## {re.escape(sid)}\b.*?(?=^## |^---\s*$|\Z)")
    text, n = sec_rx.subn(lambda m: new_sections_text.strip("\n") + "\n\n", text, count=1)
    if n != 1:
        raise ValueError(f"section for {sid} not found")
    p.write_bytes(text.replace("\n", eol).encode("utf-8"))
    return old
