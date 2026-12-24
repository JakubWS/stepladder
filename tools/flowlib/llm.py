"""LLM clients (stdlib only). One canonical message format, three wire backends:

  ollama  - POST {base_url}/api/chat            (local worker, native tools)
  openai  - POST {base_url}/chat/completions    (Qwen4 Max via DashScope-compatible API, vLLM, LM Studio, llama.cpp, ...)
  cli     - spawn a command with the prompt      (text only; e.g. an external reviewer CLI)

Canonical messages:
  {"role": "system"|"user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "arguments": dict}]}
  {"role": "tool", "id": str, "name": str, "content": str}

API keys are read from the environment variable named in `api_key_env`; they are never logged or stored.
"""
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request

from . import proc


class LLMError(Exception):
    pass


_USAGE = {"path": None}
SUPERVISOR_ROLES = ("supervisor", "escalation", "reviewer")


def set_usage_log(path):
    """Enable token metering: every model call appends one JSON line (role, purpose, model, tokens in/out)."""
    _USAGE["path"] = path


def _est(n_chars):
    return max(1, n_chars // 4)


def _record(rc, messages, content, prompt_tokens=None, completion_tokens=None, t0=None):
    """Build the usage dict of a call (exact from the API, else ~4 chars/token) and log it when metering is on."""
    exact = prompt_tokens is not None and completion_tokens is not None
    if not exact:
        prompt_tokens = _est(sum(len(m.get("content") or "") for m in messages))
        completion_tokens = _est(len(content or ""))
    ms = max(1, int((time.time() - t0) * 1000)) if t0 else 0
    usage = {"in": int(prompt_tokens), "out": int(completion_tokens), "exact": exact, "ms": ms}
    path = _USAGE["path"]
    if path:
        rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "role": rc.get("_role", "?"), "purpose": rc.get("_purpose", ""),
               "model": rc.get("model", ""), **usage}
        try:
            os.makedirs(os.path.dirname(str(path)), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            pass
    return usage


THINK_RX = re.compile(r"<think>.*?</think>", re.S | re.I)


def strip_think(text):
    """Remove reasoning blocks (<think>...</think>; also a dangling '...</think>' prefix) from model output."""
    text = THINK_RX.sub("", text or "")
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    return text.strip() if "<think>" not in text else text


def read_usage(path):
    rows = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for ln in f:
                try:
                    rows.append(json.loads(ln))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def supervisor_tokens(path):
    return sum(r["in"] + r["out"] for r in read_usage(path) if r.get("role") in SUPERVISOR_ROLES)


def _check_budget(rc):
    """Hard stop for headless supervisor spending: supervisor.budget_tokens (0 = unlimited)."""
    limit = int(rc.get("budget_tokens") or 0)
    if limit and rc.get("_role") in SUPERVISOR_ROLES and _USAGE["path"] and supervisor_tokens(_USAGE["path"]) >= limit:
        raise LLMError(f"supervisor token budget exhausted ({limit} tokens; raise supervisor.budget_tokens or finish by hand)")


def role_cfg(cfg, role):
    """Resolve the settings block of a role. 'escalation' inherits the supervisor block."""
    if role == "escalation":
        base = dict(cfg.data["supervisor"])
        base.update({k: v for k, v in cfg.data["escalation"].items() if k not in ("enabled",)})
        base["_role"] = "escalation"
        base["_cwd"] = str(cfg.root)
        return base
    out = dict(cfg.data[role])
    out["_role"] = role
    out["_cwd"] = str(cfg.root)  # a CLI backend runs in the project, wherever `flow --root ...` was started from
    return out


def configured(rc):
    if rc.get("backend") == "cli":
        return bool(rc.get("cmd"))
    return bool(rc.get("base_url")) and bool(rc.get("model"))


def _headers(rc):
    h = {"Content-Type": "application/json"}
    env = rc.get("api_key_env") or ""
    if env and os.environ.get(env):
        h["Authorization"] = "Bearer " + os.environ[env]
    return h


def _post(rc, path, body, timeout):
    url = rc["base_url"].rstrip("/") + path
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=_headers(rc))
    last = None
    for delay in (0, 5, 20, 60):
        if delay:
            time.sleep(delay)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = LLMError(f"HTTP {e.code} from {rc['base_url']}: {e.read().decode('utf-8', 'replace')[:300]}")
            if e.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException) as e:
            raise LLMError(f"cannot reach {rc['base_url']}: {e}")
        except ValueError as e:
            raise LLMError(f"non-JSON response from {rc['base_url']}: {e}")
    raise last


