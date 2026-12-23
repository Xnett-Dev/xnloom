"""Text as vectors, from any server with the OpenAI embeddings API (Ollama, llama.cpp, vLLM, LM Studio, OpenAI)."""
from __future__ import annotations

import math
from array import array

import httpx

from xnloom.providers.base import ProviderError


def embed(base_url: str, model: str, texts: list[str], api_key: str | None = None) -> list[array]:
    root = base_url.rstrip("/")
    root = root if root.endswith("/v1") or root.endswith("/openai") else root + "/v1"
    try:
        response = httpx.post(f"{root}/embeddings", json={"model": model, "input": texts}, timeout=60,
                              headers={"Authorization": f"Bearer {api_key}"} if api_key else {})
        response.raise_for_status()
        rows = sorted(response.json()["data"], key=lambda r: r.get("index", 0))
        vectors = [_unit(r["embedding"]) for r in rows]
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise ProviderError(f"{model} made no embeddings: {exc}") from exc
    if len(vectors) != len(texts):
        raise ProviderError(f"{model} answered with {len(vectors)} vectors for {len(texts)} texts")
    return vectors


def _unit(values) -> array:
    size = math.sqrt(sum(v * v for v in values)) or 1.0
    return array("f", (v / size for v in values))


def similarity(a, b) -> float:
    """Cosine of two vectors from embed()."""
    return sum(x * y for x, y in zip(a, b)) if len(a) == len(b) else 0.0
