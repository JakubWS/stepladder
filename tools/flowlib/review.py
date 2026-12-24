"""Second-model code review (per file). Findings are MECHANICALLY verified (file/line must exist) before they may block.

Reviewer backend (flow.json -> reviewer.mode): "supervisor" (same endpoint as the supervisor), "cli" (any external
CLI, e.g. another vendor's model for independent errors), or "none".
LGTM is never proof of correctness - the gates and the supervisor's own diff reading still apply.
"""
import re

from . import gitx, llm
from .steps import Steps
from .util import clip, norm_rel, now, read_text_or

SYSTEM = """You are a strict code reviewer. Stack: {stack}. Known pitfalls: {pitfalls}
Review ONLY the file given, against the step specification. Do not change anything.
Answer in English. If there are no real problems answer exactly: LGTM
Otherwise answer with the line 'FINDINGS' followed by at most 8 lines of the form:
[MUST] path:line | problem | fix        (a defect that makes the file wrong, unsafe or untestable)
[ADVICE] path:line | problem | fix      (style or minor)
Cite real line numbers of the file shown. Do not invent problems.
A [MUST] needs a concrete input or condition for which the code is wrong, or a test case of the specification it fails. If you cannot
name one, it is at most [ADVICE]. You see ONE file, not its callers: a claim that depends on code you were not shown (who calls this, what a
helper returns, which comparer or using the project already has) is at most [ADVICE] - field report: five of five [MUST]s of one review were
already handled in the callers and blocked a green step. Nothing else: no preamble, no summary."""

RETRY = ("\n\nYour previous answer was not in the required format. Answer with exactly LGTM, or with the line FINDINGS followed by lines "
         "'[MUST] path:line | problem | fix' / '[ADVICE] path:line | problem | fix'. Nothing else.")

FINDING = re.compile(r"^\[(MUST|ADVICE)\]\s+([^\s:|]+):(\d+)\s*\|\s*(.*)$")


def review_cfg(cfg):
    rc = dict(cfg.data["reviewer"])
    if rc["mode"] == "cli":
        rc.update({"backend": "cli", "_role": "reviewer", "_purpose": "review", "_cwd": str(cfg.root)})
        return "reviewer", rc
    return "supervisor", rc


def parse_findings(text, rel, n_lines):
    """Return (must, advice) lists of (line, text) for findings that cite a real line of `rel`."""
    must, advice = [], []
    for ln in text.splitlines():
        m = FINDING.match(ln.strip())
        if not m:
            continue
        sev, path, line, rest = m.group(1), m.group(2), int(m.group(3)), m.group(4)
        if norm_rel(path) != rel or not (1 <= line <= max(n_lines, 1)):
            advice.append((line, f"[unverified citation] {rest}"))
            continue
        (must if sev == "MUST" else advice).append((line, rest))
    return must, advice


def review_text(cfg, step_raw, rel, text):
    """Review one file's text against a step specification. Returns (verdict, must, advice, raw_answer); verdict is LGTM | FINDINGS | UNCLEAR.

    UNCLEAR = the model answered neither LGTM nor in the finding format, twice (a small local model does that now and then). It is
    never treated as LGTM: it is reported (REVIEW: UNCLEAR) so that nobody reads silence as approval; it does not block."""
    role, rc = review_cfg(cfg)
    numbered = "\n".join(f"{i}: {l}" for i, l in enumerate(text.splitlines(), 1))
    system = SYSTEM.format(stack=cfg.stack, pitfalls=cfg.prof("review_pitfalls", ""))
    user = (f"STEP SPECIFICATION:\n{step_raw or '(none)'}\n\n=== FILE {rel} ===\n"
            f"{clip(numbered, rc['max_chars'] // 2, rc['max_chars'] // 2)}")
    if rc.get("prompt_via", "arg") == "arg":
        user = clip(user, 14000, 8000)  # keeps argv under the Windows command-line limit
    n_lines, out = len(text.splitlines()), ""
    for attempt in range(2):
        prompt = user if attempt == 0 else user + RETRY
        if role == "reviewer":
            out = llm.chat(rc, [{"role": "system", "content": system}, {"role": "user", "content": prompt}])["content"]
        else:
            out = llm.ask(cfg, "supervisor", system, prompt, purpose="review")
        if out.strip().startswith("LGTM") and "FINDINGS" not in out:
            return "LGTM", [], [], out
        must, advice = parse_findings(out, rel, n_lines)
        if must or advice:
            return "FINDINGS", must, advice, out
    return "UNCLEAR", [], [], out


def review_file(cfg, step, rel):
    if cfg.get("reviewer.mode") == "none":
        return "SKIP", [], []
    verdict, must, advice, out = review_text(cfg, step.raw if step else "", rel, read_text_or(cfg.root / rel))
    outdir = cfg.tmp / "review"
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / (rel.replace("/", "__") + "-review.md")).write_text(f"# review {rel} {now()}\n\n{out}\n", encoding="utf-8")
    return verdict, must, advice


def review_step(cfg, step, base="HEAD"):
    """Review all changed source+test files. Returns (blocking_messages, all_lines)."""
    changed = [r for r in gitx.changed_files(cfg.root, base)
               if (cfg.root / r).is_file() and r.endswith(tuple(cfg.src_ext() or [""]))]
    blocking, lines = [], []
    for rel in changed:
        verdict, must, advice = review_file(cfg, step, rel)
        lines.append(f"REVIEW: {verdict} {rel} must={len(must)} advice={len(advice)}")
        for n, t in must:
            msg = f"REVIEW: MUST {rel}:{n} {t}"
            lines.append(msg)
            if cfg.get("reviewer.blocking", True):
                blocking.append(msg)
        lines += [f"REVIEW: advice {rel}:{n} {t}" for n, t in advice]
    return blocking, lines


def review_main(cfg, args):
    steps = Steps.load(cfg.steps_file)
    sid = args.id or steps.next_id()
    blocking, lines = review_step(cfg, steps.get(sid), args.since)
    print("\n".join(lines))
    print(f"REVIEW: {'FAIL' if blocking else 'PASS'} blocking={len(blocking)}")
    return 1 if blocking else 0
