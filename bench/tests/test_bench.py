"""The benchmark's own parts, without a model: the adapters read output the harnesses really wrote (bench/tests/samples, from a
smoke run, with the paths and the model's name replaced, and Codex's request without its metadata of the session), the proxy measures a real stream, and the Responses translation
turns a real Codex request and a real streamed answer into what each side expects."""
from __future__ import annotations

import json
import socket
import subprocess
from pathlib import Path

import pytest

from bench import responses, table
from bench.adapters import ADAPTERS
from bench.adapters.aider import last_answer
from bench.adapters.base import Context
from bench.proxy import _length, _model_seconds, measure_body, summarise
from bench.run import combine, not_applicable

SAMPLES = Path(__file__).parent / "samples"


def sample(name: str) -> str:
    return (SAMPLES / name).read_text()


def context(tmp_path: Path) -> Context:
    return Context(folder=tmp_path, home=tmp_path / "home", cache=tmp_path / "cache", base_url="http://127.0.0.1:9/v1", model="model-under-test")


def test_xnloom_reads_answer_tokens_and_tools(tmp_path):
    turn = ADAPTERS["xnloom"](tmp_path).parse(context(tmp_path), sample("xnloom-fix-a-bug.jsonl"), "")
    assert "test" in turn.answer.lower() and not turn.error
    assert turn.tokens_in > 1000 and turn.tokens_out > 10
    assert turn.tool_calls >= 2


def test_xnloom_failed_task_is_an_error(tmp_path):
    finished = {"seq": 9, "type": "finished", "data": {"status": "failed", "answer": "", "reason": "the model server could not be reached"}}
    turn = ADAPTERS["xnloom"](tmp_path).parse(context(tmp_path), json.dumps(finished), "")
    assert turn.error.startswith("failed")


def test_opencode_reads_answer_tokens_tools_and_session(tmp_path):
    ctx = context(tmp_path)
    turn = ADAPTERS["opencode"](tmp_path).parse(ctx, sample("opencode-fix-a-bug.jsonl"), "")
    assert turn.answer and not turn.error
    assert turn.tool_calls >= 2 and turn.tokens_out > 10
    assert ctx.state["session"].startswith("ses_")
    command = ADAPTERS["opencode"](tmp_path).command(ctx, "next", new_session=False)
    assert command[-3:] == ["--session", ctx.state["session"], "next"]


def test_codex_reads_answer_tokens_tools_and_thread(tmp_path):
    ctx = context(tmp_path)
    turn = ADAPTERS["codex"](tmp_path).parse(ctx, sample("codex-fix-a-bug.jsonl"), "")
    assert turn.answer and not turn.error
    assert turn.tool_calls >= 1 and turn.tokens_in > 1000
    assert ctx.state["session"]
    command = ADAPTERS["codex"](tmp_path).command(ctx, "next", new_session=False)
    assert command[1:4] == ["exec", "resume", "--json"] and ctx.state["session"] in command


def test_aider_reads_the_last_answer_of_its_history(tmp_path):
    history = sample("aider-conversation.history.md")
    assert "47" in last_answer(history)
    assert not last_answer(history).startswith(">")
    (tmp_path / ".aider.chat.history.md").write_text(sample("aider-fix-a-bug.history.md"))
    turn = ADAPTERS["aider"](tmp_path).parse(context(tmp_path), sample("aider-fix-a-bug.stdout.txt"), "")
    assert "price.py" in turn.answer and not turn.error
    assert turn.tokens_in > 100 and turn.tokens_out > 5
    assert turn.tool_calls is None


def test_aider_without_history_has_no_answer(tmp_path):
    turn = ADAPTERS["aider"](tmp_path).parse(context(tmp_path), "litellm.APIError: the server is gone\n", "")
    assert turn.answer == "" and "APIError" in turn.error


def test_measure_a_real_stream():
    found = measure_body(sample("chat-stream-tool-call.sse").encode(), True)
    assert found["tokens_in"] > 0 and found["tokens_out"] > 0
    assert found["generation_tps"] > 0 and found["prompt_ms"] > 0


def test_model_time_counts_overlap_once_and_leaves_out_busy_waits():
    calls = [{"path": "/v1/chat/completions", "status": 200, "arrived": 10, "began": 10, "ended": 14, "queued_ms": 0},
             {"path": "/v1/chat/completions", "status": 200, "arrived": 11, "began": 14, "ended": 16, "queued_ms": 3000},
             {"path": "/v1/chat/completions", "status": 200, "arrived": 20, "busy_from": 20, "began": 25, "ended": 26, "queued_ms": 0, "busy_ms": 5000}]
    assert _length([(0, 2), (1, 3), (5, 6)]) == 4
    assert _model_seconds(calls) == 7          # 10-16 and 25-26; the wait for the busy server (20-25) is not model time
    measured = summarise(calls)
    assert measured["model_calls"] == 3 and measured["busy_seconds"] == 5


