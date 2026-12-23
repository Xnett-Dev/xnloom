"""Use a ChatGPT plan: "Sign in with ChatGPT" for open-source programs that run on the user's computer.

Follows https://developers.openai.com/siwc/token-sharing-open-source (read 2026-12-17): the first sign-in registers this
program for the account (dynamic_agent_client) and returns a client id of its own; OAuth with PKCE, a callback on
127.0.0.1, no client secret. Answers come from the public Responses API with store: false and stream: true. The tokens
are one stored secret and are only ever sent to OpenAI: this kind of provider takes no other address.
"""
import base64
import hashlib
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from xnloom import brand
from xnloom.providers.base import AIProvider, ProviderError, ProviderResult, StreamInterrupted, ToolCall, usage_count
from xnloom.providers.openai import server_reason
from xnloom.providers.transport import sse, stream

AUTH = "https://auth.openai.com"
API = "https://api.openai.com/v1"
REGISTER = "dynamic_agent_client"
PLAN = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN}"
CALLBACK = "/auth/callback"
USAGE = "https://chatgpt.com/settings/usage"
TOOLS = "xnloom"     # this route takes functions only in a named group
# What to tell the user; the server's own message follows for anything else.
PROBLEMS = {
    "subscription_sharing_usage_limit_exceeded": f"the limit of your ChatGPT plan, or the one you set for this app, is reached: {USAGE}",
    "subscription_sharing_user_not_eligible": "this ChatGPT account or workspace may not use its plan in other programs",
    "subscription_sharing_invalid_user": "sign in with ChatGPT again",
}
_renewing = threading.Lock()


def _token(data: dict) -> dict:
    """One call to the token endpoint, with the answer's expiry as a time."""
    try:
        response = httpx.post(f"{AUTH}/api/accounts/oauth/token", data={**data, "resource": API}, timeout=30)
        if response.status_code >= 400:
            error = response.json().get("error") if "json" in response.headers.get("content-type", "") else None
            code = error.get("code") if isinstance(error, dict) else error
            if data["grant_type"] == "refresh_token" and response.status_code < 500 and code != "invalid_client":
                raise ProviderError("the ChatGPT sign-in has ended; sign in again")
            raise ProviderError(f"ChatGPT refused the sign-in: {code or response.status_code}")
        found = response.json()
        return {**found, "expires_at": time.time() + float(found["expires_in"])}
    except (httpx.HTTPError, ValueError, KeyError, AttributeError) as exc:
        raise ProviderError(f"ChatGPT did not answer the sign-in: {type(exc).__name__}") from exc


def _identity(id_token: str, client_id: str, nonce: str) -> dict:
    import jwt     # comes with the server; the rest of the providers need only httpx
    try:
        found = httpx.get(f"{AUTH}/.well-known/openid-configuration", timeout=15).raise_for_status().json()
        key = jwt.PyJWKClient(found["jwks_uri"], timeout=15).get_signing_key_from_jwt(id_token)
        claims = jwt.decode(id_token, key.key, algorithms=["RS256", "ES256"], audience=client_id, issuer=found["issuer"],
                            options={"require": ["exp", "sub", "aud", "iss"]})
    except (httpx.HTTPError, jwt.PyJWTError, ValueError, KeyError) as exc:
        raise ProviderError(f"the answer from ChatGPT could not be verified: {type(exc).__name__}") from exc
    if not secrets.compare_digest(str(claims.get("nonce")), nonce):
        raise ProviderError("the answer from ChatGPT belongs to another sign-in")
    return claims


