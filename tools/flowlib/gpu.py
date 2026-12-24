"""Model residency on ONE card: the coder (worker) and the local supervisor are different Ollama models that cannot sit in VRAM together
(an RTX 3080 has 10 GB; qwen3-coder 30B alone already spills into RAM). Instead of leaving the swap to Ollama's implicit eviction - where it
happens in the middle of a request, inside a timeout, with a cold prompt cache - the orchestrator makes it explicit:

  ensure(cfg, role)    block until the role's model is resident, and the only one of ours: others are unloaded (keep_alive=0), then the model is
                       pre-loaded with EXACTLY the options its requests use (a different num_ctx would make Ollama reload it a second time)
  prefetch(cfg, role)  the same in a background thread, started when a CPU-bound phase begins (gates, the next step's baseline check, a cloud
                       agent working): the load time then hides behind work that does not need the card
  join()               wait for a running prefetch (ensure() does it first)

Nobody has to "trigger" a model that is not on the card: a model is only a name in a request. The conductor (the autopilot) knows which phase
comes next and puts the right model in place; the supervisor is a function it calls at defined points, not an agent that drives the loop.

Never raises: if a swap fails the next request still makes Ollama load the model itself (slower, but the run goes on); the error is logged.
Only models of this flow's roles are touched - anything else resident on the server is left to Ollama.
Off by default (`gpu.swap`); active only when worker and supervisor share one Ollama server and neither is pinned to the CPU (`num_gpu: 0`).
Every swap is appended to tmp/flow/gpu-swaps.jsonl (`flow doctor` summarises it).
"""
import json
import threading
import time

from . import llm
from .util import now

_LOCK = threading.Lock()
_PENDING = {"thread": None}


def mode(cfg):
    v = cfg.get("gpu.swap", "off")
    return "off" if v in (False, None, "", "off", "false", "never", "no") else "on"


def _base(rc):
    return str(rc.get("base_url") or "").rstrip("/").lower()


def same_model(loaded, wanted):
    """Ollama lists 'name:latest' for a model configured as 'name'."""
    loaded, wanted = str(loaded or ""), str(wanted or "")
    return bool(wanted) and bool(loaded) and (loaded == wanted or loaded == wanted + ":latest" or loaded + ":latest" == wanted)


def roles_on_card(cfg):
    """{role: role config} of the roles whose model competes for the VRAM of the worker's Ollama server."""
    worker = llm.role_cfg(cfg, "worker")
    out = {}
    for role in ("worker", "supervisor", "escalation"):
        rc = llm.role_cfg(cfg, role)
        pinned_to_cpu = rc.get("num_gpu") is not None and int(rc["num_gpu"]) == 0
        if rc.get("backend") == "ollama" and rc.get("model") and _base(rc) and _base(rc) == _base(worker) and not pinned_to_cpu:
            out[role] = rc
    return out


def managed(cfg, role=None):
    """True when swapping applies: gpu.swap is on and worker + supervisor compete for one card."""
    if mode(cfg) == "off":
        return False
    roles = roles_on_card(cfg)
    return "worker" in roles and "supervisor" in roles and (role is None or role in roles)