@pytest.mark.parametrize("exit_code,error", [(-9, "still running after 120 s"), (1, ""), (0, "incomplete stream")])
def test_partial_stdout_does_not_pass_warmup_or_a_case(tmp_path, monkeypatch, exit_code, error):
    from types import SimpleNamespace
    from bench import run

    adapter = ADAPTERS["xnloom"](tmp_path)
    proxy = SimpleNamespace(base_url="http://127.0.0.1:9/v1", token="test", recorder=SimpleNamespace(take=lambda: []))
    bench = run.Bench(tmp_path, tmp_path, proxy, "example", 120)
    (tmp_path / "logs" / adapter.name).mkdir(parents=True)
    monkeypatch.setattr(run, "make_folder", lambda path, files: path.mkdir(parents=True))
    row = {"exit": exit_code, "answer": "ready", "error": error, "reported_tokens_in": None,
           "reported_tokens_out": None, "tool_calls": None}
    monkeypatch.setattr(bench, "turn", lambda *args: (row, 0.043))
    assert not bench.warm_up(adapter)["ok"]
    case = SimpleNamespace(name="echo", category="chat", folder=False, mode="read", turns=["say ready"],
                           check=lambda folder, answers: None)
    result = bench.run(adapter, case, 1)
    assert result["status"] == "fail" and result["turns"][0]["answer"] == "ready"
    assert (error or "status 1") in result["why"]


def test_short_calls_keep_millisecond_precision():
    calls = [{"path": "/v1/chat/completions", "status": 200, "arrived": 2, "busy_from": 2,
              "began": 2.014, "ended": 2.045, "busy_ms": 14}]
    measured = summarise(calls)
    assert measured["model_seconds"] == 0.031 and measured["busy_seconds"] == 0.014
    run = {"harness": "h", "case": "c", "category": "chat", "status": "pass", "why": "", **measured}
    assert combine([run])["model_seconds"] == 0.031


@pytest.mark.parametrize("name", ["xnloom-session", "xnloom-session-b"])
def test_project_session_adapters_keep_scope_and_resume(tmp_path, name):
    from bench.adapters import EXTRA
    adapter = EXTRA[name](tmp_path)
    ctx = context(tmp_path)
    for mode in ("read", "auto"):
        ctx.read_only = mode == "read"
        assert adapter.command(ctx, "-prompt", new_session=True) == [
            str(tmp_path / name / "bin/xnloom"), "chat", "--json", "--folder", str(tmp_path), "--session-mode", mode, "--", "-prompt"]
    assert "--session " in adapter.command(ctx, "again", new_session=False)[2]
    ctx.has_folder = False
    assert "--no-folder" in adapter.command(ctx, "hello", new_session=True)[2]


def test_responses_request_becomes_a_chat_request():
    request = json.loads(sample("codex-responses-request.json"))
    chat, custom = responses.request_to_chat(request)
    assert chat["stream"] and chat["messages"][0]["role"] == "system"
    assert sum(m["role"] == "system" for m in chat["messages"]) == 1
    names = {t["function"]["name"] for t in chat["tools"]}
    assert "exec_command" in names and "web_search" not in names       # a hosted tool cannot run in a chat completion
    assert all(t["type"] == "function" for t in chat["tools"])
    assert chat["messages"][-1]["role"] in ("user", "tool")


def test_tool_calls_and_their_results_go_back_in_order():
    chat, _ = responses.request_to_chat({"model": "m", "input": [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "fix it"}]},
        {"type": "reasoning", "summary": []},
        {"type": "function_call", "call_id": "c1", "name": "shell", "arguments": "{\"cmd\":\"ls\"}"},
        {"type": "function_call", "call_id": "c2", "name": "shell", "arguments": "{\"cmd\":\"pwd\"}"},
        {"type": "function_call_output", "call_id": "c1", "output": "a.py"},
        {"type": "function_call_output", "call_id": "c2", "output": "/w"},
        {"type": "custom_tool_call", "call_id": "c3", "name": "apply_patch", "input": "*** Begin Patch"}]})
    roles = [m["role"] for m in chat["messages"]]
    assert roles == ["user", "assistant", "tool", "tool", "assistant"]
    assert [c["id"] for c in chat["messages"][1]["tool_calls"]] == ["c1", "c2"]
    assert json.loads(chat["messages"][-1]["tool_calls"][0]["function"]["arguments"]) == {"input": "*** Begin Patch"}


