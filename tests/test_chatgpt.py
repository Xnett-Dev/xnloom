"""Sign in with ChatGPT and the Responses API, against a stand-in for OpenAI's servers that signs real ID tokens."""
import base64
import contextlib
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from xnloom import config
from xnloom.providers import chatgpt
from xnloom.providers.base import ProviderError

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class OpenAI:
    def __init__(self):
        self.forms, self.requests, self.codes, self.events = [], [], {}, []
        self.scope, self.subject, self.nonce, self.life, self.asked = chatgpt.SCOPES, "user-1", None, 3600, {"nonce": ""}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, data, status=200):
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.endswith("openid-configuration"):
                    self._json({"issuer": "https://issuer.test", "jwks_uri": f"{outer.url}/jwks", "revocation_endpoint": f"{outer.url}/revoke"})
                elif self.path == "/jwks":
                    self._json({"keys": [{**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())), "kid": "k", "use": "sig", "alg": "RS256"}]})
                else:
                    outer.requests.append({"authorization": self.headers["Authorization"]})
                    self._json({"models": [{"slug": "gpt-a", "visibility": "list"}, {"slug": "old", "visibility": "hide"}]})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
                if self.path == "/v1/responses":
                    outer.requests.append({**json.loads(raw), "authorization": self.headers["Authorization"]})
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for event in outer.events.pop(0):
                        self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                    return
                form = {k: v[0] for k, v in parse_qs(raw).items()}
                outer.forms.append((self.path, form))
                if self.path == "/revoke":
                    return self._json({})
                self._json(*outer.token(form))
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def authorize(self, url, **changes):
        """What the browser does: the user agrees, and it goes back to the address it was given."""
        asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        self.codes["code-1"] = asked
        answer = {"code": "code-1", "state": asked["state"], "client_id": "oaiapp_1", **changes}
        return asked, f"{asked['redirect_uri']}?{urlencode(answer)}"

    def token(self, form):
        if form["grant_type"] == "refresh_token":
            if form["refresh_token"] != f"refresh-{len(self.forms) - 1}":
                return {"error": "invalid_grant"}, 400
        else:
            asked = self.codes.pop(form["code"])
            proof = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            if proof != asked["code_challenge"] or form["redirect_uri"] != asked["redirect_uri"]:
                return {"error": "invalid_grant"}, 400
            self.asked = asked
        n = len(self.forms)
        claims = {"iss": "https://issuer.test", "sub": self.subject, "aud": form["client_id"], "exp": time.time() + 60, "nonce": self.nonce or self.asked["nonce"],
                  "email": "someone@example.org"}
        return {"access_token": f"access-{n}", "refresh_token": f"refresh-{n}", "id_token": jwt.encode(claims, KEY, "RS256", headers={"kid": "k"}),
                "expires_in": self.life, "scope": self.scope}, 200


@pytest.fixture
def openai(monkeypatch):
    stand_in = OpenAI()
    monkeypatch.setattr(chatgpt, "AUTH", stand_in.url)
    monkeypatch.setattr(chatgpt, "API", f"{stand_in.url}/v1")
    yield stand_in
    stand_in.http.shutdown()


def sign_in(openai, saved=None, **changes):
    stored = []
    attempt = chatgpt.SignIn("urn:uuid:here", saved, stored.append)
    asked, back = openai.authorize(attempt.url, **changes)
    page = httpx.get(back, trust_env=False).text
    return attempt, asked, stored, page


def test_the_first_sign_in_registers_and_the_next_one_reuses_it(openai):
    attempt, asked, [saved], page = sign_in(openai)
    assert attempt.state == "done" and "signed in" in page
    assert (asked["client_id"], asked["agent_name_hint"], asked["ext_agent_host_id"]) == ("dynamic_agent_client", "xnloom", "urn:uuid:here")
    assert asked["redirect_uri"].startswith("http://127.0.0.1:") and asked["code_challenge_method"] == "S256"
    assert (saved["client_id"], saved["subject"], saved["access_token"]) == ("oaiapp_1", "user-1", "access-1")
    assert openai.forms[0][1]["client_id"] == "oaiapp_1" and "client_secret" not in openai.forms[0][1]
    _, asked, [again], _ = sign_in(openai, saved)
    assert asked["client_id"] == "oaiapp_1" and "agent_name_hint" not in asked and asked["id_token_hint"] == saved["id_token"]
    assert again["access_token"] == "access-2"


