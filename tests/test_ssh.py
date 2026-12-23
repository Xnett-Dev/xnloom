"""xnloom on another computer of your own over SSH (server/tunnel.py), with a stand-in for ssh (fake_ssh.py) whose "other
computer" is this one with a home of its own: a real xnloom server starts there and a real port is forwarded."""
import json
import os
import signal
import stat
import sys
import time
from pathlib import Path

import pytest

from xnloom.server.runtime import Refused
from xnloom.server.tunnel import Tunnel, parse

FAKE = Path(__file__).with_name("fake_ssh.py")


@pytest.mark.parametrize("address", ["ssh://-oProxyCommand=touch@box", "ssh://me@-oProxyCommand=x", "ssh://me:secret@box",
                                     "ssh://me@box/home", "ssh://me@box?x=1", "ssh://me@box:99999", "ssh://", "https://box",
                                     "ssh://me@box;reboot", "ssh://me@box -oX"])
def test_an_address_never_reaches_ssh_as_an_option(address):
    with pytest.raises(Refused):
        parse(address)


def test_an_address_is_a_destination_and_a_port():
    assert parse("ssh://me@build-box") == ("me@build-box", [])
    assert parse("ssh://203.0.113.7:2222") == ("203.0.113.7", ["-p", "2222"])
    assert parse("ssh://me@[::1]") == ("me@::1", [])


@pytest.fixture
def other(tmp_path, monkeypatch):
    """The other computer: a home of its own, and ssh that reaches it. Its server is stopped at the end."""
    home, log = tmp_path / "other", tmp_path / "ssh.log"
    home.mkdir()
    ssh = tmp_path / "ssh"
    ssh.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    ssh.chmod(0o755)
    monkeypatch.setenv("XNLOOM_SSH", str(ssh))
    monkeypatch.setenv("FAKE_SSH_HOME", str(home))
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    yield home, log
    note = home / "server.json"
    if note.exists():
        os.kill(json.loads(note.read_text())["pid"], signal.SIGTERM)


def its_server(home):
    until = time.monotonic() + 10
    while not (home / "server.json").exists() and time.monotonic() < until:
        time.sleep(0.1)
    return json.loads((home / "server.json").read_text())


def test_xnloom_on_another_computer_over_ssh(server, other, tmp_path, home):
    there, log = other
    project = tmp_path / "work" / "app"
    (project / "src").mkdir(parents=True)
    (project.parent / "notes").mkdir()
    assert server.ok("PUT", "/settings/profiles/box", expect=(400,), json={"url": "ssh://me@box", "secret": "a token"})["error"]["code"] == "bad_field"
    server.ok("PUT", "/settings/profiles/box", json={"url": "ssh://me@box"})

    info = server.get("/connect/box/harness/v1/info").json()
    assert info["server"] == "xnloom" and {"folders", "terminal", "workspaces"} <= set(info["capabilities"])
    first = its_server(there)
    # Its token was read over SSH and is kept in memory only: nothing on this computer holds it.
    assert not any(first["token"] in p.read_text(errors="ignore") for p in home.rglob("*") if p.is_file())

    found = server.get("/connect/box/harness/v1/folders", params={"path": str(project.parent)}).json()
    assert found["folders"] == ["app", "notes"] and found["path"] == str(project.parent)
    made = server.post("/connect/box/harness/v1/workspaces", json={"path": str(project)}).json()
    assert made["path"] == str(project)
    assert server.get("/connect/box/harness/v1/workspaces").json()["workspaces"][0]["id"] == made["id"]
    assert server.ok("GET", "/workspaces")["workspaces"] == []        # the folder is the other computer's, not this one's

    # The server there stops (an update, say) and comes again with another port and token: the tunnel follows.
    os.kill(first["pid"], signal.SIGTERM)
    until = time.monotonic() + 10
    while (there / "server.json").exists() and time.monotonic() < until:
        time.sleep(0.1)
    # A change that may have arrived is not sent again: the tunnel still leads to the old port, so it fails once.
    assert server.post("/connect/box/harness/v1/workspaces", json={"path": str(project.parent / "notes")}).status_code == 502
    # A question is: the tunnel is opened anew to the new server.
    assert [w["id"] for w in server.get("/connect/box/harness/v1/workspaces").json()["workspaces"]] == [made["id"]]
    assert its_server(there)["token"] != first["token"]

    calls = log.read_text().splitlines()
    assert all(line.startswith("me@box ") for line in calls)
    assert sum(line.endswith("tunnel") for line in calls) == 2 and sum("serve --background" in line for line in calls) == 2

    assert tunnels()        # the check below sees them
    server.ok("DELETE", "/settings/profiles/box")
    until = time.monotonic() + 10       # a loaded computer takes a moment to end the process
    while tunnels() and time.monotonic() < until:
        time.sleep(0.1)
    assert tunnels() == []


def tunnels():
    """The stand-ins for ssh that still forward a port: read from /proc, since a build container may have no pgrep."""
    found = []
    for line in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            words = line.read_bytes().split(b"\0")
        except OSError:
            continue
        if str(FAKE).encode() in words and b"-N" in words:
            found.append(line.parent.name)
    return found


def test_a_computer_that_cannot_be_reached_says_why(server, other, monkeypatch):
    monkeypatch.setenv("FAKE_SSH_FAIL", "1")
    server.ok("PUT", "/settings/profiles/box", json={"url": "ssh://me@box:2222"})
    answer = server.get("/connect/box/harness/v1/info")
    assert answer.status_code == 502
    message = answer.json()["error"]["message"]
    assert "SSH to me@box failed" in message and "Connection refused" in message


def test_the_command_line_connects_over_ssh_without_asking_for_a_token(cli, other):
    there, log = other
    said = cli("connect", "box", "ssh://me@box")     # nothing given on stdin: no token is asked for
    assert "Connected to box" in said
    assert (there / "server.json").exists()
    assert "SSH signs in with your own keys" in cli("connect", "other", "ssh://me@box", "--user", "me", expect=1)
    cli("connect", "Local Harness")


def test_the_tunnel_ends_in_a_socket_that_only_this_user_can_reach(other):
    """Not a TCP port: another user of this computer could take a free port before ssh listens on it, and get the token."""
    tunnel = Tunnel("ssh://me@box")
    tunnel.open()
    try:
        folder = Path(tunnel.folder)
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700 and Path(tunnel.socket).parent == folder
        assert stat.S_ISSOCK(Path(tunnel.socket).stat().st_mode)
    finally:
        tunnel.close()
    assert not folder.exists()
