import json

import httpx
from xnloom.providers.transport import SSE_DONE, output_timeout, post, sse, stream

from xnloom.providers.base import (AIProvider, with_images, ProviderError, ProviderResult, StreamInterrupted, ToolCall, server_timings,
                                        strip_reasoning, usage_count)


# Thinking on, for an OpenAI-compatible local server (llama.cpp, vLLM).
THINKING_REQUEST = {"chat_template_kwargs": {"enable_thinking": True}, "temperature": 0.6, "top_p": 0.95,
                    "presence_penalty": 0.0}


def server_reason(exc: Exception, limit: int = 300) -> str:
    """The server's own reason for an HTTP error, appended to the provider error, so "500 Internal Server
    Error" also says why. The error
    object's message for JSON bodies ({"error": {"message": ...}}), else the body's start; empty when none."""
    response = getattr(exc, "response", None)
    if not isinstance(exc, httpx.HTTPStatusError) or response is None:
        return ""
    try:
        text = response.text or ""
    except Exception:  # noqa: BLE001 - a body that cannot be read adds nothing
        return ""
    try:
        body = json.loads(text)
        err = body.get("error") if isinstance(body, dict) else None
        text = (err.get("message") if isinstance(err, dict) else err if isinstance(err, str) else None) or text
    except ValueError:
        pass
    text = " ".join(str(text).split())[:limit]
    return f" - server said: {text}" if text else ""