def _log(cfg, rec):
    try:
        cfg.tmp.mkdir(parents=True, exist_ok=True)
        with open(cfg.tmp / "gpu-swaps.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def _wait_gone(rc, names, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not any(same_model(m.get("name"), n) for m in llm.ps(rc) for n in names):
            return True
        time.sleep(0.3)
    return False


def _ensure(cfg, role, say=None):
    out = {"role": role, "model": "", "swapped": False, "sec": 0.0, "unloaded": [], "error": ""}
    roles = roles_on_card(cfg)
    rc = roles.get(role)
    if mode(cfg) == "off" or rc is None or "worker" not in roles or "supervisor" not in roles:
        return out
    out["model"] = rc["model"]
    ours = [r["model"] for r in roles.values()]
    t0 = time.time()
    with _LOCK:
        try:
            want_ctx = int(rc.get("num_ctx") or 0)
            ready, evict = False, []
            for m in llm.ps(rc):
                name = m.get("name", "")
                if same_model(name, rc["model"]):
                    ctx = int(m.get("context_length") or 0)
                    if ctx and want_ctx and ctx != want_ctx:
                        evict.append(name)  # resident with another context: the first request would reload it anyway
                    else:
                        ready = True
                elif any(same_model(name, o) for o in ours):
                    evict.append(name)
            if ready and not evict:
                return out
            for name in evict:
                llm._post(rc, "/api/generate", {"model": name, "keep_alive": 0, "stream": False}, 60)
                out["unloaded"].append(name)
            if evict:
                _wait_gone(rc, evict, float(cfg.get("gpu.unload_wait_sec", 30)))
            if not ready:
                llm._post(rc, "/api/generate", {"model": rc["model"], "stream": False, "keep_alive": rc.get("keep_alive", "10m"),
                                                "options": llm.ollama_options(rc)}, int(cfg.get("gpu.load_timeout_sec", 900)))
            out["swapped"] = True
        except (llm.LLMError, OSError, ValueError) as e:
            out["error"] = str(e)[:300]
    out["sec"] = round(time.time() - t0, 1)
    _log(cfg, {"t": now(), **out})
    if say:
        if out["error"]:
            say(f"GPU: could not make {rc['model']} resident ({out['error']}); the next request will load it itself")
        else:
            say(f"GPU: {role} model {rc['model']} resident in {out['sec']}s" + (f" (unloaded {', '.join(out['unloaded'])})" if out["unloaded"] else ""))
    return out


def join(timeout=None):
    t = _PENDING["thread"]
    if t is not None:
        t.join(timeout)
        if not t.is_alive():
            _PENDING["thread"] = None


def ensure(cfg, role, say=None):
    """Blocking. Returns {role, model, swapped, sec, unloaded, error}; never raises."""
    try:
        join()
        return _ensure(cfg, role, say)
    except Exception as e:  # residency is an optimisation: it must never end a run
        return {"role": role, "model": "", "swapped": False, "sec": 0.0, "unloaded": [], "error": f"{type(e).__name__}: {e}"}


def prefetch(cfg, role, say=None):
    """Start ensure() in the background. True when a prefetch was started."""
    try:
        if not (managed(cfg, role) and cfg.get("gpu.prefetch", True)):
            return False
        join()

        def body():
            try:
                _ensure(cfg, role, say)
            except Exception:
                pass
        t = threading.Thread(target=body, name=f"gpu-prefetch-{role}", daemon=True)
        _PENDING["thread"] = t
        t.start()
        return True
    except Exception:
        return False


def stats(cfg):
    """Summary of tmp/flow/gpu-swaps.jsonl: {count, avg_sec, max_sec, errors}."""
    rows = []
    try:
        for ln in (cfg.tmp / "gpu-swaps.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(ln))
            except ValueError:
                continue
    except OSError:
        pass
    done = [r for r in rows if r.get("swapped") and not r.get("error")]
    secs = [float(r.get("sec") or 0) for r in done]
    return {"count": len(done), "avg_sec": round(sum(secs) / len(secs), 1) if secs else 0.0, "max_sec": max(secs) if secs else 0.0,
            "errors": sum(1 for r in rows if r.get("error"))}


def measure(cfg, say=print):
    """Doctor probe: put the supervisor, then the worker on the card (cold swaps) and report seconds, GPU share and context."""
    res = []
    for role in ("supervisor", "worker"):
        r = ensure(cfg, role)
        rc = roles_on_card(cfg).get(role, {})
        mem = next((m for m in llm.ps(rc) if same_model(m.get("name"), rc.get("model"))), {}) if rc else {}
        size, vram = int(mem.get("size") or 0), int(mem.get("size_vram") or 0)
        res.append({"role": role, "model": r["model"], "sec": r["sec"], "swapped": r["swapped"], "error": r["error"],
                    "gpu_pct": (100 * vram // size) if size else None, "ctx": int(mem.get("context_length") or 0)})
    return res
