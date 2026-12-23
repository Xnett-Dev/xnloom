"""Other devices of yours (a phone): pairing, access tokens, removal, and what this computer's token is good for."""
import threading
import time

import httpx
import pytest
import uvicorn
from conftest import BASE

from xnloom import config
from xnloom.server.app import create_app
from xnloom.server.devices import FAILURES_PER_ADDRESS, PAIRING_SECONDS, Devices, Network
from xnloom.server.runtime import Refused

PUBLIC = "https://harness.example.org/xnloom/"
# What the TLS proxy in front of xnloom adds to every request it passes on, from a phone at 192.0.2.10.
PROXIED = {"X-Forwarded-For": "192.0.2.10", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "harness.example.org", "Origin": "https://harness.example.org"}


def _run(app):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", timeout_graceful_shutdown=1, proxy_headers=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    return server, thread, f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"


@pytest.fixture
def harness_at(harness):
    """(this computer's client, a phone's client behind the proxy, the Devices) of a harness that other devices may use."""
    app = create_app(harness, "local-token", terminals=True, network=Network(PUBLIC))
    devices = app.user_middleware[-1].kwargs["devices"]
    server, thread, url = _run(app)
    with httpx.Client(base_url=url, headers={"Authorization": "Bearer local-token"}, timeout=10) as here, \
            httpx.Client(base_url=url, headers=PROXIED, timeout=10) as phone:
        yield here, phone, devices
    harness.close = lambda: None
    server.should_exit = True
    thread.join(10)


def _pair(here, phone, name="Phone"):
    code = here.post(BASE + "/devices/pairing", json={"name": name}).json()
    paired = phone.post(BASE + "/devices/pair", json={"code": code["code"]})
    assert paired.status_code == 201, paired.text
    secret = paired.json()["secret"]
    token = phone.post(BASE + "/devices/token", json={"secret": secret}).json()["token"]
    return paired.json()["device"], secret, {"Authorization": f"Bearer {token}"}


def test_a_phone_pairs_once_and_then_uses_its_own_token(harness_at):
    here, phone, _ = harness_at
    code = here.post(BASE + "/devices/pairing", json={"name": "My phone"})
    assert code.status_code == 201
    started = code.json()
    assert started["url"] == f"{PUBLIC}#pair={started['code']}" and len(started["code"]) == 9
    assert phone.get(BASE + "/sessions").status_code == 401, phone.get(BASE + "/sessions").text   # nothing without signing in
    paired = phone.post(BASE + "/devices/pair", json={"code": started["code"].lower().replace("-", " ")})
    assert paired.status_code == 201 and paired.json()["device"]["name"] == "My phone"
    secret = paired.json()["secret"]
    assert secret.startswith("xnd_") and len(secret) > 40
    token = phone.post(BASE + "/devices/token", json={"secret": secret})
    assert token.status_code == 200 and token.json()["expires_in"] == 900
    auth = {"Authorization": f"Bearer {token.json()['token']}"}
    assert phone.get(BASE + "/sessions", headers=auth).status_code == 200
    info = phone.get(BASE + "/info", headers=auth).json()
    assert info["device"]["name"] == "My phone" and info["device"]["last_address"] == "192.0.2.10"
    assert "devices" in info["capabilities"] and "terminal" not in info["capabilities"] and "folders" not in info["capabilities"]
    assert "terminal" in here.get(BASE + "/info").json()["capabilities"]
    listed = here.get(BASE + "/devices").json()
    assert listed["enabled"] and listed["public_url"] == PUBLIC and [d["name"] for d in listed["devices"]] == ["My phone"]
    assert "secret" not in str(listed) and secret not in str(listed)
    # Only a hash of the secret is stored.
    assert secret not in str(here.get(BASE + "/devices").json())


def test_a_code_works_once_and_not_after_it_ended(harness_at):
    here, phone, devices = harness_at
    code = here.post(BASE + "/devices/pairing", json={}).json()["code"]
    assert phone.post(BASE + "/devices/pair", json={"code": code}).status_code == 201
    again = phone.post(BASE + "/devices/pair", json={"code": code})
    assert again.status_code == 401 and again.json()["error"]["code"] == "bad_code"
    late = here.post(BASE + "/devices/pairing", json={}).json()["code"]
    devices.clock = lambda: time.time() + PAIRING_SECONDS + 1
    assert phone.post(BASE + "/devices/pair", json={"code": late}).status_code == 401
    assert phone.post(BASE + "/devices/pair", json={"code": "ABCD-EFGH"}).status_code == 401


