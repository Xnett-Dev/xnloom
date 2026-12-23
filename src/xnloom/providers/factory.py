"""Build a provider adapter from configuration.

Most servers speak the OpenAI chat API, so one adapter covers them; a kind only adds its default address and whether it
runs on the user's own hardware. `local` decides the privacy rules: a local-only run never reaches a provider without it.
"""
from dataclasses import dataclass
from ipaddress import ip_address
from urllib.parse import urlparse

from xnloom.providers.base import AIProvider, ProviderError

# The adapters (and the HTTP client under them) are imported by build(): the command line reads the configuration for
# nearly every command, and most commands never call a model.


@dataclass(frozen=True)
class Kind:
    label: str
    base_url: str | None
    needs_key: bool
    local: bool   # normally runs on the user's own machine or network
    sign_in: bool = False   # the user signs in with an account; there is no key, and the address is fixed


KINDS = {
    "ollama": Kind("Ollama", "http://127.0.0.1:11434", False, True),
    "llamacpp": Kind("llama.cpp", "http://127.0.0.1:8080/v1", False, True),
    "lmstudio": Kind("LM Studio", "http://127.0.0.1:1234/v1", False, True),
    "mlx": Kind("MLX", "http://127.0.0.1:8080/v1", False, True),
    "vllm": Kind("vLLM", "http://127.0.0.1:8000/v1", False, True),
    "openai-compatible": Kind("OpenAI-compatible", None, False, False),
    "openai": Kind("OpenAI", "https://api.openai.com", True, False),
    "chatgpt": Kind("ChatGPT plan", "https://api.openai.com/v1", False, False, True),
    "anthropic": Kind("Anthropic Claude", "https://api.anthropic.com", True, False),
    "gemini": Kind("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", True, False),
    "openrouter": Kind("OpenRouter", "https://openrouter.ai/api/v1", True, False),
    "mistral": Kind("Mistral", "https://api.mistral.ai", True, False),
}


def is_local(kind: str, base_url: str | None) -> bool:
    """Whether the address is this machine or a private network. The address decides, not the kind: an "ollama" entry
    can point at a hosted server. A host name that is not "localhost" or *.local counts as remote unless the
    configuration says otherwise (ProviderConfig.local)."""
    host = (urlparse(base_url or KINDS[kind].base_url or "").hostname or "").lower()
    if host == "localhost" or host.endswith((".localhost", ".local")):
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback


def build(kind: str, *, base_url: str | None = None, api_key: str | None = None, context: int = 0) -> AIProvider:
    spec = KINDS.get(kind)
    if spec is None:
        raise ProviderError(f"unknown provider kind {kind!r}; known: {', '.join(KINDS)}")
    url = base_url or spec.base_url
    if not url:
        raise ProviderError(f"{spec.label} needs a base URL")
    if spec.needs_key and not api_key:
        raise ProviderError(f"{spec.label} needs an API key")
    from xnloom.providers.anthropic import AnthropicProvider
    from xnloom.providers.mistral import MistralProvider
    from xnloom.providers.ollama import OllamaProvider
    from xnloom.providers.openai import OpenAICompatibleProvider, OpenAIProvider
    if kind == "ollama":
        return OllamaProvider(url, num_ctx=context)
    if kind == "anthropic":
        return AnthropicProvider(api_key, url)
    if kind == "openai":
        return OpenAIProvider(api_key, url)
    if kind == "mistral":
        return MistralProvider(api_key, url)
    provider = OpenAICompatibleProvider(url, api_key)
    provider.label = spec.label
    return provider
