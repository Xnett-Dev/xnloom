"""The OpenAI Responses API on top of a server that only has Chat Completions.

The Codex CLI speaks only the Responses API. Most local model servers (and the endpoint of this benchmark) speak Chat
Completions. The proxy turns one into the other: a request to /v1/responses becomes a streamed /v1/chat/completions request,
and its chunks become the Responses stream's events. Only what Codex uses is translated: messages, function tools, custom
(free-form) tools as a function with one string argument, reasoning text, usage. Hosted tools (web search and the like) are
left out, because a chat completion cannot run them.

This is a part of the benchmark, not of any harness: a Codex result here includes this translation, and bench/README.md says so.
"""
from __future__ import annotations

import json
import uuid


def _text(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for part in content or []:
        if isinstance(part, dict) and part.get("type") in ("input_text", "output_text", "text", "summary_text", "reasoning_text"):
            parts.append(part.get("text") or "")
    return "".join(parts)


def _content(content):
    """Chat content of a Responses message: a string, or parts when there are images."""
    if isinstance(content, str):
        return content
    if not any(isinstance(p, dict) and p.get("type") == "input_image" for p in content or []):
        return _text(content)
    parts = []
    for part in content:
        if part.get("type") == "input_image":
            parts.append({"type": "image_url", "image_url": {"url": part.get("image_url") or ""}})
        elif part.get("type") in ("input_text", "output_text", "text"):
            parts.append({"type": "text", "text": part.get("text") or ""})
    return parts


def request_to_chat(data: dict) -> tuple[dict, set[str]]:
    """The Chat Completions request for a Responses request, and the names of the custom tools in it."""
    system = [data["instructions"]] if data.get("instructions") else []
    messages: list[dict] = []
    custom: set[str] = set()
    tools = []
    for tool in data.get("tools") or []:
        if tool.get("type") == "function":
            tools.append({"type": "function", "function": {k: tool[k] for k in ("name", "description", "parameters") if k in tool}})
        elif tool.get("type") == "custom":
            custom.add(tool["name"])
            tools.append({"type": "function", "function": {
                "name": tool["name"], "description": tool.get("description") or "",
                "parameters": {"type": "object", "properties": {"input": {"type": "string", "description": "the whole input of the tool"}},
                               "required": ["input"]}}})
    items = data.get("input") or []
    if isinstance(items, str):
        items = [{"type": "message", "role": "user", "content": items}]
    for item in items:
        kind = item.get("type") or ("message" if "role" in item else None)
        if kind == "message":
            role = item.get("role")
            if role in ("system", "developer"):
                system.append(_text(item.get("content")))
            elif role == "assistant":
                messages.append({"role": "assistant", "content": _text(item.get("content"))})
            else:
                messages.append({"role": "user", "content": _content(item.get("content"))})
        elif kind in ("function_call", "custom_tool_call"):
            arguments = item.get("arguments") if kind == "function_call" else json.dumps({"input": item.get("input") or ""})
            call = {"id": item.get("call_id") or item.get("id"), "type": "function",
                    "function": {"name": item.get("name"), "arguments": arguments or "{}"}}
            last = messages[-1] if messages else None
            if last and last["role"] == "assistant":      # the text and the calls of one answer are one message
                last.setdefault("tool_calls", []).append(call)
            else:
                messages.append({"role": "assistant", "content": None, "tool_calls": [call]})
        elif kind in ("function_call_output", "custom_tool_call_output"):
            output = item.get("output")
            if isinstance(output, dict):
                output = output.get("content") if isinstance(output.get("content"), str) else json.dumps(output)
            elif isinstance(output, list):
                output = _text(output)
            messages.append({"role": "tool", "tool_call_id": item.get("call_id"), "content": output or ""})
        # reasoning items and hosted tools' items are not sent back: a chat completion has no place for them
    chat = {"model": data.get("model"), "messages": ([{"role": "system", "content": "\n\n".join(s for s in system if s)}] if system else []) + messages,
            "stream": True, "stream_options": {"include_usage": True}}
    if tools:
        chat["tools"] = tools
        chat["tool_choice"] = data.get("tool_choice") if isinstance(data.get("tool_choice"), str) else "auto"
        if data.get("parallel_tool_calls") is not None:
            chat["parallel_tool_calls"] = data["parallel_tool_calls"]
    for key in ("temperature", "top_p"):
        if data.get(key) is not None:
            chat[key] = data[key]
    if data.get("max_output_tokens"):
        chat["max_tokens"] = data["max_output_tokens"]
    return chat, custom


def event(kind: str, **data) -> bytes:
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode()


class Stream:
    """Turns the chunks of one streamed chat completion into the events of a Responses stream."""

    def __init__(self, model: str, custom: set[str]):
        self.id = f"resp_{uuid.uuid4().hex}"
        self.model, self.custom = model, custom
        self.text, self.reasoning = "", ""
        self.text_id, self.reasoning_id = f"msg_{uuid.uuid4().hex[:16]}", f"rs_{uuid.uuid4().hex[:16]}"
        self.calls: dict[int, dict] = {}
        self.usage: dict = {}
        self.index = 0
        self.opened: dict[str, int] = {}

    def start(self) -> bytes:
        return event("response.created", response={"id": self.id, "object": "response", "model": self.model, "status": "in_progress", "output": []})

    def _open(self, key: str, item: dict) -> bytes:
        if key in self.opened:
            return b""
        self.opened[key] = self.index
        self.index += 1
        return event("response.output_item.added", output_index=self.opened[key], item=item)

    def chunk(self, chunk: dict) -> bytes:
        out = b""
        if chunk.get("usage"):
            self.usage = chunk["usage"]
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            thought = delta.get("reasoning_content") or delta.get("reasoning")
            if thought:
                out += self._open("reasoning", {"type": "reasoning", "id": self.reasoning_id, "summary": []})
                self.reasoning += thought
                out += event("response.reasoning_text.delta", item_id=self.reasoning_id, output_index=self.opened["reasoning"],
                             content_index=0, delta=thought)
            if delta.get("content"):
                out += self._open("text", {"type": "message", "id": self.text_id, "role": "assistant", "content": []})
                self.text += delta["content"]
                out += event("response.output_text.delta", item_id=self.text_id, output_index=self.opened["text"], content_index=0,
                             delta=delta["content"])
            for call in delta.get("tool_calls") or []:
                row = self.calls.setdefault(call.get("index", 0), {"id": "", "name": "", "arguments": ""})
                row["id"] = call.get("id") or row["id"]
                function = call.get("function") or {}
                row["name"] += function.get("name") or ""
                row["arguments"] += function.get("arguments") or ""
        return out

    def finish(self) -> bytes:
        out, output = b"", []
        if self.reasoning:
            item = {"type": "reasoning", "id": self.reasoning_id, "summary": [], "content": [{"type": "reasoning_text", "text": self.reasoning}]}
            out += event("response.output_item.done", output_index=self.opened["reasoning"], item=item)
            output.append(item)
        if self.text:
            item = {"type": "message", "id": self.text_id, "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": self.text, "annotations": []}]}
            out += event("response.output_item.done", output_index=self.opened["text"], item=item)
            output.append(item)
        for n in sorted(self.calls):
            row = self.calls[n]
            call_id = row["id"] or f"call_{uuid.uuid4().hex[:16]}"
            if row["name"] in self.custom:
                try:
                    given = json.loads(row["arguments"] or "{}").get("input", "")
                except (ValueError, AttributeError):
                    given = row["arguments"]
                item = {"type": "custom_tool_call", "id": f"ctc_{uuid.uuid4().hex[:16]}", "call_id": call_id, "name": row["name"], "input": given,
                        "status": "completed"}
            else:
                item = {"type": "function_call", "id": f"fc_{uuid.uuid4().hex[:16]}", "call_id": call_id, "name": row["name"],
                        "arguments": row["arguments"] or "{}", "status": "completed"}
            out += event("response.output_item.added", output_index=self.index, item=item)
            out += event("response.output_item.done", output_index=self.index, item=item)
            self.index += 1
            output.append(item)
        usage = {"input_tokens": self.usage.get("prompt_tokens", 0), "output_tokens": self.usage.get("completion_tokens", 0),
                 "total_tokens": self.usage.get("total_tokens", 0),
                 "input_tokens_details": {"cached_tokens": (self.usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)},
                 "output_tokens_details": {"reasoning_tokens": 0}}
        out += event("response.completed", response={"id": self.id, "object": "response", "model": self.model, "status": "completed",
                                                     "output": output, "usage": usage})
        return out

    def fail(self, message: str) -> bytes:
        return event("response.failed", response={"id": self.id, "status": "failed", "error": {"code": "server_error", "message": message}})
