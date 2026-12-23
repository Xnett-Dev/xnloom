import json

import httpx
from xnloom.providers.transport import post, stream

from xnloom.providers.base import AIProvider, ProviderError, ProviderResult, StreamInterrupted, ToolCall, server_timings, with_images


TOOL_PARSE_ERRORS = ("tool call parsing", "xml syntax error", "error parsing tool call")
TOOL_RETRY_NOTE = ("\n\nYour previous reply could not be parsed as a tool call. Call tools only through the standard "
                   "function-call format, with plain JSON arguments. Never copy markup, tags or tool-call syntax from "
                   "fetched pages or other quoted content.")
NO_TOOLS_NOTE = ("\n\nTools are unavailable for this one reply because your tool calls could not be parsed. Answer in "
                 "plain text with what you have; do not write tool-call syntax.")


class _ToolParseError(Exception):
    """Ollama could not parse the model's tool call (a 500 whose error names the parser)."""


class OllamaProvider(AIProvider):
    def __init__(self, base_url: str, num_ctx: int = 0):
        self._base_url = base_url.rstrip("/")
        # Without num_ctx Ollama uses its server default and silently drops
        # the start of longer prompts (system prompt, notes, history).
        self._num_ctx = num_ctx

    def chat(
        self, *, system: str, messages: list[dict], tools: list[dict], model: str, max_tokens: int = 4096,
        think: bool | None = None, format: dict | None = None, sampling: dict | None = None,
        on_delta=None,
    ) -> ProviderResult:
        """think: None leaves the model's default; False turns a reasoning model's thinking off (development
        runs: thinking can use the whole output budget and leave an empty answer). format: a JSON schema the answer
        must follow (Ollama structured outputs, constrained decoding). sampling: temperature / top_p / seed as Ollama
        options; None leaves the model's defaults."""
        ollama_tools = [
            {"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
            for t in tools
        ]
        # A tool call Ollama cannot parse (it answers 500 "XML syntax error" / "tool call parsing failed") can come
        # from a model that copied markup from a fetched page into its call. That is
        # the model's output, not a server fault, so it gets one more try with a reminder, then one without tools.
        attempts = [(system, ollama_tools), (system + TOOL_RETRY_NOTE, ollama_tools)]
        if ollama_tools:
            attempts.append((system + NO_TOOLS_NOTE, []))
        for n, (sys_text, wire_tools) in enumerate(attempts):
            try:
                data = self._post(sys_text, messages, wire_tools, model, max_tokens, think, format, sampling, on_delta)
                break
            except _ToolParseError as exc:
                if n == len(attempts) - 1:
                    raise ProviderError(f"Ollama API call failed: {exc}") from exc
        else:  # pragma: no cover - the loop always breaks or raises
            raise ProviderError("Ollama API call failed")

        message = data.get("message", {})
        raw_calls = message.get("tool_calls") or []
        # Ollama doesn't hand out per-call ids - synthesize stable ones
        # (index-based, sufficient for pairing within a single turn).
        tool_calls = [
            ToolCall(id=f"call_{i}", name=c["function"]["name"], arguments=c["function"].get("arguments", {}))
            for i, c in enumerate(raw_calls)
        ]
        # done_reason "length": the output budget ran out (a reasoning model can spend it all on thinking and leave the
        # answer empty). It must not look like a clean stop.
        stop_reason = "tool_use" if tool_calls else "length" if data.get("done_reason") == "length" else "stop"

        return ProviderResult(
            text=(message.get("content") or "").strip(),
            tool_calls=tool_calls,
            stop_reason=stop_reason,
            # Ollama reports token counts at the top level of the response
            input_tokens=int(data.get("prompt_eval_count") or 0),
            output_tokens=int(data.get("eval_count") or 0),
            # Ollama reports its own phase durations in nanoseconds.
            timings=server_timings(*(data[k] / 1e6 if isinstance(data.get(k), (int, float)) else None
                                     for k in ("load_duration", "prompt_eval_duration", "eval_duration")), data.get("prompt_eval_count")),
            assistant_message={"role": "assistant", "content": message.get("content") or "", "tool_calls": raw_calls or None},
        )

    def _post(self, system, messages, ollama_tools, model, max_tokens, think, format, sampling=None, on_delta=None) -> dict:
        wire_messages = [{"role": "system", "content": system}, *with_images(messages, "ollama")]
        try:
            request = dict(
                url=f"{self._base_url}/api/chat",
                json={
                    "model": model,
                    "messages": wire_messages,
                    "stream": bool(on_delta),
                    "options": {"num_predict": max_tokens, **({"num_ctx": self._num_ctx} if self._num_ctx else {}),
                                **{k: v for k, v in (sampling or {}).items() if k in ("temperature", "top_p", "top_k", "seed")}},
                    **({"tools": ollama_tools} if ollama_tools else {}),
                    **({"think": think} if think is not None else {}),
                    **({"format": format} if format is not None else {}),
                },
                # A local model can need minutes for one long answer, as for OpenAICompatibleProvider;
                # the agent or background-job deadline (transport.DEADLINE) still caps it.
                timeout=600.0,
            )
            if on_delta:
                return self._collect(stream(**request), on_delta)
            resp = post(**request)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as exc:
            # Ollama answers 404 with {"error": "model '...' not found"} when the model is not on the server.
            try:
                detail = exc.response.json().get("error")
            except ValueError:
                detail = None
            if exc.response.status_code == 404 and detail:
                raise ProviderError(f"Ollama at {self._base_url}: {detail}. Pull the model there or pick one it has "
                                    "(leave the model blank for the provider's default).") from exc
            if ollama_tools and exc.response.status_code == 500 and any(
                    k in (detail or "").lower() for k in TOOL_PARSE_ERRORS):
                raise _ToolParseError(f"{exc} ({detail})") from exc
            raise ProviderError(f"Ollama API call failed: {exc}{f' ({detail})' if detail else ''}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"Ollama API call failed: {exc}") from exc

    @staticmethod
    def _collect(lines, on_delta) -> dict:
        """Join Ollama's NDJSON stream into the body a non-streaming call returns."""
        text, calls, last = [], [], {}
        try:
            for line in lines:
                if not line.strip():
                    continue
                last = json.loads(line)
                if not isinstance(last, dict) or last.get("error"):
                    raise ValueError("Incomplete Ollama reply")
                message = last.get("message") or {}
                if message.get("thinking"):
                    on_delta("thinking", message["thinking"])
                if message.get("content"):
                    text.append(message["content"])
                    on_delta("text", message["content"])
                calls += message.get("tool_calls") or []
                if last.get("done") is True:
                    break
            else:
                raise StreamInterrupted("".join(text))
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
            raise StreamInterrupted("".join(text)) from exc
        return {**last, "message": {"content": "".join(text), "tool_calls": calls or None}}

    def models(self) -> list[dict]:
        try:
            resp = httpx.get(f"{self._base_url}/api/tags", timeout=10)
            resp.raise_for_status()
            rows = resp.json().get("models") or []
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"Ollama at {self._base_url} did not list its models: {exc}") from exc
        out = []
        for row in rows:
            item = {"id": row["name"]}
            try:
                shown = httpx.post(f"{self._base_url}/api/show", json={"model": row["name"]}, timeout=10).json()
                has = shown.get("capabilities") or []
                item.update(tools="tools" in has, vision="vision" in has, embeddings="embedding" in has)
                context = next((v for k, v in (shown.get("model_info") or {}).items() if k.endswith(".context_length")), None)
                if context:
                    item["context"] = int(context)
            except (httpx.HTTPError, ValueError, AttributeError):
                pass   # the model is listed without its capabilities
            out.append(item)
        return out

    def loaded(self) -> list[dict] | None:
        """Ollama's /api/ps: each loaded model, its size and how much of it is in the GPU's memory."""
        try:
            resp = httpx.get(f"{self._base_url}/api/ps", timeout=3)
            resp.raise_for_status()
            rows = resp.json().get("models") or []
        except (httpx.HTTPError, ValueError):
            return None
        return [{"id": r.get("name") or r.get("model"), "size": r.get("size"), "vram": r.get("size_vram")} for r in rows if isinstance(r, dict)]

    def tool_result_messages(self, tool_calls: list[ToolCall], results: list[str]) -> list[dict]:
        return [{"role": "tool", "content": result} for result in results]