class SignIn:
    """One attempt. `url` opens in the browser; the browser comes back to this computer, or the user pastes the address
    it ended at. state: waiting, done or failed."""

    def __init__(self, host_id: str, saved: dict | None, store, seconds: float = 600):
        self.state, self.problem = "waiting", ""
        self._saved, self._store, self._done = saved or {}, store, threading.Lock()
        self._deciding = threading.Lock()     # cancelled or stored, never both
        self._check, self._nonce, self._verifier = (secrets.token_urlsafe(48) for _ in range(3))
        self._client = self._saved.get("client_id")
        attempt = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if urlsplit(self.path).path != CALLBACK:
                    self.send_error(404)
                    return
                attempt.finish(self.path)
                text = "You are signed in. You can close this page." if attempt.state == "done" else f"Not signed in: {attempt.problem}"
                body = text.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass     # the address holds the code

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self._server.timeout = 1
        self._redirect = f"http://127.0.0.1:{self._server.server_port}{CALLBACK}"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self._verifier.encode()).digest()).rstrip(b"=").decode()
        hints = {"id_token_hint": self._saved.get("id_token"), "login_hint": self._saved.get("email")} if self._client else {"agent_name_hint": brand.NAME}
        self.url = f"{AUTH}/api/accounts/authorize?" + urlencode({
            "client_id": self._client or REGISTER, "ext_agent_host_id": host_id, "response_type": "code", "redirect_uri": self._redirect, "scope": SCOPES,
            "resource": API, "state": self._check, "nonce": self._nonce, "code_challenge_method": "S256", "code_challenge": challenge,
            **{k: v for k, v in hints.items() if v}})
        self._until = time.monotonic() + seconds
        threading.Thread(target=self._listen, daemon=True, name="chatgpt-sign-in").start()

    def _listen(self):
        while self.state == "waiting" and time.monotonic() < self._until:
            self._server.handle_request()
        self._server.server_close()
        self.cancel("nobody finished the sign-in within ten minutes")

    def _end(self, state, problem=""):
        self.state, self.problem = state, problem

    def cancel(self, problem="cancelled"):
        """After this, the attempt stores nothing."""
        with self._deciding:
            if self.state == "waiting":
                self._end("failed", problem)

    def finish(self, address: str) -> None:
        """The address the browser came back to."""
        with self._done:
            if self.state != "waiting":
                return
            got = {k: v[0] for k, v in parse_qs(urlsplit(address.strip()).query).items()}
            if not secrets.compare_digest(got.get("state", ""), self._check):
                return     # not from this attempt: keep waiting for the right one
            try:
                account = self._exchange(got)
                with self._deciding:
                    if wanted := self.state == "waiting":
                        self._store(account)
                        self._end("done")
                if not wanted:
                    sign_out(account)
            except ProviderError as exc:
                self.cancel(str(exc))

    def _exchange(self, got: dict) -> dict:
        if got.get("error"):
            raise ProviderError("you did not allow it" if got["error"] == "access_denied" else f"ChatGPT said {got['error'][:80]}")
        client = self._client or got.get("client_id")
        if not got.get("code") or not client or client == REGISTER or got.get("client_id", client) != client:
            raise ProviderError("the answer from ChatGPT is not complete; try again")
        tokens = _token({"grant_type": "authorization_code", "client_id": client, "code": got["code"], "code_verifier": self._verifier,
                         "redirect_uri": self._redirect})
        claims = _identity(tokens.get("id_token") or "", client, self._nonce)
        if self._saved.get("subject") not in (None, claims["sub"]):
            raise ProviderError("that is another ChatGPT account; add it as a provider of its own")
        if PLAN not in (tokens.get("scope") or "").split():
            raise ProviderError("you signed in, but did not allow the use of your ChatGPT plan")
        return {"client_id": client, "subject": claims["sub"], "email": claims.get("email"), **_kept(tokens)}


def _kept(tokens: dict) -> dict:
    return {k: tokens[k] for k in ("access_token", "refresh_token", "id_token", "expires_at") if tokens.get(k)}


def sign_out(saved: dict) -> None:
    """End the renewable session at OpenAI. Raises ProviderError when that was not confirmed."""
    try:
        found = httpx.get(f"{AUTH}/.well-known/openid-configuration", timeout=10).raise_for_status().json()
        httpx.post(found["revocation_endpoint"], timeout=10, data={"token": saved["refresh_token"], "token_type_hint": "refresh_token",
                                                                   "client_id": saved["client_id"]}).raise_for_status()
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise ProviderError("ChatGPT did not confirm the sign-out; remove xnloom under Settings in ChatGPT") from exc


def to_input(messages: list[dict]) -> list[dict]:
    """The harness's messages (OpenAI chat form) as Responses input items."""
    out = []
    for m in messages:
        role, text = m["role"], m.get("content") or ""
        if role == "tool":
            out.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": text})
            continue
        if images := m.get("images"):
            out.append({"role": role, "content": [{"type": "input_text", "text": text or "(see the attached image)"},
                                                  *({"type": "input_image", "image_url": f"data:{i['media_type']};base64,{i['data']}"} for i in images)]})
        elif text:
            out.append({"role": "developer" if role == "system" else role, "content": text})
        for call in m.get("tool_calls") or []:
            out.append({"type": "function_call", "namespace": TOOLS, "call_id": call["id"], "name": call["function"]["name"],
                        "arguments": call["function"]["arguments"] or "{}"})
    return out