@pytest.mark.parametrize("change, why", [
    (lambda o: setattr(o, "nonce", "other"), "another sign-in"),
    (lambda o: setattr(o, "scope", "openid"), "did not allow the use of your ChatGPT plan"),
    (lambda o: setattr(o, "subject", "user-2"), "another ChatGPT account")])
def test_an_answer_that_is_not_right_is_not_kept(openai, change, why):
    change(openai)
    attempt, _, stored, _ = sign_in(openai, {"client_id": "oaiapp_1", "subject": "user-1"})
    assert attempt.state == "failed" and why in attempt.problem and not stored


def test_a_refusal_a_strange_state_and_another_client(openai):
    attempt, _, stored, _ = sign_in(openai, error="access_denied")
    assert attempt.problem == "you did not allow it" and not stored
    attempt, _, stored, _ = sign_in(openai, state="guessed")
    assert attempt.state == "waiting" and not stored and not openai.forms
    attempt.cancel()
    attempt, _, stored, _ = sign_in(openai, {"client_id": "oaiapp_9"})
    assert attempt.state == "failed" and not stored and not openai.forms


def provider(openai, **changes):
    box = [{"client_id": "oaiapp_1", "access_token": "access-0", "refresh_token": "refresh-0", "expires_at": time.time() + 3600, **changes}]
    return chatgpt.ChatGPTProvider(lambda: box[0], lambda new: box.__setitem__(0, new)), box