def test_this_computers_token_is_refused_from_other_devices(harness_at):
    here, phone, _ = harness_at
    stolen = {"Authorization": "Bearer local-token"}
    assert phone.get(BASE + "/sessions", headers=stolen).status_code == 401
    assert phone.get(BASE + "/info", headers={**stolen, "X-Forwarded-For": "127.0.0.1"}).status_code == 401
    # Through the proxy but without its forwarding headers, a request for the public address is still another device's.
    assert here.get(BASE + "/sessions", headers={"Host": "harness.example.org"}).status_code == 401
    # A device's token is that device's also on this computer: it never opens a terminal.
    _, _, auth = _pair(here, phone)
    assert here.get(BASE + "/sessions", headers=auth).status_code == 200
    assert here.get(BASE + "/terminals", headers=auth).status_code == 403


def test_a_device_gets_no_terminal_and_cannot_start_programs_or_pair_others(harness_at, tmp_path):
    here, phone, _ = harness_at
    workspace = here.post(BASE + "/workspaces", json={"path": str(tmp_path)}).json()["id"]
    _, _, auth = _pair(here, phone)
    for method, path in (("POST", f"/workspaces/{workspace}/terminals"), ("GET", "/terminals"), ("GET", "/folders"),
                         ("PUT", "/settings/mcp/run"), ("PUT", "/settings/profiles/away"), ("POST", "/settings/profiles/away/login"),
                         ("GET", "/devices"), ("POST", "/devices/pairing"), ("DELETE", "/devices/x"), ("GET", "/connect/x" + BASE + "/terminals"),
                         ("GET", "/connect/x" + BASE + "/folders"), ("POST", "/connect/x" + BASE + "/devices/pairing"),
                         ("PUT", "/connect/x" + BASE + "/settings/mcp/run"), ("POST", "/connect/x" + BASE + "/devices/sign-out")):
        answer = phone.request(method, BASE + path if not path.startswith("/connect") else path, headers=auth, json={})
        assert answer.status_code == 403, (method, path, answer.text)
    assert phone.get(BASE + "/settings", headers=auth).status_code == 200
    assert phone.get(BASE + "/approvals", headers=auth).status_code == 200


def test_a_device_does_only_what_a_phone_needs(harness_at, tmp_path):
    """An allowlist: what is not on it (opening folders, Git commits, settings, skills, layouts) is refused, also through a
    connection and with odd spellings of a path."""
    here, phone, _ = harness_at
    (tmp_path / "work").mkdir()
    workspace = here.post(BASE + "/workspaces", json={"path": str(tmp_path / "work")}).json()["id"]
    _, _, auth = _pair(here, phone)
    session = phone.post(BASE + "/sessions", headers=auth, json={"workspace_id": workspace}).json()["id"]
    for method, path, body in (
            ("POST", "/workspaces", {"path": str(tmp_path)}), ("DELETE", f"/workspaces/{workspace}", {}),
            ("POST", f"/workspaces/{workspace}/git/commit", {"message": "m", "paths": ["a"]}), ("POST", f"/sessions/{session}/worktree", {}),
            ("POST", "/skills", {"source": str(tmp_path)}), ("POST", "/skills/update", {}), ("PATCH", "/skills/x", {"enabled": True}),
            ("PUT", "/settings/agents/x", {}), ("PUT", "/settings/providers/x", {}), ("POST", "/settings/providers/x/test", {}),
            ("GET", "/settings/providers/found", {}), ("POST", "/profiles", {"source": "x"}), ("POST", "/layouts", {}),
            ("POST", "/memory/import", {"memory": []}), ("PATCH", "/settings", {"skill_sources": [str(tmp_path)]}),
            ("PATCH", "/settings", {"search_url": "https://search.example.org"}), ("POST", "/connect/x" + BASE + "/workspaces", {"path": "/"}),
            ("GET", "/connect" + BASE + "/sessions", {}), ("GET", BASE + "/sessions/x/../../terminals", {}), ("GET", BASE + "//folders", {})):
        url = path if path.startswith(("/connect", BASE)) else BASE + path
        answer = phone.request(method, url, headers=auth, json=body)
        assert answer.status_code == 403, (method, path, answer.text)
    assert phone.patch(BASE + "/settings", headers=auth, json={"default_model": "auto"}).status_code == 200
    assert phone.patch(f"{BASE}/workspaces/{workspace}", headers=auth, json={"mode": "read"}).status_code == 200
    assert phone.get("/connect/away" + BASE + "/sessions", headers=auth).status_code == 404       # passed on; no such connection
    assert here.post(BASE + "/workspaces", json={"path": str(tmp_path / "work")}).status_code == 201   # this computer may


