"""Start the local server, or find the one that already runs, so every client on this computer shares one harness."""
from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from xnloom import config
from xnloom.config import data_dir, write_private
from xnloom.server import BASE

# The server's own modules (app, runtime, devices) are imported by serve() alone: every command of the command line comes
# through here to find the server, and importing them took most of a command's start.


def _note() -> Path:
    return data_dir() / "server.json"


def _forget(note: Path, expected: str) -> None:
    """A replacement server may already have published its own address while this one was draining."""
    try:
        if note.read_bytes() == expected.encode():
            note.unlink(missing_ok=True)
    except FileNotFoundError:
        pass


def running() -> dict | None:
    """{"url", "token", "pid"} of a server that answers, or None."""
    from xnloom.loopback import TRANSPORT_ERRORS, Loopback
    try:
        row = json.loads(_note().read_text())
        answer = Loopback(row["url"], {"Authorization": f"Bearer {row['token']}"}, timeout=3).request("GET", f"{BASE}/info")
        return row if answer.status_code == 200 else None
    except (ValueError, KeyError, TypeError, *TRANSPORT_ERRORS):
        return None


def ended(pid: int, seconds: float = 10) -> bool:
    """Whether the server with this pid has ended within the time. A command that comes right after `xnloom stop` would
    otherwise find it still answering while it shuts down, and then be refused."""
    if os.name != "posix":
        return True
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        try:
            os.kill(pid, 0)
            if Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] == "Z":
                return True
        except ProcessLookupError:
            return True
        except (OSError, IndexError):
            pass
        time.sleep(0.05)
    return False


def ui_folder() -> Path | None:
    folder = Path(__file__).with_name("ui")
    return folder if (folder / "index.html").exists() else None


def _warm(harness) -> None:
    try:
        harness.models()
        harness.library.usable()
    except Exception:       # noqa: BLE001 - only a head start; the first request asks again and says what is wrong
        pass


def _url(host: str, port: int) -> str:
    return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"