def test_tokens_are_renewed_once_and_a_lost_session_says_so(openai):
    p, box = provider(openai, expires_at=time.time() + 10)
    threads = [threading.Thread(target=p.models) for _ in range(5)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(openai.forms) == 1 and box[0]["refresh_token"] == "refresh-1" and box[0]["client_id"] == "oaiapp_1"
    assert {r["authorization"] for r in openai.requests} == {"Bearer access-1"}
    box[0].update(expires_at=0, refresh_token="gone")
    with pytest.raises(ProviderError, match="sign in again"):
        p.models()


def completed(*output, status="completed", **more):
    return {"type": f"response.{status}", "response": {"status": status, "output": list(output), "usage": {
        "input_tokens": 30, "output_tokens": 4, "input_tokens_details": {"cached_tokens": 10}}, **more}}


def test_a_tool_call_and_the_answer(openai):
    p, _ = provider(openai)
    tool = {"name": "read_file", "description": "Read", "parameters": {"type": "object"}}
    openai.events = [[completed({"type": "reasoning"}, {"type": "function_call", "namespace": "xnloom", "call_id": "c1", "name": "read_file", "arguments": '{"path": "a"}'})],
                     [{"type": "response.output_text.delta", "delta": "Do"}, {"type": "response.output_text.delta", "delta": "ne"},
                      completed({"type": "message", "content": [{"type": "output_text", "text": "Done"}]})]]
    messages = [{"role": "user", "content": "look", "images": [{"media_type": "image/png", "data": "AA"}]}]
    first = p.chat(system="Be kind", messages=messages, tools=[tool], model="gpt-a")
    assert first.stop_reason == "tool_use" and first.tool_calls[0].arguments == {"path": "a"} and first.usage_reported
    messages += [first.assistant_message, *p.tool_result_messages(first.tool_calls, ["text"])]
    seen = []
    second = p.chat(system="Be kind", messages=messages, tools=[tool], model="gpt-a", on_delta=lambda *d: seen.append(d))
    assert (second.text, second.stop_reason, second.cache_read_tokens) == ("Done", "stop", 10) and seen == [("text", "Do"), ("text", "ne")]
    sent = openai.requests[-1]
    assert (sent["store"], sent["stream"], sent["instructions"]) == (False, True, "Be kind") and not {"max_output_tokens", "temperature"} & set(sent)
    assert sent["tools"][0]["type"] == "namespace" and sent["tools"][0]["tools"][0]["name"] == "read_file"
    assert [i.get("type") for i in sent["input"]] == [None, "function_call", "function_call_output"]
    assert sent["input"][0]["content"][1] == {"type": "input_image", "image_url": "data:image/png;base64,AA"}
    assert sent["input"][1]["call_id"] == sent["input"][2]["call_id"] == "c1"


def test_only_a_complete_answer_counts(openai):
    p, _ = provider(openai)
    ask = dict(system="s", messages=[{"role": "user", "content": "x"}], tools=[], model="gpt-a")
    openai.events = [[{"type": "response.output_text.delta", "delta": "half"}],
                     [{"type": "response.failed", "response": {"error": {"code": "subscription_sharing_usage_limit_exceeded", "message": "m"}}}],
                     [completed({"type": "message", "content": [{"type": "output_text", "text": "cut"}]}, status="incomplete",
                                incomplete_details={"reason": "max_output_tokens"})]]
    with pytest.raises(ProviderError, match="stopped before it was complete"):
        p.chat(**ask)
    with pytest.raises(ProviderError, match="limit of your ChatGPT plan"):
        p.chat(**ask)
    assert p.chat(**ask).stop_reason == "length"


def test_through_the_server(server, openai):
    server.ok("PUT", "/settings/providers/gpt", json={"kind": "chatgpt", "base_url": "https://elsewhere.example"}, expect=(400,))
    server.ok("PUT", "/settings/providers/gpt", json={"kind": "chatgpt", "local": True}, expect=(400,))
    server.ok("PUT", "/settings/providers/gpt", json={"kind": "chatgpt", "secret": "x"}, expect=(400,))
    server.ok("PUT", "/settings/providers/gpt", json={"kind": "chatgpt"})
    assert "sign in" in server.ok("POST", "/settings/providers/gpt/test", json={})["problem"]
    path = "/settings/providers/gpt/sign-in"
    _, back = openai.authorize(server.ok("POST", path, json={})["url"])
    assert server.ok("GET", path)["state"] == "waiting"
    assert server.ok("POST", path, json={"callback": back})["state"] == "done"       # pasted, from a browser on another computer
    row = next(p for p in server.ok("GET", "/settings")["providers"] if p["name"] == "gpt")
    assert row["has_key"] and not row["is_local"] and "access-1" not in json.dumps(server.ok("GET", "/settings"))
    assert "gpt/gpt-a" in [m["name"] for m in server.ok("GET", "/models?fresh=1")["models"]]
    assert server.ok("DELETE", "/settings/providers/gpt")["notice"] is None
    assert openai.forms[-1] == ("/revoke", {"token": "refresh-1", "token_type_hint": "refresh_token", "client_id": "oaiapp_1"})


def test_the_account_never_becomes_a_key(server, openai):
    """Another kind of provider under the same name gets neither the stored account nor one from a sign-in still open."""
    row, path = "/settings/providers/gpt", "/settings/providers/gpt/sign-in"
    server.ok("PUT", row, json={"kind": "chatgpt"})
    server.ok("POST", path, json={"callback": openai.authorize(server.ok("POST", path, json={})["url"])[1]})
    assert config.get_secret("account:gpt") and config.get_secret("provider:gpt") is None
    server.ok("PUT", row, json={"kind": "chatgpt", "enabled": False})      # the same place: still signed in
    assert config.get_secret("account:gpt")

    _, late = openai.authorize(server.ok("POST", path, json={})["url"])
    server.ok("PUT", row, json={"kind": "openai-compatible", "base_url": "http://127.0.0.1:9/v1"})
    assert openai.forms[-1][0] == "/revoke" and config.get_secret("account:gpt") is None
    server.ok("POST", path, json={"callback": late}, expect=(400,))
    with contextlib.suppress(httpx.HTTPError):
        httpx.get(late, trust_env=False, timeout=3)
    assert config.get_secret("account:gpt") is None and config.get_secret("provider:gpt") is None


def test_cancelled_while_openai_answers(openai, monkeypatch):
    """The tokens that arrive after a cancel are given back, not kept."""
    stored, exchange = [], chatgpt.SignIn._exchange

    def slow(self, got):
        account = exchange(self, got)
        self.cancel()
        return account
    monkeypatch.setattr(chatgpt.SignIn, "_exchange", slow)
    attempt = chatgpt.SignIn("urn:uuid:here", None, stored.append)
    attempt.finish(openai.authorize(attempt.url)[1])
    assert (attempt.state, attempt.problem, stored) == ("failed", "cancelled", []) and openai.forms[-1][0] == "/revoke"