def test_a_device_never_reads_or_writes_credentials(harness_at, project):
    here, phone, _ = harness_at
    workspace = here.post(BASE + "/workspaces", json={"path": str(project)}).json()["id"]
    (project / "notes.txt").symlink_to(project / ".env")
    (project / "keys").mkdir()
    (project / "keys" / "id_ed25519").write_text("private\n")
    _, _, auth = _pair(here, phone)
    file = f"{BASE}/workspaces/{workspace}/file"
    assert phone.get(file, params={"path": "main.py"}, headers=auth).json()["text"] == "print('one')\n"
    for path in (".env", "notes.txt", "keys/id_ed25519", "./.env", "keys/../.env"):
        assert phone.get(file, params={"path": path}, headers=auth).status_code == 403, path
        assert phone.put(file, headers=auth, json={"path": path, "text": "x", "version": "v"}).status_code == 403, path
    assert phone.put(file, headers=auth, json={"path": "new.txt", "text": "hello"}).status_code == 200
    assert "very-secret" not in phone.get(f"{BASE}/workspaces/{workspace}/files", headers=auth).text
    assert here.get(file, params={"path": ".env"}).json()["text"] == "TOKEN=very-secret\n"     # the computer itself may


def test_a_removal_between_checking_and_watching_cannot_happen(harness):
    """Devices.enter checks the token and starts watching at once: removed before, it is refused; removed after, it is seen."""
    import asyncio
    devices = Devices(harness.store)
    code = devices.start("Phone")["code"]
    paired = devices.pair(code, None, "192.0.2.10")
    token = devices.token(paired["secret"], "192.0.2.10")["token"].encode()
    loop = asyncio.new_event_loop()
    try:
        event = asyncio.Event()
        device_id, leave = devices.enter(token, "192.0.2.10", loop, event)
        assert device_id == paired["device"]["id"] and devices._watchers[device_id]
        devices.revoke(device_id)
        loop.run_until_complete(asyncio.wait_for(event.wait(), 1))
        leave()
        assert devices.enter(token, "192.0.2.10", loop, asyncio.Event()) is None and not devices._watchers
    finally:
        loop.close()


