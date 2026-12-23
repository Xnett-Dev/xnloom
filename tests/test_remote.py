"""Signing in to a remote harness that keeps users: the password is not kept, tokens are renewed once and never reach a page."""
import itertools
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import BASE

from xnloom import config
from xnloom.server.runtime import Refused


@pytest.fixture
def ops():
    """A harness under /api that takes a user name, as Ops Center does. Each refresh token works once."""
    class Ops(BaseHTTPRequestHandler):
        count, valid, refresh, logins, expires_in, decided = itertools.count(1), set(), None, [], 900, []

        def reply(self, status, data):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api" + BASE + "/inbox/decide":
                if self.headers.get("Authorization", "").removeprefix("Bearer ") not in Ops.valid:
                    return self.reply(401, {"error": {"code": "unauthorized", "message": "no"}})
                Ops.decided.append(data)
                return self.reply(200, {"decision": data["decision"], "done": 1, "results": [{"key": k, "ok": True, "status": 200, "title": k, "message": ""} for k in data["keys"]]})
            if self.path != "/api" + BASE + "/login":
                return self.reply(404, {"detail": "Not Found"})
            Ops.logins.append(data)
            if not (data.get("password") == "pass phrase" or data.get("refresh") and data["refresh"] == Ops.refresh):
                return self.reply(401, {"error": {"code": "unauthorized", "message": "invalid username or password"}})
            n = next(Ops.count)
            Ops.valid, Ops.refresh = {f"access-{n}"}, f"refresh-{n}"
            self.reply(200, {"token": f"access-{n}", "refresh": Ops.refresh, "expires_in": Ops.expires_in, "user": "kari"})

        def do_GET(self):
            if self.headers.get("Authorization", "").removeprefix("Bearer ") not in Ops.valid:
                return self.reply(401, {"error": {"code": "unauthorized", "message": "no"}})
            if self.path.startswith("/api" + BASE + "/inbox"):
                return self.reply(200, {"items": [{"key": "actions:action:1", "title": "Restart a service", "asked": self.path}], "total": 1})
            self.reply(200, {"protocol": 1, "name": "Ops", "user": "kari", "channels": ["stable", "development"], "asked": self.headers.get("xnloom-channel")})

        def log_message(self, *a):
            pass
    http = ThreadingHTTPServer(("127.0.0.1", 0), Ops)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    Ops.url = f"http://127.0.0.1:{http.server_port}"
    yield Ops
    http.shutdown()


def kept():
    return json.loads(config.get_secret("connection:Ops") or "null")


def test_sign_in_and_renew(server, ops):  # noqa: F811
    sign_in = {"url": ops.url, "user": "kari", "password": "pass phrase"}
    wrong = server.ok("POST", "/settings/profiles/Ops/login", json={**sign_in, "password": "wrong"}, expect=(401,))
    assert wrong["error"]["message"] == "invalid username or password"
    assert [p["name"] for p in server.ok("GET", "/settings")["profiles"]] == ["Local Harness"]
    server.ok("POST", "/settings/profiles/Local Harness/login", json=sign_in, expect=(409,))
    server.ok("POST", "/settings/profiles/Ops/login", json={**sign_in, "url": "http://ops.example.org"}, expect=(400,))

    settings = server.ok("POST", "/settings/profiles/Ops/login", json=sign_in)
    assert settings["profiles"][-1] == {"name": "Ops", "url": ops.url + "/api", "channel": "stable", "user": "kari"}
    stored = kept()
    assert stored == {"url": ops.url + "/api", "secret": ops.refresh} and "pass phrase" not in json.dumps(settings) + (config.config_dir() / "config.yaml").read_text()
    info = "/connect/Ops" + BASE + "/info"
    assert server.get(info).json()["user"] == "kari"
    # The tokens of the remote harness never reach a page.
    for path in ("/login", "/x/%2e%2e/login", "/%2e/login", "//login", "/login/", "/x/%2e%2e/%2e%2e/%2e%2e/login"):
        assert server.post("/connect/Ops" + BASE + path, json={"refresh": stored["secret"]}).status_code == 404, path
    assert len(ops.logins) == 2      # the wrong password and the right one: nothing came through here

    # The access token stops working: ten requests at once renew it one time.
    ops.valid, before = set(), len(ops.logins)
    with ThreadPoolExecutor(10) as pool:
        answers = list(pool.map(lambda _: server.get(info).status_code, range(10)))
    assert answers == [200] * 10 and len(ops.logins) == before + 1
    assert kept()["secret"] == ops.refresh != stored["secret"]

    # The session was ended there.
    ops.valid, ops.refresh = set(), None
    ended = server.get(info)
    assert ended.status_code == 401 and ended.json()["error"] == {"code": "sign_in", "message": "sign in to Ops again"}


