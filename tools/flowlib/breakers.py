"""Circuit breakers: stop the autopilot when the TREND is bad, not only when one step fails.

Evaluated after every finished step over tmp/flow/attempts.jsonl (records since the last trip). Config `breakers`:
  escalation_streak  N consecutive finished steps each needed the escalation model
  avg_attempts       mean attempts per step over the last `window` finished steps exceeds this
  same_fp_steps      the same first-error fingerprint failed attempts in N different steps (systematic cause, e.g. environment)
  time_factor        the last step took more than this many times the median of the earlier ones (and > 60 s)
All of them need `min_steps` finished steps (except same_fp_steps). After a trip, old records are ignored (acknowledged).
`advisory` (default: same_fp_steps, time_factor) lists the breakers that only WRITE A NOTE to the flow-issues journal and let the run go on: both
fire AFTER a step has passed and been committed (field report the PowerShell/.NET field project: three false stops, each cost a supervisor intervention), while
escalation_streak and avg_attempts describe a trend that really gets worse. `"advisory": []` restores the old behaviour (every breaker stops).
"""
import json
import statistics
from collections import defaultdict

from .state import read_attempts
from .util import read_text_or, write_bytes_text

DEFAULTS = {"enabled": True, "min_steps": 3, "window": 5, "escalation_streak": 2, "avg_attempts": 2.0,
            "same_fp_steps": 3, "time_factor": 3.0, "advisory": ["same_fp_steps", "time_factor"]}


def _ack_path(cfg):
    return cfg.tmp / "breaker-ack.json"


def _acked(cfg):
    try:
        return int(json.loads(read_text_or(_ack_path(cfg)) or "{}").get("n", 0))
    except ValueError:
        return 0


def acknowledge(cfg):
    write_bytes_text(_ack_path(cfg), json.dumps({"n": len(read_attempts(cfg))}))


def _advised_path(cfg):
    return cfg.tmp / "breaker-advised.json"


def _trip(cfg, c, name, reason, key=None):
    """The reason when breaker `name` stops the run; None (after one journal note) when it is advisory."""
    if name not in (c.get("advisory") or []):
        return reason
    try:
        seen = json.loads(read_text_or(_advised_path(cfg)) or "{}")
    except ValueError:
        seen = {}
    key = f"{name}:{key or reason}"  # a trend reason carries a running mean: key those on the step that moved it, not on the text
    if key not in seen:
        seen[key] = True
        write_bytes_text(_advised_path(cfg), json.dumps(seen))
        from . import journal
        journal.log(cfg, "NOTE", f"circuit breaker {name} (advisory, the run goes on): {reason}",
                    cause="trend signal after a step that passed", fix="none needed unless it repeats; `breakers.advisory: []` makes it stop the run")
    return None


def evaluate(cfg):
    """Return a human-readable reason string when a breaker trips, else None."""
    c = dict(DEFAULTS, **(cfg.get("breakers") or {}))
    if not c["enabled"]:
        return None
    rows = read_attempts(cfg)[_acked(cfg):]
    by_step, order = defaultdict(list), []
    for r in rows:
        if r["step"] not in by_step:
            order.append(r["step"])
        by_step[r["step"]].append(r)
    done = [s for s in order if any(r["status"] == "PASS" for r in by_step[s])]
    fps = defaultdict(set)
    for r in rows:
        if r["status"] != "PASS" and r.get("fp"):
            fps[r["fp"]].add(r["step"])
    for fp, steps in fps.items():
        if len(steps) >= int(c["same_fp_steps"]):
            reason = _trip(cfg, c, "same_fp_steps",
                           f"the same error fingerprint failed attempts in {len(steps)} different steps ({', '.join(sorted(steps))}): systematic cause?")
            if reason:
                return reason
    if len(done) < int(c["min_steps"]):
        return None
    streak = int(c["escalation_streak"])
    if streak and len(done) >= streak and all(any(r["role"] == "escalation" for r in by_step[s]) for s in done[-streak:]):
        reason = _trip(cfg, c, "escalation_streak", f"the last {streak} steps each needed the escalation model ({', '.join(done[-streak:])})", key=done[-1])
        if reason:
            return reason
    win = done[-int(c["window"]):]
    avg = sum(len(by_step[s]) for s in win) / len(win)
    if avg > float(c["avg_attempts"]):
        reason = _trip(cfg, c, "avg_attempts", f"{avg:.1f} attempts per step on average over the last {len(win)} steps (limit {c['avg_attempts']})", key=done[-1])
        if reason:
            return reason
    secs = [sum(r["sec"] for r in by_step[s]) for s in done]
    if len(secs) > int(c["min_steps"]):
        med = statistics.median(secs[:-1])
        if secs[-1] > 60 and med > 0 and secs[-1] > float(c["time_factor"]) * med:
            return _trip(cfg, c, "time_factor", f"{done[-1]} took {secs[-1]}s, {secs[-1] / med:.1f}x the median of earlier steps ({med:.0f}s)")
    return None