def test_large_bodies_are_stopped_also_without_a_length(harness_at, monkeypatch):
    from xnloom.server import app as served
    here, phone, _ = harness_at

    def chunks(size):
        for _ in range(size // 1024):
            yield b"x" * 1024
    big = b'{"code": "' + b"A" * 5000 + b'"}'
    assert phone.post(BASE + "/devices/pair", content=big, headers={"Content-Type": "application/json"}).status_code == 413
    sent = phone.post(BASE + "/devices/token", content=chunks(8 * 1024), headers={"Content-Type": "application/json"})
    assert sent.status_code == 413 and "content-length" not in sent.request.headers
    monkeypatch.setattr(served, "MAX_BODY", 4096)
    assert here.post(BASE + "/sessions", content=chunks(8 * 1024), headers={"Content-Type": "application/json"}).status_code == 413
    assert here.post(BASE + "/sessions", json={"title": "Small"}).status_code == 201


def test_a_removed_device_is_out_at_once_also_its_open_stream(harness_at, model):
    here, phone, _ = harness_at
    device, secret, auth = _pair(here, phone)
    model.answer = lambda r: [f"word{n} " for n in range(400)]
    model.delay = 0.05
    session = phone.post(BASE + "/sessions", headers=auth, json={}).json()["id"]
    task = phone.post(f"{BASE}/sessions/{session}/messages", headers=auth, json={"text": "slowly"}).json()["id"]
    ended = threading.Event()

    def read():
        with phone.stream("GET", f"{BASE}/tasks/{task}/events", headers=auth, timeout=30) as stream:
            for _ in stream.iter_lines():
                pass
        ended.set()
    threading.Thread(target=read, daemon=True).start()
    time.sleep(0.5)
    assert not ended.is_set()
    assert here.delete(f"{BASE}/devices/{device['id']}").status_code == 204
    assert ended.wait(3), "the stream of a removed device stays open"
    assert phone.get(BASE + "/sessions", headers=auth).status_code == 401
    assert phone.post(BASE + "/devices/token", json={"secret": secret}).status_code == 401
    assert here.get(BASE + "/devices").json()["devices"] == []
    here.post(f"{BASE}/tasks/{task}/cancel")


def test_devices_are_renamed_and_sign_themselves_out(harness_at, monkeypatch):
    here, phone, _ = harness_at
    device, secret, auth = _pair(here, phone, "Old name")
    assert here.patch(f"{BASE}/devices/{device['id']}", json={"name": "Tablet"}).json()["name"] == "Tablet"
    assert here.patch(f"{BASE}/devices/{device['id']}", json={"name": " "}).status_code == 400
    assert here.post(BASE + "/devices/sign-out", json={}).status_code == 409                  # this computer is not a device
    original = Devices.revoke

    def revoke(self, device_id):
        original(self, device_id)
        time.sleep(0.05)  # let all open requests observe the revocation before this reply

    monkeypatch.setattr(Devices, "revoke", revoke)
    assert phone.post(BASE + "/devices/sign-out", headers=auth, json={}).is_success
    assert phone.post(BASE + "/devices/token", json={"secret": secret}).status_code == 401
    assert here.get(BASE + "/devices").json()["devices"] == []


def test_guessing_codes_is_stopped(harness_at):
    here, phone, _ = harness_at
    code = here.post(BASE + "/devices/pairing", json={}).json()["code"]
    for _ in range(FAILURES_PER_ADDRESS):
        assert phone.post(BASE + "/devices/pair", json={"code": "WRNG-CODE"}).status_code == 401
    # Now even the right code is refused from that address; another one may still pair.
    assert phone.post(BASE + "/devices/pair", json={"code": code}).status_code == 429
    other = phone.post(BASE + "/devices/pair", json={"code": code}, headers={"X-Forwarded-For": "192.0.2.11"})
    assert other.status_code == 201
    # Wrong secrets lock out the address they come from, not the others.
    for _ in range(FAILURES_PER_ADDRESS):
        assert phone.post(BASE + "/devices/token", json={"secret": "xnd_wrong"}, headers={"X-Forwarded-For": "192.0.2.66"}).status_code == 401
    assert phone.post(BASE + "/devices/token", json={"secret": other.json()["secret"]}, headers={"X-Forwarded-For": "192.0.2.66"}).status_code == 429
    for n in range(20):
        phone.post(BASE + "/devices/token", json={"secret": "xnd_wrong"}, headers={"X-Forwarded-For": f"192.0.2.{100 + n}"})
    assert phone.post(BASE + "/devices/token", json={"secret": other.json()["secret"]}, headers={"X-Forwarded-For": "192.0.2.12"}).status_code == 200


def test_many_wrong_codes_cancel_the_waiting_ones(harness):
    devices = Devices(harness.store)
    code = devices.start("Phone")["code"]
    for n in range(20):
        with pytest.raises(Refused, match="not valid"):
            devices.pair("WRNG-CODE", None, f"198.51.100.{n}")
    devices._failures["pair"].clear()
    with pytest.raises(Refused, match="not valid"):
        devices.pair(code, None, "198.51.100.200")


def test_without_a_public_address_only_this_computer_is_served(harness):
    app = create_app(harness, "local-token", network=Network())
    server, thread, url = _run(app)
    try:
        here = httpx.Client(base_url=url, headers={"Authorization": "Bearer local-token"})
        assert here.get(BASE + "/info").status_code == 200
        assert here.post(BASE + "/devices/pairing", json={}).json()["error"]["code"] == "not_configured"
        assert here.get(BASE + "/devices").json()["enabled"] is False
        away = httpx.Client(base_url=url, headers={"X-Forwarded-For": "192.0.2.10"})
        assert away.get(BASE + "/info", headers={"Authorization": "Bearer local-token"}).status_code == 403
        assert away.post(BASE + "/devices/pair", json={"code": "ABCD-EFGH"}).status_code == 403
    finally:
        harness.close = lambda: None
        server.should_exit = True
        thread.join(10)


def _scope(peer, **headers):
    return {"client": (peer, 1234), "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}


def test_who_a_request_comes_from():
    network = Network(PUBLIC, ["198.51.100.5"])
    assert network.look(_scope("127.0.0.1", Host="127.0.0.1:8790")) == (True, "127.0.0.1")
    assert network.look(_scope("::1", Host="[::1]:8790"))[0] is True
    assert network.look(_scope("127.0.0.1", Host="harness.example.org"))[0] is False
    assert network.look(_scope("127.0.0.1", **{"X-Real-IP": "1.2.3.4"}))[0] is False
    assert network.look(_scope("203.0.113.7", Host="127.0.0.1"))[0] is False
    # X-Forwarded-For counts from a trusted proxy only, and then its last entry (the one the proxy wrote).
    assert network.look(_scope("198.51.100.5", **{"X-Forwarded-For": "6.6.6.6, 192.0.2.10"})) == (False, "192.0.2.10")
    assert network.look(_scope("203.0.113.7", **{"X-Forwarded-For": "192.0.2.10"})) == (False, "203.0.113.7")
    assert "proxy" in network.refuses(_scope("203.0.113.7"), "203.0.113.7")
    assert network.refuses(_scope("198.51.100.5", Origin="https://harness.example.org"), "198.51.100.5") is None
    assert network.refuses(_scope("198.51.100.5", Origin="https://evil.example"), "198.51.100.5")
    assert network.refuses(_scope("198.51.100.5", **{"X-Forwarded-Host": "evil.example"}), "198.51.100.5")
    assert Network().refuses(_scope("127.0.0.1"), "127.0.0.1")


def test_the_network_settings_are_checked(home):
    assert config.network_problem({"public_url": "http://harness.example.org/"}) == "public_url must use https: put a TLS proxy in front of xnloom"
    assert config.network_problem({"public_url": "http://127.0.0.1:8790/"}) is None
    assert "proxies" in config.network_problem({"trusted_proxies": ["not an address"]})
    assert "unknown" in config.network_problem({"tls": True})
    assert config.network_problem({"host": "0.0.0.0", "port": 8790, "public_url": PUBLIC, "trusted_proxies": ["198.51.100.0/24"]}) is None


def test_serving_others_needs_the_proxy_and_its_address(home):
    from xnloom.server import local
    with pytest.raises(RuntimeError, match="public-url"):
        local.serve("0.0.0.0", 0, announce=lambda *_: None)
    with pytest.raises(RuntimeError, match="https"):
        local.serve("0.0.0.0", 0, public_url="http://127.0.0.1:9/", announce=lambda *_: None)
    with pytest.raises(RuntimeError, match="trusted-proxy"):
        local.serve("0.0.0.0", 0, public_url=PUBLIC, announce=lambda *_: None)


def test_one_server_serves_this_computer_and_the_proxy(home, monkeypatch):
    """Bound to an address of the network for the proxy, the server also listens on loopback for this computer's own clients
    (the desktop app, also through an SSH tunnel): they keep their token and their terminals; through the proxy only devices."""
    import json

    import uvicorn
    from starlette.testclient import TestClient

    from xnloom.server import local
    real, bound, seen = local._listen, [], {}
    # No address of this host's network is used in tests: the one for the proxy is a loopback socket that stands in for it.
    monkeypatch.setattr(local, "_listen", lambda host, port: bound.append(host) or real("127.0.0.1", 0))

    def run(server, sockets):
        seen.update(app=server.config.app, sockets=[s.getsockname() for s in sockets], note=json.loads(local._note().read_text()))
    monkeypatch.setattr(uvicorn.Server, "run", run)
    local.serve("192.0.2.5", 8765, public_url=PUBLIC, trusted_proxies=["198.51.100.1/32"], announce=lambda *_: None)
    assert bound == ["192.0.2.5", "127.0.0.1"] and len(seen["sockets"]) == 2
    assert seen["note"]["url"] == f"http://127.0.0.1:{seen['sockets'][1][1]}"        # what `xnloom serve --background` and ssh use
    token = {"Authorization": f"Bearer {seen['note']['token']}"}
    # Without `with`: one client's end would close the harness that the others still use.
    here = TestClient(seen["app"], client=("127.0.0.1", 50000))
    assert "terminal" in here.get(BASE + "/info", headers=token).json()["capabilities"]
    assert here.get(BASE + "/terminals", headers=token).status_code == 200
    proxy = TestClient(seen["app"], client=("198.51.100.1", 50000), headers=PROXIED)
    assert proxy.get(BASE + "/info", headers=token).status_code == 401                 # the token is never good from there
    assert proxy.post(BASE + "/devices/pair", json={"code": "ABCD-EFGH"}).status_code == 401   # signing in is
    elsewhere = TestClient(seen["app"], client=("198.51.100.9", 50000), headers=PROXIED)
    answer = elsewhere.post(BASE + "/devices/pair", json={"code": "ABCD-EFGH"})        # not the proxy: its X-Forwarded-For is no use
    assert answer.status_code == 403 and "proxy" in answer.json()["error"]["message"]


def test_a_backup_holds_no_paired_device(harness, tmp_path):
    from xnloom import care
    Devices(harness.store).store.insert("devices", id="d", name="Phone", secret_hash="h", created_at=1.0)
    made = tmp_path / "b.tar.gz"
    care.backup(made)
    import sqlite3
    import tarfile
    with tarfile.open(made) as tar:
        tar.extract("xnloom.db", tmp_path, filter="data")
    assert sqlite3.connect(tmp_path / "xnloom.db").execute("SELECT count(*) FROM devices").fetchone()[0] == 0


def test_devices_from_the_command_line(cli, model):
    from xnloom import config as settings
    cli("provider", "add", "mine", "--kind", "openai-compatible", "--url", model.url)
    cli("stop")
    found = settings.load()
    found.network = {"public_url": "http://127.0.0.1:9/xnloom/"}
    settings.save(found)
    assert "No device is paired." in cli("device")
    made = cli("device", "add", "Tablet")
    assert "http://127.0.0.1:9/xnloom/#pair=" in made and "ten minutes" in made
    doctor = cli("doctor")
    assert "other devices through your TLS proxy at http://127.0.0.1:9/xnloom/" in doctor and "0 devices paired" in doctor
    assert "no device named 'Tablet'" in cli("device", "remove", "Tablet", expect=1)
    cli("stop")
    found.network = {"host": "0.0.0.0"}
    settings.save(found)
    assert "an https public_url and trusted_proxies are not both set" in cli("doctor", expect=1)


def test_folders_that_start_programs_or_hold_xnloom_are_never_opened(home, tmp_path, monkeypatch):
    from xnloom.permissions import policy
    person = tmp_path / "person"
    monkeypatch.setenv("HOME", str(person))
    for name in (".config", ".config/autostart", ".local", ".local/bin", "bin"):
        (person / name).mkdir(parents=True, exist_ok=True)
        assert policy.too_wide(person / name), name
    (home / "skills").mkdir(parents=True)
    assert policy.too_wide(home) and policy.too_wide(home / "skills") and policy.too_wide(home / "worktrees")
    assert policy.too_wide(home / "worktrees" / "shop-1a2b") is None
    (person / "code" / "shop").mkdir(parents=True)
    assert policy.too_wide(person / "code" / "shop") is None


def test_restricted_file_policy_at_the_opening_server(harness_at, project, monkeypatch):
    import xnloom.server.app as app
    here, phone, _ = harness_at
    workspace = here.post(BASE + "/workspaces", json={"path": str(project)}).json()["id"]
    (project / "alias.txt").symlink_to(project / ".env")
    assert here.put(BASE + "/settings/profiles/Remote", json={
        "url": str(here.base_url).rstrip("/"), "secret": "local-token"}).is_success
    device, _, auth = _pair(here, phone)
    for base in [BASE, "/connect/Remote" + BASE]:
        assert phone.patch(base + "/settings", headers=auth, json={"local_only": False}).status_code == 403
        assert phone.patch(base + "/settings", headers=auth, json={"default_model": "auto"}).is_success
        root = f"{base}/workspaces/{workspace}"
        for name in (".env", "alias.txt"):
            for route in ("/file", "/git/diff"):
                assert phone.get(root + route, headers=auth, params={"path": name}).status_code == 403
            assert phone.put(root + "/file", headers=auth, json={"path": name, "text": "new"}).status_code == 403
        assert phone.get(root + "/file", headers=auth, params={"path": "main.py"}).is_success
        assert phone.get(root + "/git/diff", headers=auth, params={"path": "main.py"}).is_success
    monkeypatch.setattr(app, "CAPABILITIES", [c for c in app.CAPABILITIES if c != "device_file_policy"])
    assert phone.get(root + "/file", headers=auth, params={"path": "main.py"}).status_code == 403
    here.delete(BASE + "/devices/" + device["id"])
    assert phone.get(base + "/info", headers=auth).status_code == 401
