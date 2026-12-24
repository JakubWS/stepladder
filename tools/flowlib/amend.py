"""flow amend: change the plan mid-run in a controlled way (no hand-editing of STEPS.md).

    flow amend --add FILE            append the '## Sxx Title' sections of FILE (new ids only) at the end of the plan
    flow amend --replace Sxx FILE    replace a NOT yet finished step by the section of FILE (same id)
    flow amend --drop Sxx            remove a NOT yet finished step (nothing may depend on it)
    flow amend --spec Sxx PATH --reason "..." [--from FILE]
                                     amend ONE frozen spec test of a step. The gates compare the tree copy byte for byte with
                                     AGENT/spec-tests/Sxx/PATH, so editing only one of the two copies fails with "spec test modified or
                                     missing"; this changes BOTH, records the reason in AGENT/DEVIATIONS.md and commits on its own.
                                     Use it only for an assertion that is impossible or contradicts the source of truth (probe first).

Every change is linted as a whole; on errors the previous STEPS.md is restored. Changed steps lose their plan approval
(the approval hash covers step text, spec tests and Accept scripts), so `flow plan-approve [--through Sxx]` is needed again.
The change is committed on its own (AGENT/STEPS.md + AGENT/spec-tests) unless --no-commit.
"""
import difflib
import re
from pathlib import Path

from . import gitx, specs
from .lint import lint
from .steps import HEAD_RX, INDEX_RX, Steps, replace_step
from .supervisor import extract_sections
from .util import clip, detect_eol, now, norm_rel, read_text, read_text_or, write_bytes_text


def _sections_of(path):
    p = Path(path)
    if not p.exists():
        return None, f"file not found: {path}"
    secs = extract_sections(read_text(p))
    if not secs:
        return None, f"no '## Sxx Title' section found in {path}"
    return secs, ""


def _title(section):
    return HEAD_RX.match(section.split("\n")[0]).group(2).strip()


def id_order(ids):
    """Step ids in plan order: by number, then by suffix (S9 < S10 < S99 < S100, S12 < S12a). A plain string sort puts S100 before S99, and a plan
    whose `Depends: S99` then fails the lint."""
    def key(i):
        m = re.fullmatch(r"S(\d+)([a-z]*)", i)
        return (0, int(m.group(1)), m.group(2), i) if m else (1, 0, "", i)
    return sorted(ids, key=key)


def _add(cfg, steps, secs):
    clash = sorted(i for i in secs if i in steps.sections)
    if clash:
        return None, f"ids already exist: {', '.join(clash)} (use --replace for an existing step)"
    old = read_text(cfg.steps_file)
    eol = detect_eol(old.encode("utf-8"))
    text = old.replace("\r\n", "\n")
    idx = [m for m in INDEX_RX.finditer(text)]
    line = "".join(f"- [ ] {i} {_title(secs[i])}\n" for i in id_order(secs))
    if idx:
        end = text.index("\n", idx[-1].start()) + 1
        text = text[:end] + line + text[end:]
    else:
        text = text.rstrip("\n") + "\n\n" + line
    text = text.rstrip("\n") + "\n\n" + "\n\n".join(secs[i].strip("\n") for i in id_order(secs)) + "\n"
    write_bytes_text(cfg.steps_file, text.replace("\n", eol))
    return old, ""


def _replace(cfg, steps, sid, secs):
    if sid not in steps.sections:
        return None, f"no such step {sid}"
    if sid in steps.done_ids():
        return None, f"{sid} is already finished (a finished step is history; add a new step instead)"
    if set(secs) != {sid}:
        return None, f"the file must contain exactly one section '## {sid} Title' (found: {', '.join(sorted(secs))})"
    return replace_step(cfg.steps_file, sid, secs[sid], [f"- [ ] {sid} {_title(secs[sid])}"]), ""


def _drop(cfg, steps, sid):
    if sid not in steps.sections:
        return None, f"no such step {sid}"
    if sid in steps.done_ids():
        return None, f"{sid} is already finished and cannot be dropped"
    deps = [i for i in steps.order if i != sid and sid in steps.sections[i].depends()]
    if deps:
        return None, f"{', '.join(deps)} depend on {sid}: amend them first"
    old = read_text(cfg.steps_file)
    eol = detect_eol(old.encode("utf-8"))
    text = old.replace("\r\n", "\n")
    text = re.sub(rf"(?m)^- \[ \] {re.escape(sid)} .*\n?", "", text, count=1)
    text = re.sub(rf"(?ms)^## {re.escape(sid)}\b.*?(?=^## |\Z)", "", text, count=1)
    write_bytes_text(cfg.steps_file, text.replace("\n", eol))
    return old, ""


