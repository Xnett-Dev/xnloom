"""Your phone through Tailscale (server/tailscale.py): a listener of its own on which every request is another device's, never
Funnel, and setting it up with a stand-in for the tailscale command (fake_tailscale.py)."""
import json
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from conftest import BASE

from xnloom import config
from xnloom.server import local, tailscale
from xnloom.server.app import create_app
from xnloom.server.devices import Network

NAME = "build-box.tailnet-example.ts.net"
TS = f"https://{NAME}/"
PUBLIC = "https://harness.example.org/xnloom/"
# What tailscaled adds to a request from a phone at 100.64.0.7 that it passes on (ipnlocal/serve.go).
SERVED = {"X-Forwarded-For": "100.64.0.7", "X-Forwarded-Proto": "https", "X-Forwarded-Host": NAME, "Origin": f"https://{NAME}",
          "Tailscale-User-Login": "person@example.org", "Tailscale-User-Name": "A Person", "Tailscale-Headers-Info": "https://tailscale.com/s/serve-headers"}
STATUS = {"BackendState": "Running", "Self": {"DNSName": NAME + "."}, "CertDomains": [NAME],
          "CurrentTailnet": {"Name": "example", "MagicDNSSuffix": "tailnet-example.ts.net", "MagicDNSEnabled": True}}


class Fake:
    def __init__(self, folder: Path):
        self.file, self.log = folder / "tailscale.json", folder / "tailscale.log"
        self.write({"status": json.loads(json.dumps(STATUS)), "serve": {}, "log": str(self.log)})

    def read(self) -> dict:
        return json.loads(self.file.read_text())

    def write(self, state: dict) -> None:
        self.file.write_text(json.dumps(state))

    def change(self, **values) -> None:
        self.write({**self.read(), **values})

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []


@pytest.fixture
def fake(tmp_path, monkeypatch):
    folder = tmp_path / "fake-bin"
    folder.mkdir()
    program = folder / "tailscale"
    program.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).with_name("fake_tailscale.py")}" "$@"\n')
    program.chmod(0o755)
    found = Fake(tmp_path)
    monkeypatch.setenv("FAKE_TAILSCALE", str(found.file))
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    return found


def _two(app, network):
    """The server as `xnloom serve` runs it with Tailscale on: its own listener, and the one for Tailscale."""
    main, other = local._listen("127.0.0.1", 0), local._listen("127.0.0.1", 0)
    network.tailscale_listener = other.getsockname()[:2]
    server = local._server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=1, proxy_headers=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [main, other]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    return server, thread, [f"http://127.0.0.1:{s.getsockname()[1]}" for s in (main, other)], (main, other)


@pytest.fixture
def through(harness):
    """(this computer's client, a client on the listener for Tailscale without any header, the Network)."""
    network = Network(tailscale_url=TS)
    app = create_app(harness, "local-token", terminals=True, network=network)
    server, thread, (here_url, ts_url), sockets = _two(app, network)
    with httpx.Client(base_url=here_url, headers={"Authorization": "Bearer local-token"}, timeout=10) as here, \
            httpx.Client(base_url=ts_url, timeout=10) as there:
        yield here, there, network
    harness.close = lambda: None
    server.should_exit = True
    thread.join(10)
    for s in sockets:
        s.close()


def _pair(here, there, headers=None):
    code = here.post(BASE + "/devices/pairing", json={"name": "Phone"}).json()
    paired = there.post(BASE + "/devices/pair", json={"code": code["code"]}, headers=headers or {})
    assert paired.status_code == 201, paired.text
    token = there.post(BASE + "/devices/token", json={"secret": paired.json()["secret"]}, headers=headers or {}).json()["token"]
    return paired.json()["device"], {"Authorization": f"Bearer {token}"}