def test_a_real_stream_becomes_responses_events():
    stream = responses.Stream("model-under-test", custom=set())
    raw = stream.start()
    for line in sample("chat-stream-tool-call.sse").splitlines():
        if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
            raw += stream.chunk(json.loads(line[5:]))
    raw += stream.finish()
    events = [json.loads(line[6:]) for line in raw.decode().splitlines() if line.startswith("data: ")]
    kinds = [e["type"] for e in events]
    assert kinds[0] == "response.created" and kinds[-1] == "response.completed"
    calls = [e["item"] for e in events if e["type"] == "response.output_item.done" and e["item"]["type"] == "function_call"]
    assert calls and json.loads(calls[0]["arguments"])
    assert events[-1]["response"]["usage"]["input_tokens"] > 0


def test_custom_tool_comes_back_as_custom_call():
    stream = responses.Stream("m", custom={"apply_patch"})
    stream.chunk({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "x", "function": {"name": "apply_patch", "arguments": "{\"input\": \"P\"}"}}]}}]})
    events = [json.loads(line[6:]) for line in stream.finish().decode().splitlines() if line.startswith("data: ")]
    item = next(e["item"] for e in events if e["type"] == "response.output_item.done")
    assert item["type"] == "custom_tool_call" and item["input"] == "P"


@pytest.mark.parametrize("name,applicable", [("xnloom", True), ("aider", False), ("opencode", False), ("codex", False)])
def test_memory_is_not_applicable_without_memory(tmp_path, name, applicable):
    case = type("Case", (), {"category": "memory", "mode": "auto"})()
    assert (not_applicable(case, ADAPTERS[name](tmp_path)) is None) == applicable


def test_runs_combine_by_majority_and_median():
    runs = [{"harness": "h", "case": "c", "category": "x", "run": n, "status": s, "why": w, "seconds": t, "tokens_out": 10 * n, "tool_calls": None}
            for n, (s, w, t) in enumerate([("pass", "", 10), ("fail", "no", 30), ("pass", "", 20)], 1)]
    row = combine(runs)
    assert row["status"] == "pass" and row["runs_passed"] == 2 and row["seconds"] == 20 and row["tool_calls"] is None


def test_table_names_no_private_path():
    report = {"out": "/srv/secret/bench", "started_at": "2026-12-18T00:00:00+00:00", "repeat": 1, "timeout": 60, "model_label": "A model",
              "harness_host": "Linux, x86_64", "cases": ["c"], "runs": [],
              "harnesses": {"h": {"status": "ok", "version": "1", "warm_up": {"ok": True}}},
              "cases_combined": [{"harness": "h", "case": "c", "category": "x", "status": "fail", "why": "turn 1: /srv/secret/bench/work/x | y",
                                  "runs": 1, "runs_passed": 0, "seconds": 5}]}
    text = table.render(report)
    assert "/srv/secret" not in text and "**fail**" in text and "A model" in text


# -- the box and the proxy keep the harnesses away from what is not theirs

def _boxed(tmp_path: Path, script: str) -> subprocess.CompletedProcess:
    from bench import sandbox
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    command = sandbox.wrap(["/bin/sh", "-c", script], workdir=work, writable=[work], readable=[], env={"HOME": str(work)})
    return subprocess.run(command, capture_output=True, text=True, timeout=60)


@pytest.fixture
def box(tmp_path):
    from bench import sandbox
    if not sandbox.available() or _boxed(tmp_path, "true").returncode != 0:
        pytest.skip("bubblewrap cannot run here")
    return tmp_path


def test_the_box_hides_home_repository_and_data(box):
    home, repo = Path.home().resolve(), Path(__file__).resolve().parents[2]
    outside = box / "outside.txt"
    outside.write_text("secret")
    listed = _boxed(box, f'ls -A "{home}" "{repo}"')
    assert sorted(listed.stdout.split()) == sorted([f"{home}:", f"{repo}:"]), listed.stdout      # both there, both empty
    files = _boxed(box, "find /data /opt /var /srv /mnt /root -type f 2>/dev/null | head -5; true")
    assert files.stdout == ""
    for path in (outside, home / ".ssh" / "id_ed25519", home / ".ssh" / "id_rsa", home / ".config" / "xnloom" / "secrets.json",
                 repo / "pyproject.toml", Path("/etc/shadow"), Path("/etc/ssh/ssh_host_ed25519_key")):
        assert _boxed(box, f'cat "{path}"').returncode != 0, path
    wrote = _boxed(box, "echo ok > made && cat made && command -v git >/dev/null && echo tools")
    assert wrote.stdout.split() == ["ok", "tools"], wrote.stderr