def _listen(host: str, port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((host, port))
    return listener


def _server(config, *, on_stopped=None):
    """uvicorn's server, which can also start listening on one more socket while it runs (Tailscale, turned on from a client)."""
    import asyncio

    import uvicorn

    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            self.loop = asyncio.get_running_loop()
            await super().startup(sockets)

        async def shutdown(self, sockets=None):
            await super().shutdown(sockets)
            # Uvicorn can re-raise SIGTERM before run() returns to the outer finally block.
            if on_stopped:
                on_stopped()

        async def _add(self, sock):
            config = self.config

            def protocol(_loop=None):
                return config.http_protocol_class(config=config, server_state=self.server_state, app_state=self.lifespan.state, _loop=_loop)
            self.servers.append(await self.loop.create_server(protocol, sock=sock, backlog=config.backlog))

        def add(self, sock) -> None:
            """From another thread than the server's."""
            if not getattr(self, "loop", None) or not self.started:
                raise OSError("the server has not started yet")
            asyncio.run_coroutine_threadsafe(self._add(sock), self.loop).result(10)
    return Server(config)


def _tailscale_funnel(settings: dict) -> str | None:
    """Why the server must not start: Tailscale puts xnloom's address on the public internet (Funnel). Tailscale that does not
    answer is no reason: its listener then gets nothing, and refuses a request that Tailscale marks as one from Funnel anyway."""
    from xnloom.server import tailscale
    host, https_port = tailscale.address(settings["tailscale_url"])
    try:
        config = tailscale.served(seconds=5)     # the desktop app waits 15 s for a server
    except tailscale.TailscaleError:
        return None
    on = [f"{h}:{p}" if h else f"port {p}" for h, p in tailscale.funnel_to(config, settings["tailscale_port"])]
    on += [f"{host}:{https_port}"] if tailscale.funnel(config, host, https_port) and f"{host}:{https_port}" not in on else []
    return (f"Tailscale Funnel is on for {', '.join(on)}, which puts xnloom on the public internet. Turn it off "
            f"(tailscale funnel --https=<port> off), or turn Tailscale off for xnloom (xnloom device tailscale off).") if on else None


def serve(host: str | None = None, port: int | None = None, *, public_url: str | None = None, trusted_proxies: list[str] | None = None,
          announce=print) -> None:
    """host, port, public_url and trusted_proxies default to `network` in the settings. A server that other devices reach
    (docs/guide.md, "On your phone") needs the https address they open and the proxy in front of it, or it does not start."""
    import uvicorn

    from xnloom.server.app import create_app
    from xnloom.server.devices import Network
    from xnloom.server.runtime import Harness
    if found := running():
        raise RuntimeError(f"xnloom already runs at {found['url']}")
    loaded = config.load()
    settings = dict(loaded.network)
    settings.update({k: v for k, v in (("host", host), ("port", port), ("public_url", public_url), ("trusted_proxies", trusted_proxies)) if v is not None})
    if why := config.network_problem(settings):
        raise RuntimeError(f"network: {why}")
    host, port = settings.get("host") or "127.0.0.1", settings.get("port") or 0
    network = Network.from_config(settings)
    only_here = host in config.LOOPBACK
    if not only_here:
        if not network.proxy or not network.public_url.startswith("https://"):
            raise RuntimeError(f"xnloom listens on {host} only for your other devices, and they sign in through a TLS proxy: give the https "
                               "address they open (--public-url, or network: public_url in the settings). See “On your phone” in the guide.")
        if not settings.get("trusted_proxies"):
            raise RuntimeError(f"give the address of the proxy in front of xnloom (--trusted-proxy), so that only it may reach {host}")
    for_tailscale = None
    if settings.get("tailscale"):
        if why := _tailscale_funnel(settings):
            raise RuntimeError(why)
        try:    # first: a free port that the server's own might take is not free for it any more
            for_tailscale = _listen("127.0.0.1", settings["tailscale_port"])
        except OSError as exc:
            raise RuntimeError(f"xnloom cannot listen for Tailscale on 127.0.0.1:{settings['tailscale_port']} ({exc.strerror or exc}). "
                               "Stop what uses that port, or set tailscale_port in the settings to a free one and turn Tailscale "
                               "off and on again.") from exc
    try:
        listeners = [_listen(host, port)]
    except OSError:
        if for_tailscale:
            for_tailscale.close()
        raise
    try:
        bound = listeners[0].getsockname()[1]
        if host in ("0.0.0.0", "::"):
            here = _url("127.0.0.1" if host == "0.0.0.0" else "::1", bound)
        elif only_here:
            here = _url("127.0.0.1" if host == "localhost" else host, bound)
        else:   # this computer's own clients come in over loopback, never through the address for the other devices
            listeners.append(_listen("127.0.0.1", 0))
            here = _url("127.0.0.1", listeners[-1].getsockname()[1])
        if for_tailscale:
            # Only `tailscale serve` is told about this one, and every request on it is another device's (devices.py).
            listeners.append(for_tailscale)
            network.listen_for_tailscale(for_tailscale.getsockname())
        row = {"url": here, "token": secrets.token_urlsafe(32), "pid": os.getpid()}
        harness = Harness(settings=loaded)
        # The providers' model lists are asked for now, not by the first request, which would wait for them.
        threading.Thread(target=_warm, args=(harness,), daemon=True, name="warm").start()
        # Terminals stay on for this computer's own clients (also the desktop app through an SSH tunnel): the token they need is
        # refused from any other address, and a device's token never opens one (app._device_may).
        app = create_app(harness, row["token"], ui=ui_folder(), terminals=True, network=network)
        # proxy_headers off: uvicorn would put the address from X-Forwarded-For in place of the proxy's, and devices.py must see both.
        note, marker = _note(), json.dumps(row)
        server = _server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=2, proxy_headers=False),
                         on_stopped=lambda: _forget(note, marker))

        def opener(tailscale_port: int) -> tuple:
            listeners.append(_listen("127.0.0.1", tailscale_port))
            network.listen_for_tailscale(listeners[-1].getsockname())    # before it takes the first request
            server.add(listeners[-1])
            return listeners[-1].getsockname()[:2]
        network.opener = opener
        write_private(note, marker)
        if network.proxy:
            announce(f"Your other devices open {network.public_url} (through your proxy; trusted: {', '.join(network.trusted_proxies)}). "
                     "Keep it on a private network or a VPN.")
        if network.tailscale:
            announce(f"Your other devices open {network.tailscale_url} through Tailscale, inside your tailnet only.")
        # The token opens everything this server can do, so it is shown to a person at a terminal and never written to a log.
        announce(f"xnloom runs at {row['url']}" + (f"/#token={row['token']}" if sys.stdout.isatty() else ""))
        try:
            server.run(sockets=listeners)
        finally:
            _forget(note, marker)
    finally:
        for listener in listeners:
            listener.close()


def ensure() -> dict:
    """The running server, started in the background when there is none."""
    # On a cold start, import the HTTP client during server startup, after spawning the child.
    if _note().exists() and (found := running()):
        return found
    log = data_dir() / "server.log"
    log.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    command = [sys.executable, "serve"] if getattr(sys, "frozen", False) else [sys.executable, "-P", "-m", "xnloom.server.local"]
    with open(log, "ab") as out:
        os.chmod(log, 0o600)
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
    # Load the parser while Core starts. Read the actual client settings only after the server answers.
    if (config.config_dir() / "config.yaml").is_file():
        import yaml  # noqa: F401
    for _ in range(750):
        if found := running():
            return found
        if process.poll() is not None:
            break
        time.sleep(0.02)
    raise RuntimeError(f"xnloom's server did not start; see {log}")


if __name__ == "__main__":
    # The background process has no command line to parse. Keep the same network and device checks as serve.
    try:
        serve()
    except (config.ConfigError, RuntimeError, OSError) as exc:
        raise SystemExit(f"xnloom: {exc}") from None
