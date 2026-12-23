"""Web search: one tool for the assistant, several services to choose from. The person chooses the service; the model only asks.

A key is only ever sent to the address of its own service, which is fixed here. SearXNG is the person's own server.
"""
from __future__ import annotations

import html
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from xnloom import __version__, brand
from xnloom import config as configuration

COUNT = 8
TEXT = 400


class SearchError(Exception):
    """A search that could not be made, said so that the person (or the model) knows what to do."""


@dataclass(frozen=True)
class Service:
    label: str
    url: str                  # where the words go; empty for SearXNG, whose address is the person's own
    variable: str | None      # the environment variable other programs read the key from; None: no key
    keys: str                 # where to get a key, or how to set the service up
    note: str


SERVICES = {
    "searxng": Service("SearXNG", "", None, "https://docs.searxng.org", "your own server, free; it asks the search engines you choose"),
    "brave": Service("Brave Search", "https://api.search.brave.com/res/v1/web/search", "BRAVE_API_KEY", "https://api-dashboard.search.brave.com",
                     "Brave's own index of the web"),
    "tavily": Service("Tavily", "https://api.tavily.com/search", "TAVILY_API_KEY", "https://app.tavily.com", "made for AI assistants"),
    "exa": Service("Exa", "https://api.exa.ai/search", "EXA_API_KEY", "https://dashboard.exa.ai/api-keys", "search by meaning, made for AI assistants"),
    "ollama": Service("Ollama web search", "https://ollama.com/api/web_search", "OLLAMA_API_KEY", "https://ollama.com/settings/keys",
                      "with an account at ollama.com"),
}


def key(name: str) -> str | None:
    """The key given to xnloom, or else the one other programs use from the environment."""
    service = SERVICES[name]
    if service.variable is None:
        return None
    return configuration.get_secret(f"search:{name}") or os.environ.get(service.variable) or None


def problem(config) -> str | None:
    """Why web search cannot be used now, or None when it can."""
    name = config.search
    if not name:
        return "no search service is chosen"
    if name not in SERVICES:
        return f"unknown search service {name!r}; known: {', '.join(SERVICES)}"
    if name == "searxng":
        return None if config.search_url else "SearXNG needs the address of your server"
    return None if key(name) else f"{SERVICES[name].label} needs an API key ({SERVICES[name].keys})"


def describe(config) -> str:
    if why := problem(config):
        return why
    service = SERVICES[config.search]
    return f"{service.label} at {config.search_url}" if config.search == "searxng" else f"{service.label} (the words are sent to {service.url.split('/')[2]})"


def found(addresses=("http://127.0.0.1:8888", "http://127.0.0.1:8080")) -> str | None:
    """A SearXNG server on this computer that answers in JSON, at its usual addresses."""
    import httpx
    for address in addresses:
        try:
            with _client() as http:
                response = http.get(address + "/search", params={"q": "xnloom", "format": "json"}, timeout=2)
            if response.status_code == 200 and isinstance(response.json().get("results"), list):
                return address
        except (httpx.HTTPError, ValueError, AttributeError):
            pass
    return None


def search(config, query: str, count: int = COUNT) -> list[dict]:
    """The results: title, address and a short text, at most count of them."""
    import httpx
    if why := problem(config):
        raise SearchError(why)
    name = config.search
    label = SERVICES[name].label
    try:
        rows = _ASK[name](config, query.strip()[:400], count)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code in (401, 403) and name == "searxng":
            raise SearchError(f"SearXNG answered {code}: turn on the JSON format in its settings.yml (search: formats: [html, json])") from exc
        why = {401: "the key was refused", 403: "the key was refused", 402: "the account has no searches left",
               429: "too many searches just now, or none left this month"}.get(code, f"it answered {code}")
        raise SearchError(f"{label}: {why}") from exc
    except httpx.HTTPError as exc:
        raise SearchError(f"{label} does not answer: {exc}") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise SearchError(f"{label} gave an answer xnloom does not understand") from exc
    found, seen = [], set()
    for row in rows:
        url = str(row.get("url") or "")
        address = urlsplit(url)
        if address.scheme in ("https", "http") and address.hostname and url not in seen:      # some engines give links without a host
            seen.add(url)
            found.append({"title": _plain(row.get("title"))[:300], "url": url, "text": _plain(row.get("text"))[:TEXT]})
    return found[:count]


def _plain(text) -> str:
    """Text without the markup some services put around the words that matched."""
    return " ".join(html.unescape(re.sub(r"<[^>]{0,200}>", "", str(text or ""))).split())


def _client(**headers):
    import httpx
    return httpx.Client(timeout=30, headers={"User-Agent": f"{brand.NAME}/{__version__}", "Accept": "application/json", **headers})


def _searxng(config, query, count):
    with _client() as http:
        response = http.get(config.search_url.rstrip("/") + "/search", params={"q": query, "format": "json"})
    response.raise_for_status()
    return [{"title": r.get("title"), "url": r.get("url"), "text": r.get("content")} for r in response.json().get("results", [])]


def _brave(config, query, count):
    with _client(**{"X-Subscription-Token": key("brave")}) as http:
        response = http.get(SERVICES["brave"].url, params={"q": query, "count": min(count, 20)})
    response.raise_for_status()
    return [{"title": r.get("title"), "url": r.get("url"), "text": r.get("description")} for r in (response.json().get("web") or {}).get("results", [])]


def _tavily(config, query, count):
    with _client(Authorization=f"Bearer {key('tavily')}") as http:
        response = http.post(SERVICES["tavily"].url, json={"query": query, "max_results": min(count, 20)})
    response.raise_for_status()
    return [{"title": r.get("title"), "url": r.get("url"), "text": r.get("content")} for r in response.json().get("results", [])]


def _exa(config, query, count):
    with _client(**{"x-api-key": key("exa")}) as http:
        response = http.post(SERVICES["exa"].url, json={"query": query, "numResults": count, "contents": {"text": {"maxCharacters": TEXT}}})
    response.raise_for_status()
    return [{"title": r.get("title"), "url": r.get("url"), "text": r.get("text") or " ".join(r.get("highlights") or [])}
            for r in response.json().get("results", [])]


def _ollama(config, query, count):
    with _client(Authorization=f"Bearer {key('ollama')}") as http:
        response = http.post(SERVICES["ollama"].url, json={"query": query, "max_results": min(count, 10)})
    response.raise_for_status()
    return [{"title": r.get("title"), "url": r.get("url"), "text": r.get("content")} for r in response.json().get("results", [])]


_ASK = {"searxng": _searxng, "brave": _brave, "tavily": _tavily, "exa": _exa, "ollama": _ollama}