def test_a_changed_connection_keeps_no_old_tokens(server, ops):  # noqa: F811
    server.ok("POST", "/settings/profiles/Ops/login", json={"url": ops.url, "user": "kari", "password": "pass phrase"})
    same = server.ok("PUT", "/settings/profiles/Ops", json={"url": ops.url + "/api"})
    assert same["profiles"][-1]["user"] == "kari"
    moved = server.ok("PUT", "/settings/profiles/Ops", json={"url": "https://other.example.org"})
    assert moved["profiles"][-1]["user"] is None and kept() is None
    server.ok("POST", "/settings/profiles/Ops/login", json={"url": ops.url, "user": "kari", "password": "pass phrase"})
    server.ok("DELETE", "/settings/profiles/Ops")
    assert kept() is None


def test_a_credential_goes_only_to_its_own_address(ops):
    """A request that still holds the old connection gets nothing of the new one, and a late renewal is not stored over it."""
    from xnloom.server.remote import Connections
    ways = Connections()
    old = ways.sign_in("Ops", ops.url, "kari", "pass phrase")
    ways.set_token("Ops", "https://new.example.org", "made-there")
    with pytest.raises(Refused, match="sign in"):
        ways.token(old, "access-1")
    assert ways.token(config.Profile("Ops", old.url)) is None
    assert ways.token(config.Profile("Ops", "https://new.example.org")) == "made-there"


def test_the_connection_says_which_harness_answers(server, ops):
    server.ok("POST", "/settings/profiles/Ops/login", json={"url": ops.url, "user": "kari", "password": "pass phrase"})
    info = "/connect/Ops" + BASE + "/info"
    assert server.get(info).json()["asked"] is None             # stable is what a harness gives when nothing is asked
    row = server.ok("PUT", "/settings/profiles/Ops", json={"url": ops.url + "/api", "user": "kari", "channel": "development"})["profiles"][-1]
    assert row == {"name": "Ops", "url": ops.url + "/api", "channel": "development", "user": "kari"}
    assert server.get(info).json()["asked"] == "development"
    assert kept()["secret"] == ops.refresh                       # choosing a channel keeps the sign-in
    server.ok("PUT", "/settings/profiles/Ops", json={"url": ops.url + "/api", "channel": "Dev; rm"}, expect=(400,))


def test_the_inbox_of_a_connected_harness_is_read_and_decided_with_the_connections_own_sign_in(server, ops):  # noqa: F811
    """Capability inbox (Ops Center): this computer passes the list and the person's decision on with the connection's token."""
    server.ok("POST", "/settings/profiles/Ops/login", json={"url": ops.url, "user": "kari", "password": "pass phrase"})
    listed = server.get("/connect/Ops" + BASE + "/inbox", params={"keys": "actions:action:1", "session": "s1"}).json()
    assert listed["items"][0]["key"] == "actions:action:1" and "keys=actions%3Aaction%3A1" in listed["items"][0]["asked"]
    decided = server.post("/connect/Ops" + BASE + "/inbox/decide", json={"keys": ["actions:action:1"], "decision": "approve", "confirm": False, "fingerprints": {"actions:action:1": "f1"}})
    assert decided.status_code == 200 and decided.json()["done"] == 1
    assert ops.decided == [{"keys": ["actions:action:1"], "decision": "approve", "confirm": False, "fingerprints": {"actions:action:1": "f1"}}]


def test_proxy_does_not_replay_unknown_mutations(server, monkeypatch):
    import httpx
    server.ok("PUT", "/settings/profiles/Away", json={"url": str(server.base_url), "secret": "right-token"})
    attempts = []

    async def lost(self, request, **options):
        attempts.append(request.method)
        raise httpx.ReadError("answer lost", request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", lost)
    response = server.post("/connect/Away" + BASE + "/sessions", json={})
    assert response.status_code == 502 and attempts == ["POST"]
