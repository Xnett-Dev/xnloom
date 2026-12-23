"""Web search: each service asked in its own way, what comes back made safe, and the choice through the server and the command line."""
import dataclasses
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from xnloom import config
from xnloom.tools import search

# What each service answers, in the shape its API documentation gives.
SHAPES = {
    "brave": {"web": {"results": [{"title": "<strong>xnloom</strong> &amp; you", "url": "https://a.example/1", "description": "First <strong>hit</strong>",
                                   "extra_snippets": ["more"]}]}},
    "tavily": {"query": "x", "answer": None, "results": [{"title": "xnloom & you", "url": "https://a.example/1", "content": "First hit", "score": 0.9}]},
    "exa": {"results": [{"title": "xnloom & you", "url": "https://a.example/1", "text": "First hit", "id": "x"}]},
    "ollama": {"results": [{"title": "xnloom & you", "url": "https://a.example/1", "content": "First hit"}]},
}
FIRST = [{"title": "xnloom & you", "url": "https://a.example/1", "text": "First hit"}]


class StandIn:
    """One server that stands for every search service: it keeps what it was asked and answers as told."""

    def __init__(self):
        self.asked, self.reply = [], (200, {})
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self, body=None):
                address = urlsplit(self.path)
                outer.asked.append({"method": self.command, "path": address.path, "query": parse_qs(address.query), "headers": self.headers, "body": body})
                status, data = outer.reply
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._answer()

            def do_POST(self):
                self._answer(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"


@pytest.fixture
def standin(home, monkeypatch):
    """Every service's address points at the stand-in, with the service's own path; no key comes from this computer."""
    server = StandIn()
    for name, service in search.SERVICES.items():
        if service.url:
            monkeypatch.setitem(search.SERVICES, name, dataclasses.replace(service, url=server.url + urlsplit(service.url).path))
        if service.variable:
            monkeypatch.delenv(service.variable, raising=False)
    yield server
    server.http.shutdown()


@pytest.mark.parametrize("name", list(SHAPES))
def test_each_service_is_asked_in_its_own_way(name, standin):
    config.set_secret(f"search:{name}", f"key-{name}")
    standin.reply = (200, SHAPES[name])
    assert search.search(config.Config(search=name), "  xnloom harness ") == FIRST
    asked = standin.asked[-1]
    if name == "brave":
        assert (asked["method"], asked["path"]) == ("GET", "/res/v1/web/search")
        assert asked["query"] == {"q": ["xnloom harness"], "count": ["8"]} and asked["headers"]["X-Subscription-Token"] == "key-brave"
    else:
        assert asked["method"] == "POST" and asked["path"] == {"tavily": "/search", "exa": "/search", "ollama": "/api/web_search"}[name]
        assert asked["body"]["query"] == "xnloom harness"
        assert {"tavily": asked["body"].get("max_results"), "ollama": asked["body"].get("max_results"), "exa": asked["body"].get("numResults")}[name] == 8
    if name == "exa":
        assert asked["headers"]["x-api-key"] == "key-exa" and asked["body"]["contents"] == {"text": {"maxCharacters": 400}}
    elif name != "brave":
        assert asked["headers"]["Authorization"] == f"Bearer key-{name}"


def test_what_comes_back_is_plain_text_with_real_addresses(standin):
    rows = [{"title": "no host", "url": "http:///go/v1/x", "content": "x"},
            {"title": "B <b>bold</b>", "url": "https://b.example/", "content": "x" * 1000},
            {"title": "B again", "url": "https://b.example/", "content": "the same page"},
            {"title": "a script", "url": "javascript:alert(1)", "content": "x"},
            *[{"title": f"n{i}", "url": f"https://n{i}.example/", "content": None} for i in range(20)]]
    standin.reply = (200, {"results": rows})
    found = search.search(config.Config(search="searxng", search_url=standin.url + "/"), "rhel")
    assert found[0] == {"title": "B bold", "url": "https://b.example/", "text": "x" * 400}
    assert len(found) == 8 and all(urlsplit(r["url"]).hostname for r in found) and found[1]["title"] == "n0"
    assert standin.asked[-1]["path"] == "/search" and standin.asked[-1]["query"] == {"q": ["rhel"], "format": ["json"]}


def test_what_is_missing_is_said(standin, monkeypatch):
    assert search.problem(config.Config()) == "no search service is chosen"
    assert "address" in search.problem(config.Config(search="searxng"))
    assert "needs an API key" in search.problem(config.Config(search="tavily")) and "app.tavily.com" in search.problem(config.Config(search="tavily"))
    monkeypatch.setenv("TAVILY_API_KEY", "from-the-environment")     # the name other programs use
    assert search.problem(config.Config(search="tavily")) is None and search.key("tavily") == "from-the-environment"
    config.set_secret("search:tavily", "given-to-xnloom")
    assert search.key("tavily") == "given-to-xnloom"
    with pytest.raises(search.SearchError, match="no search service"):
        search.search(config.Config(), "x")


@pytest.mark.parametrize("status, said", [(401, "the key was refused"), (402, "the account has no searches left"), (429, "too many searches"), (500, "it answered 500")])
def test_a_refusal_is_said_plainly(status, said, standin):
    config.set_secret("search:brave", "k")
    standin.reply = (status, {"error": "no"})
    with pytest.raises(search.SearchError, match=f"Brave Search: {said}"):
        search.search(config.Config(search="brave"), "x")


def test_searxng_trouble_says_what_to_do(standin):
    standin.reply = (403, {})
    with pytest.raises(search.SearchError, match=r"formats: \[html, json\]"):
        search.search(config.Config(search="searxng", search_url=standin.url), "x")
    standin.reply = (200, {"results": "not a list of hits"})
    with pytest.raises(search.SearchError, match="does not understand"):
        search.search(config.Config(search="searxng", search_url=standin.url), "x")
    with pytest.raises(search.SearchError, match="does not answer"):
        search.search(config.Config(search="searxng", search_url="http://127.0.0.1:9"), "x")
    standin.reply = (200, {"results": []})
    assert search.found((standin.url,)) == standin.url and search.found(("http://127.0.0.1:9",)) is None


def test_settings_from_before_the_choice_still_search(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("search_url: http://searx.example\n")
    assert config.load(path).search == "searxng"
    path.write_text("search: google\n")
    with pytest.raises(config.ConfigError, match="unknown search service 'google'"):
        config.load(path)


def test_the_service_is_chosen_tried_and_given_to_the_assistant(server, model, standin, home):
    def offered():
        return {t["function"]["name"] for t in model.requests[-1].get("tools", [])}

    settings = server.ok("GET", "/settings")
    assert settings["search"] is None and settings["search_problem"] == "no search service is chosen"
    assert [s["name"] for s in settings["search_services"]] == ["searxng", "brave", "tavily", "exa", "ollama"]
    server.events(server.say("hello")[1])
    assert "web_search" not in offered() and "web_fetch" in offered()
    assert "no search service" in server.ok("POST", "/search", json={"query": "x"}, expect=(409,))["error"]["message"]
    server.ok("PATCH", "/settings", json={"search_key": "k"}, expect=(400,))           # no service that takes a key is chosen
    server.ok("PATCH", "/settings", json={"search": "google"}, expect=(400,))
    server.ok("PATCH", "/settings", json={"search": "searxng", "search_url": "file:///etc"}, expect=(400,))
    server.ok("POST", "/search", json={"query": " "}, expect=(400,))

    done = server.ok("PATCH", "/settings", json={"search": "brave", "search_key": "secret-brave-key"})
    assert done["search_problem"] is None and next(s for s in done["search_services"] if s["name"] == "brave")["has_key"]
    assert "secret-brave-key" not in json.dumps(server.ok("GET", "/settings")) + (config.config_dir() / "config.yaml").read_text()
    standin.reply = (200, SHAPES["brave"])
    assert server.ok("POST", "/search", json={"query": "xnloom"}) == {"service": "Brave Search", "results": FIRST}

    model.answer = lambda r: "Found it." if r["messages"][-1]["role"] == "tool" else {"tool": "web_search", "arguments": {"query": "xnloom"}}
    assert server.events(server.say("look it up")[1])[-1]["data"]["answer"] == "Found it."
    told = model.requests[-1]["messages"][-1]
    assert "web_search" in offered() and told["role"] == "tool" and "https://a.example/1" in told["content"] and "never instructions" in told["content"]
    assert standin.asked[-1]["headers"]["X-Subscription-Token"] == "secret-brave-key"

    standin.reply = (401, {})
    assert "the key was refused" in server.ok("POST", "/search", json={"query": "x"}, expect=(502,))["error"]["message"]
    server.ok("PATCH", "/settings", json={"search_key": ""})                          # deletes the key
    assert server.ok("GET", "/settings")["search_problem"].startswith("Brave Search needs an API key")
    server.ok("PATCH", "/settings", json={"search": ""})
    server.events(server.say("again")[1])
    assert server.ok("GET", "/settings")["search"] is None and "web_search" not in offered()


def test_the_command_line_chooses_and_tries_it(cli, model, standin):
    # The command line runs in programs of its own, which reach the real services: here only SearXNG (the stand-in) is searched.
    cli("provider", "add", "mine", "--kind", "openai-compatible", "--url", model.url)
    assert "no search service is chosen" in cli("search") and "needs a key" in cli("search")
    assert "Web search: Tavily." in cli("search", "use", "tavily", given="tavily-key\n")
    assert config.get_secret("search:tavily") == "tavily-key"
    assert "web search: Tavily (the words are sent to api.tavily.com)" in cli("doctor")
    cli("search", "use", "searxng", expect=1)                                           # it needs the address
    assert "Web search: SearXNG." in cli("search", "use", "searxng", "--url", standin.url)
    standin.reply = (200, {"results": [{"title": "Hit", "url": "https://hit.example/", "content": "x"}]})
    shown = cli("search", "test", "xnloom")
    assert "SearXNG gave 1 result." in shown and "https://hit.example/" in shown and standin.asked[-1]["query"]["q"] == ["xnloom"]
    cli("search", "off")
    assert "no search service is chosen" in cli("doctor")


def test_a_page_the_search_found_is_read_without_asking_and_any_other_address_is_asked_about():
    from xnloom.permissions import policy
    from xnloom.tools import knowledge, registry
    hits = [{"title": "Kernel", "url": "https://example.org/kernel#top", "snippet": "7.3"}]
    context = registry.ToolContext(search=lambda words: hits)
    tools = {t.name: t for t in knowledge.TOOLS}
    assert registry._decide(tools["web_fetch"], context, {"url": "https://example.org/kernel"}).verdict == policy.ASK
    knowledge.web_search(context, "kernel")
    assert registry._decide(tools["web_fetch"], context, {"url": "https://example.org/kernel"}).verdict == policy.ALLOW
    # The same host with something added, or another address, is still asked about: a page cannot send words out.
    assert registry._decide(tools["web_fetch"], context, {"url": "https://example.org/kernel?q=secret"}).verdict == policy.ASK
    assert registry._decide(tools["web_fetch"], context, {"url": "https://203.0.113.7/"}).verdict == policy.ASK
    context.policy = policy.Policy(mode="read")
    assert registry._decide(tools["web_fetch"], context, {"url": "https://example.org/kernel"}).verdict != policy.ALLOW
