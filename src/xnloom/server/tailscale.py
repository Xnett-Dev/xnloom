"""Your phone through Tailscale (docs/guide.md, "On your phone"): `tailscale serve` gives this computer an https address inside
your own tailnet and passes what comes to it on to a listener of xnloom's own on 127.0.0.1.

That listener is only ever the target of `tailscale serve`, so every request on it is another device's (devices.Network.look),
whatever its headers say. Never Funnel: xnloom refuses to set itself up, or to start, where Tailscale puts that address on the
public internet, and refuses every request that Tailscale marks as one from Funnel. xnloom never runs `tailscale funnel`.
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
from urllib.parse import urlsplit

ADMIN_DNS = "https://login.tailscale.com/admin/dns"
DOWNLOAD = "https://tailscale.com/download"
OTHER_PORT = 8443
SECONDS = 20


class TailscaleError(Exception):
    """What stands in the way, in words for the person. code: what a client may offer to do about it."""

    def __init__(self, message: str, code: str = "tailscale"):
        super().__init__(message)
        self.code = code


def _run(*args: str, seconds: float = SECONDS) -> str:
    program = shutil.which("tailscale")
    if program is None:
        raise TailscaleError(f"Tailscale is not installed on this computer. Install it ({DOWNLOAD}), sign in, and try again.", "not_installed")
    try:
        done = subprocess.run([program, *args], capture_output=True, text=True, timeout=seconds, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise TailscaleError("Tailscale did not answer in time. Is it running?", "not_running") from exc
    except OSError as exc:
        raise TailscaleError(f"Tailscale could not be started: {exc.strerror or exc}", "not_running") from exc
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip().splitlines()
        said = said[0][:300] if said else f"exit code {done.returncode}"
        if "access denied" in said.lower() or "permission" in said.lower():
            raise TailscaleError("Tailscale does not let your user change what it serves. Allow it once, in a terminal: "
                                 "sudo tailscale set --operator=$USER", "not_allowed")
        raise TailscaleError(f"tailscale {args[0]}: {said}")
    return done.stdout


def _json(*args: str, seconds: float = SECONDS) -> dict:
    text = _run(*args, seconds=seconds).strip()
    try:
        found = json.loads(text) if text else {}
    except ValueError as exc:
        raise TailscaleError(f"tailscale {args[0]} gave an answer xnloom does not understand") from exc
    return found if isinstance(found, dict) else {}


def me() -> str:
    """This computer's name in the tailnet (its MagicDNS name), when Tailscale runs and can give it an https address."""
    status = _json("status", "--json")
    state = status.get("BackendState")
    if state != "Running":
        raise TailscaleError(f"Tailscale is not signed in or not connected ({state or 'unknown state'}). Sign in in the Tailscale app, "
                             "or run: tailscale up", "not_running")
    tailnet = status.get("CurrentTailnet") or {}
    name = str((status.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
    if not name or tailnet.get("MagicDNSEnabled") is False:
        raise TailscaleError(f"MagicDNS is off in your tailnet. Turn it on under DNS in the Tailscale admin console: {ADMIN_DNS}", "no_magicdns")
    if not status.get("CertDomains"):
        raise TailscaleError(f"HTTPS certificates are off in your tailnet. Turn on “HTTPS Certificates” under DNS in the Tailscale "
                             f"admin console: {ADMIN_DNS}", "no_https")
    return name


def served(seconds: float = SECONDS) -> dict:
    """What Tailscale serves on this computer (`tailscale serve status --json`): TCP, Web, AllowFunnel, Foreground."""
    return _json("serve", "status", "--json", seconds=seconds)


def _configs(config: dict):
    yield config
    for other in (config.get("Foreground") or {}).values():
        if isinstance(other, dict):
            yield other


LOCAL = ("127.0.0.1", "localhost", "::1")


def reaches(text, port: int) -> bool:
    """Whether a target of Tailscale's (http://127.0.0.1:8791/x, localhost:8791, [::1]:8791) is this computer's port."""
    text = str(text or "").strip()
    if not text:
        return False
    parts = urlsplit(text if "://" in text else f"tcp://{text}")
    try:
        found = parts.port
    except ValueError:
        return False
    return (parts.hostname or "").lower() in LOCAL and found == port


def funnel(config: dict, host: str, port: int) -> bool:
    """Whether Tailscale puts host:port on the public internet (Funnel), also from a `tailscale funnel` in a terminal."""
    return any((c.get("AllowFunnel") or {}).get(f"{host}:{port}") for c in _configs(config))


def _funnel_port(config: dict, port: int) -> bool:
    """Funnel on this port, for any name."""
    return any(on and str(key).rpartition(":")[2] == str(port) for c in _configs(config) for key, on in (c.get("AllowFunnel") or {}).items())


def target(config: dict, host: str, port: int) -> str | None:
    """What host:port passes requests to: "http://127.0.0.1:8791" for a proxy at the root; "" for anything else; None: nothing."""
    found = None
    for c in _configs(config):
        if str(port) in (c.get("TCP") or {}) or f"{host}:{port}" in (c.get("Web") or {}):
            handlers = ((c.get("Web") or {}).get(f"{host}:{port}") or {}).get("Handlers") or {}
            proxy = (handlers.get("/") or {}).get("Proxy") if list(handlers) == ["/"] else None
            tcp = (c.get("TCP") or {}).get(str(port)) or {}
            found = str(proxy).rstrip("/") if proxy and found is None and not tcp.get("TCPForward") else ""
    return found


def pointing(config: dict, listener: int) -> list[tuple[str, int, str]]:
    """Every (host, port, "web" or "tcp") whose requests reach xnloom's listener: any web handler, any TCP forward, also one
    left from an earlier port."""
    found = []
    for c in _configs(config):
        for key, web in (c.get("Web") or {}).items():
            host, _, port = str(key).rpartition(":")
            handlers = (web or {}).get("Handlers") or {}
            if port.isdigit() and any(reaches((h or {}).get("Proxy"), listener) for h in handlers.values()):
                found.append((host.lower(), int(port), "web"))
        for port, tcp in (c.get("TCP") or {}).items():
            if str(port).isdigit() and reaches((tcp or {}).get("TCPForward"), listener):
                found.append(("", int(port), "tcp"))
    return sorted(set(found))


def funnel_to(config: dict, listener: int) -> list[tuple[str, int]]:
    """The entries to xnloom's listener that Tailscale puts on the public internet (Funnel on that port, for any name)."""
    return [(h, p) for h, p, _ in pointing(config, listener) if funnel(config, h, p) or _funnel_port(config, p)]


def address(url: str) -> tuple[str, int]:
    """(host, https port) of a Tailscale address."""
    parts = urlsplit(url)
    return (parts.hostname or "").lower(), parts.port or 443


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def turn_on(network: dict, https_port: int = 443) -> dict:
    """Serves https://<this computer>.<tailnet>.ts.net[:port]/ to xnloom's listener for Tailscale (tailscale_port, which the
    caller has open already); the network settings with it. On any failure, the entry it made is taken back."""
    if not 1 <= https_port <= 65535:
        raise TailscaleError("the https port is a number from 1 to 65535", "bad_port")
    port = network["tailscale_port"]
    mine = f"http://127.0.0.1:{port}"
    name = me()
    config = served()
    for host, public in [*funnel_to(config, port), *([(name, https_port)] if funnel(config, name, https_port) or _funnel_port(config, https_port) else [])]:
        raise TailscaleError(f"Tailscale Funnel is on for port {public}{' of ' + host if host else ''}, which puts it on the public internet. "
                             f"xnloom is never served there. Turn Funnel off (tailscale funnel --https={public} off) or choose another port.", "funnel")
    # An entry of xnloom's at another port (turned on before with another one) goes: only one way in, the one in the settings.
    for host, other, kind in pointing(config, port):
        if (host, other) != (name, https_port):
            if kind != "web" or host != name or not reaches(target(config, host, other), port):
                raise TailscaleError(f"Tailscale passes port {other} to xnloom's listener as well, set up by hand. Remove it first "
                                     f"(see tailscale serve status)", "port_busy")
            _run("serve", f"--https={other}", "off")
    config = served()
    now = target(config, name, https_port)
    if now is not None and not reaches(now, port):
        raise TailscaleError(f"Tailscale already serves something else at port {https_port} of {name}. Use another port, "
                             f"such as {OTHER_PORT}.", "port_busy")
    if now is None:
        _run("serve", "--bg", f"--https={https_port}", mine)
        try:
            config = served()
            if funnel_to(config, port):                 # set at the same moment from somewhere else
                raise TailscaleError("Tailscale Funnel came on for this address; xnloom took its entry back. Turn Funnel off first.", "funnel")
            if not reaches(target(config, name, https_port), port):
                raise TailscaleError("Tailscale did not take the setting; see: tailscale serve status")
        except TailscaleError:
            take_back(https_port)
            raise
    url = f"https://{name}/" if https_port == 443 else f"https://{name}:{https_port}/"
    return {**network, "tailscale": True, "tailscale_url": url, "tailscale_port": port}


def take_back(https_port: int) -> None:
    """Remove the entry xnloom just made, after something went wrong; what stands in the way of that is not hidden."""
    try:
        _run("serve", f"--https={https_port}", "off")
    except TailscaleError:
        pass


def turn_off(network: dict) -> tuple[dict, str | None]:
    """Removes xnloom's own entries from what Tailscale serves, and nothing else. (settings without Tailscale, a note or None)."""
    left = {k: v for k, v in network.items() if k not in ("tailscale", "tailscale_url")}
    port = network.get("tailscale_port")
    if not network.get("tailscale_url") or not port:
        return left, None
    try:
        config = served()
        others = []
        for host, https_port, kind in pointing(config, port):      # also one left from an earlier port
            if kind == "web" and reaches(target(config, host, https_port), port):
                _run("serve", f"--https={https_port}", "off")
            else:
                others.append(str(https_port))
    except TailscaleError as exc:
        return left, f"xnloom no longer takes requests through Tailscale, but its entry may still be there ({exc}). See: tailscale serve status"
    return left, (f"Tailscale still passes port {', '.join(others)} to xnloom's listener (set up by hand); xnloom refuses it. "
                  "See: tailscale serve status") if others else None


def describe(network: dict, listening: int | None) -> dict:
    """The state, for Settings > Devices, `xnloom device tailscale` and `xnloom doctor`. listening: the port of the running
    server's listener for Tailscale."""
    row = {"on": bool(network.get("tailscale")), "url": network.get("tailscale_url"), "port": network.get("tailscale_port"),
           "listening": listening is not None and listening == network.get("tailscale_port"), "name": None, "served": False,
           "funnel": False, "problem": None, "code": None}
    try:
        row["name"] = me()
        if row["on"] and row["url"]:
            host, https_port = address(row["url"])
            config = served()
            row["funnel"] = bool(funnel(config, host, https_port) or (row["port"] and funnel_to(config, row["port"])))
            row["served"] = bool(row["port"]) and reaches(target(config, host, https_port), row["port"])
            if host != row["name"]:
                row["problem"], row["code"] = f"this computer is now {row['name']} in your tailnet; turn Tailscale off and on again", "renamed"
            elif row["funnel"]:
                row["problem"], row["code"] = ("Tailscale Funnel is on for an address of xnloom's: xnloom refuses every request from it. "
                                               "Turn it off: tailscale funnel --https=<port> off (see tailscale serve status)"), "funnel"
            elif not row["served"]:
                row["problem"], row["code"] = "Tailscale no longer serves xnloom's address; turn Tailscale off and on again", "not_served"
    except TailscaleError as exc:
        row["problem"], row["code"] = str(exc), exc.code
    return row
