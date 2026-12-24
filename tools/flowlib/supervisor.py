"""Headless supervisor roles that need a model: plan drafting and step splitting.

Pattern for every LLM output here: generate -> mechanical lint -> feed the exact lint errors back (max 2 rounds)
-> otherwise give up and leave the decision to a human. The model never writes straight into STEPS.md unchecked.
"""
import os
import re
from pathlib import Path

from . import llm
from .lint import lint
from .steps import ID, HEAD_RX, Steps, replace_step, retarget_depends
from .util import clip, read_text_or, write_bytes_text

OUTLINE_RX = re.compile(rf"^({ID})\s*\|\s*(\w+)\s*\|\s*(.+?)\s*\|\s*(.*?)\s*\|\s*(.*)$")
REPAIR_ROUNDS = 2


def spec_bundle(cfg, limit=18000):
    parts, total = [], 0
    spec = cfg.agent / "spec"
    for p in sorted(spec.glob("*.md")) if spec.exists() else []:
        t = read_text_or(p)
        if total + len(t) > limit:
            t = clip(t, limit - total - 200, 100) if limit - total > 400 else ""
        if t:
            parts.append(f"=== AGENT/spec/{p.name} ===\n{t}")
            total += len(t)
    return "\n\n".join(parts)


def tree_listing(cfg, limit=100):
    out = []
    skip = {".git", "node_modules", ".venv", "venv", "build", "bin", "obj", "target", "tmp", "__pycache__", "AGENT"}
    for dp, dns, fns in os.walk(cfg.root):
        dns[:] = sorted(d for d in dns if d not in skip)
        depth = len(os.path.relpath(dp, cfg.root).split(os.sep))
        if depth > 3:
            dns[:] = []
            continue
        for fn in sorted(fns):
            out.append(os.path.relpath(os.path.join(dp, fn), cfg.root).replace("\\", "/"))
    return "\n".join(out[:limit]) or "(empty project)"


def strip_fences(text):
    return "\n".join(l for l in text.splitlines() if not l.strip().startswith("```"))


def extract_sections(text):
    """Split model output into {id: section_text} (sections start at '## Sxx')."""
    secs, cur, buf = {}, None, []
    for line in strip_fences(text).splitlines():
        m = HEAD_RX.match(line)
        if m:
            if cur:
                secs[cur] = "\n".join(buf).rstrip()
            cur, buf = m.group(1), [line]
        elif cur:
            buf.append(line)
    if cur:
        secs[cur] = "\n".join(buf).rstrip()
    return secs


def parse_outline(text):
    rows = []
    for ln in strip_fences(text).splitlines():
        m = OUTLINE_RX.match(ln.strip())
        if m:
            rows.append({"id": m.group(1), "kind": m.group(2).lower(), "title": m.group(3), "files": m.group(4),
                         "deps": m.group(5)})
    return rows


def assemble(rows, sections):
    idx = "\n".join(f"- [ ] {r['id']} {r['title']}" for r in rows)
    body = "\n\n".join(sections[r["id"]] for r in rows if r["id"] in sections)
    return f"# STEPS\n\n{idx}\n\n---\n\n{body}\n"


def _step_errors(cfg, rows, sections, sid):
    done = [r for r in rows if r["id"] in sections]
    errs, _ = lint(cfg, Steps(assemble(done, sections)))
    return [e for e in errs if e.startswith(f"{sid}:")]


def _files_of(section_text, sid):
    st = Steps(section_text).get(sid)
    return st.files() if st else []


def expand_step(cfg, planner, spec, outline_txt, rows, sections, row, say):
    # The system prompt and the first part of the user prompt are IDENTICAL for every step of the plan, so providers
    # with prefix caching bill the (large) spec/tree/outline once. Only the tail differs per step.
    system = planner + "\n\nYou now write ONE step section in the exact template. Output ONLY the section, starting with '## Sxx' (the id you are asked for)."
    written = "\n".join(f"{i}: {', '.join(_files_of(sections[i], i))}" for i in sections)
    base = (f"PROJECT SPEC:\n{spec}\n\nPROJECT TREE:\n{tree_listing(cfg)}\n\nFULL OUTLINE:\n{outline_txt}\n\n"
            f"ALREADY WRITTEN STEPS (their Files):\n{written or '(none yet)'}\n\n"
            f"Write the section for: {row['id']} | {row['kind']} | {row['title']} | {row['files']} | depends: {row['deps']}")
    prompt = base
    for attempt in range(REPAIR_ROUNDS + 1):
        out = extract_sections(llm.ask(cfg, "supervisor", system, prompt, purpose="plan-step"))
        if row["id"] not in out:
            prompt = base + f"\n\nYour previous answer had no '## {row['id']}' section. Output only that section."
            continue
        sections[row["id"]] = out[row["id"]]
        errs = _step_errors(cfg, rows, sections, row["id"])
        if not errs:
            return True
        say(f"  {row['id']}: {len(errs)} lint error(s), repair round {attempt + 1}")
        prompt = base + "\n\nYOUR PREVIOUS SECTION:\n" + sections[row["id"]] + "\n\nFIX THESE LINT ERRORS (change only what is needed):\n" + "\n".join(errs)
    return False


