"""SPEC SUSPECT: the same assertion fails with the same two values in several attempts (also after escalation) ->
the expected value in the plan is probably wrong, no amount of retrying the worker will fix it. Pure text analysis."""
import re

_PAIRS = [
    re.compile(r"AssertionError: (?P<a>.+?) != (?P<b>.+?)\s*$", re.M),                      # unittest
    re.compile(r"^E\s+assert (?P<a>.+?) == (?P<b>.+?)\s*$", re.M),                          # pytest
    re.compile(r"strictly equal:\s*\n\s*\n?\s*(?P<a>.+?) !== (?P<b>.+?)\s*$", re.M),       # node:test
    re.compile(r"\bgot:? (?P<a>[^,\n]+),? want:? (?P<b>[^\n]+?)\s*$", re.M | re.I),         # go
    re.compile(r"left: (?P<a>.+?)\s*\n\s*right: (?P<b>.+?)\s*$", re.M),                     # rust
    re.compile(r"expected: ?<(?P<a>.*?)> but was: ?<(?P<b>.*?)>", re.I),                    # junit
    re.compile(r"expected:? (?P<a>[^,\n]+),? (?:but )?(?:got|was|actual:?) (?P<b>[^\n]+?)\s*$", re.M | re.I),
]
_TEST = re.compile(r"(?:FAIL|ERROR): (\S+)|--- FAIL: (\w+)|\b(test_\w+)")


def pair_from(text):
    """(frozenset of the two compared values, test name) from a failure report, or None."""
    for rx in _PAIRS:
        m = rx.search(text or "")
        if m:
            a, b = m.group("a").strip(), m.group("b").strip()
            if a != b:
                t = _TEST.search(text)
                return frozenset((a, b)), next((g for g in (t.groups() if t else ()) if g), "")
    return None


def suspect(reports, min_reports=2):
    """Message when >= min_reports failure reports all show the same failing assertion with the same values, else None."""
    pairs = [pair_from(r) for r in reports]
    if len(pairs) < min_reports or any(p is None for p in pairs) or len(set(pairs)) != 1:
        return None
    vals, test = pairs[0]
    a, b = sorted(vals)
    return (f"SPEC SUSPECT: {len(pairs)} attempts failed on the same assertion{' (' + test + ')' if test else ''} comparing "
            f"{a} with {b}. The expected value in the step is probably wrong - check it against the source of truth.")