def test_a_request_through_tailscale_is_never_this_computer(through):
    """No header at all, from 127.0.0.1, for 127.0.0.1: on the listener for Tailscale it is still another device's request."""
    here, there, _ = through
    assert here.get(BASE + "/info").status_code == 200                                  # the computer's own listener is unchanged
    assert "terminal" in here.get(BASE + "/info").json()["capabilities"]
    assert here.get(BASE + "/terminals").status_code == 200
    stolen = {"Authorization": "Bearer local-token"}
    for headers in ({}, {"Host": "127.0.0.1"}, {"Host": "localhost", "Origin": "http://127.0.0.1"}, SERVED):
        answer = there.get(BASE + "/sessions", headers={**headers, **stolen})
        assert answer.status_code in (401, 403), (headers, answer.text)
        assert there.get(BASE + "/terminals", headers={**headers, **stolen}).status_code in (401, 403)
    # Without what tailscaled always adds it is not tailscaled: refused before any token is looked at.
    assert there.get(BASE + "/sessions", headers=stolen).json()["error"]["code"] == "forbidden"
    assert there.post(BASE + "/devices/pair", json={"code": "ABCD-EFGH"}).status_code == 403
    assert there.get(BASE + "/sessions", headers={**SERVED, **stolen}).json()["error"]["code"] == "unauthorized"
    assert there.get(BASE + "/sessions", headers=SERVED).status_code == 401
    assert there.get("/").status_code in (200, 404)                                     # the pages need no token (none built here)


def test_a_phone_pairs_through_tailscale_and_gets_only_a_devices_rights(through, tmp_path, project):
    here, there, _ = through
    listed = here.get(BASE + "/devices").json()
    assert listed["enabled"] and listed["addresses"] == [{"via": "tailscale", "url": TS}] and listed["public_url"] is None
    code = here.post(BASE + "/devices/pairing", json={"name": "Phone"}).json()
    assert code["url"] == f"{TS}#pair={code['code']}" and code["via"] == "tailscale"
    device, auth = _pair(here, there, SERVED)
    info = there.get(BASE + "/info", headers={**SERVED, **auth}).json()
    assert info["device"]["last_address"] == "100.64.0.7"                               # shown, from tailscaled's header
    assert "terminal" not in info["capabilities"]
    # Without tailscaled's headers even a device's own token is refused there.
    assert there.get(BASE + "/sessions", headers=auth).status_code == 403
    auth = {**SERVED, **auth}
    assert there.get(BASE + "/sessions", headers=auth).status_code == 200
    workspace = here.post(BASE + "/workspaces", json={"path": str(project)}).json()["id"]
    for method, path in (("GET", "/terminals"), ("POST", f"/workspaces/{workspace}/terminals"), ("GET", "/folders"), ("POST", "/workspaces"),
                         ("GET", "/devices"), ("POST", "/devices/pairing"), ("GET", "/devices/tailscale"), ("POST", "/devices/tailscale"),
                         ("PUT", "/settings/mcp/run"), ("PATCH", "/settings")):
        answer = there.request(method, BASE + path, headers=auth, json={"search_url": "x"} if path == "/settings" else {})
        assert answer.status_code == 403, (method, path, answer.text)
    file = f"{BASE}/workspaces/{workspace}/file"
    assert there.get(file, params={"path": "main.py"}, headers=auth).status_code == 200
    for path in (".env", "./.env"):
        assert there.get(file, params={"path": path}, headers=auth).status_code == 403
        assert there.put(file, headers=auth, json={"path": path, "text": "x"}).status_code == 403
    assert here.delete(f"{BASE}/devices/{device['id']}").status_code == 204
    assert there.get(BASE + "/sessions", headers=auth).status_code == 401


def test_tailscale_requests_from_elsewhere_or_from_funnel_are_refused(through):
    here, there, network = through
    code = here.post(BASE + "/devices/pairing", json={}).json()["code"]
    for headers in ({**SERVED, "Tailscale-Funnel-Request": "?1"}, {**SERVED, "Origin": "https://evil.example"},
                    {**SERVED, "X-Forwarded-Host": "evil.example"}):
        answer = there.post(BASE + "/devices/pair", json={"code": code}, headers=headers)
        assert answer.status_code == 403, (headers, answer.text)
    assert "public internet" in there.get(BASE + "/info", headers={"Tailscale-Funnel-Request": "?1"}).json()["error"]["message"]
    # Funnel's mark also on the computer's own listener: never this computer, and refused.
    assert here.get(BASE + "/info", headers={"Tailscale-Funnel-Request": "?1"}).status_code == 403
    # Tailscale's headers on the computer's own listener: not this computer, so its token is no good there.
    assert here.get(BASE + "/info", headers={"Tailscale-User-Login": "person@example.org"}).status_code == 403
    assert here.get(BASE + "/info", headers={"Host": NAME}).status_code == 403
    # Turned off while the server runs: its listener refuses everything at once.
    network.set_tailscale(None)
    assert "Tailscale is off" in there.post(BASE + "/devices/pair", json={"code": code}, headers=SERVED).json()["error"]["message"]
    assert here.get(BASE + "/devices").json()["enabled"] is False


