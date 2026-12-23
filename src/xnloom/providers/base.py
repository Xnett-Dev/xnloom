"""
Provider-agnostic chat/tool-calling contract.

Message history is kept in one generic shape regardless of which provider
is in use:

    {"role": "user" | "assistant" | "tool", "content": str,
     "tool_call_id": str | None, "name": str | None}

Each provider's chat() translates this generic history into its own wire
format and translates the reply back into a ProviderResult; each
provider's tool_result_messages() builds the generic messages to append
after tools have actually run. This is what lets an
agent switch provider by changing configuration, not code.
"""
import re
from dataclasses import dataclass, field


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class ProviderResult:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = "stop"  # "tool_use" | "stop" | "error"
    assistant_message: dict | None = None
    # Token usage for this one round trip, as reported by the provider
    # (0 when it reports nothing).
    input_tokens: int = 0
    output_tokens: int = 0
    usage_reported: bool = False
    cache_read_tokens: int = 0
    cache_write_tokens: int | None = 0
    cache_write_1h_tokens: int | None = 0
    # Usage remains available even when model content cannot be used safely.
    error_message: str | None = None
    # Phase timings the model server itself measured, in ms (load_ms, prompt_ms, gen_ms), or None.
    # Only servers that report them fill this; nothing is estimated.
    timings: dict | None = None
    # Auto Routing: the Semantic Router's decision for this call (decision, model, latency_ms,
    # served_model) or {"fallback": True}; None when the call was not routed.
    routing: dict | None = None


def server_timings(load_ms=None, prompt_ms=None, gen_ms=None, prompt_n=None) -> dict | None:
    """Keeps only non-negative finite numbers; None when the server reported no generation time. prompt_n: the prompt
    tokens the server processed in prompt_ms, which leaves out what it took from its cache."""
    def ok(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1e9 else None
    out = {"load_ms": ok(load_ms), "prompt_ms": ok(prompt_ms), "gen_ms": ok(gen_ms), "prompt_n": ok(prompt_n)}
    return out if out["gen_ms"] is not None else None


_THINK = re.compile(r"<think>.*?</think>", re.S)
_HARMONY_FINAL = re.compile(r"<\|channel\|>\s*final\s*<\|message\|>(.*?)(?:<\|end\|>|<\|return\|>|$)", re.S)
_HARMONY_OTHER = re.compile(r"<\|channel\|>\s*(?:analysis|commentary)\b.*?<\|message\|>.*?(?:<\|end\|>|$)", re.S)
_HARMONY_TOKENS = re.compile(r"<\|(?:start|end|return|message|channel|constrain)\|>(?:assistant)?")


def strip_reasoning(text: str) -> str:
    """Answer text without raw reasoning: thinking tokens are never content.
    Handles <think>...</think> blocks (Qwen, DeepSeek templates; also a leading block whose opening tag the template
    already sent) and the harmony channel format of gpt-oss when a server runs without a reasoning parser. Text
    without those markers is returned unchanged."""
    if not text:
        return text
    if "</think>" in text:
        text = _THINK.sub("", text)
        if "</think>" in text and "<think>" not in text:
            text = text.split("</think>", 1)[1]
    if "<|channel|>" in text:
        final = _HARMONY_FINAL.findall(text)
        text = "".join(final) if final else _HARMONY_OTHER.sub("", text)
        text = _HARMONY_TOKENS.sub("", text)
    return text.strip()


def with_images(messages: list[dict], style: str) -> list[dict]:
    """Translate the generic image attachment of a user message ({"images": [{"media_type", "data" (base64)}]}) into
    the provider's wire format; messages without images pass unchanged (and the "images" key never reaches a
    provider). style: ollama (images list on the message), openai (content parts with a data URL), mistral (same,
    image_url as a string), anthropic (image blocks before the text)."""
    out = []
    for message in messages:
        images = message.get("images")
        if not images:
            out.append({k: v for k, v in message.items() if k != "images"} if "images" in message else message)
            continue
        text = message.get("content") or ""
        base = {k: v for k, v in message.items() if k not in ("images", "content")}
        if style == "ollama":
            out.append({**base, "content": text, "images": [i["data"] for i in images]})
        elif style == "anthropic":
            out.append({**base, "content": [*({"type": "image", "source": {"type": "base64", "media_type": i["media_type"],
                                                                           "data": i["data"]}} for i in images),
                                            {"type": "text", "text": text or "(see the attached image)"}]})
        else:
            urls = [f"data:{i['media_type']};base64,{i['data']}" for i in images]
            parts = [{"type": "image_url", "image_url": u if style == "mistral" else {"url": u}} for u in urls]
            out.append({**base, "content": [{"type": "text", "text": text or "(see the attached image)"}, *parts]})
    return out


class ProviderError(RuntimeError):
    """Raised for any provider-side failure (network, auth, bad response) -
    callers must show 'AI provider unavailable', never guess at a reply."""


class StreamInterrupted(ProviderError):
    """There is no final message to act on. Keep only visible text from the incomplete round."""

    def __init__(self, text: str):
        super().__init__("The answer stream stopped before it was complete. No tools from this reply were run.")
        # A local template may have started a thinking block without sending its closing tag.
        self.text = strip_reasoning(text).split("<think>", 1)[0].strip()


class ProviderCallNotStarted(ProviderError):
    """The transport proved that no HTTP request was attempted."""


def usage_count(usage: dict, key: str, default: int | None = 0) -> tuple[int | None, bool]:
    """Keep absent optional metadata distinct from reported counts."""
    if key not in usage or usage[key] is None:
        return default, True
    value = usage[key]
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value, True
    return default, False


class AIProvider:
    def chat(
        self, *, system: str, messages: list[dict], tools: list[dict], model: str, max_tokens: int = 4096, on_delta=None
    ) -> ProviderResult:
        """One model call. on_delta(kind, text), kind "text" or "thinking", receives the answer while it is written;
        without it the call returns when the answer is complete. The result is the same either way."""
        raise NotImplementedError

    def models(self) -> list[dict]:
        """The models this provider serves now: [{"id", "context"?, "vision"?, "tools"?, "price"? ([in, out] dollars per million tokens)}]."""
        raise NotImplementedError

    def loaded(self) -> list[dict] | None:
        """The models the server holds in memory now, as it reports them: [{"id", "size", "vram"}] in bytes. None: it
        does not say."""
        return None

    def tool_result_messages(self, tool_calls: list[ToolCall], results: list[str]) -> list[dict]:
        raise NotImplementedError
