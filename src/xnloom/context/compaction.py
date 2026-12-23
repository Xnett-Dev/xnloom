"""Keep a run's model context small and provider-agnostic.

Sizes are a byte-based upper bound of the tokens, so a request stays inside the model's window without a tokenizer:
* cap_tool_output: one tool result never exceeds TOOL_RESULT_CHARS;
* compact_history: above the bound, older tool results are replaced by a short head of their text. The newest round
  stays intact, so the model always sees what it just asked for.
"""
import json
from collections import Counter

MAX_INPUT_BOUND = 180_000


def input_bound(system, messages, tools) -> int:
    """An upper bound of the request's tokens: its UTF-8 bytes plus room for protocol framing. Images are counted
    with a flat allowance instead of their base64 size."""
    def plain(message):
        return {k: v for k, v in message.items() if k != "images"} if isinstance(message, dict) else message
    images = sum(len(m.get("images") or ()) for m in messages if isinstance(m, dict))
    payload = json.dumps({"system": system, "messages": [plain(m) for m in messages], "tools": tools}, ensure_ascii=False)
    return len(payload.encode("utf-8")) + 4096 + 256 * (len(messages) + len(tools)) + 4096 * images



TOOL_RESULT_CHARS = 8000
COMPACT_AT = int(MAX_INPUT_BOUND * 0.55)
_KEPT_HEAD = 500
_MARK = "[trimmed earlier tool result"


# Command, log and job output: errors and the final status are printed last, so a long result keeps its start (the
# command, the first lines) and its end . Every other result keeps its start, as before.
TAIL_TOOLS = frozenset({"run_command"})
_TAIL_HEAD = 1500


def cap_tool_output(text: str, limit: int = TOOL_RESULT_CHARS, tail: bool = False) -> str:
    if len(text) <= limit:
        return text
    if tail and limit > 2 * _TAIL_HEAD:
        cut = len(text) - limit
        return (text[:_TAIL_HEAD] + f"\n[... {cut} characters cut from the middle; the start and the end (where errors "
                "and the final status are) are kept. Narrow the command or query for the rest ...]\n"
                + text[len(text) - (limit - _TAIL_HEAD):])
    return (text[:limit] + f"\n[truncated: {len(text)} characters in total. "
            "Narrow the query (host, time range, search text) for the rest.]")


def _trim(text: str) -> str:
    if not isinstance(text, str) or len(text) <= _KEPT_HEAD + 80 or text.startswith(_MARK):
        return text
    return f"{_MARK}, {len(text)} characters; head follows] " + text[:_KEPT_HEAD]


def _tool_results(message):
    """Yield (container, key) for every tool result string in one message."""
    if message.get("role") == "tool" and isinstance(message.get("content"), str):
        yield message, "content"
    elif message.get("role") == "user" and isinstance(message.get("content"), list):
        for block in message["content"]:
            if isinstance(block, dict) and block.get("type") == "tool_result" and isinstance(block.get("content"), str):
                yield block, "content"


# Local routes: the bound follows the model's served context . Room is kept for the answer; bytes per token is taken low (JSON-escaped code runs
# about 3), so the request stays inside the window; the context-overflow retry in the runtime remains the backstop.
LOCAL_COMPACT_FALLBACK = 60_000
_BYTES_PER_TOKEN = 3
_LOCAL_SHARE = 0.8
LOCAL_COMPACT_MAX = int(MAX_INPUT_BOUND * 0.9)
# Once triggered, trim well below the trigger so the request prefix (and the engine's prompt cache) changes rarely.
TRIM_TO = 0.6


def local_compact_at(context_tokens: int | None, output_tokens: int, share: float | None = None) -> int:
    """The compaction bound in bytes for a local model with `context_tokens` served context; the fallback when
    the context is unknown or small. share: of the room, instead of the usual 0.8 (a model profile's compact_at)."""
    if not context_tokens:
        return LOCAL_COMPACT_FALLBACK
    room = context_tokens - min(output_tokens, context_tokens // 4)
    # The cap only keeps a huge context from producing an absurd bound.
    return max(LOCAL_COMPACT_FALLBACK, min(LOCAL_COMPACT_MAX, int(room * _BYTES_PER_TOKEN * (share or _LOCAL_SHARE))))


def _string_bytes(text: str) -> int:
    return len(json.dumps(text, ensure_ascii=False).encode("utf-8"))


def compact_history(system: str, messages: list[dict], tools: list[dict], keep_last: int = 1, at: int | None = None,
                    to: int | None = None) -> bool:
    """Trim older tool results in place while the request is too large.

    keep_last counts tool-result rounds (one round = the results of one model
    turn). Compaction starts above `at` and trims down to `to` (default `at`).
    Returns True when anything changed.
    """
    limit = at or COMPACT_AT
    size = input_bound(system, messages, tools)
    if size <= limit:
        return False
    limit = min(limit, to or limit)
    rounds, previous_was_result = [], False
    occurrences = Counter()
    for message in messages:
        results = list(_tool_results(message))
        if results and not previous_was_result:
            rounds.append([])
        if results:
            rounds[-1].extend(results)
            occurrences.update(id(container) for container, _ in results)
        previous_was_result = bool(results)
    changed = False
    for results in rounds[:-keep_last] if keep_last else rounds:
        for container, key in results:
            original = container[key]
            trimmed = _trim(original)
            if trimmed != original:
                # Only these JSON strings change. Count every occurrence of a shared result object.
                size -= (_string_bytes(original) - _string_bytes(trimmed)) * occurrences[id(container)]
                container[key], changed = trimmed, True
        if size <= limit:
            break
    return changed


def call_key(name: str, arguments) -> str:
    return name + ":" + json.dumps(arguments, sort_keys=True, default=str)