def plan(cfg, say=print):
    """Draft AGENT/STEPS.draft.md from the spec: outline first, then one call per step. Returns exit code."""
    planner = read_text_or(cfg.agent / "PLANNER.md")
    spec = spec_bundle(cfg)
    if not spec.strip():
        say("PLAN: FAIL AGENT/spec/ is empty - fill 00-assumptions.md and 01-architecture.md first")
        return 1
    system = planner + ("\n\nTask: produce ONLY the OUTLINE: one line per step, format\n"
                        "Sxx | kind | Title | `path`,`path` | depends (ids or -)\nSteps bottom-up (data -> model -> engine -> storage -> "
                        "view-model -> screens -> integration -> polish). No other text.")
    outline_txt = llm.ask(cfg, "supervisor", system, f"PROJECT SPEC:\n{spec}\n\nPROJECT TREE:\n{tree_listing(cfg)}", purpose="plan-outline")
    rows = parse_outline(outline_txt)
    if not rows:
        say("PLAN: FAIL the model returned no parsable outline")
        return 1
    say(f"PLAN: outline has {len(rows)} steps")
    sections, failed = {}, []
    for row in rows:
        ok = expand_step(cfg, planner, spec, outline_txt, rows, sections, row, say)
        say(f"  {row['id']} {'ok' if ok else 'LINT ERRORS REMAIN'} {row['title']}")
        if not ok:
            failed.append(row["id"])
    draft = cfg.agent / "STEPS.draft.md"
    write_bytes_text(draft, assemble(rows, sections))
    errs, warns = lint(cfg, Steps.load(draft))
    say(f"PLAN: draft written to AGENT/STEPS.draft.md (lint errors={len(errs)} warnings={len(warns)})")
    say("PLAN: review it, fix what lint reports, then run: flow plan-accept")
    return 0 if not errs else 1


def plan_accept(cfg, say=print):
    draft = cfg.agent / "STEPS.draft.md"
    if not draft.exists():
        say("PLAN-ACCEPT: FAIL no AGENT/STEPS.draft.md")
        return 1
    steps = Steps.load(draft)
    errs, _ = lint(cfg, steps)
    if errs:
        for e in errs:
            say(f"LINT: ERROR {e}")
        say("PLAN-ACCEPT: FAIL draft has lint errors")
        return 1
    write_bytes_text(cfg.steps_file, steps.text)
    draft.unlink()
    say("PLAN-ACCEPT: OK AGENT/STEPS.md replaced; next: flow plan-approve (after the user agrees)")
    return 0


def split_step(cfg, sid, report, say=print):
    """Replace failed step `sid` by 2-3 smaller steps (ids sid+'a','b','c'). Returns True on success, else restores."""
    steps = Steps.load(cfg.steps_file)
    step = steps.get(sid)
    if not step or not llm.configured(llm.role_cfg(cfg, "supervisor")):  # configured = an endpoint + model, or a CLI command (backend "cli" has no base_url)
        return False
    planner = read_text_or(cfg.agent / "PLANNER.md")
    system = (planner + f"\n\nThe step below failed repeatedly because it is too big or unclear. Replace it by 2 or 3 smaller "
              f"steps with ids {sid}a, {sid}b, {sid}c (use only as many as needed), each following the template, each with "
              f"at most {cfg.data['limits']['max_files_per_step']} files and its own tests. Output ONLY the sections.")
    base = (f"SPEC:\n{spec_bundle(cfg, 9000)}\n\nFAILED STEP:\n{step.raw}\n\nWHY IT FAILED (tail):\n{clip(report, 500, 1500)}\n\n"
            f"Steps before it already exist; the order of the new steps matters (later ones may depend on earlier ones).")
    prompt, old = base, None
    for rnd in range(REPAIR_ROUNDS + 1):
        secs = extract_sections(llm.ask(cfg, "supervisor", system, prompt, purpose="split"))
        ids = sorted(secs)
        if not ids or not all(re.fullmatch(rf"{sid}[a-c]", i) for i in ids):
            prompt = base + f"\n\nUse ONLY the ids {sid}a, {sid}b, {sid}c as '## {sid}a Title'."
            continue
        titles = {i: HEAD_RX.match(secs[i].split("\n")[0]).group(2).strip() for i in ids}
        index = [f"- [ ] {i} {titles[i]}" for i in ids]
        old = replace_step(cfg.steps_file, sid, "\n\n".join(secs[i] for i in ids), index)
        retarget_depends(cfg.steps_file, sid, ids[-1])
        errs, _ = lint(cfg, Steps.load(cfg.steps_file))
        mine = [e for e in errs if e.split(":")[0] in ids or e.startswith("plan") or f"unknown step {sid}" in e]
        if not mine:
            say(f"SPLIT: {sid} -> {', '.join(ids)}")
            return True
        Path(cfg.steps_file).write_bytes(old.encode("utf-8"))
        prompt = base + "\n\nYOUR PREVIOUS ANSWER:\n" + "\n\n".join(secs[i] for i in ids) + "\n\nFIX THESE LINT ERRORS:\n" + "\n".join(mine)
    return False
