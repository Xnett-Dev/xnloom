"""A scripted model server that speaks the OpenAI API over real HTTP, and a harness that uses it."""
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
import uvicorn

from xnloom.server.app import create_app


class ModelServer:
    """answer(request) -> text, or {"tool": name, "arguments": {...}}, or a list (or any other iterable) of text pieces, or an int
    (an HTTP error). A stream ends early when the client has gone."""

    def __init__(self):
        self.answer, self.requests, self.delay = lambda request: "Hello from the model", [], 0.0
        self.timings = None      # llama.cpp's own measurement of a call ({"prompt_n", "prompt_ms", "predicted_ms"}), sent with the usage
        self.models = [{"id": "test-model", "context_length": 32000}]
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, data, status=200):
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self._json({"data": outer.models})

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path.endswith("/embeddings"):
                    texts = request["input"]
                    return self._json({"data": [{"index": i, "embedding": outer.embed(t)} for i, t in enumerate(texts)]})
                request["authorization"] = self.headers.get("Authorization")
                outer.requests.append(request)
                found = outer.answer(request)
                if isinstance(found, int):
                    return self._json({"error": {"message": "scripted failure"}}, found)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if isinstance(found, dict):
                    calls = found["calls"] if "calls" in found else [found]
                    delta = {"tool_calls": [{"index": i, "id": f"call{i}-{len(outer.requests)}", "type": "function", "function": {
                        "name": c["tool"], "arguments": json.dumps(c["arguments"])}} for i, c in enumerate(calls)]}
                    self._event({"choices": [{"index": 0, "delta": delta}]})
                    reason = "tool_calls"
                else:
                    for piece in [found] if isinstance(found, str) else found:
                        if not self._event({"choices": [{"index": 0, "delta": {"content": piece}}]}):
                            return
                        time.sleep(outer.delay)
                    reason = "stop"
                self._event({"choices": [{"index": 0, "delta": {}, "finish_reason": reason}]})
                self._event({"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 20}, **({"timings": outer.timings} if outer.timings else {})})
                self.wfile.write(b"data: [DONE]\n\n")

            def _event(self, data) -> bool:
                try:
                    self.wfile.write(b"data: " + json.dumps(data).encode() + b"\n\n")
                    self.wfile.flush()
                    return True
                except OSError:
                    return False

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    @staticmethod
    def embed(text):
        """A tiny stand-in for meaning: cars and bicycles are near each other, food is not."""
        groups = (("car", "vehicle", "bicycle", "volvo"), ("food", "pizza", "dinner", "eat"))
        return [1.0 if any(w in text.lower() for w in g) else 0.01 for g in groups]


def last_text(request):
    content = request["messages"][-1].get("content")
    return content if isinstance(content, str) else json.dumps(content)


@pytest.fixture
def model():
    server = ModelServer()
    yield server
    server.http.shutdown()


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XNLOOM_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def cli(home, model, tmp_path):
    """The command line as a user runs it, with its own background server in this test's home."""
    def run(*arguments, given="", expect=0):
        done = subprocess.run([sys.executable, "-m", "xnloom", *arguments], input=given, capture_output=True, text=True, timeout=60, cwd=tmp_path)
        assert done.returncode == expect, done.stdout + done.stderr
        if "--json" in arguments and "chat" in arguments:
            for line in done.stdout.splitlines():
                json.loads(line)
            return done.stdout
        return done.stdout + done.stderr
    yield run
    run("stop")


@pytest.fixture
def harness(home, model):
    from xnloom import config
    from xnloom.server.runtime import Harness
    config.save(config.Config(providers=[config.ProviderConfig("test", "openai-compatible", model.url)]))
    found = Harness()
    yield found
    found.close()


def wait(harness, task_id, *status, seconds=15):
    status = status or ("completed", "partial", "failed", "cancelled", "interrupted")
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        row = harness.store.task(task_id)
        if row["status"] in status:
            return row
        time.sleep(0.02)
    raise AssertionError(f"still {row['status']} after {seconds} s")


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "main.py").write_text("print('one')\n")
    (folder / ".env").write_text("TOKEN=very-secret\n")
    return folder


BASE = "/harness/v1"


class Client(httpx.Client):
    def ok(self, method, path, expect=(200, 201, 202, 204), **kw):
        response = self.request(method, BASE + path, **kw)
        assert response.status_code in expect, response.text
        return response.json() if response.content else None

    def events(self, task_id, after=0, until="finished", within=120):
        """The task's events up to the first of the kind(s) in until; a test that waits for one that never comes fails instead of hanging."""
        out, kinds, deadline = [], {until} if isinstance(until, str) else set(until), time.monotonic() + within
        with self.stream("GET", f"{BASE}/tasks/{task_id}/events", params={"after": after}, timeout=20) as response:
            for line in response.iter_lines():     # the stream says ": still here" while it waits, so the read timeout alone never ends it
                if line.startswith("data: "):
                    out.append(json.loads(line[6:]))
                    if out[-1]["type"] in kinds:
                        return out
                assert time.monotonic() < deadline, f"no {sorted(kinds)} within {within} s; came: {[e['type'] for e in out]}"
        return out

    def say(self, text, session=None, **kw):
        session = session or self.ok("POST", "/sessions", json={})["id"]
        task = self.ok("POST", f"/sessions/{session}/messages", json={"text": text, **kw})
        return session, task["id"]


@pytest.fixture
def server(harness):
    app = uvicorn.Server(uvicorn.Config(create_app(harness, "right-token", terminals=True), host="127.0.0.1", port=0, log_level="error", timeout_graceful_shutdown=1))
    thread = threading.Thread(target=app.run, daemon=True)
    thread.start()
    while not app.started:
        time.sleep(0.01)
    url = f"http://127.0.0.1:{app.servers[0].sockets[0].getsockname()[1]}"
    with Client(base_url=url, headers={"Authorization": "Bearer right-token"}) as client:
        yield client
    harness.close = lambda: None     # the application closed it
    app.should_exit = True
    thread.join(10)