def test_the_proxy_lets_through_only_its_paths_with_the_token():
    from bench.proxy import Proxy
    proxy = Proxy("http://127.0.0.1:9/v1", "server-key", "the-model")
    ok, token = json.dumps({"model": "the-model", "messages": []}).encode(), f"Bearer {proxy.token}"
    assert proxy.check("POST", "/v1/chat/completions", token, ok)[0] == 0
    assert proxy.check("POST", "/v1/responses", token, ok)[0] == 0
    assert proxy.check("GET", "/v1/models?client_version=1", token, b"")[0] == 0
    for path in ("/v1/../v1/chat/completions", "/v1/chat%2Fcompletions", "/v1/%2e%2e/admin", "/v1/chat/completions/", "/v1/files",
                 "//v1/chat/completions", "http://example.com/v1/chat/completions", "/v1/chat/completions?x=1", "/admin"):
        assert proxy.check("POST", path, token, ok)[0] == 404, path
    assert proxy.check("POST", "/v1/models", token, ok)[0] == 404
    assert proxy.check("POST", "/v1/chat/completions", None, ok)[0] == 401
    assert proxy.check("POST", "/v1/chat/completions", "Bearer server-key", ok)[0] == 401
    assert proxy.check("POST", "/v1/chat/completions", token, b"[1]")[0] == 400
    assert proxy.check("POST", "/v1/chat/completions", token, b"{}")[0] == 400
    assert proxy.check("POST", "/v1/chat/completions", token, json.dumps({"model": "other"}).encode())[0] == 400


def test_the_proxy_sends_the_server_key_only_with_allowed_requests():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import httpx

    from bench.proxy import Proxy
    seen = []

    class Server(BaseHTTPRequestHandler):            # a stand-in for the model server
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, self.headers.get("Authorization"), json.loads(body)))
            raw = json.dumps({"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 1}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        do_GET = do_POST

    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    proxy = Proxy(f"http://127.0.0.1:{server.server_address[1]}/v1", "server-key", "the-model").start()
    try:
        with httpx.Client(base_url=proxy.base_url.removesuffix("/v1"), trust_env=False) as client:
            good = client.post("/v1/chat/completions", content=b'{"model": "the-model", "messages": [], "extra": 1}',
                               headers={"Authorization": f"Bearer {proxy.token}", "X-Forwarded-For": "1.2.3.4"})
            assert good.status_code == 200 and good.json()["choices"][0]["message"]["content"] == "hi"
            assert client.post("/v1/chat/completions", json={"model": "the-model"}).status_code == 401
        port = int(proxy.base_url.rsplit(":", 1)[1].split("/")[0])
        for target in ("/v1/../v1/chat/completions", "/v1/models/../../secret", "/v1/%2e%2e/chat/completions"):   # as sent, not normalised
            with socket.create_connection(("127.0.0.1", port)) as raw:
                raw.sendall(f"GET {target} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {proxy.token}\r\nConnection: close\r\n\r\n".encode())
                answer = b""
                while chunk := raw.recv(4096):
                    answer += chunk
            assert answer.split(b"\r\n", 1)[0].split()[1] == b"404", (target, answer[:80])
    finally:
        proxy.stop()
        server.shutdown()
    assert seen == [("/v1/chat/completions", "Bearer server-key", {"model": "the-model", "messages": [], "extra": 1})]


def test_a_second_build_of_xnloom_runs_only_when_asked_for_and_from_its_own_folder(tmp_path):
    from bench.adapters import EXTRA
    assert "xnloom-b" not in ADAPTERS
    second = EXTRA["xnloom-b"](tmp_path)
    assert second.executable() == tmp_path / "xnloom-b" / "bin" / "xnloom" and second.readable() == [tmp_path / "xnloom-b"]
    assert str(tmp_path / "xnloom-b" / "bin" / "python") in " ".join(second.command(context(tmp_path), "hi", new_session=False))


def test_pi_bolt_uses_proxy_and_restricts_read_only(tmp_path):
    from bench.adapters import EXTRA
    adapter = EXTRA["pi-bolt"](tmp_path)
    ctx = context(tmp_path)
    ctx.home.mkdir()
    ctx.read_only, ctx.token = True, "temporary"
    adapter.prepare(ctx)
    provider = json.loads((ctx.home / "agent/models.json").read_text())["providers"]["bench"]
    assert provider["baseUrl"] == ctx.base_url and provider["apiKey"] == "$BENCH_TOKEN"
    assert adapter.env(ctx)["BENCH_TOKEN"] == ctx.token
    command = adapter.command(ctx, "hello", new_session=False)
    assert "read,grep,find,ls" in command and "--continue" in command and "--offline" in command
    assert "memory" not in adapter.features
