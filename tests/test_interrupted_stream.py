"""An incomplete round must never start a tool or replay work from a previous round."""
import json

import httpx
import pytest

from xnloom.harness.loop import Host, RunSpec, Target, run
from xnloom.providers import build
from xnloom.providers.base import ProviderError


def event(data):
    return "data: " + json.dumps(data)


def chunk(delta, finish=None):
    return event({"choices": [{"delta": delta, "finish_reason": finish}]})


def write(finish=None):
    return chunk({"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "write_file", "arguments": '{"path":"a.txt"}'}}]}, finish)


class RecordingHost(Host):
    def __init__(self):
        self.writes = []

    def call_tool(self, call):
        self.writes.append(call.arguments["path"])
        return {"ok": True}


def request(monkeypatch, replies, *, provider="vllm", **options):
    def stream(**kw):
        yield from replies.pop(0)
    module = "openai" if provider in ("vllm", "openai") else provider
    monkeypatch.setattr(f"xnloom.providers.{module}.stream", stream)
    adapter = build(provider, base_url="http://localhost", api_key="unused")
    target = Target(adapter, "sample", local=True)
    tools = [{"name": "write_file", "description": "Write", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}]
    spec = RunSpec(target, "Help.", [{"role": "user", "content": "Write a note"}], tools, fallbacks=[target], **options)
    host = RecordingHost()
    return run(spec, host), host.writes


@pytest.mark.parametrize("provider", ["openai", "vllm", "mistral"])
@pytest.mark.parametrize("tail", [[], ['data: {"choices":'], [httpx.RemoteProtocolError("lost")]])
def test_interrupted_round_keeps_text_and_drops_even_complete_calls(monkeypatch, provider, tail):
    def interrupted():
        yield chunk({"reasoning_content": "private"})
        yield chunk({"content": "Half an answer"})
        yield write()
        for item in tail:
            if isinstance(item, Exception):
                raise item
            yield item
    result, writes = request(monkeypatch, [[write("tool_calls")], interrupted()], provider=provider)
    assert result.status == result.answer_status == "partial"
    assert result.text == "Half an answer" and "stream" in result.reason
    assert writes == ["a.txt"] and result.usage.model_calls == 2


@pytest.mark.parametrize("last", [[chunk({}, "stop")], ["data: [DONE]"], [chunk({}, "stop"), "data: [DONE]"]])
def test_compatible_chat_completion_endings(monkeypatch, last):
    result, _ = request(monkeypatch, [[chunk({"content": "Done"}), *last]])
    assert result.status == "completed" and result.text == "Done"


def test_interrupted_tool_only_round_is_never_executed(monkeypatch):
    result, writes = request(monkeypatch, [[write()]])
    assert result.status == "partial" and result.answer_status == "none" and not writes
    with pytest.raises(ProviderError, match="stream"):
        request(monkeypatch, [[write()]], keep_partial=False)


@pytest.mark.parametrize("ending", [[], [event({"type": "message_stop"})], [event({"type": "message_delta", "delta": {"stop_reason": "end_turn"}})]])
def test_anthropic_uses_its_own_end_markers(monkeypatch, ending):
    data = [event({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
            event({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "A note"}})]
    result, _ = request(monkeypatch, [[*data, *ending]], provider="anthropic")
    assert result.status == ("completed" if ending else "partial") and result.text == "A note"


def test_anthropic_does_not_infer_tool_use_from_a_block(monkeypatch):
    data = [event({"type": "content_block_start", "index": 0, "content_block": {
        "type": "tool_use", "name": "write_file", "id": "x", "input": {"path": "a.txt"}}}),
        event({"type": "message_stop"})]
    result, writes = request(monkeypatch, [data], provider="anthropic")
    assert result.status == "partial" and not writes


def test_saved_partial_result_retains_answer_only_and_does_not_retry(server, monkeypatch):
    def stream(**kw):
        yield chunk({"reasoning_content": "thought"})
        yield chunk({"content": "Part of the answer"})
        yield chunk({"content": "<think>unfinished"})
    monkeypatch.setattr("xnloom.providers.openai.stream", stream)
    session, task = server.say("Hello")
    end = server.events(task)[-1]["data"]
    assert end["status"] == "partial" and end["answer"] == "Part of the answer"
    assert end["details"]["outcome"] == {"answer": "partial", "verification": "unverified"}
    assert end["usage"]["model_calls"] == 1 and end["details"]["calls"][0]["status"] == "error"
    row = server.ok("GET", f"/sessions/{session}")["turns"][0]
    assert row["status"] == "partial" and row["answer"] == end["answer"]


@pytest.mark.parametrize("provider", ["ollama", "anthropic"])
@pytest.mark.parametrize("end", ["clean", "lost", "truncated", "complete"])
def test_end_of_message_is_required(monkeypatch, provider, end):
    def frames():
        if provider == "ollama":
            yield json.dumps({"message": {"content": "Visible"}, "done": False})
            if end == "complete":
                yield '{"done":true}'
                return
            yield json.dumps({"message": {"tool_calls": [{"function": {"name": "write_file", "arguments": {"path": "a.txt"}}}]}})
            if end == "truncated":
                yield '{"done":'
        else:
            yield event({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "Visible"}})
            if end == "complete":
                yield event({"type": "message_stop"})
                return
            yield event({"type": "content_block_start", "index": 1, "content_block": {
                "type": "tool_use", "name": "write_file", "id": "x", "input": {"path": "a.txt"}}})
            if end == "truncated":
                yield 'data: {"type":'
        if end == "lost":
            raise httpx.RemoteProtocolError("closed")
    result, writes = request(monkeypatch, [frames()], provider=provider)
    assert not writes and result.text == "Visible"
    assert result.status == ("completed" if end == "complete" else "partial")