def _to_ollama(messages):
    out = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content") or "",
                        "tool_calls": [{"function": {"name": c["name"], "arguments": c["arguments"]}}
                                       for c in m["tool_calls"]]})
        elif m["role"] == "tool":
            out.append({"role": "tool", "content": m["content"], "tool_name": m.get("name", "")})
        else:
            out.append({"role": m["role"], "content": m.get("content") or ""})
    return out


def _to_openai(messages):
    out = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content") or None,
                        "tool_calls": [{"id": c["id"], "type": "function",
                                        "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                                       for c in m["tool_calls"]]})
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m.get("id", ""), "content": m["content"]})
        else:
            out.append({"role": m["role"], "content": m.get("content") or ""})
    return out


def _args(a):
    if isinstance(a, str):
        try:
            a = json.loads(a)
        except ValueError:
            return {}
    return a if isinstance(a, dict) else {}


def ollama_options(rc):
    """The `options` of an Ollama request. ONE place builds them for chat AND for gpu.py's pre-load: Ollama reloads a resident model
    when a request's runner options (num_ctx, num_gpu) differ from the loaded ones, so a pre-load with other options would be wasted."""
    opts = {"num_ctx": rc.get("num_ctx", 32768), "temperature": rc.get("temperature", 0.2),
            "top_p": rc.get("top_p", 0.9), "top_k": rc.get("top_k", 20),
            "repeat_penalty": rc.get("repeat_penalty", 1.05), "num_predict": rc.get("num_predict", 6000)}
    if rc.get("seed") is not None:
        opts["seed"] = int(rc["seed"])
    if rc.get("num_gpu") is not None:  # 0 = keep this model on the CPU / in RAM (see gpu.py, strategy 'cpu_supervisor')
        opts["num_gpu"] = int(rc["num_gpu"])
    return opts


_THINK_WARNED = set()
_NO_EFFORT = set()  # (base_url, model) of engines that answered HTTP 400 to reasoning_effort


