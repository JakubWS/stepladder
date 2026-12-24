"""flow watch: compact live view of an unattended run (step, attempt, last worker action, speed, context use, log tail)."""
import json
import time

from .util import read_text_or


def snapshot(cfg):
    from . import llm
    from . import runstate
    out = [runstate.summary_line(cfg)]
    hb = runstate.read(cfg)
    sid = hb.get("step")
    if sid and sid != "-":
        last = None
        for ln in read_text_or(cfg.tmp / f"{sid}-transcript.jsonl").splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if "calls" in r:
                last = r
        if last:
            c = last["calls"][0] if last["calls"] else {}
            out.append(f"WORKER: turn {last['turn']} last call {c.get('name', '-')} {json.dumps(c.get('args', {}), ensure_ascii=False)[:100]}")
    rows = [r for r in llm.read_usage(cfg.tmp / "llm-usage.jsonl") if r.get("role") in ("worker", "escalation")][-5:]
    if rows:
        ctx = int(cfg.get("worker.num_ctx") or 32768)
        speeds = [r["out"] * 1000 // r["ms"] for r in rows if r.get("ms") and r.get("exact")]
        out.append(f"MODEL: last prompt {rows[-1]['in']} tokens ({100 * rows[-1]['in'] // ctx}% of ctx)"
                   + (f", ~{sum(speeds) // len(speeds)} tok/s (last {len(speeds)} calls)" if speeds else ""))
    log = [l for l in read_text_or(cfg.tmp / "autopilot.log").splitlines() if l.strip()][-3:]
    out += ["LOG: " + l[:150] for l in log]
    stop = cfg.agent / "AUTOPILOT_STOP.md"
    if stop.exists():
        out.append("STOPPED: " + next((l for l in read_text_or(stop).splitlines() if l.startswith("- Reason:")), "see AGENT/AUTOPILOT_STOP.md"))
    return out


def watch_main(cfg, args):
    from . import runstate
    try:
        while True:
            print("\n".join(snapshot(cfg)), flush=True)
            if args.once or runstate.classify(cfg)["cls"] not in ("RUNNING", "STARTING"):
                return 0
            print("---", flush=True)
            time.sleep(max(1, int(args.interval)))
    except KeyboardInterrupt:
        return 0
