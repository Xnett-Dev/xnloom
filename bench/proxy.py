"""A measuring proxy between a harness and the model server.

Every harness talks to the same model through this proxy, on 127.0.0.1. It passes each request on unchanged with two
exceptions, both written down in bench/README.md:

- a streamed chat completion asks for the usage at the end (`stream_options.include_usage`), so that every harness is
  measured the same way; it does not change what the model generates;
- requests reach the model server one at a time: one that comes while another is open waits for it (the time it waits
  is recorded). Many servers allow one request per key at a time, and a local model works on one anyway;
- a server that answers 429 or 503 (busy: it is shared, and another client has a request open) is asked again
  every two seconds, for up to ten minutes, instead of passing the 429 on: that is the shared server's doing, not the
  harness's. The time it waited is recorded and left out of the harness's time;
- a request for any other model than the one under test is refused (400) and counted, so that no harness loads a second
  model on a shared server.

The API key of the server is added here; the harnesses never see it. They get a random token of this run as their key, and
the proxy answers nothing without it. It passes on only POST /v1/chat/completions, /v1/completions and /v1/responses (each a
JSON object for the model under test, sent on as it was read and serialised again) and GET /v1/models; every other path, also
with dot segments or encoded characters, is refused.

What is recorded per call: the path, whether it streamed, when it began and ended, the time to the first token, the tokens
in and out (from the server's `usage`), and llama.cpp's `timings` when the server sends them (prompt and generation speed).
"""
from __future__ import annotations

import contextlib
import hmac
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

from bench import responses

ALLOWED = {("POST", "/v1/chat/completions"), ("POST", "/v1/completions"), ("POST", "/v1/responses"), ("GET", "/v1/models")}
BUSY = (429, 503)   # the server is busy, or overloaded: asked again, not passed on
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding", "host", "authorization", "upgrade",
       "proxy-authorization", "te", "trailer", "accept-encoding"}


def _first_token(chunk: dict) -> bool:
    """A streamed chunk that carries generated text, reasoning or a tool call."""
    for choice in chunk.get("choices") or []:
        delta = choice.get("delta") or {}
        if delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning") or delta.get("tool_calls"):
            return True
    return False


def measure_body(body: bytes, streamed: bool) -> dict:
    """Usage and timings from a response body, streamed (server-sent events) or not."""
    out: dict = {}
    chunks = []
    if streamed:
        for line in body.decode("utf-8", "replace").splitlines():
            if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
                try:
                    chunks.append(json.loads(line[5:]))
                except ValueError:
                    continue
    else:
        try:
            chunks.append(json.loads(body))
        except ValueError:
            return out
    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        usage = chunk.get("usage")
        if isinstance(usage, dict) and usage:
            out["tokens_in"] = usage.get("prompt_tokens", usage.get("input_tokens"))
            out["tokens_out"] = usage.get("completion_tokens", usage.get("output_tokens"))
            details = usage.get("prompt_tokens_details") or {}
            if details.get("cached_tokens") is not None:
                out["tokens_cached"] = details["cached_tokens"]
        timings = chunk.get("timings")
        if isinstance(timings, dict) and timings:
            out["prompt_ms"] = timings.get("prompt_ms")
            out["generation_ms"] = timings.get("predicted_ms")
            out["generation_tps"] = timings.get("predicted_per_second")
            out["prompt_tps"] = timings.get("prompt_per_second")
    return out


class Recorder:
    def __init__(self):
        self.lock = threading.Lock()
        self.calls: list[dict] = []
        self.open = 0          # requests that have not been recorded yet

    def begin(self) -> None:
        with self.lock:
            self.open += 1

    def end(self) -> None:
        with self.lock:
            self.open -= 1

    def add(self, row: dict) -> None:
        with self.lock:
            self.calls.append(row)

    def take(self, wait: float = 10) -> list[dict]:
        """The calls since the last take. A harness can end before the proxy has recorded its last answer; that is waited for."""
        until = time.monotonic() + wait
        while self.open and time.monotonic() < until:
            time.sleep(0.05)
        with self.lock:
            calls, self.calls = self.calls, []
        return calls


