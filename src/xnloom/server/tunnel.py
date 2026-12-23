"""xnloom on another computer of your own, over SSH, the way VS Code and Zed reach a remote machine: xnloom runs there
(started when it is not), and an SSH tunnel brings its server to a socket on this computer. Folders, files, tools and the
terminal are then that computer's, under that computer's rules and sandbox.

An address is ssh://[user@]host[:port]. SSH decides the rest (keys, agent, ~/.ssh/config, known hosts). xnloom never asks
for a password and never accepts a host key SSH does not know already (BatchMode). The other server's token is read over
SSH each time a tunnel opens and kept in memory only; nothing about it is stored on this computer.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import defaultdict
from urllib.parse import urlsplit

import httpx

from xnloom.server.runtime import Refused

OPTIONS = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3")
# Starts xnloom there or finds the one that runs; without a terminal it answers {"url", "token"} as JSON (as for the desktop
# app). A login shell, so that a program installed for the user (~/.local/bin) is found as in a terminal there.
START = "sh -lc 'exec xnloom serve --background'"
USER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*|[0-9A-Fa-f:.]+")
NEAR = "http://xnloom"      # a request through a tunnel goes to its socket; this name is only what it says in Host


def command() -> str:
    """The ssh program; tests put a stand-in here."""
    return os.environ.get("XNLOOM_SSH") or "ssh"


def parse(address: str) -> tuple[str, list[str]]:
    """ssh://[user@]host[:port] -> (destination, ssh's options for it). Nothing in it may reach ssh as an option."""
    bad = Refused("bad_address", "an SSH address is ssh://user@computer, or ssh://user@computer:port", 422)
    try:
        parts = urlsplit(address.strip())
        port = parts.port
    except ValueError:
        raise bad from None
    host, user = parts.hostname, parts.username
    if (parts.scheme != "ssh" or not host or parts.path not in ("", "/") or parts.query or parts.fragment
            or parts.password is not None or not HOST.fullmatch(host) or (user is not None and not USER.fullmatch(user))):
        raise bad
    return (f"{user}@{host}" if user else host), (["-p", str(port)] if port else [])


def _said(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1][:300] if lines else "no reason given"


class Tunnel:
    def __init__(self, address: str):
        self.address = address
        self.destination, extra = parse(address)
        self.ssh = [command(), *OPTIONS, *extra]
        self.process: subprocess.Popen | None = None
        self.errors = None      # what ssh says while the tunnel is open: a file, so that a long-lived tunnel never blocks on it
        self.folder = self.socket = self.token = ""

    def open(self) -> None:
        found = self._start_there()
        there = urlsplit(found["url"]).port
        # The tunnel ends in a socket in a folder that only this user may enter. A free TCP port could be taken by another
        # user of this computer between finding it and ssh listening on it, and would then be sent the token.
        self.folder = tempfile.mkdtemp(prefix="xnloom-ssh-")
        self.socket = os.path.join(self.folder, "harness.sock")
        self.process = subprocess.Popen([*self.ssh, "-N", "-o", "ExitOnForwardFailure=yes", "-L", f"{self.socket}:127.0.0.1:{there}",
                                         "--", self.destination], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=(errors := tempfile.TemporaryFile()), start_new_session=True)
        self.errors = errors
        self.token = found["token"]
        until = time.monotonic() + 20
        with httpx.Client(transport=httpx.HTTPTransport(uds=self.socket), timeout=3, trust_env=False) as near:
            while time.monotonic() < until:
                if self.process.poll() is not None:
                    errors.seek(0)
                    said = _said(errors.read().decode(errors="replace"))
                    self.close()
                    raise Refused("unreachable", f"the SSH tunnel to {self.destination} closed: {said}", 502)
                try:
                    if near.get(f"{NEAR}/harness/v1/info", headers={"Authorization": f"Bearer {self.token}"}).status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.2)
        self.close()
        raise Refused("unreachable", f"xnloom on {self.destination} did not answer through the SSH tunnel", 502)

    def _start_there(self) -> dict:
        """Start xnloom on the other computer, or find the one that runs: its address there and its token."""
        try:
            done = subprocess.run([*self.ssh, "--", self.destination, START], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90)
        except FileNotFoundError:
            raise Refused("no_ssh", "this computer has no ssh command", 502) from None
        except subprocess.TimeoutExpired:
            raise Refused("unreachable", f"{self.destination} did not answer over SSH within 90 s", 502) from None
        if done.returncode == 255:
            raise Refused("unreachable", f"SSH to {self.destination} failed: {_said(done.stderr)}. xnloom uses your SSH keys and "
                                         "known hosts; try `ssh " + self.destination + "` in a terminal once", 502)
        if done.returncode == 127:
            raise Refused("no_harness", f"xnloom is not installed on {self.destination}: install it there first", 502)
        # A login shell there may print greetings first: the answer is the last line that is a JSON object.
        for line in reversed(done.stdout.splitlines()):
            if line.startswith("{"):
                try:
                    row = json.loads(line)
                except ValueError:
                    break
                if isinstance(row, dict) and isinstance(row.get("url"), str) and isinstance(row.get("token"), str) and urlsplit(row["url"]).port:
                    return row
                break
        raise Refused("no_harness", f"xnloom on {self.destination} did not start: {_said(done.stderr or done.stdout)}", 502)

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def close(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None
        if self.errors is not None:
            self.errors.close()
            self.errors = None
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder = ""


class Tunnels:
    """One tunnel per connection, opened when it is first used and opened again when it broke or the other server changed."""

    def __init__(self):
        self._open: dict[str, Tunnel] = {}
        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)

    def reach(self, name: str, address: str, failed: tuple[str, str] | None = None) -> tuple[str, str]:
        """The socket and token of the connection's server. failed: the socket and token a request could not use; the
        tunnel is opened anew when it is still that one (another request may have done so meanwhile)."""
        with self._locks[name]:
            tunnel = self._open.get(name)
            if tunnel and (tunnel.address != address or not tunnel.alive() or (tunnel.socket, tunnel.token) == failed):
                tunnel.close()
                tunnel = None
            if tunnel is None:
                tunnel = Tunnel(address)
                tunnel.open()
                self._open[name] = tunnel
            return tunnel.socket, tunnel.token

    def close(self, name: str) -> None:
        with self._locks[name]:
            if tunnel := self._open.pop(name, None):
                tunnel.close()

    def close_all(self) -> None:
        for name in list(self._open):
            self.close(name)
