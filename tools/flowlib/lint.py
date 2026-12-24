"""Plan lint: mechanical checks of STEPS.md against the step template and the size limits.

Every rule here replaces a judgement the supervisor would otherwise have to make by eye.
"""
import re

from . import gitx, specs
from .steps import KINDS, REQUIRED, Steps
from .util import FLOW_RX, PY_INTERPRETER, any_match, est_tokens, glob_match, read_text_or

DIRECT_TOOLS = re.compile(rf"^(?:pytest|{PY_INTERPRETER}\s+-m\s+(?:pytest|unittest)|gradle\S*|\./gradlew|mvn\S*|dotnet\s+(?:test|build)|"
                          r"go\s+test|cargo\s+test|npm\s+(?:test|run)|ctest|make)\b")


EXPECT_RX = re.compile(r"(==|!=|<=|>=|->|=>|\u2192|\braises?\b|\bthrows?\b|\breturns?\b|\bequals?\b|\byields?\b|\bis\b|"
                       r"\bshould be\b|\bgives?\b|\bresults? in\b|\bzwraca\b|\bwynosi\b|\brzuca\b|\bdaje\b|\bjest\b|"
                       r"\b(?:contains?|matches)\s+['\"`])", re.I)  # "contains 'x'" / "matches '^\d+'" state a value; "contains a loop" does not
RAISES_RX = re.compile(r"\b(?:raises?|throws?|rzuca|error|exception|panics?)\b", re.I)
LITERAL_RX = re.compile(r"\d|[\"'`\[\]{}]|\b(?:None|null|nil|true|false|empty|pust\w*)\b", re.I)
VAGUE_RX = re.compile(r"\b(?:correctly|properly|appropriate(?:ly)?|as expected|works?|handles?|reasonable|etc|and so on|similar|"
                      r"poprawnie|prawid\u0142owo|odpowiednio|itp|dzia\u0142a)\b\.?", re.I)
PLACEHOLDER_RX = re.compile(r"<<|\bTBD\b|\bTODO\b|\?\?\?")
FILTER_RX = re.compile(r"--filter[ =]\s*(?:\"([^\"]+)\"|'([^']+)'|(\S+))")


def is_test_path(cfg, rel):
    globs = cfg.prof("test_globs", [])
    excl = cfg.prof("test_exclude_globs", [])
    return any_match(rel, globs) and not any_match(rel, excl)


def _lines(path):
    return len(read_text_or(path).splitlines())


