"""Model servers that already run on this computer, at the addresses they use unless told otherwise.

Only this computer is asked, and only for its list of models: nothing is sent to a model, and no other machine is
contacted. What answers is offered to the user, who decides whether it is added.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import httpx

# (kind, address, where the list of models is, a name for people). Several programs share 8080; they all speak the OpenAI API.
PLACES = [
    ("ollama", "http://127.0.0.1:11434", "/api/tags", "Ollama"),
    ("lmstudio", "http://127.0.0.1:1234/v1", "/models", "LM Studio"),
    ("llamacpp", "http://127.0.0.1:8080/v1", "/models", "llama.cpp, llama-swap, MLX or LocalAI"),
    ("vllm", "http://127.0.0.1:8000/v1", "/models", "vLLM"),
    ("openai-compatible", "http://127.0.0.1:1337/v1", "/models", "Jan"),
    ("openai-compatible", "http://127.0.0.1:5001/v1", "/models", "KoboldCpp"),
]


def _ask(place: tuple, timeout: float) -> dict | None:
    kind, url, path, label = place
    try:
        response = httpx.get(url + path, timeout=timeout)
        body = response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(body, dict):
        return None
    rows = body.get("models") if kind == "ollama" else body.get("data")
    if not isinstance(rows, list):
        return None
    names = [str(r.get("name") or r.get("id") or r.get("model")) for r in rows if isinstance(r, dict)]
    return {"kind": kind, "base_url": url, "label": label, "models": len(names), "examples": names[:5]}


def find(known: list[str] | tuple = (), timeout: float = 0.8) -> list[dict]:
    """The servers that answer, without those at an address in `known`."""
    same = {u.rstrip("/").removesuffix("/v1") for u in known if u}
    places = [p for p in PLACES if p[1].removesuffix("/v1") not in same]
    with ThreadPoolExecutor(max_workers=len(places) or 1) as pool:
        return [row for row in pool.map(lambda p: _ask(p, timeout), places) if row]
