"""The way to a remote harness: where it is and with which credentials. docs/protocol.md, "Signing in".

A connection has either an access token made in that harness, or a signed-in user. For a user only the refresh token is
kept, in the keyring; each one works once, so renewing takes a lock. The access token stays in memory.

Every credential is stored with the address it was given for and is sent nowhere else, also when the connection is changed
while a request is on its way.
"""
from __future__ import annotations

import json
import threading
import time
from collections import defaultdict

import httpx

from xnloom import config
from xnloom.server.runtime import Refused

LOGIN = "/harness/v1/login"
EARLY = 60      # seconds before its end that an access token is renewed


class Connections:
    def __init__(self):
        self.http = httpx.Client(timeout=30, trust_env=True)
        self._tokens: dict[str, tuple[str, str, float]] = {}        # name: address, token, when it ends
        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)

    def token(self, profile: config.Profile, refused: str | None = None) -> str | None:
        """The token to send. `refused` is one the harness just answered 401 to: it is renewed, once for all who waited."""
        if not profile.user:
            return self._stored(profile)
        with self._locks[profile.name]:
            url, token, ends = self._tokens.get(profile.name, ("", "", 0.0))
            if url == profile.url and token != refused and time.monotonic() < ends - EARLY:
                return token
            refresh = self._stored(profile)
            if not refresh:
                raise Refused("sign_in", f"sign in to {profile.name} again", 401)
            try:
                return self._keep(profile.name, profile.url, self._ask(profile.url, {"refresh": refresh}))
            except Refused as exc:
                if exc.status == 401:
                    self._tokens.pop(profile.name, None)
                    raise Refused("sign_in", f"sign in to {profile.name} again", 401) from exc
                raise

    def sign_in(self, name: str, url: str, user: str, password: str) -> config.Profile:
        """Sign in and give the connection back. An address without the path of the API is found too (Ops Center: /api)."""
        for address in (url, f"{url}/api"):
            try:
                answer = self._ask(address, {"username": user, "password": password})
            except Refused as exc:
                if exc.code != "no_harness" or address != url:
                    raise
                continue
            with self._locks[name]:
                self._keep(name, address, answer)
            return config.Profile(name, address, user=str(answer.get("user") or user))
        raise AssertionError("unreachable")

    def set_token(self, name: str, url: str, token: str | None) -> None:
        """Store an access token made in the remote harness, or forget everything about this connection."""
        with self._locks[name]:     # a renewal under way ends first, and cannot bring the old tokens back
            self._tokens.pop(name, None)
            self._store(name, url, token)

    def _store(self, name: str, url: str, secret: str | None) -> None:
        config.set_secret(f"connection:{name}", json.dumps({"url": url, "secret": secret}) if secret else None)

    def _stored(self, profile: config.Profile) -> str | None:
        try:
            kept = json.loads(config.get_secret(f"connection:{profile.name}") or "{}")
            return kept["secret"] if kept.get("url") == profile.url else None
        except (ValueError, AttributeError, KeyError):
            return None     # not written by xnloom: sign in again

    def _keep(self, name: str, url: str, answer: dict) -> str:
        self._store(name, url, answer["refresh"])
        self._tokens[name] = (url, answer["token"], time.monotonic() + float(answer.get("expires_in") or 300))
        return answer["token"]

    def _ask(self, url: str, data: dict) -> dict:
        try:
            answer = self.http.post(url + LOGIN, json=data)
        except httpx.HTTPError as exc:
            raise Refused("unreachable", f"{url} did not answer: {type(exc).__name__}", 502) from exc
        try:
            found = answer.json()
        except ValueError:
            found = None
        if answer.is_success and isinstance(found, dict) and all(isinstance(found.get(k), str) for k in ("token", "refresh")):
            return found
        problem = found.get("error") if isinstance(found, dict) else None
        if isinstance(problem, dict) and answer.status_code not in (404, 405):
            raise Refused(str(problem.get("code") or "refused"), str(problem.get("message") or "the harness refused"), answer.status_code)
        raise Refused("no_harness", f"no harness that takes a user name answers at {url}", 502)
