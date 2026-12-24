"""flow report: a deterministic progress report for the USER, assembled from facts (no model, no memory).
Every 'done' line carries its evidence; everything not proven is listed as unverified. Language: chat_language (pl|en)."""
import re

from . import brief, gitx, reqs
from .state import phase, read_attempts
from .steps import Steps
from .util import read_text_or

TXT = {
    "title": ("RAPORT", "REPORT"), "phase": ("Faza", "Phase"), "progress": ("Postęp", "Progress"), "steps": ("kroków", "steps"),
    "next": ("Następny krok", "Next step"), "done": ("Ukończone kroki (z dowodami)", "Finished steps (with evidence)"),
    "noev": ("brak raportu bramek", "no gate report"), "req": ("Pokrycie wymagań (Definition of done)", "Requirements coverage"),
    "human": ("wymaga akceptacji człowieka", "needs human acceptance"), "uncov": ("NIE POKRYTE", "NOT COVERED"),
    "unver": ("Niezweryfikowane / ryzyka", "Unverified / risks"), "block": ("Blokada", "Blocker"),
    "approve": ("Plan czeka na zatwierdzenie użytkownika", "The plan awaits the user's approval"),
    "cost": ("Zużycie modeli", "Model usage"), "none": ("brak", "none"), "flaky": ("testy flaky (zapis w tmp/flow/flaky.log)", "flaky tests (tmp/flow/flaky.log)"),
    "dev": ("Odstępstwa od specyfikacji", "Deviations from the spec"), "tree": ("Drzewo robocze", "Working tree"),
    "clean": ("czyste", "clean"), "dirty": ("brudne", "dirty"),
}


def report_lines(cfg):
    pl = str(cfg.get("chat_language", "pl")).lower().startswith("pl")
    T = lambda k: TXT[k][0 if pl else 1]  # noqa: E731
    ph = phase(cfg)
    steps = Steps.load(cfg.steps_file) if cfg.steps_file.exists() else None
    out = [f"{T('title')}: {cfg.get('project', '')} ({cfg.stack})", f"{T('phase')}: {ph['phase']}"]
    if steps:
        out.append(f"{T('progress')}: {len(steps.done_ids())}/{len(steps.index)} {T('steps')}; {T('next')}: {steps.next_id() or '-'}")
    attempts = read_attempts(cfg)
    if steps and steps.done_ids():
        out.append(f"\n{T('done')}:")
        for sid in steps.done_ids()[-8:]:
            gates = read_text_or(cfg.tmp / f"{sid}-gates.txt")
            ev = re.findall(r"RESULT: PASS .*", gates)
            rows = [r for r in attempts if r["step"] == sid]
            extra = f", {len(rows)} prób(y)" if pl and len(rows) > 1 else (f", {len(rows)} attempts" if len(rows) > 1 else "")
            out.append(f"  - {sid} {steps.sections[sid].title}: " + (ev[-1][:110] if ev else T("noev")) + extra)
    items = reqs.dod_items(cfg)
    if items and steps:
        cov = reqs.coverage(cfg, steps)
        from . import proof
        proven = proof.latest(cfg).get("scenarios", {}) if proof.fresh(cfg)[0] else {}
        out.append(f"\n{T('req')}:")
        for i, text, human in items:
            if human:
                out.append(f"  - {i}: {T('human')} - {text[:70]}")
            else:
                ids = cov.get(i) or []
                state = ", ".join(f"{s}{'✓' if s in steps.done_ids() or proven.get(s, {}).get('status') == 'PASS' else '…'}" for s in ids) or T("uncov")
                out.append(f"  - {i}: {state} - {text[:70]}")
    unver = [f"{i}: {T('human')}" for i, _, h in items if h]
    risks = []
    for sid in (steps.done_ids() if steps else []):
        risks += [f"{sid}: {l[:110]}" for l in read_text_or(cfg.tmp / f"{sid}-gates.txt").splitlines() if l.startswith("RISK:")][:2]
    flaky = [l for l in read_text_or(cfg.tmp / "flaky.log").splitlines() if l.strip()]
    if flaky:
        unver.append(f"{len(flaky)} {T('flaky')}")
    dev = [l for l in read_text_or(cfg.agent / "DEVIATIONS.md").splitlines() if l.strip() and not l.startswith("#")]
    out.append(f"\n{T('unver')}:")
    out += [f"  - {x}" for x in (unver + risks)] or [f"  - {T('none')}"]
    if dev:
        out.append(f"\n{T('dev')}:")
        out += [f"  - {l[:140]}" for l in dev[-5:]]
    stop = read_text_or(cfg.agent / "AUTOPILOT_STOP.md")
    if stop.strip():
        out.append(f"\n{T('block')}: " + next((l[2:] for l in stop.splitlines() if l.startswith("- Reason:")), "AUTOPILOT_STOP.md"))
    if ph["phase"] == "PLAN_REVIEW":
        out.append(f"\n{T('approve')}.")
    usage = brief.usage_lines(cfg)[-1:]
    if usage:
        out.append(f"\n{T('cost')}: " + usage[0])
    if gitx.is_repo(cfg.root) and gitx.has_head(cfg.root):
        out.append(f"{T('tree')}: " + (T("clean") if gitx.is_clean(cfg.root) else T("dirty")))
    return out


def report_main(cfg, args):
    text = "\n".join(report_lines(cfg))
    print(text)
    if args.write:
        (cfg.agent / "REPORT.md").write_text(text + "\n", encoding="utf-8")
    return 0
