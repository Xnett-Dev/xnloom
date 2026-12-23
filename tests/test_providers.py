"""Every adapter against a local server that answers in the provider's own wire format, streamed and not."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from xnloom.providers import ProviderError, build
from xnloom.providers.factory import is_local
from xnloom.providers.openai import OpenAICompatibleProvider

TOOL = [{"name": "add", "description": "Add", "parameters": {"type": "object", "properties": {"a": {"type": "integer"}}}}]


def sse(*events):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


def openai(stream, tool):
    call = {"id": "x1", "type": "function", "function": {"name": "add", "arguments": '{"a": 2}'}}
    usage = {"prompt_tokens": 7, "completion_tokens": 3}
    if not stream:
        message = {"content": None, "tool_calls": [call]} if tool else {"content": "Hello there"}
        return json.dumps({"choices": [{"message": message, "finish_reason": "tool_calls" if tool else "stop"}], "usage": usage})
    if tool:
        return sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "x1", "function": {"name": "add", "arguments": ""}}]}}]},
                   {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '{"a":'}}]}}]},
                   {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": " 2}"}}]}, "finish_reason": "tool_calls"}]},
                   {"choices": [], "usage": usage})
    return sse({"choices": [{"delta": {"content": "Hello "}}]}, {"choices": [{"delta": {"content": "there"}, "finish_reason": "stop"}]},
               {"choices": [], "usage": usage})


def anthropic(stream, tool):
    block = {"type": "tool_use", "id": "x1", "name": "add", "input": {"a": 2}} if tool else {"type": "text", "text": "Hello there"}
    stop = "tool_use" if tool else "end_turn"
    if not stream:
        return json.dumps({"content": [block], "stop_reason": stop, "usage": {"input_tokens": 7, "output_tokens": 3}})
    start = {**block, "input": {}} if tool else {"type": "text", "text": ""}
    deltas = ([{"type": "input_json_delta", "partial_json": p} for p in ('{"a":', " 2}")] if tool
              else [{"type": "text_delta", "text": p} for p in ("Hello ", "there")])
    return sse({"type": "message_start", "message": {"usage": {"input_tokens": 7, "output_tokens": 1}}},
               {"type": "content_block_start", "index": 0, "content_block": start},
               *[{"type": "content_block_delta", "index": 0, "delta": d} for d in deltas],
               {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 3}})


def ollama(stream, tool):
    calls = [{"function": {"name": "add", "arguments": {"a": 2}}}]
    tail = {"done": True, "prompt_eval_count": 7, "eval_count": 3, "eval_duration": 1_000_000_000}
    if not stream:
        return json.dumps({"message": {"content": "", "tool_calls": calls} if tool else {"content": "Hello there"}, **tail})
    parts = [{"message": {"content": "", "tool_calls": calls}}] if tool else [{"message": {"content": p}} for p in ("Hello ", "there")]
    return "".join(json.dumps(p) + "\n" for p in [*parts, {"message": {"content": ""}, **tail}])


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.seen.append((self.path, dict(self.headers), body))
        wire = ollama if self.path == "/api/chat" else anthropic if self.path == "/v1/messages" else openai
        status = 500 if body["model"] == "broken" else 200
        answer = '{"error": {"message": "out of memory"}}' if status == 500 else wire(bool(body.get("stream")), bool(body.get("tools")))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(answer.encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.seen = []
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    httpd.url = f"http://127.0.0.1:{httpd.server_port}"
    yield httpd
    httpd.shutdown()


KINDS = ["ollama", "vllm", "gemini", "openai", "anthropic", "mistral"]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("stream", [False, True])
def test_text_and_tool_calls_read_the_same_streamed_or_not(server, kind, stream):
    provider, pieces = build(kind, base_url=server.url, api_key="k"), []
    on_delta = (lambda k, t: pieces.append(t)) if stream else None
    ask = dict(system="s", messages=[{"role": "user", "content": "hi"}], model="m", on_delta=on_delta)
    text = provider.chat(tools=[], **ask)
    assert (text.text, text.tool_calls, text.input_tokens, text.output_tokens) == ("Hello there", [], 7, 3)
    assert pieces == (["Hello ", "there"] if stream else [])
    tool = provider.chat(tools=TOOL, **ask)
    assert tool.stop_reason == "tool_use" and (tool.tool_calls[0].name, tool.tool_calls[0].arguments) == ("add", {"a": 2})
    assert provider.tool_result_messages(tool.tool_calls, ["4"])


@pytest.mark.parametrize("stream", [False, True])
def test_the_servers_own_reason_is_in_the_error(server, stream):
    with pytest.raises(ProviderError, match="out of memory"):
        build("llamacpp", base_url=server.url).chat(system="", messages=[], tools=[], model="broken",
                                                    on_delta=print if stream else None)


def test_an_adapter_can_read_headers_and_keep_the_answer_as_it_came(server):
    class Router(OpenAICompatibleProvider):
        def finish(self, data, headers):
            result = super().finish(data, headers)
            result.routing = {"server": headers.get("server")}
            return result

        def clean(self, text):
            return text

    router = Router(server.url)
    result = router.chat(system="", messages=[], tools=[], model="m")
    assert result.text == "Hello there" and "BaseHTTP" in result.routing["server"]
    thinking = {"choices": [{"message": {"content": "<think>x</think>Done"}, "finish_reason": "stop"}]}
    assert router._result(thinking).text == "<think>x</think>Done"
    assert OpenAICompatibleProvider(server.url)._result(thinking).text == "Done"


def test_configuration_errors_say_what_is_missing():
    with pytest.raises(ProviderError, match="API key"):
        build("anthropic")
    with pytest.raises(ProviderError, match="base URL"):
        build("openai-compatible")


@pytest.mark.parametrize("url,local", [("http://127.0.0.1:1", True), ("http://localhost:1", True), ("http://box.local", True),
                                       ("https://api.openai.com", False), ("http://8.8.8.8", False), ("http://localhost.evil.com", False)])
def test_the_address_decides_whether_a_provider_is_local(url, local):
    assert is_local("ollama", url) is local