class ChatGPTProvider(AIProvider):
    label = "ChatGPT"

    def __init__(self, load, store):
        self._load, self._store = load, store

    def _access(self) -> str:
        """A token that is valid for a while yet. One renewal at a time: each one replaces the renewal token."""
        with _renewing:
            saved = self._load()
            if not saved or not saved.get("refresh_token"):
                raise ProviderError("sign in with ChatGPT first")
            if saved["expires_at"] - time.time() < 300:
                fresh = _token({"grant_type": "refresh_token", "client_id": saved["client_id"], "refresh_token": saved["refresh_token"]})
                saved = {**saved, **_kept(fresh)}
                self._store(saved)
            return saved["access_token"]

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._access()}", "Content-Type": "application/json"}

    def models(self) -> list[dict]:
        try:
            rows = httpx.get(f"{API}/models", headers=self._headers(), timeout=15).raise_for_status().json()["models"]
            return [{"id": r["slug"], "tools": True} for r in rows if r.get("visibility") == "list"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise ProviderError(f"ChatGPT did not list its models: {_reason(exc)}") from exc

    def chat(self, *, system, messages, tools, model, max_tokens=4096, on_delta=None) -> ProviderResult:
        """max_tokens is not sent: this route refuses a limit on the answer."""
        functions = [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["parameters"], "strict": False} for t in tools]
        body = {"model": model, "instructions": system, "input": to_input(messages), "store": False, "stream": True}
        if functions:
            body["tools"] = [{"type": "namespace", "name": TOOLS, "description": "The tools of this conversation.", "tools": functions}]
        try:
            final = self._read(stream(f"{API}/responses", headers=self._headers(), json=body, timeout=600), on_delta or (lambda *_: None))
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"ChatGPT call failed: {_reason(exc)}") from exc
        return self._result(final)

    @staticmethod
    def _read(lines, on_delta) -> dict:
        text = []
        for event in sse(lines):
            kind = event.get("type")
            if kind == "response.output_text.delta":
                text.append(event["delta"])
                on_delta("text", event["delta"])
            elif kind == "response.reasoning_summary_text.delta":
                on_delta("thinking", event["delta"])
            elif kind in ("response.completed", "response.incomplete"):
                return event["response"]
            elif kind in ("response.failed", "error"):
                error = (event.get("response") or {}).get("error") or event.get("error") or event
                raise ValueError(PROBLEMS.get(error.get("code")) or error.get("message") or "no reason given")
        raise StreamInterrupted("".join(text))

    @staticmethod
    def _result(final: dict) -> ProviderResult:
        usage = final.get("usage") if isinstance(final.get("usage"), dict) else {}
        details = usage.get("input_tokens_details") if isinstance(usage.get("input_tokens_details"), dict) else {}
        inp, inp_ok = usage_count(usage, "input_tokens")
        out, out_ok = usage_count(usage, "output_tokens")
        cached, cached_ok = usage_count(details, "cached_tokens")
        accounting = dict(input_tokens=inp, output_tokens=out, cache_read_tokens=cached, usage_reported=bool(usage) and inp_ok and out_ok and cached_ok)
        text, calls = [], []
        try:
            for item in final.get("output") or []:
                if item["type"] == "message":
                    text += [part.get("text") or part.get("refusal") or "" for part in item["content"]]
                elif item["type"] == "function_call":
                    arguments = json.loads(item["arguments"] or "{}")
                    if not isinstance(arguments, dict):
                        raise ValueError("arguments")
                    calls.append(ToolCall(item["call_id"], item["name"], arguments))
        except (KeyError, TypeError, ValueError):
            return ProviderResult(text="", stop_reason="error", error_message="ChatGPT returned an invalid response. No tools were executed.", **accounting)
        joined = "".join(text).strip()
        cut = final.get("status") == "incomplete"
        reason = {"max_output_tokens": "length"}.get((final.get("incomplete_details") or {}).get("reason"), "content_filter")
        wire = [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.arguments)}} for c in calls]
        return ProviderResult(text=joined, tool_calls=calls, stop_reason=reason if cut else "tool_use" if calls else "stop",
                              assistant_message={"role": "assistant", "content": joined or None, "tool_calls": wire or None}, **accounting)

    def tool_result_messages(self, tool_calls, results):
        return [{"role": "tool", "tool_call_id": c.id, "content": r} for c, r in zip(tool_calls, results)]


def _reason(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            body = exc.response.json()
            error = body.get("error") if isinstance(body.get("error"), dict) else {}
            return PROBLEMS.get(error.get("code")) or error.get("message") or str(body.get("detail") or f"HTTP {exc.response.status_code}")[:300]
        except (ValueError, AttributeError, httpx.ResponseNotRead):
            pass
    return f"{exc}{server_reason(exc)}"
