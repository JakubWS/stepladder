"""Requirements traceability: Definition-of-done items (D1, D2, ...) in AGENT/spec/00-assumptions.md <-> `Covers:` in steps.

Item syntax (inside the '## Definition of done' section):   - D3: text      - D4 (human): text      - D5 (ui): text
`(human)` items are accepted by the user (visual/UX/store); `(ui)` items must be covered by a GUI scenario (AGENT/scenarios/*.json,
'covers': ["D5"]), i.e. they are proven by the click test at the end; every other item must be covered by at least one step.
Skipped while the section still holds <<placeholders>> (the REQUIREMENTS phase handles that).
"""
import re

from .util import read_text_or

ITEM = re.compile(r"^\s*[-*]\s*(?:\[[ xX]\]\s*)?(D\d+)\s*(\((?:human|ui)\))?\s*[:.)\-]\s*(.+)$", re.I)


def dod_section(cfg):
    text = read_text_or(cfg.agent / "spec" / "00-assumptions.md")
    m = re.search(r"^##\s+Definition of done[^\n]*\n(.*?)(?=^##\s|\Z)", text, re.M | re.S | re.I)
    return m.group(1) if m else ""


def dod_items(cfg):
    """[(id, text, human)] ([] when the section is empty/unfilled)."""
    sec = dod_section(cfg)
    if not sec.strip() or "<<" in sec:
        return []
    return [(m.group(1).upper(), m.group(3).strip(), (m.group(2) or "").lower() == "(human)") for m in map(ITEM.match, sec.splitlines()) if m]


def ui_ids(cfg):
    """Ids of the (ui) items: the ones that only a GUI scenario can prove."""
    sec = dod_section(cfg)
    if not sec.strip() or "<<" in sec:
        return []
    return [m.group(1).upper() for m in map(ITEM.match, sec.splitlines()) if m and (m.group(2) or "").lower() == "(ui)"]


def coverage(cfg, steps):
    """{item_id: [step ids and GUI scenario ids (Pxx) that cover it]} for every DoD item."""
    from . import proofspec
    cov = {i: [] for i, _, _ in dod_items(cfg)}
    for sid in steps.order:
        for d in steps.sections[sid].covers():
            if d in cov:
                cov[d].append(sid)
    for sc in proofspec.load(cfg):
        for d in sc.covers:
            if d in cov and sc.id:
                cov[d].append(sc.id)
    return cov


def lint_requirements(cfg, steps):
    errs, warns = [], []
    sec = dod_section(cfg)
    if not sec.strip() or "<<" in sec:
        return errs, warns
    items = dod_items(cfg)
    if not items:
        if re.search(r"^\s*[-*]\s+\S", sec, re.M):
            warns.append("requirements: Definition-of-done bullets have no IDs ('- D1: ...'): traceability is off")
        return errs, warns
    ids = [i for i, _, _ in items]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        errs.append(f"requirements: duplicate Definition-of-done id {dup}")
    for sid in steps.order:
        for d in steps.sections[sid].covers():
            if d not in ids:
                errs.append(f"{sid}: Covers {d}, which is not a Definition-of-done item")
    cov = coverage(cfg, steps)
    ui = set(ui_ids(cfg))
    for i, text, human in items:
        if not human and not cov[i]:
            what = ("a GUI scenario (AGENT/scenarios/Pxx-*.json with \"covers\": [\"%s\"])" % i) if i in ui else \
                f"any step (add 'Covers: {i}' to the step that proves it)"
            errs.append(f"requirements: {i} is not covered by {what}: {text[:60]}")
        elif i in ui and not any(c.startswith("P") for c in cov[i]):
            errs.append(f"requirements: {i} is a (ui) item: it needs a GUI scenario that covers it (steps alone cannot prove a click path): {text[:60]}")
    return errs, warns