class Proxy:
    """Start with `Proxy(upstream, key, model).start()`; `base_url` is what the harnesses get."""

    def __init__(self, upstream: str, key: str | None, model: str, timeout: float = 1800, patience: float = 600):
        self.upstream, self.key, self.model, self.patience = upstream.rstrip("/"), key, model, patience
        self.token = secrets.token_urlsafe(24)   # the harnesses' key: only for this run, and only for this proxy
        self.inject_usage = True
        self.dump = None                 # a folder: every request body and answer is kept there (for tests and for finding faults)
        self.recorder = Recorder()
        self.one = threading.Lock()      # one request at a time to the model server
        self.http = httpx.Client(timeout=httpx.Timeout(timeout, connect=30), trust_env=False)
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):   # quiet
                pass

            def do_GET(self):
                proxy.handle(self, "GET")

            def do_POST(self):
                proxy.handle(self, "POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def start(self) -> Proxy:
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.http.close()

    @contextlib.contextmanager
    def _open(self, method: str, url: str, row: dict, **request):
        """The server's answer, asked again while it is busy (429, 503). Sets row["began"] to the start of the request that was taken."""
        first, row["busy_from"] = time.monotonic(), time.time()
        while True:
            row["began"], row["_began"] = time.time(), time.monotonic()
            answer = self.http.send(self.http.build_request(method, url, **request), stream=True)
            if answer.status_code not in BUSY or time.monotonic() - first > self.patience:
                break
            answer.read()
            answer.close()
            row["busy_retries"] = row.get("busy_retries", 0) + 1
            time.sleep(2)
        row["busy_ms"] = round((row["_began"] - first) * 1000)
        try:
            yield answer
        finally:
            answer.close()

    def check(self, method: str, target: str, authorization: str | None, body: bytes) -> tuple[int, str, str, dict | None]:
        """Whether a request may go on: (0, path, "", data) when it may, else (status, path, why, data)."""
        path, _, query = target.partition("?")
        if (method, path) not in ALLOWED or (query and path != "/v1/models"):
            return 404, path, "not a path of this proxy", None
        if not hmac.compare_digest((authorization or "").encode(), f"Bearer {self.token}".encode()):
            return 401, path, "the key of this run is missing or wrong", None
        if method == "GET":
            return 0, path, "", None
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return 400, path, "the request is not a JSON object", None
        if data.get("model") != self.model:
            return 400, path, f"only {self.model} may be used in this benchmark", data
        return 0, path, "", data

    def handle(self, handler: BaseHTTPRequestHandler, method: str) -> None:
        self.recorder.begin()
        try:
            # The request is read at once, also when it has to wait for its turn: a client whose request is not read can
            # stall on writing it.
            try:
                length = min(int(handler.headers.get("Content-Length") or 0), 64 * 1024 * 1024)
            except ValueError:
                length = 0
            body = handler.rfile.read(length) if length else b""
            status, path, why, data = self.check(method, handler.path, handler.headers.get("Authorization"), body)
            if status:
                row = {"path": path[:200], "arrived": time.time(), "began": time.time(), "ended": time.time(), "status": status,
                       "queued_ms": 0, "refused": why}
                if isinstance(data, dict) and "model" in data:
                    row["refused_model"] = str(data["model"])[:200]
                self.recorder.add(row)
                self._reply(handler, status, {"error": {"message": why, "type": "invalid_request_error"}})
                return
            if method == "POST":
                waited = time.monotonic()
                with self.one:
                    self.forward(handler, method, path, data, round((time.monotonic() - waited) * 1000))
            else:
                self.forward(handler, method, path, None)
        finally:
            self.recorder.end()

    def forward(self, handler: BaseHTTPRequestHandler, method: str, path: str, data: dict | None, queued_ms: int = 0) -> None:
        body = json.dumps(data).encode() if data is not None else b""
        row = {"path": path, "arrived": time.time() - queued_ms / 1000, "began": time.time(), "streamed": False, "status": None,
               "queued_ms": queued_ms}
        if path == "/v1/responses":
            self._responses(handler, data, row)
            return
        if self.inject_usage and isinstance(data, dict) and data.get("stream") and path == "/v1/chat/completions":
            options = data.setdefault("stream_options", {}) if isinstance(data.get("stream_options", {}), dict) else None
            if options is not None and "include_usage" not in options:
                options["include_usage"] = True
                body = json.dumps(data).encode()
        row["streamed"] = bool(isinstance(data, dict) and data.get("stream"))
        headers = {"Content-Type": "application/json", "Accept": handler.headers.get("Accept") or "*/*"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        row["_began"] = time.monotonic()
        kept = bytearray()
        try:
            with self._open(method, self.upstream + path[3:], row, content=body or None, headers=headers) as answer:
                row["status"] = answer.status_code
                handler.send_response(answer.status_code)
                for key, value in answer.headers.items():
                    if key.lower() not in HOP:
                        handler.send_header(key, value)
                handler.send_header("Connection", "close")      # the end of the answer is the end of the connection, as simple as it gets
                handler.close_connection = True
                handler.end_headers()
                pending = b""
                for piece in answer.iter_bytes():
                    if not piece:
                        continue
                    kept += piece
                    if "ttft_ms" not in row and row["streamed"]:
                        pending += piece
                        *lines, pending = pending.split(b"\n")
                        for line in lines:
                            if line.startswith(b"data:") and line[5:].strip() not in (b"", b"[DONE]"):
                                try:
                                    if _first_token(json.loads(line[5:])):
                                        row["ttft_ms"] = round((time.monotonic() - row["_began"]) * 1000)
                                        break
                                except ValueError:
                                    pass
                    handler.wfile.write(piece)
                    handler.wfile.flush()
        except (httpx.HTTPError, OSError) as exc:
            row["error"] = f"{type(exc).__name__}: {exc}"[:300]
            if row["status"] is None:
                try:
                    self._reply(handler, 502, {"error": {"message": f"the model server could not be reached: {exc}"}})
                except OSError:
                    pass
        row["ended"] = time.time()
        row["ms"] = round((time.monotonic() - row.pop("_began")) * 1000)
        if not row["streamed"] and row.get("status") == 200 and path.endswith(("/chat/completions", "/completions", "/responses")):
            row["ttft_ms"] = None     # not streamed: the first token cannot be seen
        if path.endswith(("/chat/completions", "/completions", "/responses")):
            row.update(measure_body(bytes(kept), row["streamed"]))
        self._keep(row, body, bytes(kept))
        self.recorder.add(row)

    def _keep(self, row: dict, request: bytes, answer: bytes) -> None:
        if self.dump is None:
            return
        self.dump.mkdir(parents=True, exist_ok=True)
        name = f"{row['began']:.3f}-{row['path'].strip('/').replace('/', '-')}"
        (self.dump / f"{name}.request").write_bytes(request)
        (self.dump / f"{name}.answer").write_bytes(answer)

    def _responses(self, handler: BaseHTTPRequestHandler, data: dict, row: dict) -> None:
        """A Responses request, answered from a streamed chat completion (bench/responses.py)."""
        chat, custom = responses.request_to_chat(data)
        stream = responses.Stream(self.model, custom)
        row.update(streamed=True, translated="responses")
        headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {self.key}"} if self.key else {})}
        row["_began"] = time.monotonic()
        kept = bytearray()
        started = False

        def send(raw: bytes) -> None:
            if raw:
                handler.wfile.write(raw)
                handler.wfile.flush()
        try:
            with self._open("POST", self.upstream + "/chat/completions", row, json=chat, headers=headers) as answer:
                row["status"] = answer.status_code
                if answer.status_code != 200:
                    text = answer.read()
                    self._reply(handler, answer.status_code, {"error": {"message": text.decode("utf-8", "replace")[:2000]}})
                    row["error"] = text.decode("utf-8", "replace")[:300]
                else:
                    handler.send_response(200)
                    handler.send_header("Content-Type", "text/event-stream")
                    handler.send_header("Connection", "close")      # the end of the answer is the end of the connection, as simple as it gets
                    handler.close_connection = True
                    handler.end_headers()
                    started = True
                    send(stream.start())
                    for line in answer.iter_lines():
                        kept += line.encode() + b"\n"
                        if not line.startswith("data:") or line[5:].strip() in ("", "[DONE]"):
                            continue
                        try:
                            chunk = json.loads(line[5:])
                        except ValueError:
                            continue
                        if "ttft_ms" not in row and _first_token(chunk):
                            row["ttft_ms"] = round((time.monotonic() - row["_began"]) * 1000)
                        send(stream.chunk(chunk))
                    send(stream.finish())
        except (httpx.HTTPError, OSError) as exc:
            row["error"] = f"{type(exc).__name__}: {exc}"[:300]
            try:
                if started:
                    send(stream.fail(str(exc)))
                else:
                    self._reply(handler, 502, {"error": {"message": f"the model server could not be reached: {exc}"}})
            except OSError:
                pass
        row["ended"] = time.time()
        row["ms"] = round((time.monotonic() - row.pop("_began")) * 1000)
        row.update(measure_body(bytes(kept), True))
        self._keep(row, json.dumps(data).encode(), bytes(kept))
        self.recorder.add(row)

    @staticmethod
    def _reply(handler, status: int, data: dict) -> None:
        raw = json.dumps(data).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)


def _length(spans: list[tuple[float, float]]) -> float:
    """Seconds covered by at least one of the spans."""
    total, start, end = 0.0, None, None
    for a, b in sorted(spans):
        if end is None or a > end:
            total += (end - start) if end is not None else 0
            start, end = a, b
        else:
            end = max(end, b)
    return total + ((end - start) if end is not None else 0)


def _busy_spans(calls: list[dict]) -> list[tuple[float, float]]:
    return [(c["busy_from"], c["began"]) for c in calls if c.get("busy_ms")]


def _model_seconds(calls: list[dict]) -> float:
    """Seconds in which a request to the model was open or waiting for its turn (overlapping calls count once), less the time in
    which the shared server was busy with other clients."""
    spans = [(c["began"], c["ended"]) for c in calls if c.get("ended")]
    spans += [(c["arrived"], c["arrived"] + c["queued_ms"] / 1000) for c in calls if c.get("queued_ms")]
    busy = _busy_spans(calls)
    return _length(spans + busy) - _length(busy)


def summarise(calls: list[dict]) -> dict:
    """The numbers of a case from the proxy's calls: model calls, tokens, time in the model, speed and first token."""
    gen = sorted((c for c in calls if c["path"].endswith(("/chat/completions", "/completions", "/responses")) and c.get("status") == 200),
                 key=lambda c: c["began"])
    tps = sorted(c["generation_tps"] for c in gen if c.get("generation_tps"))
    ttft = [c["ttft_ms"] for c in gen if c.get("ttft_ms") is not None]
    return {
        "model_calls": len(gen),
        "failed_model_calls": sum(1 for c in calls if c.get("status") not in (200, None) or c.get("error")),
        "refused_other_model": sorted({c["refused_model"] for c in calls if c.get("refused_model")}),
        "tokens_in": sum(c.get("tokens_in") or 0 for c in gen),
        "tokens_out": sum(c.get("tokens_out") or 0 for c in gen),
        "tokens_cached": sum(c.get("tokens_cached") or 0 for c in gen),
        "model_seconds": round(_model_seconds(calls), 3),
        "generation_tps": round(tps[len(tps) // 2], 1) if tps else None,
        "first_token_ms": sorted(ttft)[len(ttft) // 2] if ttft else None,      # median over the calls
        "first_call_first_token_ms": ttft[0] if ttft else None,
        "usage_missing": sum(1 for c in gen if c.get("tokens_out") is None),
        "busy_seconds": round(_length(_busy_spans(calls)), 3),
    }


def main() -> None:
    """Run the proxy alone, for trying a harness by hand: prints the address, and every call as a line of JSON."""
    import os
    import sys
    proxy = Proxy(os.environ["BENCH_URL"], os.environ.pop("BENCH_KEY", None), os.environ["BENCH_MODEL"])
    proxy.start()
    print(f"{proxy.base_url} key {proxy.token}", file=sys.stderr, flush=True)
    try:
        while True:
            time.sleep(1)
            for call in proxy.recorder.take():
                print(json.dumps(call), flush=True)
    except KeyboardInterrupt:
        proxy.stop()


if __name__ == "__main__":
    main()