def collect(lines, on_delta) -> dict:
    """Join a chat completion stream into the body a non-streaming call returns, so one parser reads both."""
    text, reasoning, calls, finish, usage, timings = [], [], {}, None, None, None
    for chunk in sse(lines, include_done=True):
        if chunk is SSE_DONE:
            finish = finish or "stop"
            break
        if chunk.get("error"):
            error = chunk["error"]
            raise ValueError(error.get("message") if isinstance(error, dict) else str(error))
        usage, timings = chunk.get("usage") or usage, chunk.get("timings") or timings
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            reason = choice.get("finish_reason")
            if isinstance(reason, str) and reason.strip():
                finish = reason
            if thought := delta.get("reasoning_content") or delta.get("reasoning"):
                reasoning.append(thought)
                on_delta("thinking", thought)
            if piece := delta.get("content"):
                text.append(piece)
                on_delta("text", piece)
            for part in delta.get("tool_calls") or []:
                call = calls.setdefault(part.get("index", len(calls)), {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                call["id"] = part.get("id") or call["id"]
                fn = part.get("function") or {}
                call["function"]["name"] += fn.get("name") or ""
                call["function"]["arguments"] += fn.get("arguments") or ""
    if not finish or (calls and finish != "tool_calls"):
        raise StreamInterrupted("".join(text))
    ordered = [calls[i] for i in sorted(calls)]
    for n, call in enumerate(ordered):
        call["id"] = call["id"] or f"call_{n}"
    return {"choices": [{"finish_reason": finish, "message": {"content": "".join(text), "tool_calls": ordered or None}}],
            "usage": usage, "timings": timings}


class OpenAIProvider(AIProvider):
    label = "OpenAI"
    image_style = "openai"

    def __init__(self, api_key: str, base_url: str | None = None):
        self._api_key = api_key
        self._base_url = (base_url or "https://api.openai.com").rstrip("/")

    def chat(
        self, *, system: str, messages: list[dict], tools: list[dict], model: str, max_tokens: int = 4096, on_delta=None
    ) -> ProviderResult:
        openai_tools = [
            {"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
            for t in tools
        ]
        wire_messages = [{"role": "system", "content": system}, *with_images(messages, self.image_style)]
        # Only reviewed 5.6 reasoning models accept this setting. Sending it
        # to GPT-4.x prevents otherwise valid, less expensive tool requests.
        reasoning_model = any(model == name or model.startswith(name + "-") for name in
                              ("gpt-5.6-luna", "gpt-5.6-terra", "gpt-5.6-sol"))
        try:
            request = dict(
                url=f"{self._base_url}/v1/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "service_tier": "default",
                    "max_completion_tokens": max_tokens,
                    "messages": wire_messages,
                    **({"tools": openai_tools} if openai_tools else {}),
                    **({"reasoning_effort": "none"} if reasoning_model else {}),
                },
                timeout=output_timeout(max_tokens),
            )
            data, _headers = self._send(request, on_delta)
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"OpenAI API call failed: {exc}{server_reason(exc)}") from exc
        return self._result(data, reasoning_model)

    @staticmethod
    def _send(request: dict, on_delta) -> tuple[dict, dict]:
        """The response's body and headers; the headers of a streamed answer are not kept."""
        if on_delta:
            request["json"] = {**request["json"], "stream": True, "stream_options": {"include_usage": True}}
            return collect(stream(**request), on_delta), {}
        resp = post(request.pop("url"), **request)
        resp.raise_for_status()
        return resp.json(), resp.headers

    def models(self) -> list[dict]:
        """GET /models: OpenAI, OpenRouter, vLLM, llama.cpp and LM Studio answer the same shape."""
        root = self._base_url if isinstance(self, OpenAICompatibleProvider) else f"{self._base_url}/v1"
        try:
            resp = httpx.get(f"{root}/models", headers={"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}, timeout=10)
            resp.raise_for_status()
            rows = resp.json().get("data") or []
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise ProviderError(f"{self.label} did not list its models: {exc}{server_reason(exc)}") from exc
        out = []
        for row in rows:
            meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
            context = row.get("max_model_len") or row.get("context_length") or meta.get("n_ctx") or meta.get("n_ctx_train")
            out.append({"id": row["id"], **({"context": int(context)} if context else {}), **_price(row.get("pricing"))})
        return out

    def _result(self, data, reasoning_model: bool = False) -> ProviderResult:
        # Capture the provider's accounting before interpreting model content.
        usage = data.get("usage") if isinstance(data, dict) else None
        usage = usage if isinstance(usage, dict) else {}
        raw_details = usage.get("prompt_tokens_details")
        details = raw_details if isinstance(raw_details, dict) else {}
        inp, inp_valid = usage_count(usage, "prompt_tokens")
        out, out_valid = usage_count(usage, "completion_tokens")
        cached, read_valid = usage_count(details, "cached_tokens")
        writes, write_valid = usage_count(details, "cache_write_tokens", None if reasoning_model else 0)
        accounting = dict(input_tokens=inp, output_tokens=out,
            usage_reported=all((inp_valid, out_valid, read_valid, write_valid,
                isinstance(usage.get("prompt_tokens"), int) and not isinstance(usage.get("prompt_tokens"), bool),
                isinstance(usage.get("completion_tokens"), int) and not isinstance(usage.get("completion_tokens"), bool),
                raw_details is None or isinstance(raw_details, dict))),
            cache_read_tokens=cached, cache_write_tokens=writes)
        # llama.cpp-style servers add their own measured phases ("timings", ms).
        raw_timings = data.get("timings") if isinstance(data, dict) else None
        if isinstance(raw_timings, dict):
            accounting["timings"] = server_timings(None, raw_timings.get("prompt_ms"), raw_timings.get("predicted_ms"), raw_timings.get("prompt_n"))
        try:
            choice = data["choices"][0]
            message = choice["message"]
            text = message.get("content") or ""
            if not isinstance(text, str):
                raise ValueError("Invalid text")
            raw_calls = message.get("tool_calls") or []
            if not isinstance(raw_calls, list):
                raise ValueError("Invalid tool calls")
            tool_calls = []
            for call in raw_calls:
                arguments = json.loads(call["function"]["arguments"] or "{}")
                if (not isinstance(arguments, dict) or not isinstance(call["id"], str) or not call["id"]
                        or not isinstance(call["function"]["name"], str) or not call["function"]["name"]):
                    raise ValueError("Invalid tool call")
                tool_calls.append(ToolCall(id=call["id"], name=call["function"]["name"], arguments=arguments))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            finish = (choice.get("finish_reason") if isinstance(locals().get("choice"), dict) else None)
            if finish == "length":
                # Cut off mid tool call: the arguments are incomplete JSON. Say so, instead of "invalid".
                return ProviderResult(text="", stop_reason="error", error_message=f"{self.label} reached the output limit while writing a tool call ({out} tokens). No tools were executed; split the work into smaller calls.", **accounting)
            return ProviderResult(text="", stop_reason="error", error_message=f"{self.label} returned an invalid response. No tools were executed; reported usage was retained.", **accounting)
        stop_reason = choice.get("finish_reason") or "stop"
        # A provider stop takes precedence over any complete calls that came
        # before a truncated or filtered response. Do not start another round.
        if tool_calls and stop_reason not in ("length", "content_filter"):
            stop_reason = "tool_use"
        return ProviderResult(
            text=text.strip(), tool_calls=tool_calls,
            stop_reason=stop_reason,
            assistant_message={"role": "assistant", "content": message.get("content"), "tool_calls": raw_calls or None},
            **accounting,
        )

    def tool_result_messages(self, tool_calls: list[ToolCall], results: list[str]) -> list[dict]:
        return [
            {"role": "tool", "tool_call_id": call.id, "content": result}
            for call, result in zip(tool_calls, results)
        ]


class OpenAICompatibleProvider(OpenAIProvider):
    """A self-hosted server speaking the OpenAI chat API (llama.cpp-style).

    base_url is the API root including its version path, e.g.
    https://llm.example.lan/v1; the key is optional. Only the portable subset
    of the request is sent (no service_tier, max_tokens instead of
    max_completion_tokens). Local servers are slow, so the per-request
    timeout is long; the agent deadline (transport.DEADLINE) still caps it.
    """

    label = "OpenAI-compatible endpoint"
    error_prefix = "OpenAI-compatible API"
    TIMEOUT_SECONDS = 600.0

    def __init__(self, base_url: str, api_key: str | None = None):
        self._api_key = api_key or None
        self._base_url = base_url.rstrip("/")

    def chat(
        self, *, system: str, messages: list[dict], tools: list[dict], model: str, max_tokens: int = 4096,
        think: bool | None = None, sampling: dict | None = None, on_delta=None,
    ) -> ProviderResult:
        """think False: the model's thinking off through the chat template (vLLM and llama.cpp accept
        chat_template_kwargs; Qwen3 templates read enable_thinking). True: thinking on, with Qwen's sampling for
        thinking on precise tasks (temperature 0.6, top_p 0.95, no presence penalty: the server's defaults are the
        non-thinking ones). None leaves the model's default.
        sampling: temperature / top_p / seed sent as given; it overrides
        the thinking sampler. None sends none (the server's defaults)."""
        compat_tools = [
            {"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
            for t in tools
        ]
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        try:
            request = dict(
                url=f"{self._base_url}/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "max_tokens": max_tokens,
                    "messages": [{"role": "system", "content": system}, *with_images(messages, "openai")],
                    "stream": False,
                    **({"tools": compat_tools} if compat_tools else {}),
                    **({"chat_template_kwargs": {"enable_thinking": False}} if think is False else {}),
                    **(THINKING_REQUEST if think is True else {}),
                    **(sampling or {}),
                },
                timeout=self.TIMEOUT_SECONDS,
            )
            data, response_headers = self._send(request, on_delta)
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"{self.error_prefix} call failed: {exc}{server_reason(exc)}") from exc
        return self.finish(data, response_headers)

    def finish(self, data: dict, headers) -> ProviderResult:
        """The result of a response; an adapter for a server that reports more in its headers reads them here."""
        return self._result(data)

    def clean(self, text: str) -> str:
        """The answer as it is kept. A local server without a reasoning parser can return the model's thinking in it."""
        return strip_reasoning(text)

    def _result(self, data, reasoning_model: bool = False) -> ProviderResult:
        result = super()._result(data, reasoning_model)
        result.text = self.clean(result.text)
        if result.assistant_message and isinstance(result.assistant_message.get("content"), str):
            result.assistant_message["content"] = self.clean(result.assistant_message["content"])
        return result



def _price(pricing) -> dict:
    """OpenRouter and others give dollars per token as text; kept as dollars per million tokens in and out."""
    try:
        price = (float(pricing["prompt"]) * 1e6, float(pricing["completion"]) * 1e6)
    except (TypeError, KeyError, ValueError):
        return {}
    return {"price": [round(p, 4) for p in price]} if all(p >= 0 for p in price) else {}
