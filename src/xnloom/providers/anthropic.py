import json

import httpx
from xnloom.providers.transport import output_timeout, post, sse, stream

from xnloom.providers.base import AIProvider, ProviderError, ProviderResult, StreamInterrupted, ToolCall, usage_count, with_images
from xnloom.providers.openai import server_reason

_API_VERSION = "2023-06-01"


def collect(lines, on_delta) -> dict:
    """Join a message stream into the body a non-streaming call returns."""
    blocks, partial, usage, stop = {}, {}, {}, None
    for event in sse(lines):
        kind = event.get("type")
        if kind == "error":
            raise ValueError((event.get("error") or {}).get("message") or "stream error")
        if kind == "message_start":
            usage.update((event.get("message") or {}).get("usage") or {})
        elif kind == "content_block_start":
            blocks[event["index"]] = dict(event["content_block"])
        elif kind == "content_block_delta":
            block, delta = blocks[event["index"]], event["delta"]
            if delta["type"] == "text_delta":
                block["text"] = block.get("text", "") + delta["text"]
                on_delta("text", delta["text"])
            elif delta["type"] == "thinking_delta":
                block["thinking"] = block.get("thinking", "") + delta["thinking"]
                on_delta("thinking", delta["thinking"])
            elif delta["type"] == "signature_delta":
                block["signature"] = delta["signature"]
            elif delta["type"] == "input_json_delta":
                partial[event["index"]] = partial.get(event["index"], "") + delta["partial_json"]
        elif kind == "message_delta":
            reason = (event.get("delta") or {}).get("stop_reason")
            if isinstance(reason, str) and reason.strip():
                stop = reason
            usage.update(event.get("usage") or {})
        elif kind == "message_stop":
            # A message_stop alone can finish text. A tool needs explicit confirmation of tool_use.
            if not stop and not any(b.get("type") == "tool_use" for b in blocks.values()):
                stop = "end_turn"
            break
    if not stop or (stop != "tool_use" and any(b.get("type") == "tool_use" for b in blocks.values())):
        raise StreamInterrupted("\n".join(b.get("text") or "" for b in blocks.values() if b.get("type") == "text"))
    for index, text in partial.items():
        blocks[index]["input"] = json.loads(text or "{}")
    return {"content": [blocks[i] for i in sorted(blocks)], "usage": usage, "stop_reason": stop}


class AnthropicProvider(AIProvider):
    def __init__(self, api_key: str, base_url: str | None = None):
        self._api_key = api_key
        self._base_url = (base_url or "https://api.anthropic.com").rstrip("/")

    def chat(
        self, *, system: str, messages: list[dict], tools: list[dict], model: str, max_tokens: int = 4096, on_delta=None
    ) -> ProviderResult:
        anthropic_tools = [
            {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools
        ]
        try:
            request = dict(
                url=f"{self._base_url}/v1/messages",
                headers={"x-api-key": self._api_key, "anthropic-version": _API_VERSION, "content-type": "application/json"},
                json={"model": model, "max_tokens": max_tokens, "service_tier": "standard_only",
                    "cache_control": {"type": "ephemeral"},
                    "system": system, "messages": with_images(messages, "anthropic"),
                    **({"tools": anthropic_tools} if anthropic_tools else {})},
                timeout=output_timeout(max_tokens),
            )
            if on_delta:
                request["json"]["stream"] = True
                data = collect(stream(**request), on_delta)
            else:
                resp = post(**request)
                resp.raise_for_status()
                data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"Anthropic API call failed: {exc}{server_reason(exc)}") from exc

        usage = data.get("usage") if isinstance(data, dict) else None
        usage = usage if isinstance(usage, dict) else {}
        inp, inp_valid = usage_count(usage, "input_tokens")
        out, out_valid = usage_count(usage, "output_tokens")
        cached, read_valid = usage_count(usage, "cache_read_input_tokens")
        writes, write_valid = usage_count(usage, "cache_creation_input_tokens")
        raw_creation = usage.get("cache_creation")
        creation = raw_creation if isinstance(raw_creation, dict) else {}
        hour_writes, ttl_valid = usage_count(creation, "ephemeral_1h_input_tokens", None if writes else 0)
        accounting = dict(input_tokens=inp + cached + writes, output_tokens=out,
            usage_reported=all((inp_valid, out_valid, read_valid, write_valid, ttl_valid,
                isinstance(usage.get("input_tokens"), int) and not isinstance(usage.get("input_tokens"), bool),
                isinstance(usage.get("output_tokens"), int) and not isinstance(usage.get("output_tokens"), bool),
                raw_creation is None or isinstance(raw_creation, dict))),
            cache_read_tokens=cached, cache_write_tokens=writes, cache_write_1h_tokens=hour_writes)
        try:
            content = data["content"]
            if not isinstance(content, list):
                raise ValueError("Invalid content blocks")
            text_parts, tool_calls = [], []
            for block in content:
                if block.get("type") == "text":
                    if not isinstance(block["text"], str):
                        raise ValueError("Invalid text")
                    text_parts.append(block["text"])
                elif block.get("type") == "tool_use":
                    if (not isinstance(block["id"], str) or not block["id"] or not isinstance(block["name"], str)
                            or not block["name"] or not isinstance(block.get("input", {}), dict)):
                        raise ValueError("Invalid tool call")
                    tool_calls.append(ToolCall(id=block["id"], name=block["name"], arguments=block.get("input", {})))
        except (KeyError, TypeError, ValueError, AttributeError):
            return ProviderResult(text="", stop_reason="error", error_message="Anthropic returned an invalid response. No tools were executed; reported usage was retained.", **accounting)
        return ProviderResult(text="\n".join(text_parts).strip(), tool_calls=tool_calls,
            stop_reason=data.get("stop_reason") or "stop",
            assistant_message={"role": "assistant", "content": content}, **accounting)

    def models(self) -> list[dict]:
        try:
            resp = httpx.get(f"{self._base_url}/v1/models?limit=100", timeout=10,
                             headers={"x-api-key": self._api_key, "anthropic-version": _API_VERSION})
            resp.raise_for_status()
            return [{"id": row["id"], "context": row.get("max_input_tokens") or 200_000, "vision": True, "tools": True}
                    for row in resp.json().get("data") or []]
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"Anthropic did not list its models: {exc}{server_reason(exc)}") from exc

    def tool_result_messages(self, tool_calls: list[ToolCall], results: list[str]) -> list[dict]:
        return [
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": call.id, "content": result}
                    for call, result in zip(tool_calls, results)
                ],
            }
        ]