def lint(cfg, steps):
    """Return (errors, warnings); each item is 'Sxx: message'."""
    L = cfg.data["limits"]
    errs, warns = [], []
    protected = cfg.protected()
    hard = cfg.hard_protected()
    writable = cfg.writable()
    created = set()

    idx_ids = [i for _, i, _ in steps.index]
    for dup in {i for i in idx_ids if idx_ids.count(i) > 1}:
        errs.append(f"{dup}: duplicate id in index")
    for i in idx_ids:
        if i not in steps.sections:
            errs.append(f"{i}: listed in the index but has no '## {i}' section")
    for i in steps.order:
        if i not in idx_ids:
            errs.append(f"{i}: has a section but no '- [ ] {i} ...' index line")
    if not steps.order:
        errs.append("plan: no steps")

    pos = {i: n for n, i in enumerate(steps.order)}
    for sid in steps.order:
        s = steps.sections[sid]
        kind = s.kind()
        if kind not in KINDS:
            errs.append(f"{sid}: Kind '{kind}' invalid (use one of {', '.join(KINDS)})")
        for req in REQUIRED:
            if not s.f(req):
                if req == "tests" and kind in ("doc", "spike"):
                    continue
                errs.append(f"{sid}: missing field '{req}:'")
        goal = s.f("goal")
        if len(goal) > 260 or len(re.findall(r"[.!?](?:\s|$)", goal)) > 1:
            warns.append(f"{sid}: Goal should be ONE short sentence")
        if len(s.raw) > L["max_step_chars"]:
            errs.append(f"{sid}: step text {len(s.raw)} chars > {L['max_step_chars']} (split the step)")

        files = s.files()
        if not files and s.f("files"):
            errs.append(f"{sid}: Files has no `backticked/path` entries")
        if len(files) > L["max_files_per_step"]:
            errs.append(f"{sid}: {len(files)} files > max {L['max_files_per_step']} (split the step)")
        has_test_file = False
        for rel in files:
            if rel.startswith("/") or ".." in rel.split("/") or re.match(r"^[A-Za-z]:", rel):
                errs.append(f"{sid}: path must be relative inside the project: {rel}")
                continue
            if any_match(rel, hard):
                errs.append(f"{sid}: {rel} is hard-protected (AGENT/, .git/) and cannot be a step file")
            elif any_match(rel, protected):
                warns.append(f"{sid}: {rel} is protected - listing it explicitly grants the worker write access")
            elif not any_match(rel, writable) and "*" not in rel:
                errs.append(f"{sid}: {rel} is outside the writable roots {writable}")
            if is_test_path(cfg, rel):
                has_test_file = True
            abs_p = cfg.root / rel
            if abs_p.exists() and "*" not in rel:
                # Size limits are about SOURCE THAT ALREADY EXISTS. A file that is on disk but unknown to git is the output of an
                # interrupted attempt (the step creates it); judging it here flipped the project back to PLANNING and blocked the restart
                # (the `sizes` gate still limits the final content of every file the step produces).
                if gitx.is_tracked(cfg.root, rel) or not gitx.has_head(cfg.root):
                    n = _lines(abs_p)
                    if n > L["max_file_lines"] and kind not in ("refactor", "fix"):
                        errs.append(f"{sid}: {rel} has {n} lines > {L['max_file_lines']}; add a refactor/split step first")
                    if n > L["big_file_lines"] and "replace_in_file" not in s.raw:
                        errs.append(f"{sid}: {rel} has {n} lines; the step must instruct replace_in_file (no write_file)")
            elif "*" not in rel and rel not in created and "(new" not in s.f("files").lower() and "(nowy" not in s.f("files").lower():
                warns.append(f"{sid}: {rel} does not exist yet - mark it '(new)' in Files")
        created.update(files)
        read_tokens = sum(est_tokens(read_text_or(cfg.root / r)) for r in sorted(set(files) | set(s.reads())) if (cfg.root / r).is_file())
        if read_tokens > int(L.get("max_step_read_tokens", 9000)):
            warns.append(f"{sid}: the existing files it edits/reads are ~{read_tokens} tokens (> {L.get('max_step_read_tokens', 9000)}): the worker "
                         "keeps ~23000 tokens of history, so split the step, or shrink the Read list (the context cost, not the line count, is what hurts)")
        if step_spec := s.spec_tests():
            errs.extend(specs.lint_step(cfg, s, files, is_test_path))
            has_test_file = True
        if kind not in ("doc", "spike") and files and not has_test_file:
            errs.append(f"{sid}: no test file among Files (kind={kind}); a step without tests is not done")

        n_cases = s.test_cases()
        if kind not in ("doc", "spike"):
            if n_cases == 0:
                errs.append(f"{sid}: Tests must be a numbered list '1. ...' with concrete expected values")
            elif n_cases < L["min_tests_per_step"] and kind != "fix":
                warns.append(f"{sid}: only {n_cases} numbered test cases (recommended >= {L['min_tests_per_step']})")
            elif n_cases > L["max_tests_per_step"]:
                errs.append(f"{sid}: {n_cases} test cases > {L['max_tests_per_step']} (split the step)")
            if n_cases and s.need_tests() > n_cases + 2:
                warns.append(f"{sid}: Success demands >= {s.need_tests()} tests but only {n_cases} cases are listed")
            if not re.search(r"\d|['\"`]", s.f("tests")):
                warns.append(f"{sid}: Tests contain no concrete values (numbers/strings)")
            strict = L.get("strict_cases", True)
            bucket = errs if strict else warns
            seen_cases = set()
            for n, c in enumerate(s.case_texts(), 1):
                if not EXPECT_RX.search(c):
                    bucket.append(f"{sid}: test case {n} states no expected result (use ==, ->, returns, raises ...): {c[:70]}")
                elif not LITERAL_RX.search(c) and not RAISES_RX.search(c):
                    bucket.append(f"{sid}: test case {n} has no concrete value (number, string, literal): {c[:70]}")
                if VAGUE_RX.search(c):
                    warns.append(f"{sid}: test case {n} uses vague wording ('{VAGUE_RX.search(c).group(0).strip()}'): state the exact value")
                key = re.sub(r"\s+", " ", c.lower())
                if key in seen_cases:
                    warns.append(f"{sid}: test case {n} duplicates an earlier case")
                seen_cases.add(key)
        if PLACEHOLDER_RX.search(s.raw):
            errs.append(f"{sid}: step contains an unfilled placeholder (<<...>>, TBD, TODO, ???)")

        cmds = s.commands()
        if not cmds:
            errs.append(f"{sid}: Command must contain at least one `backticked command`")
        for c in cmds:
            fm = FILTER_RX.search(c)
            flt = next((g for g in (fm.groups() if fm else ()) if g), "")
            if flt and ("/" in flt or "\\" in flt or re.search(r"\.\w{1,5}$", flt)):
                flt = flt.replace("\\", "/")
                if not any(flt == f or f.endswith("/" + flt) or flt.endswith("/" + f) for f in files + s.spec_tests()):
                    errs.append(f"{sid}: `--filter {flt}` is not among Files/Spec-tests (a typo here means zero tests at run time)")
            if DIRECT_TOOLS.match(c):
                errs.append(f"{sid}: call the flow, not the tool directly: `{c}` -> `flow check --filter ...`")
        if cmds and not any(re.match(r"check\b", (FLOW_RX.match(c.strip()).group(1) if FLOW_RX.match(c.strip()) else c.strip())) for c in cmds):
            warns.append(f"{sid}: Command has no `flow check ...` - the step may pass without running its tests")

        if kind not in ("doc", "spike") and not s.guard_tokens():
            warns.append(f"{sid}: no Guard tokens (numbers/strings that MUST appear in the test sources)")
        text_tests = s.f("tests") + "\n" + s.f("goal")
        for tok in s.guard_tokens():
            if tok not in text_tests:
                errs.append(f"{sid}: guard token `{tok}` does not appear in Tests/Goal text")

        for dep in s.depends():
            if dep not in pos:
                errs.append(f"{sid}: depends on unknown step {dep}")
            elif pos[dep] >= pos[sid]:
                errs.append(f"{sid}: depends on {dep}, which is not earlier in the plan")
        for rel in s.reads():
            if rel.startswith("AGENT/") or "*" in rel:
                if rel.startswith("AGENT/") and not (cfg.root / rel).exists():
                    errs.append(f"{sid}: Read file missing: {rel}")
                continue
            earlier = any(rel in steps.sections[p].files() for p in steps.order[:pos[sid]])
            if not (cfg.root / rel).exists() and not earlier:
                errs.append(f"{sid}: Read file does not exist and no earlier step creates it: {rel}")
        spec_chars = sum(len(read_text_or(cfg.agent / "spec" / n)) for n in s.spec_names())
        if spec_chars > L["max_spec_chars"]:
            errs.append(f"{sid}: referenced spec files are {spec_chars} chars > {L['max_spec_chars']} (split spec or step)")
        for n in s.spec_names():
            if not (cfg.agent / "spec" / n).exists():
                errs.append(f"{sid}: spec file missing: AGENT/spec/{n}")
        for rel in s.touch_not():
            for f in files:
                if glob_match(f, rel):
                    errs.append(f"{sid}: file {f} is both in Files and Touch-not")

    from .reqs import lint_requirements
    e, w = lint_requirements(cfg, steps)
    errs += e
    warns += w
    from . import proofspec
    e, w = proofspec.validate(cfg, steps)
    errs += e
    warns += w
    from . import initcheck
    if not initcheck.path(cfg).exists():
        warns.append("plan: init.ps1 is missing in the project root (the architect adds it: copy AGENT/tools/templates/init.ps1)")
    base = sum(len(read_text_or(cfg.agent / n)) for n in ("RULES.md", "START.md", "HINTS.md"))
    if base > L["max_base_prompt_chars"]:
        warns.append(f"plan: RULES+START+HINTS are {base} chars > {L['max_base_prompt_chars']} - shrink them (32k context)")
    return errs, warns


def run_lint(cfg, steps=None, say=print):
    steps = steps or Steps.load(cfg.steps_file)
    errs, warns = lint(cfg, steps)
    for w in warns:
        say(f"LINT: WARN {w}")
    for e in errs:
        say(f"LINT: ERROR {e}")
    say(f"LINT: {'FAIL' if errs else 'PASS'} errors={len(errs)} warnings={len(warns)} steps={len(steps.order)}")
    return (1 if errs else 0), errs, warns