def chat(rc, messages, tools=None):
    """Send messages, return {"content": str, "tool_calls": [{"id","name","arguments"}]}."""
    backend = rc.get("backend")
    timeout = int(rc.get("request_timeout_sec") or rc.get("timeout_sec") or 600)
    _check_budget(rc)
    t0 = time.time()
    if backend == "ollama":
        body = {"model": rc["model"], "messages": _to_ollama(messages), "stream": False,
                "keep_alive": rc.get("keep_alive", "3h"), "options": ollama_options(rc)}
        if rc.get("think") is not None:  # reasoning models: true/false, or "low"|"medium"|"high" (gpt-oss); others answer HTTP 400
            body["think"] = rc["think"]
        if tools:
            body["tools"] = tools
        try:
            data = _post(rc, "/api/chat", body, timeout)
        except LLMError as e:
            if "think" not in body or not str(e).startswith("HTTP 400") or "think" not in str(e).lower():
                raise
            # this model does not take that `think` value (a level like "medium" is for gpt-oss; others want true/false or nothing): ask without it
            body.pop("think")
            if rc.get("model") not in _THINK_WARNED:
                _THINK_WARNED.add(rc.get("model"))
                print(f"WARN: {rc.get('model')} rejected think={rc.get('think')!r}; asking without it (set `think` for this role to true/false/null)", flush=True)
            data = _post(rc, "/api/chat", body, timeout)
        msg = data.get("message", {})
        calls = [{"id": f"c{i}", "name": c["function"]["name"], "arguments": _args(c["function"].get("arguments"))}
                 for i, c in enumerate(msg.get("tool_calls") or [])]
        content = strip_think(msg.get("content") or "")
        usage = _record(rc, messages, content, data.get("prompt_eval_count"), data.get("eval_count"), t0)
        return {"content": content, "tool_calls": calls, "usage": usage}
    if backend == "openai":
        body = {"model": rc["model"], "messages": _to_openai(messages),
                "temperature": rc.get("temperature", 0.2), "max_tokens": rc.get("max_tokens") or rc.get("num_predict") or 4096}  # a coder moved to an OpenAI-compatible engine keeps its num_predict
        if tools:
            body["tools"] = tools
        engine = (rc.get("base_url"), rc.get("model"))
        if rc.get("reasoning_effort") and engine not in _NO_EFFORT:  # reasoning models: "none"|"low"|"medium"|"high"
            body["reasoning_effort"] = rc["reasoning_effort"]
        try:
            data = _post(rc, "/chat/completions", body, timeout)
        except LLMError as e:
            if "reasoning_effort" not in body or not str(e).startswith("HTTP 400"):
                raise
            # the same request without the field: when THAT works, the engine does not take it (remembered); else the 400 had
            # another cause and that error is raised
            body.pop("reasoning_effort")
            data = _post(rc, "/chat/completions", body, timeout)
            _NO_EFFORT.add(engine)
            print(f"WARN: {rc.get('model')} rejected reasoning_effort={rc.get('reasoning_effort')!r}; asking without it from now on", flush=True)
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise LLMError("unexpected response shape: " + json.dumps(data)[:300])
        calls = [{"id": c.get("id") or f"c{i}", "name": c["function"]["name"], "arguments": _args(c["function"].get("arguments"))}
                 for i, c in enumerate(msg.get("tool_calls") or [])]
        use = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        content = strip_think(msg.get("content") or "")
        usage = _record(rc, messages, content, use.get("prompt_tokens"), use.get("completion_tokens"), t0)
        finish = str(data["choices"][0].get("finish_reason") or "")  # "length" = cut off at max_tokens / the context end
        return {"content": content, "tool_calls": calls, "usage": usage, "finish": finish}
    if backend == "cli":
        out = strip_think(_cli(rc, messages))
        return {"content": out, "tool_calls": [], "usage": _record(rc, messages, out, t0=t0)}
    raise LLMError(f"unknown backend {backend!r}")


def _cli(rc, messages):
    prompt = "\n\n".join(m["content"] for m in messages if m.get("content"))
    via = rc.get("prompt_via", "arg")
    cmd = [c.replace("{prompt}", prompt) for c in rc["cmd"]] if via == "arg" else stdin_argv(rc["cmd"])
    timeout = int(rc.get("timeout_sec", 600))
    cwd = rc.get("_cwd") or os.getcwd()
    if via == "arg" and proc.cmd_wrapper_problem(cmd):
        raise LLMError(proc.cmd_wrapper_problem(cmd))
    for _ in range(int(rc.get("retries", 3))):
        if via == "arg":
            code, out = proc.run(cmd, cwd, timeout, None)
        else:
            code, out = _cli_stdin(rc, cmd, prompt, cwd=cwd)
        if code == 0:
            return out
        if "429" in out or "rate limit" in out.lower():
            time.sleep(int(rc.get("retry_sleep_sec", 70)))
            continue
        raise LLMError(f"cli exit={code}: {out[-300:]}")
    raise LLMError("cli failed after retries (rate limit?)")


