"""Scripted mock model server: Ollama (/api/chat, /api/tags) and OpenAI-compatible (/chat/completions, /models).

    m = MockLLM(script=[{"calls": [("write_file", {...})]}, {"content": "text"}])   # consumed in order
    m = MockLLM(handler=lambda body, n, flavor: {...})                            # or computed per request
    m.requests -> list of (flavor, body) the server received; m.url -> base url; m.close()

Response dict keys: content, calls=[(name, args_dict)], usage=(tokens_in, tokens_out), status (HTTP status, default 200),
finish (OpenAI finish_reason, e.g. "length" for an answer cut at max_tokens).
The OpenAI flavour is STRICT: assistant tool_calls need id/type/function.arguments(str) and tool messages need
tool_call_id, otherwise it answers HTTP 400 - this validates the wire conversion in llm.py.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class MockLLM:
    def __init__(self, script=None, handler=None, models=("mock",), ps=None):
        self.script, self.handler, self.models = list(script or []), handler, list(models)
        self.ps = ps if ps is not None else []
        self.requests, self.lock = [], threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, obj):
                data = json.dumps(obj).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path.endswith("/api/tags"):
                    return self._send(200, {"models": [{"name": m, "digest": "sha256:abcdef0123456789ff"} for m in outer.models]})
                if self.path.endswith("/api/ps"):
                    return self._send(200, {"models": outer.ps})
                if self.path.endswith("/models"):
                    return self._send(200, {"data": [{"id": m} for m in outer.models]})
                self._send(404, {"error": "not found"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"))
                flavor = "ollama" if self.path.endswith("/api/chat") else "openai"
                err = outer.validate(flavor, body)
                if err:
                    return self._send(400, {"error": err})
                with outer.lock:
                    outer.requests.append((flavor, body))
                    n = len(outer.requests)
                    resp = outer.handler(body, n, flavor) if outer.handler else (outer.script.pop(0) if outer.script else {"content": "(script exhausted)"})
                if resp.get("status", 200) != 200:
                    return self._send(resp["status"], {"error": "scripted failure"})
                self._send(200, outer.render(flavor, resp, n))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def validate(flavor, body):
        if flavor != "openai":
            return None
        for m in body.get("messages", []):
            if m["role"] == "tool" and not m.get("tool_call_id"):
                return "tool message without tool_call_id"
            for c in m.get("tool_calls") or []:
                if not (c.get("id") and c.get("type") == "function" and isinstance(c["function"].get("arguments"), str)):
                    return "malformed assistant tool_call"
        return None

    @staticmethod
    def render(flavor, resp, n):
        calls = resp.get("calls") or []
        if flavor == "ollama":
            msg = {"role": "assistant", "content": resp.get("content", "")}
            if calls:
                msg["tool_calls"] = [{"function": {"name": c[0], "arguments": c[1]}} for c in calls]
            out = {"message": msg}
            if resp.get("usage"):
                out["prompt_eval_count"], out["eval_count"] = resp["usage"]
            return out
        msg = {"role": "assistant", "content": resp.get("content", "") or None}
        if calls:
            msg["tool_calls"] = [{"id": f"call_{n}_{i}", "type": "function", "function": {"name": c[0], "arguments": json.dumps(c[1])}}
                                 for i, c in enumerate(calls)]
        out = {"choices": [{"message": msg, "finish_reason": resp.get("finish", "tool_calls" if calls else "stop")}]}
        if resp.get("usage"):
            out["usage"] = {"prompt_tokens": resp["usage"][0], "completion_tokens": resp["usage"][1]}
        return out

    def last_tool_result(self, i):
        """Content of the last 'tool' message in request number i (0-based)."""
        msgs = self.requests[i][1]["messages"]
        tools = [m for m in msgs if m["role"] == "tool"]
        return tools[-1]["content"] if tools else ""

    def close(self):
        self.server.shutdown()
        self.server.server_close()
