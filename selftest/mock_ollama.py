"""Stateful Ollama stand-in for the one-card tests: it remembers WHICH models are resident, like the real server does.

    m = MockOllama(models=("coder", "judge"), loaded=("coder",), chat=lambda body, n: "LGTM", load_delay=0.0, max_loaded=1)
    m.url, m.loaded (name -> context), m.log -> [(kind, model, detail)] in arrival order, m.close()

kind: load (explicit pre-load via /api/generate), unload (keep_alive 0), evict (the server evicted a model to make room, as OLLAMA_MAX_LOADED_MODELS=1
does), implicit-load (a chat request had to load its model itself - exactly what gpu.py is there to avoid), reload (chat with another num_ctx),
chat. /api/ps lists 'name:latest' for a name without a tag, like Ollama.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def tagged(name):
    return name if ":" in name else name + ":latest"


class MockOllama:
    def __init__(self, models=("coder", "judge"), loaded=(), chat=None, load_delay=0.0, max_loaded=1, ctx=32768, chat_delay=0.0):
        self.models, self.max_loaded, self.load_delay, self.chat_delay = list(models), max_loaded, load_delay, chat_delay
        self.loaded = {m: ctx for m in loaded}
        self.log, self.lock, self.chat_fn, self.chats = [], threading.Lock(), chat, 0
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
                    return self._send(200, {"models": [{"name": tagged(m), "digest": "sha256:abcdef0123456789ff"} for m in outer.models]})
                if self.path.endswith("/api/ps"):
                    with outer.lock:
                        return self._send(200, {"models": [{"name": tagged(n), "size": 1000, "size_vram": 600, "context_length": c}
                                                           for n, c in outer.loaded.items()]})
                self._send(404, {"error": "not found"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"))
                name = str(body.get("model", "")).replace(":latest", "")
                if name not in outer.models:
                    return self._send(404, {"error": f"model '{name}' not found"})
                if self.path.endswith("/api/generate"):
                    return self._send(200, outer.generate(name, body))
                if self.path.endswith("/api/chat"):
                    return self._send(200, outer.chat(name, body))
                self._send(404, {"error": "not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def _make_room(self, name):
        while len([m for m in self.loaded if m != name]) >= self.max_loaded:
            victim = next(m for m in self.loaded if m != name)
            del self.loaded[victim]
            self.log.append(("evict", victim, ""))

    def generate(self, name, body):
        with self.lock:
            if body.get("keep_alive") == 0:
                self.loaded.pop(name, None)
                self.log.append(("unload", name, ""))
                return {"done": True, "done_reason": "unload"}
            ctx = int((body.get("options") or {}).get("num_ctx") or 0)
            self.log.append(("load", name, f"num_ctx={ctx} keep_alive={body.get('keep_alive')}"))
            self._make_room(name)
        time.sleep(self.load_delay)
        with self.lock:
            self.loaded[name] = ctx
        return {"done": True, "done_reason": "load"}

    def chat(self, name, body):
        ctx = int((body.get("options") or {}).get("num_ctx") or 0)
        with self.lock:
            if name not in self.loaded:
                self._make_room(name)
                self.log.append(("implicit-load", name, f"num_ctx={ctx}"))
                self.loaded[name] = ctx
            elif ctx and self.loaded[name] != ctx:
                self.log.append(("reload", name, f"num_ctx {self.loaded[name]} -> {ctx}"))
                self.loaded[name] = ctx
            self.chats += 1
            n = self.chats
            self.log.append(("chat", name, ""))
        time.sleep(self.chat_delay)
        text = self.chat_fn(body, n) if self.chat_fn else "LGTM"
        return {"message": {"role": "assistant", "content": text}, "prompt_eval_count": 10, "eval_count": 5}

    def kinds(self, *kinds):
        return [(k, m) for k, m, _ in self.log if not kinds or k in kinds]

    def close(self):
        self.server.shutdown()
        self.server.server_close()