def _amend_spec(cfg, a):
    sid, rel = a.spec[0].strip(), norm_rel(a.spec[1])
    step = Steps.load(cfg.steps_file).get(sid)
    if not step:
        print(f"AMEND: FAIL no step {sid}")
        return 1
    if rel not in [norm_rel(r) for r in step.spec_tests()]:
        print(f"AMEND: FAIL {rel} is not a spec test of {sid} (its spec tests: {', '.join(step.spec_tests()) or 'none'})")
        return 1
    if len((a.reason or "").strip()) < 20:
        print("AMEND: FAIL --reason is required (at least a sentence: which assertion, why it is impossible or wrong, what proves it)")
        return 2
    frozen = specs.source(cfg, step, rel)
    if not frozen.is_file():
        print(f"AMEND: FAIL the frozen copy {frozen.relative_to(cfg.root).as_posix()} does not exist")
        return 1
    new_path = Path(a.from_file) if a.from_file else cfg.root / rel
    if not new_path.is_file():
        print(f"AMEND: FAIL new content not found: {new_path} (edit the tree copy {rel} first, or pass --from FILE)")
        return 1
    new = new_path.read_bytes()
    if new == frozen.read_bytes() and (cfg.root / rel).is_file() and (cfg.root / rel).read_bytes() == new:
        print("AMEND: nothing to do, both copies already have this content")
        return 0
    old_lines = frozen.read_bytes().decode("utf-8", "replace").splitlines()
    frozen.write_bytes(new)
    (cfg.root / rel).parent.mkdir(parents=True, exist_ok=True)
    (cfg.root / rel).write_bytes(new)
    diff = list(difflib.unified_diff(old_lines, new.decode("utf-8", "replace").splitlines(), f"{rel} (frozen, before)", f"{rel} (amended)", lineterm="", n=1))
    print(clip("\n".join(diff), 2500, 500))
    dev = cfg.agent / "DEVIATIONS.md"
    entry = f"- {now()} SPEC AMENDMENT {sid} {rel}: {' '.join(a.reason.split())}\n"
    write_bytes_text(dev, read_text_or(dev).rstrip("\n") + "\n" + entry if read_text_or(dev).strip() else "# DEVIATIONS\n\n" + entry)
    if not a.no_commit and gitx.has_head(cfg.root):
        paths = [f"AGENT/spec-tests/{sid}", "AGENT/DEVIATIONS.md"] + ([rel] if gitx.is_tracked(cfg.root, rel) else [])
        ok, msg = gitx.commit_paths(cfg.root, paths, f"spec: amend {rel} of {sid}")
        print("AMEND: committed" if ok else f"AMEND: not committed ({msg[:120]})")
    print(f"AMEND: OK; both copies of {rel} are identical now. {sid} is no longer approved: run flow plan-approve [--through Sxx] after the user agrees")
    return 0


def amend_main(cfg, a):
    if getattr(a, "spec", None):
        if a.add or a.replace or a.drop:
            print("AMEND: FAIL --spec cannot be combined with --add / --replace / --drop")
            return 2
        return _amend_spec(cfg, a)
    modes = [x for x in (a.add, a.replace, a.drop) if x]
    if len(modes) != 1:
        print("AMEND: FAIL give exactly one of --add FILE, --replace Sxx FILE, --drop Sxx, --spec Sxx PATH")
        return 2
    steps = Steps.load(cfg.steps_file)
    if a.add:
        secs, err = _sections_of(a.add)
        old, err = (None, err) if secs is None else _add(cfg, steps, secs)
    elif a.replace:
        sid, file = a.replace
        secs, err = _sections_of(file)
        old, err = (None, err) if secs is None else _replace(cfg, steps, sid.strip(), secs)
    else:
        old, err = _drop(cfg, steps, a.drop)
    if old is None:
        print(f"AMEND: FAIL {err}")
        return 1
    new_steps = Steps.load(cfg.steps_file)
    errs, warns = lint(cfg, new_steps)
    if errs:
        write_bytes_text(cfg.steps_file, old)
        for e in errs[:15]:
            print(f"LINT: ERROR {e}")
        print("AMEND: FAIL the amended plan does not lint; STEPS.md restored")
        return 1
    new = read_text(cfg.steps_file)
    diff = list(difflib.unified_diff(old.replace("\r\n", "\n").splitlines(), new.replace("\r\n", "\n").splitlines(),
                                     "STEPS.md (before)", "STEPS.md (after)", lineterm="", n=1))
    print(clip("\n".join(diff), 2500, 500))
    for w in warns[:5]:
        print(f"LINT: WARN {w}")
    if not a.no_commit and gitx.has_head(cfg.root):
        paths = ["AGENT/STEPS.md"] + (["AGENT/spec-tests"] if (cfg.agent / "spec-tests").exists() else [])
        ok, msg = gitx.commit_paths(cfg.root, paths, "plan: amended")
        print("AMEND: committed" if ok else f"AMEND: not committed ({msg[:120]})")
    print("AMEND: OK; changed steps are no longer approved: run flow plan-approve [--through Sxx] after the user agrees")
    return 0