def stdin_argv(cmd):
    """The argv of a CLI that reads its prompt on stdin: an argument that is the `{prompt}` placeholder (left over from a preset made for
    `prompt_via: arg`) is dropped together with the flag in front of it (`-p {prompt}`); the literal text "{prompt}" is never sent."""
    out = []
    for a in cmd:
        if "{prompt}" in a:
            if out and out[-1].startswith("-") and a == "{prompt}":
                out.pop()
            continue
        out.append(a)
    return out


def _cli_stdin(rc, cmd, prompt, cwd=None, env=None):
    """Run `cmd` with `prompt` on stdin. Through proc.run like every other child: `gemini` resolves to `gemini.cmd` on Windows, the process TREE is
    killed on a timeout (exit 124), it runs in the project directory."""
    return proc.run(stdin_argv(cmd), cwd or rc.get("_cwd") or os.getcwd(), int(rc.get("timeout_sec", 600)), env, input_text=prompt)


def ask(cfg, role, system, user, purpose=""):
    """Single-shot text completion for supervisor-style roles. `purpose` labels the call in the token meter."""
    rc = role_cfg(cfg, role)
    rc["_purpose"] = purpose
    if not configured(rc):
        raise LLMError(f"role '{role}' is not configured (AGENT/flow.json: {role}.base_url/model or cmd)")
    from . import gpu  # local import: gpu.py uses this module
    gpu.ensure(cfg, role)  # one model at a time on the card: make the role's model resident first (no-op unless gpu.swap is on)
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    return chat(rc, msgs)["content"].strip()


def ps(rc):
    """Loaded Ollama models: [{name, size, size_vram, context_length}] ([] on any problem or non-ollama backend)."""
    if rc.get("backend") != "ollama" or not rc.get("base_url"):
        return []
    try:
        req = urllib.request.Request(rc["base_url"].rstrip("/") + "/api/ps", headers=_headers(rc))
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8")).get("models", [])
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
        return []


def model_digest(rc):
    """Ollama digest of the configured model ('' if unknown) - stamped into attempt records for reproducibility."""
    if rc.get("backend") != "ollama" or not rc.get("base_url"):
        return ""
    try:
        req = urllib.request.Request(rc["base_url"].rstrip("/") + "/api/tags", headers=_headers(rc))
        with urllib.request.urlopen(req, timeout=10) as r:
            for m in json.loads(r.read().decode("utf-8")).get("models", []):
                if m.get("name") in (rc["model"], rc["model"] + ":latest"):
                    return str(m.get("digest", ""))[:16]
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
        pass
    return ""


def ping(rc):
    """(ok, message). For ollama also checks that the model exists."""
    if rc.get("backend") == "cli":
        return (bool(rc.get("cmd")), "cli command configured" if rc.get("cmd") else "no cmd")
    if not rc.get("base_url"):
        return False, "base_url empty"
    try:
        if rc["backend"] == "ollama":
            req = urllib.request.Request(rc["base_url"].rstrip("/") + "/api/tags", headers=_headers(rc))
            with urllib.request.urlopen(req, timeout=10) as r:
                names = [m.get("name", "") for m in json.loads(r.read().decode("utf-8")).get("models", [])]
            want = rc["model"]
            if want in names or f"{want}:latest" in names:
                return True, f"ollama up, model {want} present"
            return False, f"ollama up but model '{want}' missing (have: {', '.join(names[:6]) or 'none'})"
        req = urllib.request.Request(rc["base_url"].rstrip("/") + "/models", headers=_headers(rc))
        with urllib.request.urlopen(req, timeout=10):
            return True, "endpoint reachable"
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False, f"endpoint reachable but authentication failed (HTTP {e.code}) - check {rc.get('api_key_env') or 'api_key_env'}"
        return (e.code == 404), f"endpoint answered HTTP {e.code}"
    except (urllib.error.URLError, OSError, ValueError) as e:
        return False, f"unreachable: {e}"