def _scope(peer, server, **headers):
    return {"client": (peer, 1234), "server": server, "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}


def test_who_a_request_comes_from_by_its_listener():
    network = Network(PUBLIC, ["198.51.100.5"], tailscale_url=TS, tailscale_listener=("127.0.0.1", 8791))
    assert network.look(_scope("127.0.0.1", ("127.0.0.1", 8790), Host="127.0.0.1:8790")) == (True, "127.0.0.1")
    assert network.look(_scope("127.0.0.1", ("127.0.0.1", 8791), Host="127.0.0.1:8791")) == (False, "tailscale")
    assert network.look(_scope("127.0.0.1", ["127.0.0.1", 8791], **{"X-Forwarded-For": "100.64.0.7"})) == (False, "100.64.0.7")
    assert network.look(_scope("127.0.0.1", ("127.0.0.1", 8791), **{"X-Forwarded-For": "not an address"})) == (False, "tailscale")
    assert "tailscale serve" in network.refuses(_scope("127.0.0.1", ("127.0.0.1", 8791)), "127.0.0.1")
    tailscaled = {"X-Forwarded-Host": NAME, "X-Forwarded-Proto": "https"}
    assert network.refuses(_scope("127.0.0.1", ("127.0.0.1", 8791), **tailscaled), "127.0.0.1") is None
    assert network.refuses(_scope("127.0.0.1", ("127.0.0.1", 8791), **{**tailscaled, "X-Forwarded-Proto": "http"}), "127.0.0.1")
    # A request through Tailscale is not checked as one through the proxy, nor the other way round.
    assert network.refuses(_scope("127.0.0.1", ("127.0.0.1", 8791), Origin="https://harness.example.org"), "127.0.0.1")
    assert network.refuses(_scope("198.51.100.5", ("192.0.2.5", 8790), Origin=f"https://{NAME}"), "198.51.100.5")
    assert network.refuses(_scope("198.51.100.5", ("192.0.2.5", 8790), Origin="https://harness.example.org"), "198.51.100.5") is None
    assert [w["via"] for w in network.addresses()] == ["tailscale", "proxy"]
    assert Network(tailscale_url=TS).look(_scope("127.0.0.1", ("127.0.0.1", 8791)))[0] is True    # no listener for Tailscale: as before


def test_both_ways_at_once_each_with_its_own_address(harness):
    network = Network(PUBLIC, tailscale_url=TS)
    app = create_app(harness, "local-token", network=network)
    server, thread, (here_url, _), sockets = _two(app, network)
    try:
        here = httpx.Client(base_url=here_url, headers={"Authorization": "Bearer local-token"})
        assert [w["via"] for w in here.get(BASE + "/devices").json()["addresses"]] == ["tailscale", "proxy"]
        assert here.post(BASE + "/devices/pairing", json={}).json()["url"].startswith(TS)
        assert here.post(BASE + "/devices/pairing", json={"via": "proxy"}).json()["url"].startswith(PUBLIC)
        assert here.post(BASE + "/devices/pairing", json={"via": "carrier pigeon"}).status_code == 409
    finally:
        harness.close = lambda: None
        server.should_exit = True
        thread.join(10)
        for s in sockets:
            s.close()


def test_the_settings_for_tailscale_are_checked(home):
    on = {"tailscale": True, "tailscale_url": TS, "tailscale_port": 8791}
    assert config.network_problem(on) is None
    assert config.network_problem({**on, "public_url": PUBLIC, "trusted_proxies": ["198.51.100.5/32"], "host": "0.0.0.0", "port": 8790}) is None
    assert "tailscale_url" in config.network_problem({**on, "tailscale_url": f"http://{NAME}/"})
    assert "tailscale_url" in config.network_problem({**on, "tailscale_url": f"https://{NAME}/xnloom/"})
    assert "tailscale_port" in config.network_problem({"tailscale": True, "tailscale_url": TS})
    assert "tailscale_port" in config.network_problem({**on, "port": 8791})
    assert config.network_problem({**on, "tailscale": "yes"}) == "tailscale has the wrong type"
    assert config.network_problem({"port": True}) == "port has the wrong type"
    assert config.network_problem({"tailscale": False}) is None
    # Settings from before Tailscale are read as they were.
    assert config.network_problem({"host": "0.0.0.0", "port": 8790, "public_url": PUBLIC, "trusted_proxies": ["198.51.100.0/24"]}) is None
    assert Network.from_config({"tailscale": False, "tailscale_url": TS, "tailscale_port": 8791}).tailscale is False


def test_setting_up_tailscale_checks_what_is_needed(fake, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(tailscale.TailscaleError, match="not installed") as caught:
        tailscale.turn_on({"tailscale_port": 8791})
    assert caught.value.code == "not_installed"
    monkeypatch.setenv("PATH", f"{Path(fake.file).parent / 'fake-bin'}:/usr/bin:/bin")
    for change, code, words in (({"BackendState": "NeedsLogin"}, "not_running", "tailscale up"),
                                ({"CurrentTailnet": {"MagicDNSEnabled": False}}, "no_magicdns", tailscale.ADMIN_DNS),
                                ({"Self": {"DNSName": ""}}, "no_magicdns", "MagicDNS"),
                                ({"CertDomains": None}, "no_https", "HTTPS Certificates")):
        fake.change(status={**STATUS, **change})
        with pytest.raises(tailscale.TailscaleError, match=words) as caught:
            tailscale.turn_on({"tailscale_port": 8791})
        assert caught.value.code == code
    assert not [c for c in fake.calls() if c.startswith("serve --")]                     # nothing was changed
    assert not [c for c in fake.calls() if "funnel" in c]


def test_tailscale_serves_xnloom_and_off_removes_only_its_own_entry(fake):
    made = tailscale.turn_on({"public_url": PUBLIC, "tailscale_port": 8791}, 443)
    port = made["tailscale_port"]
    assert made == {"public_url": PUBLIC, "tailscale": True, "tailscale_url": TS, "tailscale_port": port}
    assert f"serve --bg --https=443 http://127.0.0.1:{port}" in fake.calls()
    assert tailscale.turn_on(made, 443) == made                                          # again: nothing to change
    assert len([c for c in fake.calls() if c.startswith("serve --bg")]) == 1
    state = tailscale.describe(made, port)
    assert state["on"] and state["served"] and state["listening"] and not state["funnel"] and state["problem"] is None
    # Something else of the person's on 8443 stays as it was.
    served = fake.read()["serve"]
    served["TCP"]["8443"] = {"HTTPS": True}
    served["Web"][f"{NAME}:8443"] = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}
    fake.change(serve=served)
    left, note = tailscale.turn_off(made)
    assert left == {"public_url": PUBLIC, "tailscale_port": port} and note is None
    assert list(fake.read()["serve"]["Web"]) == [f"{NAME}:8443"]
    assert not [c for c in fake.calls() if "funnel" in c]


def test_a_taken_port_and_funnel_are_refused(fake):
    fake.change(serve={"TCP": {"443": {"HTTPS": True}}, "Web": {f"{NAME}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}}})
    with pytest.raises(tailscale.TailscaleError, match="8443") as caught:
        tailscale.turn_on({"tailscale_port": 8791})
    assert caught.value.code == "port_busy"
    made = tailscale.turn_on({"tailscale_port": 8791}, 8443)
    assert made["tailscale_url"] == f"https://{NAME}:8443/"
    assert fake.read()["serve"]["Web"][f"{NAME}:443"]["Handlers"]["/"]["Proxy"] == "http://127.0.0.1:3000"     # left alone
    # Funnel on that port, also from a foreground `tailscale funnel` in a terminal.
    fake.change(serve={"Foreground": {"x": {"AllowFunnel": {f"{NAME}:443": True}}}})
    with pytest.raises(tailscale.TailscaleError, match="public internet") as caught:
        tailscale.turn_on({"tailscale_port": 8791})
    assert caught.value.code == "funnel"
    fake.change(serve={}, funnel_comes_on=True)          # switched on at the same moment: xnloom takes its entry back
    with pytest.raises(tailscale.TailscaleError, match="Funnel"):
        tailscale.turn_on({"tailscale_port": 8791})
    assert not fake.read()["serve"].get("Web")
    fake.change(funnel_comes_on=False, deny=True)
    with pytest.raises(tailscale.TailscaleError, match="--operator") as caught:
        tailscale.turn_on({"tailscale_port": 8791})
    assert caught.value.code == "not_allowed"
    assert not [c for c in fake.calls() if "funnel" in c]


def test_the_server_turns_tailscale_on_and_off_and_listens_at_once(fake, harness):
    """Turned on from Settings > Devices: the running server starts its listener for Tailscale without a restart."""
    network = Network()
    app = create_app(harness, "local-token", terminals=True, network=network)
    main = local._listen("127.0.0.1", 0)
    server = local._server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=1, proxy_headers=False))
    opened = []

    def opener(port):
        opened.append(local._listen("127.0.0.1", port))
        network.listen_for_tailscale(opened[-1].getsockname())
        server.add(opened[-1])
        return opened[-1].getsockname()[:2]
    network.opener = opener
    thread = threading.Thread(target=server.run, kwargs={"sockets": [main]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    here = httpx.Client(base_url=f"http://127.0.0.1:{main.getsockname()[1]}", headers={"Authorization": "Bearer local-token"}, timeout=20)
    try:
        assert here.get(BASE + "/devices/tailscale").json()["on"] is False
        fake.change(serve={"TCP": {"443": {"HTTPS": True}}, "Web": {f"{NAME}:443": {"Handlers": {"/": {"Text": "hello"}}}}})
        busy = here.post(BASE + "/devices/tailscale", json={"on": True})
        assert busy.status_code == 409 and busy.json()["error"]["code"] == "port_busy"
        state = here.post(BASE + "/devices/tailscale", json={"on": True, "https_port": 8443}).json()
        assert state["on"] and state["listening"] and state["served"] and state["note"] is None, state
        assert config.load().network["tailscale_url"] == f"https://{NAME}:8443/"
        there = httpx.Client(base_url=f"http://127.0.0.1:{state['port']}", timeout=10)
        assert there.get(BASE + "/info", headers={**SERVED, "Origin": f"https://{NAME}:8443", "X-Forwarded-Host": f"{NAME}:8443",
                                                  "Authorization": "Bearer local-token"}).status_code == 401
        code = here.post(BASE + "/devices/pairing", json={}).json()
        assert code["url"].startswith(f"https://{NAME}:8443/#pair=")
        at_8443 = {**SERVED, "Origin": f"https://{NAME}:8443", "X-Forwarded-Host": f"{NAME}:8443"}
        assert there.post(BASE + "/devices/pair", json={"code": code["code"]}, headers=at_8443).status_code == 201
        off = here.post(BASE + "/devices/tailscale", json={"on": False}).json()
        assert off["on"] is False and "tailscale" not in config.load().network
        assert there.post(BASE + "/devices/pair", json={"code": "ABCD-EFGH"}, headers=at_8443).status_code == 403
        assert list(fake.read()["serve"]["Web"]) == [f"{NAME}:443"]                       # the other entry is still there
        assert here.post(BASE + "/devices/tailscale", json={}).status_code == 400
    finally:
        harness.close = lambda: None
        server.should_exit = True
        thread.join(10)
        for s in (main, *opened):
            s.close()


def test_without_a_running_server_to_listen_it_says_to_restart(fake, harness):
    app = create_app(harness, "local-token", network=Network())
    from starlette.testclient import TestClient
    here = TestClient(app, client=("127.0.0.1", 50000), headers={"Authorization": "Bearer local-token"})
    state = here.post(BASE + "/devices/tailscale", json={"on": True}).json()
    assert state["on"] and not state["listening"] and "xnloom stop" in state["note"]
    assert here.get(BASE + "/devices").json()["enabled"] is False          # not until it listens


def test_serve_listens_for_tailscale_and_refuses_funnel(home, fake, monkeypatch):
    real, bound, seen = local._listen, [], {}
    monkeypatch.setattr(local, "_listen", lambda host, port: bound.append((host, port)) or real("127.0.0.1", 0))
    monkeypatch.setattr(uvicorn.Server, "run", lambda server, sockets: seen.update(app=server.config.app, sockets=[s.getsockname() for s in sockets]))
    found = config.load()
    found.network = {"tailscale": True, "tailscale_url": TS, "tailscale_port": 8791}
    config.save(found)
    said = []
    local.serve(announce=said.append)
    assert bound == [("127.0.0.1", 8791), ("127.0.0.1", 0)] and len(seen["sockets"]) == 2
    assert any(TS in s and "tailnet" in s for s in said)
    fake.change(serve={"AllowFunnel": {f"{NAME}:443": True}})
    with pytest.raises(RuntimeError, match="Funnel"):
        local.serve(announce=said.append)
    monkeypatch.setattr(local, "_listen", lambda host, port: (_ for _ in ()).throw(OSError(98, "Address already in use")))
    fake.change(serve={})
    with pytest.raises(RuntimeError, match="tailscale_port"):
        local.serve(announce=said.append)


def test_tailscale_from_the_command_line(cli, fake, model):
    cli("provider", "add", "mine", "--kind", "openai-compatible", "--url", model.url)
    assert "Tailscale: off. This computer is build-box.tailnet-example.ts.net" in cli("device", "tailscale")
    fake.change(status={**STATUS, "CertDomains": []})
    assert "HTTPS Certificates" in cli("device", "tailscale", "on", expect=1)
    fake.change(status=STATUS)
    made = cli("device", "tailscale", "on")
    assert f"Your devices open {TS}" in made and "never Funnel" in made
    assert f"{TS}#pair=" in cli("device", "add", "Phone")
    assert f"Through Tailscale: {TS}" in cli("device", "list")
    doctor = cli("doctor")
    assert f"tailscale: other devices in your tailnet open {TS}" in doctor and "1 device" not in doctor
    fake.change(serve={**fake.read()["serve"], "AllowFunnel": {f"{NAME}:443": True}})
    assert "Funnel is on" in cli("doctor", expect=1)
    fake.change(serve={k: v for k, v in fake.read()["serve"].items() if k != "AllowFunnel"})
    assert "Tailscale: off." in cli("device", "tailscale", "off")
    assert "this computer only" in cli("doctor")
    assert not fake.read()["serve"].get("Web")
    assert "use: xnloom device tailscale" in cli("device", "tailscale", "maybe", expect=1)


def test_an_entry_from_an_earlier_port_is_removed_and_its_funnel_counts(fake, home, monkeypatch):
    """Turned on again at another port: the old entry to the same listener goes, so there is one way in; Funnel on any entry
    that reaches the listener refuses setting up and starting."""
    first = tailscale.turn_on({"tailscale_port": 8791}, 443)
    mine = f"http://127.0.0.1:{first['tailscale_port']}"
    again = tailscale.turn_on(first, 8443)
    assert tailscale.pointing(fake.read()["serve"], first["tailscale_port"]) == [(NAME, 8443, "web")]
    assert "serve --https=443 off" in fake.calls()
    # An entry to the listener left elsewhere (by hand) with Funnel on it: refused, at setup and at start, and shown.
    served = fake.read()["serve"]
    served["TCP"]["10000"] = {"HTTPS": True}
    served["Web"][f"{NAME}:10000"] = {"Handlers": {"/": {"Proxy": mine}}}
    served["AllowFunnel"] = {f"{NAME}:10000": True}
    fake.change(serve=served)
    with pytest.raises(tailscale.TailscaleError, match="10000") as caught:
        tailscale.turn_on(again, 8443)
    assert caught.value.code == "funnel"
    assert tailscale.describe(again, again["tailscale_port"])["code"] == "funnel"
    found = config.load()
    found.network = again
    config.save(found)
    with pytest.raises(RuntimeError, match="10000"):
        local.serve(announce=lambda *_: None)
    # Off removes every entry of xnloom's, also that one, and only those.
    served["Web"][f"{NAME}:443"] = {"Handlers": {"/": {"Text": "something else"}}}
    served["AllowFunnel"] = {}
    fake.change(serve=served)
    left, note = tailscale.turn_off(again)
    assert note is None and list(fake.read()["serve"]["Web"]) == [f"{NAME}:443"]
    assert not [c for c in fake.calls() if "funnel" in c]


def test_a_listener_for_tailscale_stays_tailscales_when_another_takes_over():
    network = Network(tailscale_url=TS)
    network.listen_for_tailscale(("127.0.0.1", 8791))
    network.listen_for_tailscale(["127.0.0.1", 8792])
    for port in (8791, 8792):
        assert network.look(_scope("127.0.0.1", ("127.0.0.1", port)))[0] is False
    assert network.look(_scope("127.0.0.1", ("127.0.0.1", 8790)))[0] is True
    assert network.look(_scope("127.0.0.1", None))[0] is True


def test_the_server_never_shares_its_port_with_the_listener_for_tailscale(home, fake):
    found = config.load()
    found.network = {"tailscale": True, "tailscale_url": TS, "tailscale_port": 8791}
    config.save(found)
    with pytest.raises(RuntimeError, match="tailscale_port"):
        local.serve(port=8791, announce=lambda *_: None)          # also given on the command line


def _running(harness, network):
    """A server with an opener, as `xnloom serve` runs it: (this computer's client, stop)."""
    app = create_app(harness, "local-token", terminals=True, network=network)
    main = local._listen("127.0.0.1", 0)
    server = local._server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=1, proxy_headers=False))
    opened = []

    def opener(port):
        opened.append(local._listen("127.0.0.1", port))
        network.listen_for_tailscale(opened[-1].getsockname())
        server.add(opened[-1])
        return opened[-1].getsockname()[:2]
    network.opener = opener
    thread = threading.Thread(target=server.run, kwargs={"sockets": [main]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    here = httpx.Client(base_url=f"http://127.0.0.1:{main.getsockname()[1]}", headers={"Authorization": "Bearer local-token"}, timeout=20)

    def stop():
        harness.close = lambda: None
        server.should_exit = True
        thread.join(10)
        for s in (main, *opened):
            s.close()
    return here, stop


def test_the_listener_is_open_before_tailscale_points_at_it_and_a_failure_leaves_nothing(fake, harness, tmp_path):
    """Fail closed: listen first (refusing everything), then `tailscale serve`, then save. A saved port that is taken gets a
    new one; when anything fails, xnloom's entry is taken back and nothing is saved."""
    fake.change(listening=str(tmp_path / "listening.log"))
    taken = local._listen("127.0.0.1", 0)
    taken.listen()
    found = config.load()
    found.network = {"tailscale_port": taken.getsockname()[1]}       # saved before, now used by something else
    config.save(found)
    harness.config = config.load()
    network = Network()
    here, stop = _running(harness, network)
    try:
        fake.change(funnel_comes_on=True)                             # fails after `tailscale serve` ran
        failed = here.post(BASE + "/devices/tailscale", json={"on": True})
        assert failed.status_code == 409 and failed.json()["error"]["code"] == "funnel"
        assert not fake.read()["serve"].get("Web")                    # taken back
        assert "tailscale" not in config.load().network and network.tailscale is False
        fake.change(funnel_comes_on=False)
        state = here.post(BASE + "/devices/tailscale", json={"on": True}).json()
        assert state["on"] and state["listening"] and state["port"] != taken.getsockname()[1]
        assert (tmp_path / "listening.log").read_text().split() == ["yes", "yes"]   # listening each time `tailscale serve` ran
        assert config.load().network["tailscale_port"] == state["port"]
    finally:
        stop()
        taken.close()


def test_without_a_running_listener_a_taken_port_is_not_published(fake, harness):
    taken = local._listen("127.0.0.1", 0)
    taken.listen()
    harness.config.network = {"tailscale_port": taken.getsockname()[1]}
    from starlette.testclient import TestClient
    here = TestClient(create_app(harness, "local-token", network=Network()), client=("127.0.0.1", 50000),
                      headers={"Authorization": "Bearer local-token"})
    try:
        state = here.post(BASE + "/devices/tailscale", json={"on": True}).json()
        assert state["port"] != taken.getsockname()[1] and "xnloom stop" in state["note"]
        web = fake.read()["serve"]["Web"][f"{NAME}:443"]["Handlers"]["/"]["Proxy"]
        assert web == f"http://127.0.0.1:{state['port']}"
    finally:
        taken.close()


def test_an_open_stream_through_tailscale_ends_when_tailscale_is_turned_off(through, model):
    here, there, network = through
    _, auth = _pair(here, there, SERVED)
    auth = {**SERVED, **auth}
    model.answer = lambda r: [f"word{n} " for n in range(400)]
    model.delay = 0.05
    session = there.post(BASE + "/sessions", headers=auth, json={}).json()["id"]
    task = there.post(f"{BASE}/sessions/{session}/messages", headers=auth, json={"text": "slowly"}).json()["id"]
    ended = threading.Event()

    def read():
        with there.stream("GET", f"{BASE}/tasks/{task}/events", headers=auth, timeout=30) as stream:
            for _ in stream.iter_lines():
                pass
        ended.set()
    threading.Thread(target=read, daemon=True).start()
    time.sleep(0.5)
    assert not ended.is_set()
    network.set_tailscale(None)
    assert ended.wait(3), "a stream through Tailscale stays open after Tailscale was turned off"
    until = time.monotonic() + 3        # the server lets go of the stream just after the client saw it end
    while network._open and time.monotonic() < until:
        time.sleep(0.05)
    assert not network._open
    here.post(f"{BASE}/tasks/{task}/cancel")


def test_every_way_tailscale_reaches_the_listener_counts(fake):
    """TCP forwards and every spelling of this computer's address are xnloom's listener; Funnel on any such port counts."""
    config_ = {"TCP": {"443": {"HTTPS": True}, "10000": {"TCPForward": "localhost:8791"}},
               "Web": {f"{NAME}:443": {"Handlers": {"/x": {"Proxy": "http://[::1]:8791/sub/"}}},
                       f"{NAME}:8443": {"Handlers": {"/": {"Proxy": "127.0.0.1:8791"}}},
                       f"{NAME}:9443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:87910"}}}}}
    assert tailscale.pointing(config_, 8791) == [("", 10000, "tcp"), (NAME, 443, "web"), (NAME, 8443, "web")]
    assert tailscale.reaches("http://LOCALHOST:8791", 8791) and not tailscale.reaches("http://192.0.2.5:8791", 8791)
    assert not tailscale.reaches("http://127.0.0.1:bad", 8791) and not tailscale.reaches("", 8791)
    assert tailscale.funnel_to(config_, 8791) == []
    config_["AllowFunnel"] = {"other-name.tailnet-example.ts.net:10000": True}
    assert tailscale.funnel_to(config_, 8791) == [("", 10000)]
    # A TCP forward to the listener, set up by hand: setting up refuses it, and turning off says it is still there.
    fake.change(serve={"TCP": {"10000": {"TCPForward": "localhost:8791"}}})
    with pytest.raises(tailscale.TailscaleError, match="10000") as caught:
        tailscale.turn_on({"tailscale_port": 8791}, 443)
    assert caught.value.code == "port_busy"
    left, note = tailscale.turn_off({"tailscale": True, "tailscale_url": TS, "tailscale_port": 8791})
    assert "10000" in note and "tailscale" not in left
    assert fake.read()["serve"]["TCP"] == {"10000": {"TCPForward": "localhost:8791"}}
