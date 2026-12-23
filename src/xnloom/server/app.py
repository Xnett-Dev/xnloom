"""Harness Protocol v1 over HTTP, for the harness on this machine. docs/protocol.md describes it.

Every client uses only this: the desktop app, the terminal interface and the command line. A remote harness (Ops Center,
or another xnloom) speaks the same protocol. Its address and token stay here: a client asks for /connect/<profile>/...,
and this server passes the request on.
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import json
import math
import re
import socket
import os
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from functools import partial
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from xnloom import __version__
from xnloom import config as configuration
from xnloom.memory.engine import MemoryRefused
from xnloom.permissions import policy, sandbox
from xnloom.providers.base import ProviderError
from xnloom.providers.chatgpt import SignIn, sign_out
from xnloom.providers.factory import KINDS
from xnloom.server import metrics, tailscale, workbench
from xnloom.server.activity import Activity
from xnloom.server.agents_live import OpsCenter, local_one, local_rows
from xnloom.server.devices import Devices, Network
from xnloom.server.remote import Connections
from xnloom.server.tunnel import NEAR, Tunnels, parse as ssh_address
from xnloom.server.runtime import SESSION_SETTINGS, Harness, Refused
from xnloom.server.terminal import Terminals, possible
from xnloom.routing.profiles import ProfileError
from xnloom.skills.engine import SkillError
from xnloom.skills.library import trusted
from xnloom.tools import commands, search

PROTOCOL = 1
from xnloom.server import BASE  # noqa: E402
MAX_BODY = 40 * 1024 * 1024
MAX_SIGN_IN = 4 * 1024      # signing in is open to anyone who reaches the harness
MAX_IMAGE = 12 * 1024 * 1024
IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")
# The desktop app's own pages. Any other site in a browser is refused by the browser, and has no token either.
APP_ORIGINS = ["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"]
# The pages load nothing from elsewhere and talk only to this server, whatever a model writes into an answer. Styles may be set from
# the pages' own code: the editor and the terminal make theirs while they run.
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; "
       "manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
CAPABILITIES = ["sessions", "events", "approvals", "memory", "skills", "workspaces", "routing", "providers", "mcp", "agents", "metrics", "images",
                "connections", "edit_message", "delete_session", "files", "git", "undo", "tasks", "search", "measured", "performance", "profiles", "activity",
                "queue", "attach", "session_settings", "layouts", "worktree", "code_tools", "check_tests", "image_tools",
                "agents_live", "device_file_policy"]
FINISHED = ("completed", "partial", "failed", "cancelled", "interrupted")
# WebKit (the desktop window on Linux) keeps the end of what came last in a stream until more arrives. A short comment after a
# moment without news lets it go; without it, a question or the last step could wait for the next "still here", 15 s later.
NUDGE, NUDGE_SECONDS = ":\n\n", 0.05


def _problem(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status)


# Open without a token: a device signs in with these. The pages themselves hold no data and need none either.
SIGN_IN = (BASE + "/devices/pair", BASE + "/devices/token")


# What another device (a phone) may do, whatever its token: read, chat, answer questions, and change only what it was given.
# Not: open folders, run anything outside the sandbox (terminals, Git commits), change settings, providers, skills or devices.
DEVICE_ROUTES = [(method, re.compile("^" + re.sub(r"\{\w+\}", "[^/]+", route) + "$")) for method, route in (
    ("GET", "/info"), ("GET", "/models"), ("GET", "/agents"), ("GET", "/agents/live"), ("GET", "/agents/live/{id}"), ("GET", "/tools"), ("GET", "/mcp"), ("GET", "/settings"), ("PATCH", "/settings"),
    ("GET", "/metrics"), ("GET", "/activity"), ("GET", "/performance"), ("GET", "/clients"), ("GET", "/queue"),
    ("GET", "/layouts"), ("GET", "/layouts/{id}"), ("GET", "/skills"), ("GET", "/skills/{id}"), ("POST", "/route"), ("POST", "/search"),
    ("GET", "/image-models"),
    ("GET", "/sessions"), ("POST", "/sessions"), ("GET", "/sessions/{id}"), ("PATCH", "/sessions/{id}"), ("DELETE", "/sessions/{id}"),
    ("POST", "/sessions/{id}/messages"), ("POST", "/sessions/{id}/attach"), ("POST", "/sessions/{id}/detach"),
    ("GET", "/tasks"), ("GET", "/tasks/{id}"), ("GET", "/tasks/{id}/events"), ("GET", "/tasks/{id}/changes"),
    ("POST", "/tasks/{id}/cancel"), ("POST", "/tasks/{id}/undo"), ("GET", "/approvals"), ("POST", "/approvals/{id}"),
    # The approvals inbox of a harness that has one (capability inbox, such as Ops Center): the person decides there.
    ("GET", "/inbox"), ("POST", "/inbox/decide"),
    ("GET", "/memory"), ("POST", "/memory"), ("PATCH", "/memory/{id}"), ("DELETE", "/memory/{id}"),
    # Only the folders that are open already, and in them nothing that holds keys (device_file).
    ("GET", "/workspaces"), ("PATCH", "/workspaces/{id}"), ("GET", "/workspaces/{id}/files"), ("GET", "/workspaces/{id}/file"),
    ("PUT", "/workspaces/{id}/file"), ("GET", "/workspaces/{id}/git"), ("GET", "/workspaces/{id}/git/diff"),
)]


# What the pages leave out for a device: it may not do these (DEVICE_ROUTES).
DEVICE_LACKS = ("layouts", "worktree")


def _device_may(method: str, path: str) -> bool:
    """Whether a device may make this request: one of DEVICE_ROUTES, here or at a harness it reaches through this one.
    Signing itself out is the only thing it may do about devices, and only here."""
    if path.startswith("/connect/"):
        parts = path.split("/", 3)
        if len(parts) < 4 or not parts[2]:
            return False
        path = "/" + parts[3]
    elif (method, path) == ("POST", BASE + "/devices/sign-out"):
        return True
    if not path.startswith(BASE + "/"):
        return False
    rest = path[len(BASE):]
    return all(part not in ("", ".", "..") for part in rest.split("/")[1:]) and any(
        method == allowed and route.match(rest) for allowed, route in DEVICE_ROUTES)


def device_settings(data: dict) -> dict:
    """Of the settings, a device changes only which harness it talks to and the model of new sessions."""
    if other := set(data) - {"profile", "default_model"}:
        raise Refused("not_allowed", f"not from another device; use this computer: {', '.join(sorted(other))}", 403)
    return data


def device_file(root: Path, path: str) -> None:
    """A device never reads or writes a file that can hold credentials, by the name it gives or the one a link leads to.
    (Git's own folder, whose hooks run outside the sandbox, is closed to every client: policy.inside.)"""
    real = policy.inside(root, path).relative_to(root.resolve()).as_posix()
    if policy.SENSITIVE.search(path.replace("\\", "/")) or policy.SENSITIVE.search(real):
        raise Refused("not_allowed", "not from another device; use this computer", 403)


class _Guard:
    """Every request needs a token, except the pages and signing in. This computer's own clients use the server's token;
    another device (docs/guide.md, "On your phone") uses its own access token, and never this computer's."""

    def __init__(self, app, token: str, network: Network, devices: Devices):
        self.app, self.token, self.network, self.devices = app, token.encode(), network, devices

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith((BASE, "/connect/")) or scope["method"] == "OPTIONS":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        most = MAX_SIGN_IN if scope["path"] in SIGN_IN else MAX_BODY
        try:
            if int(headers.get(b"content-length", b"0") or 0) > most:
                return await _problem("too_large", "the request is too large", 413)(scope, receive, send)
        except ValueError:
            return await _problem("bad_request", "the length of the request is not a number", 400)(scope, receive, send)
        receive = _counted(receive, most)
        try:
            await self._check(scope, receive, send, headers)
        except _TooLarge:
            # Only reached before an answer began: an endpoint reads the whole body first.
            await _problem("too_large", "the request is too large", 413)(scope, _nothing, send)

    async def _check(self, scope, receive, send, headers):
        here, address = self.network.look(scope)
        scope["xnloom.address"] = address
        if not here and (why := self.network.refuses(scope, (scope.get("client") or ("", 0))[0])):
            return await _problem("forbidden", why, 403)(scope, receive, send)
        if scope["path"] in SIGN_IN:
            return await self.app(scope, receive, send)
        given = headers.get(b"authorization", b"").removeprefix(b"Bearer ")
        if here and hmac.compare_digest(given, self.token):
            if headers.get(b"x-xnloom-device-policy") == b"1":
                scope["xnloom.restricted"] = True
            return await self.app(scope, receive, send)
        # A device's token works from this computer too (a browser here that was paired), with the same limits. Checking it and
        # watching for its removal happen at once: a removal in between would leave this request open.
        gone, loop = asyncio.Event(), asyncio.get_running_loop()
        found = await run_in_threadpool(self.devices.enter, given, address, loop, gone) if given else None
        if found is None:
            return await _problem("unauthorized", "a valid token is needed", 401)(scope, receive, send)
        device_id, leave = found
        through = None
        try:
            if not _device_may(scope["method"], scope["path"]):
                return await _problem("not_allowed", "not from another device; use this computer", 403)(scope, receive, send)
            # Through Tailscale, the request also ends when Tailscale is turned off.
            if self.network.through_tailscale(scope) and (through := self.network.watch_tailscale(loop, gone)) is None:
                return await _problem("forbidden", "Tailscale is off for this harness", 403)(scope, receive, send)
            scope["xnloom.device"] = device_id
            # Revoking this token also signals its own watcher. Let the sign-out response reach the caller.
            if scope["method"] == "POST" and scope["path"] == BASE + "/devices/sign-out":
                return await self.app(scope, receive, send)
            await self._as_device(scope, receive, send, gone)
        finally:
            leave()
            if through:
                through()

    async def _as_device(self, scope, receive, send, gone: asyncio.Event):
        """Run the request, and end it the moment the device is removed: also an event stream that is open."""
        started = False

        async def sending(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)
        work, stop = asyncio.ensure_future(self.app(scope, receive, sending)), asyncio.ensure_future(gone.wait())
        try:
            await asyncio.wait({work, stop}, return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                return work.result()
            work.cancel()
            try:
                await work
            except asyncio.CancelledError:
                pass
            if started:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
            else:
                await _problem("unauthorized", "this device was signed out", 401)(scope, receive, send)
        finally:
            stop.cancel()


class _TooLarge(Exception):
    pass


def _counted(receive, most: int):
    """receive, but it stops a body larger than `most` however it is sent (also without a Content-Length)."""
    got = 0

    async def counting():
        nonlocal got
        message = await receive()
        if message["type"] == "http.request":
            got += len(message.get("body", b""))
            if got > most:
                raise _TooLarge()
        return message
    return counting


async def _nothing():
    return {"type": "http.disconnect"}


async def _body(request) -> dict:
    try:
        data = await request.json()
    except ValueError as exc:
        raise Refused("bad_json", "the request is not valid JSON") from exc
    if not isinstance(data, dict):
        raise Refused("bad_json", "the request must be an object")
    return data


def _pick(data: dict, /, **kinds) -> dict:
    """Known fields of the right type; anything else is an error the client can fix."""
    if unknown := set(data) - set(kinds):
        raise Refused("unknown_field", f"unknown: {', '.join(sorted(unknown))}; known: {', '.join(kinds)}")
    for name, value in data.items():
        if value is not None and (not isinstance(value, kinds[name]) or (isinstance(value, bool) and kinds[name] is not bool)):
            raise Refused("bad_field", f"{name} has the wrong type")
        if isinstance(value, float) and not math.isfinite(value):
            raise Refused("bad_field", f"{name} must be a finite number")
    return data


def _count(text: str | None, default: int, most: int) -> int:
    """A count from the query: a whole number from 1 to most."""
    if text is None:
        return default
    if not text.isdigit() or not 1 <= int(text) <= most:
        raise Refused("bad_field", f"limit must be a whole number from 1 to {most}")
    return int(text)


def _images(rows) -> list[dict]:
    out = []
    for row in rows or []:
        if not isinstance(row, dict) or row.get("media_type") not in IMAGE_TYPES or not isinstance(row.get("data"), str):
            raise Refused("bad_image", f"an image needs a media_type ({', '.join(IMAGE_TYPES)}) and base64 data")
        if len(row["data"]) > MAX_IMAGE * 4 // 3:
            raise Refused("bad_image", f"an image may be at most {MAX_IMAGE // 2**20} MB")
        out.append({"media_type": row["media_type"], "data": row["data"]})
    if len(out) > 8:
        raise Refused("bad_image", "at most eight images per message")
    return out


class Api:
    def __init__(self, harness: Harness, name: str, terminals: bool = False, network: Network | None = None):
        self.h, self.name = harness, name
        self.network = network or Network()
        self.devices = Devices(harness.store)
        self.terminals = Terminals() if terminals and possible() else None
        self.connections = Connections()
        self.tunnels = Tunnels()        # connections over SSH to xnloom on another computer of your own
        self.sign_ins: dict[str, SignIn] = {}
        self.remote = httpx.AsyncClient(timeout=httpx.Timeout(30, read=None), trust_env=True)
        self.near: dict[str, tuple[str, httpx.AsyncClient]] = {}     # per SSH connection: its tunnel's socket, and a client for it
        self.started = time.time()
        self.kinds: dict[str, tuple[str, float, dict]] = {}         # per connection: its address, when asked, its /info
        self.crews: dict[str, tuple[str, OpsCenter]] = {}           # per connection: the agents of a harness that has them only in its own API

    async def nearby(self, name: str, socket: str) -> httpx.AsyncClient:
        """The client for an SSH connection's tunnel: made again, and the old one closed, when the tunnel was opened anew."""
        held = self.near.get(name)
        if held and held[0] == socket:
            return held[1]
        client = httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket), timeout=httpx.Timeout(30, read=None), trust_env=False)
        self.near[name] = (socket, client)
        if held:
            await held[1].aclose()
        return client

    def folders(self, path: str | None) -> dict:
        """The folders in a folder of this computer, to choose a project from a window on another computer (SSH). Offered
        with the terminal only: to the person's own clients, who could list them there anyway."""
        where = Path(path).expanduser() if path else Path.home()
        if not where.is_absolute():
            raise Refused("bad_field", "give the full path of a folder")
        where = where.resolve()
        if not where.is_dir():
            raise Refused("not_found", f"{where} is not a folder", 404)
        try:
            names = sorted((e.name for e in os.scandir(where) if not e.name.startswith(".") and e.is_dir()), key=str.lower)
        except OSError as exc:
            raise Refused("forbidden", f"{where} cannot be read: {exc.strerror}", 403) from exc
        return {"path": str(where), "parent": str(where.parent) if where.parent != where else None, "home": str(Path.home()),
                "folders": names[:1000], "more": max(0, len(names) - 1000)}

    # -- what this is
    def info(self, device: str | None = None):
        # started_at changes only when the server starts again: a client that sees another value knows that running tasks were
        # interrupted and terminals closed, and that it did not merely lose its connection.
        own = ["terminal", "folders"] if self.terminals and not device else []
        return {"protocol": PROTOCOL, "server": "xnloom", "version": __version__, "name": self.name, "user": None, "capabilities": [*(c for c in CAPABILITIES if not (device and c in DEVICE_LACKS)), "devices", *own],
                "modes": policy.MODES, "sandbox": sandbox.describe(), "provider_kinds": {k: asdict(v) for k, v in KINDS.items()},
                "started_at": self.started, "core": self.h.core, **({"device": self.devices.get(device)} if device else {})}

    # -- other devices of the person's (docs/guide.md, "On your phone")
    def device_list(self):
        return {"devices": self.devices.all(), "public_url": self.network.public_url, "enabled": self.network.enabled,
                "addresses": self.network.addresses()}

    def start_pairing(self, data):
        _pick(data, name=str, via=str)
        ways = self.network.addresses()
        if not ways:
            raise Refused("not_configured", "other devices are not set up: use Tailscale (Settings > Devices, or xnloom device tailscale on), "
                          "or give the address they open through your TLS proxy as network: public_url; see “On your phone” in the guide", 409)
        way = next((w for w in ways if w["via"] == data["via"]), None) if data.get("via") else ways[0]
        if way is None:
            raise Refused("not_configured", f"other devices do not come in through {data['via']}; known: {', '.join(w['via'] for w in ways)}", 409)
        started = self.devices.start(data.get("name") or "")
        return {**started, "via": way["via"], "url": f"{way['url']}#pair={started['code']}"}

    def _listening(self) -> int | None:
        return self.network.tailscale_listener[1] if self.network.tailscale_listener else None

    def tailscale_state(self):
        return tailscale.describe(self.h.config.network, self._listening())

    def change_tailscale(self, data):
        """On: first xnloom's listener for Tailscale is open and known as Tailscale's (it refuses everything until Tailscale is on),
        then `tailscale serve` is pointed at it, then the settings are saved. Whatever fails, nothing is left published or
        saved. Without a running server to listen, the port is checked and the listener starts with the server. Off: xnloom's
        entries are removed, its listener refuses everything, and requests through it that are open end at once."""
        _pick(data, on=bool, https_port=int)
        if data.get("on") is None:
            raise Refused("bad_field", "on is true or false")
        before = dict(self.h.config.network)
        if not data["on"]:
            self.network.set_tailscale(None)
            try:
                after, note = tailscale.turn_off(before)
            except tailscale.TailscaleError as exc:
                raise Refused(exc.code, str(exc), 409) from exc
            self.h.config.network = after
            self.h.save_config()
            return {**self.tailscale_state(), "note": note}
        port = self._tailscale_port(before.get("tailscale_port"))
        if why := configuration.network_problem({**before, "tailscale": True, "tailscale_url": "https://check.invalid/", "tailscale_port": port}):
            raise Refused("bad_field", why)
        https_port = data.get("https_port") or 443
        try:
            after = tailscale.turn_on({**before, "tailscale_port": port}, https_port)
        except tailscale.TailscaleError as exc:
            raise Refused(exc.code, str(exc), 409) from exc
        try:
            self.h.config.network = after
            self.h.save_config()
        except Exception:
            self.h.config.network = before
            tailscale.take_back(https_port)
            raise
        self.network.set_tailscale(after["tailscale_url"] if self._listening() == port else None)
        state = self.tailscale_state()
        return {**state, "note": None if state["listening"] else "Restart xnloom to finish: run xnloom stop, then open xnloom again."}

    def _tailscale_port(self, saved: int | None) -> int:
        """A port for the listener for Tailscale, open now when the server can listen (else free now): the saved one, or a new one."""
        if saved and self._listening() == saved:
            return saved
        for port in ([saved] if saved else []) + [tailscale.free_port(), tailscale.free_port()]:
            try:
                if callable(self.network.opener):
                    self.network.listen_for_tailscale(self.network.opener(port))     # the opener marks it before it takes a request
                else:
                    with socket.socket() as probe:
                        probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
        raise Refused("tailscale", "xnloom could not open a port for Tailscale on 127.0.0.1", 409)

    def models(self, fresh=False, agent=None):
        found, problems = self.h.models(fresh)
        return {"models": [{"name": m.name, **asdict(m), "cost": m.cost} for m in found], "problems": problems,
                "default": next((m for m in (*(a.model for a in self.h.config.agents if a.name == agent), self.h.config.default_model) if m and m != "auto"), "auto")}

    # -- sessions
    def sessions(self, query: str, archived: bool):
        """The sessions, each with what it does now, who has it open, and what its answers used."""
        rows = self.h.store.sessions(query, archived)
        attached = self.h.clients.all()
        totals = self.h.store.totals([r["id"] for r in rows])
        for row in rows:
            row.update(self.h.status(row["id"], row["last_status"]), clients=attached.get(row["id"], []),
                       usage=totals.get(row["id"], {"input_tokens": 0, "output_tokens": 0, "cost": None, "tokens_per_second": None}))
        return {"sessions": rows}

    def session(self, session_id):
        row = self.h.store.session(session_id)
        if row is None:
            raise Refused("no_session", "the session does not exist", 404)
        turns = self.h.store.turns(session_id)
        children = self.h.store.rows("SELECT id, parent_id, status, request, answer, model FROM tasks WHERE session_id=? AND parent_id IS NOT NULL ORDER BY created_at", session_id)
        for turn in turns:
            turn["helpers"] = [c for c in children if c["parent_id"] == turn["id"]]
        return {**row, **self.h.status(session_id), "turns": turns, "workspace": self.h.workspace(row["workspace_id"]),
                "clients": self.h.clients.of(session_id), "shared_with": self.h.sharing(row)}

    def _settings(self, given, old: dict | None = None) -> str:
        """A session's settings, checked; a null value takes one back to the standard."""
        if not isinstance(given, dict):
            raise Refused("bad_field", "settings must be an object")
        _pick(given, **SESSION_SETTINGS)
        for name in ("skills", "tools", "mcp"):
            if given.get(name) is not None and not all(isinstance(x, str) for x in given[name]):
                raise Refused("bad_field", f"{name} lists names")
        if given.get("mode") is not None and given["mode"] not in policy.MODES:
            raise Refused("bad_mode", f"the mode must be one of {', '.join(policy.MODES)}")
        if len(given.get("instructions") or "") > 20_000:
            raise Refused("bad_field", "the instructions may be at most 20000 characters")
        merged = {**(old or {}), **given}
        return json.dumps({k: v for k, v in merged.items() if v is not None})

    def new_session(self, data):
        _pick(data, agent=str, title=str, workspace_id=str, model=str, settings=dict)
        agent = self.h.config.agent(data.get("agent"))
        if data.get("workspace_id") and not self.h.workspace(data["workspace_id"]):
            raise Refused("no_workspace", "the workspace does not exist", 404)
        settings = self._settings(data["settings"]) if data.get("settings") else None
        row = self.h.store.create_session(agent.name, data.get("title") or "New session", data.get("workspace_id"), data.get("model"))
        if settings:
            self.h.store.update("sessions", row["id"], settings=settings)
            row = self.h.store.session(row["id"])
        return row

    def attach(self, session_id, data):
        _pick(data, client_id=str, kind=str, name=str)
        if not self.h.store.session(session_id):
            raise Refused("no_session", "the session does not exist", 404)
        if not (data.get("client_id") or "").strip():
            raise Refused("bad_field", "give client_id, the client's own id")
        self.h.clients.attach(session_id, data["client_id"].strip()[:100], data.get("kind") or "other", data.get("name") or "")
        return {"clients": self.h.clients.of(session_id), **self.h.status(session_id)}

    def detach(self, session_id, data):
        _pick(data, client_id=str)
        return {"detached": self.h.clients.detach(session_id, data.get("client_id") or None), "clients": self.h.clients.of(session_id)}

    def queue(self):
        state = self.h.scheduler.state()
        return {**state, "files": self.h.locks.rows(), "terminals": len(self.terminals.rows()) if self.terminals else 0}

    def save_layout(self, key, data):
        _pick(data, name=str, client=str, data=dict, sessions=list)
        name = (data.get("name") or key or "").strip()
        if not name or len(name) > 100:
            raise Refused("bad_field", "give the layout a name of at most 100 characters")
        if not all(isinstance(x, str) for x in data.get("sessions") or []):
            raise Refused("bad_field", "sessions lists session ids")
        old = self.h.store.layout(key) if key else None
        taken = self.h.store.layout(name)
        if old and taken and taken["id"] != old["id"]:
            raise Refused("name_taken", f"a layout named {name!r} exists already", 409)
        if old and old["name"] != name:
            self.h.store.update("layouts", old["id"], name=name)
        return self.h.store.save_layout(name, data.get("client") or "", data.get("data") or {}, data.get("sessions") or [])

    def layout(self, key):
        found = self.h.store.layout(key)
        if found is None:
            raise Refused("not_found", "no such layout", 404)
        return found

    def change_session(self, session_id, data):
        _pick(data, title=str, pinned=bool, archived=bool, folder=str, model=str, agent=str, workspace_id=str, settings=dict)
        old = self.h.store.session(session_id)
        if not old:
            raise Refused("no_session", "the session does not exist", 404)
        if "settings" in data:
            data["settings"] = self._settings(data["settings"] or {}, old["settings"])
        if data.get("agent"):
            self.h.config.agent(data["agent"])
        if data.get("workspace_id") and not self.h.workspace(data["workspace_id"]):
            raise Refused("no_workspace", "the workspace does not exist", 404)
        if "title" in data and not (data["title"] or "").strip():
            raise Refused("bad_field", "the title is empty")
        if data:
            self.h.store.update("sessions", session_id, **{k: int(v) if isinstance(v, bool) else v for k, v in data.items()})
        return self.h.store.session(session_id)

    def delete_session(self, session_id):
        live = self.h.store.one("SELECT id FROM tasks WHERE session_id=? AND parent_id IS NULL AND status IN ('queued', 'running', 'waiting')", session_id)
        if live:
            raise Refused("busy", "stop the running task first", 409)
        self.h.store.write("DELETE FROM memory WHERE scope='session' AND scope_id=?", session_id)
        if not self.h.store.write("DELETE FROM sessions WHERE id=?", session_id):
            raise Refused("no_session", "the session does not exist", 404)

    def send(self, session_id, data, key=None):
        _pick(data, text=str, images=list, model=str, replace=str, idempotency_key=str, queue=bool, background=bool)
        key = (data.get("idempotency_key") or key or "").strip()[:200] or None
        how = {"key": key, "queue": bool(data.get("queue")), "background": bool(data.get("background"))}
        if data.get("replace"):    # edit or regenerate: the old turn and what followed are put aside
            old = self.h.store.task(data["replace"])
            if key and (sent := self.h.store.one("SELECT id FROM tasks WHERE session_id=? AND idempotency_key=?", session_id, key)):
                return {**self.h.store.task(sent["id"]), "repeated": True}
            if not old or old["session_id"] != session_id or old["status"] not in FINISHED:
                raise Refused("no_task", "that message cannot be replaced now", 409)
            images = _images(data["images"]) if "images" in data else old["images"]
            how["replace_id"] = old["id"]
            return self.h.submit(session_id, data.get("text") or old["request"], images, data.get("model"), **how)
        return self.h.submit(session_id, data.get("text") or "", _images(data.get("images")), data.get("model"), **how)

    def task(self, task_id):
        row = self.h.store.task(task_id)
        if row is None:
            raise Refused("no_task", "the task does not exist", 404)
        return {**row, "approvals": [a for a in self.h.approvals() if a["task_id"] == task_id], "queue": self.h.scheduler.reason(task_id)}

    # -- workspaces
    def workspaces(self):
        return [self.h.workspace(r["id"]) for r in self.h.store.rows("SELECT id FROM workspaces ORDER BY name")]

    def change_workspace(self, workspace_id, data):
        _pick(data, name=str, mode=str, network=bool, rules=list)
        if not self.h.workspace(workspace_id):
            raise Refused("no_workspace", "the workspace does not exist", 404)
        if "mode" in data and data["mode"] not in policy.MODES:
            raise Refused("bad_mode", f"the mode must be one of {', '.join(policy.MODES)}")
        values = {k: json.dumps([str(r) for r in v]) if k == "rules" else int(v) if isinstance(v, bool) else v for k, v in data.items()}
        if values:
            self.h.store.update("workspaces", workspace_id, **values)
        return self.h.workspace(workspace_id)

    # -- files, Git and the person's own terminal in an open folder
    def files(self, workspace_id, path, query):
        root = self.h.context(workspace_id).workspace
        return {"files": workbench.find(root, query)} if query else {"path": path, "entries": workbench.folder(root, path)}

    def write_file(self, workspace_id, data, device: str | None = None):
        _pick(data, path=str, text=str, version=str)
        if not data.get("path") or data.get("text") is None:
            raise Refused("bad_field", "give the path and the text")
        root = self.h.context(workspace_id).workspace
        if device:
            device_file(root, data["path"])
        return workbench.write(root, data["path"], data["text"], data.get("version"))

    def commit(self, workspace_id, data):
        _pick(data, message=str, paths=list)
        if not (data.get("message") or "").strip() or not data.get("paths"):
            raise Refused("bad_field", "write what the change does, and choose the files")
        done = commands.git_commit(self.h.context(workspace_id), data["message"].strip(), data["paths"])
        if done.get("error"):
            raise Refused("git", done["error"], 409)
        return done

    def changes(self, task_id):
        return {"changes": [{k: v for k, v in row.items() if k not in ("before", "after")} for row in self.h.changes(task_id)]}

    def undo(self, task_id, data):
        self.h.undo(task_id, _pick(data, paths=list).get("paths"))
        return self.changes(task_id)

    def terminal(self, terminal_id):
        found = self.terminals.get(terminal_id)
        if found is None:
            raise Refused("no_terminal", "the terminal is closed", 404)
        return found

    def open_terminal(self, workspace_id, data):
        _pick(data, columns=int, rows=int)
        folder = self.h.context(workspace_id).workspace
        try:
            return self.terminals.open(workspace_id, str(folder), data.get("columns") or 80, data.get("rows") or 24).row()
        except ValueError as exc:
            raise Refused("too_many", str(exc), 409) from exc

    def use_terminal(self, terminal_id, data):
        _pick(data, text=str, columns=int, rows=int)
        terminal = self.terminal(terminal_id)
        if data.get("columns") and data.get("rows"):
            terminal.resize(data["columns"], data["rows"])
        if data.get("text"):
            try:
                terminal.write(data["text"])
            except ValueError as exc:
                raise Refused("busy", str(exc), 409) from exc

    def close_terminal(self, terminal_id):
        self.terminal(terminal_id)
        self.terminals.close(terminal_id)

    # -- settings
    def settings(self):
        config = self.h.config
        rows = [{**asdict(p), "has_key": bool(p.account() if KINDS[p.kind].sign_in else configuration.get_secret(f"provider:{p.name}")), "is_local": p.is_local} for p in config.providers]
        return {**{k: v for k, v in asdict(config).items() if k not in ("providers", "mcp")}, "providers": rows,
                "mcp": [{**asdict(m), "has_token": bool(configuration.get_secret(f"mcp:{m.name}"))} for m in config.mcp],
                "search_services": [{"name": name, "label": s.label, "note": s.note, "keys": s.keys, "needs_key": s.variable is not None,
                                     "needs_address": not s.url, "sends_to": urlsplit(s.url).hostname, "has_key": bool(search.key(name))} for name, s in search.SERVICES.items()],
                "search_problem": search.problem(config), "image_problem": self.h.image_problem() if config.image_model else None}

    def change_settings(self, data):
        _pick(data, profile=str, default_model=str, local_only=bool, prefer_local=bool, routes=dict, embedding_model=str, search=str, search_url=str,
              search_key=str, prices=dict, max_cost=(int, float), skill_sources=list, check_tests=bool, check_seconds=int,
              image_model=str, image_seconds=int)
        for name in ("local_only", "prefer_local", "routes", "prices", "skill_sources", "profile", "check_tests", "check_seconds", "image_seconds"):
            if name in data and data[name] is None:
                raise Refused("bad_field", f"{name} cannot be null")
        if not all(isinstance(s, str) and s.strip() for s in data.get("skill_sources") or ()):
            raise Refused("bad_field", "skill_sources lists addresses or folders")
        if "check_seconds" in data and not 10 <= data["check_seconds"] <= 3600:
            raise Refused("bad_field", "check_seconds is the time the tests may take, 10 to 3600 seconds")
        if why := configuration.image_problem(data.get("image_model") or None, data.get("image_seconds", self.h.config.image_seconds)):
            raise Refused("bad_field", why)
        if data.get("max_cost") is not None and data["max_cost"] < 0:
            raise Refused("bad_field", "max_cost is dollars per million tokens, 0 or more")
        for name, price in (data.get("prices") or {}).items():
            if not (isinstance(price, list) and len(price) == 2
                    and all(isinstance(p, (int, float)) and not isinstance(p, bool) and math.isfinite(p) and p >= 0 for p in price)):
                raise Refused("bad_field", f"the price of {name} must be [dollars per million tokens in, out]")
        if "profile" in data and not any(r.name == data["profile"] for r in self.h.config.profiles):
            raise Refused("no_connection", "no such connection", 404)
        if data.get("search") and data["search"] not in search.SERVICES:
            raise Refused("bad_field", f"search is one of: {', '.join(search.SERVICES)}")
        if data.get("search_url") and urlsplit(data["search_url"]).scheme not in ("http", "https"):
            raise Refused("bad_field", "search_url is the http(s) address of your SearXNG server")
        if (secret := data.pop("search_key", None)) is not None:     # kept apart, like every key, and never sent back
            service = data.get("search") or self.h.config.search
            if not service or search.SERVICES[service].variable is None:
                raise Refused("bad_field", "choose a search service that takes a key first")
            configuration.set_secret(f"search:{service}", secret.strip() or None)
        for key, value in data.items():
            setattr(self.h.config, key, value if value != "" else None)
        self.h.config.default_model = self.h.config.default_model or "auto"
        self.h.save_config()
        return self.settings()

    def put_row(self, kind, name, data):
        """Create or replace a provider, assistant, MCP server or connection. A secret is stored apart and never sent back."""
        secret = data.pop("secret", None)
        if secret is not None and not isinstance(secret, str):
            raise Refused("bad_field", "secret must be text")
        row = configuration._row(configuration._LISTS[kind], {**data, "name": name}, kind)
        if kind == "providers" and secret is not None and KINDS[row.kind].sign_in:
            raise Refused("bad_field", "this provider has no key; sign in instead")
        if kind == "profiles" and row.url != "local":
            row.url = _address(row.url)
            if row.url.startswith("ssh://") and (secret or row.user):
                raise Refused("bad_field", "an SSH connection takes no token or user: SSH signs in with your keys")
            self.tunnels.close(name)
        rows = getattr(self.h.config, kind)
        old = next((r for r in rows if r.name == name), None)
        notice = None
        if kind in _SECRET and _destination(old) != _destination(row):    # a stored key or account is never sent to a new place
            notice = self._forget(kind, old or row)
        if kind == "profiles":
            if old and secret is None and old.url == row.url:
                row.user = old.user
            else:
                self.connections.set_token(name, row.url, secret)
        # The new key and the row it goes with change together: a provider is never asked for with one and not the other
        # (Harness.connect reads both under this lock).
        with self.h._lock:
            if secret is not None and kind in _SECRET:
                configuration.set_secret(f"{_SECRET[kind]}:{name}", secret)
            self._replace(rows, row)
        return {**self.settings(), "notice": notice}

    def _forget(self, kind, row):
        """Remove what is stored for a provider or MCP server; what the user should know, if the sign-out was not confirmed."""
        notice = None
        if kind == "providers":
            if attempt := self.sign_ins.pop(row.name, None):
                attempt.cancel()
            if account := row.account():
                try:
                    sign_out(account)
                except ProviderError as exc:
                    notice = str(exc)
                configuration.set_secret(f"account:{row.name}", None)
        configuration.set_secret(f"{_SECRET[kind]}:{row.name}", None)
        return notice

    def _replace(self, rows, row):
        rows[:] = [row if r.name == row.name else r for r in rows] if any(r.name == row.name for r in rows) else [*rows, row]
        self.h.save_config()

    def sign_in(self, name, data):
        """Connect as a user of the remote harness. The password is used once and not kept."""
        _pick(data, url=str, user=str, password=str)
        if not all(data.get(k) for k in ("url", "user", "password")):
            raise Refused("bad_field", "give the address, the user name and the password")
        if any(r.name == name and r.url == "local" for r in self.h.config.profiles):
            raise Refused("name_taken", f"{name} is the harness on this computer; choose another name", 409)
        if data["url"].strip().startswith("ssh://"):
            raise Refused("bad_field", "an SSH connection signs in with your SSH keys; add it without a user")
        self._replace(self.h.config.profiles, self.connections.sign_in(name, _address(data["url"]), data["user"], data["password"]))
        return self.settings()

    def delete_row(self, kind, name):
        rows = getattr(self.h.config, kind)
        if not any(r.name == name for r in rows):
            raise Refused("not_found", f"nothing named {name!r}", 404)
        if len(rows) == 1 and kind in ("agents", "profiles"):
            raise Refused("last_one", "the last one cannot be removed", 409)
        row = next(r for r in rows if r.name == name)
        rows[:] = [r for r in rows if r.name != name]
        notice = self._forget(kind, row) if kind in _SECRET else None
        if kind == "profiles":
            self.connections.set_token(name, "", None)
            self.tunnels.close(name)
        self.h.save_config()
        return {**self.settings(), "notice": notice}

    def start_sign_in(self, name, data):
        """Sign in to a provider that uses an account. The answer holds the address to open; with `callback`, the address the
        browser ended at, when it runs on another computer."""
        _pick(data, callback=str)
        provider = self.h.config.provider(name)
        if not KINDS[provider.kind].sign_in:
            raise Refused("no_sign_in", f"{name} has no sign-in; it takes an API key")
        if data.get("callback"):
            if name not in self.sign_ins:
                raise Refused("no_sign_in", "start the sign-in first", 409)
            self.sign_ins[name].finish(data["callback"])
            return self.sign_in_state(name)
        if name in self.sign_ins:
            self.sign_ins[name].cancel()

        def store(account):
            if not any(p.name == name and p.kind == provider.kind for p in self.h.config.providers):
                raise ProviderError(f"{name} was removed or changed during the sign-in")
            provider.set_account(account)
            self.h.save_config()     # the models are asked for again
        self.sign_ins[name] = SignIn(configuration.host_id(), provider.account(), store)
        return {**self.sign_in_state(name), "url": self.sign_ins[name].url}

    def sign_in_state(self, name):
        attempt = self.sign_ins.get(name)
        if attempt is None:
            raise Refused("no_sign_in", "no sign-in has been started", 404)
        return {"state": attempt.state, "problem": attempt.problem}

    def found_providers(self):
        """Model servers that run on the harness's computer and are not added yet."""
        from xnloom.providers import discover
        from xnloom.providers.factory import KINDS
        return {"found": discover.find([row.base_url or KINDS[row.kind].base_url for row in self.h.config.providers])}

    def test_provider(self, name):
        try:
            return {"ok": True, "models": self.h.connect(name).models()}
        except (ProviderError, OSError) as exc:
            return {"ok": False, "problem": str(exc)}

    def mcp_status(self):
        self.h.mcp.use(self.h.config.mcp)
        return {"servers": self.h.mcp.status()}

    def search(self, data):
        """A search with the chosen service, as the assistant would make it: to try the setting."""
        words = str(_pick(data, query=str).get("query") or "").strip()
        if not words:
            raise Refused("bad_field", "give query, the words to search for")
        try:
            found = search.search(self.h.config, words)
        except search.SearchError as exc:
            raise Refused("search_failed", str(exc), 409 if search.problem(self.h.config) else 502) from exc
        return {"service": search.SERVICES[self.h.config.search].label, "results": found}

    def tools(self):
        from xnloom.tools import commands, files, images, knowledge
        return {"tools": [{"name": t.name, "description": t.description, "kind": t.kind, "source": t.source, "parameters": t.parameters}
                          for t in [*files.TOOLS, *commands.TOOLS, *knowledge.TOOLS, *(images.TOOLS if self.h.config.image_model else ()),
                                    *self.h.mcp.tools()]]}

    def skills(self):
        return {"skills": [{**{k: v for k, v in s.items() if k not in ("files", "body")}, "files": sorted(s.get("files") or {})}
                           for s in self.h.library.all()]}

    def profiles(self):
        """The profiles, where each came from, and the one each model now uses."""
        found = self.h.profiles
        models, _ = self.h.models()
        return {"profiles": [p.row() for p in found.all], "sources": found.sources(), "problems": found.problems,
                "models": {f"{m.provider}/{m.id}": p.label for m in models if (p := found.find(m.id))}}

    def install_profiles(self, source: str):
        allowed = self.h.config.skill_sources
        if allowed and not trusted(source, allowed):
            raise Refused("not_trusted", f"{source} is not one of your sources ({', '.join(allowed)}); add it to skill_sources in the settings first")
        return self.h.profiles.install(source)

    def skill(self, name):
        row = self.h.library.get(name)
        if row is None:
            raise Refused("not_found", f"no skill named {name!r}", 404)
        return {**row, "files": {k: v["text"] for k, v in (row.get("files") or {}).items()}}


def _address(url: str) -> str:
    if url.strip().startswith("ssh://"):
        ssh_address(url)
        return url.strip().rstrip("/")
    address = urlsplit(url.strip())
    if address.scheme not in ("https", "http") or not address.hostname:
        raise Refused("bad_address", "give the full address of the harness, for example https://harness.example.org")
    if address.scheme == "http" and address.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise Refused("bad_address", "a connection to another machine needs https, because it carries your token")
    return url.strip().rstrip("/").removesuffix(BASE)


_SECRET = {"providers": "provider", "mcp": "mcp"}


def _destination(row):
    """Where a provider's or MCP server's secret is sent."""
    return row and (getattr(row, "kind", None), getattr(row, "base_url", None), getattr(row, "url", None))


def create_app(harness: Harness, token: str, *, name: str = "Local Harness", ui: Path | None = None, terminals: bool = False,
               network: Network | None = None) -> Starlette:
    """terminals: offer the person's own shell to this computer's clients. network: how other devices reach it, if they do."""
    api = Api(harness, name, terminals, network)

    def route(path, method, work, status=200):
        """work(request, data) runs in a thread: the database and the model servers may block."""
        async def endpoint(request):
            try:
                data = await _body(request) if method in ("POST", "PATCH", "PUT") else {}
                result = await run_in_threadpool(work, request, data)
            except Refused as exc:
                return _problem(exc.code, str(exc), exc.status)
            except (MemoryRefused, SkillError, ProfileError, configuration.ConfigError) as exc:
                return _problem("refused", str(exc), 400)
            except workbench.Conflict as exc:
                return _problem("conflict", str(exc), 409)
            except workbench.GitProblem as exc:
                return _problem("git", str(exc), 409)
            except PermissionError as exc:
                return _problem("not_allowed", exc.strerror or str(exc), 403)
            except FileNotFoundError as exc:
                return _problem("not_found", exc.strerror or str(exc), 404)
            return Response(status_code=204) if result is None else JSONResponse(result, status)
        return Route(BASE + path, endpoint, methods=[method])

    def p(request, key="id"):
        return request.path_params[key]

    def memory_row(row):
        if row is None:
            raise Refused("not_found", "the fact does not exist", 404)
        return row

    def forget(request, _):
        memory_row(harness.memory.get(p(request)))
        harness.memory.delete(p(request))

    def approve(request, data):
        _pick(data, decision=str, note=str)
        harness.answer(p(request), data.get("decision") or "", data.get("note") or "")

    def toggle_skill(request, data):
        _pick(data, enabled=bool)
        harness.library.enable(p(request), bool(data.get("enabled")))

    def delete_workspace(request, _):
        harness.store.write("DELETE FROM memory WHERE scope='workspace' AND scope_id=?", p(request))
        if not harness.store.write("DELETE FROM workspaces WHERE id=?", p(request)):
            raise Refused("no_workspace", "the workspace does not exist", 404)

    def restricted(request):
        return request.scope.get("xnloom.device") or request.scope.get("xnloom.restricted")

    def read_diff(request, _):
        context, path = harness.context(p(request)), request.query_params.get("path", "")
        if restricted(request):
            device_file(context.workspace, path)
            if not path or policy.inside(context.workspace, path).is_dir():
                raise Refused("not_allowed", "choose one file", 403)
        return {"diff": workbench.git_diff(context, path)}

    def read_file(request, _):
        root, path = harness.context(p(request)).workspace, request.query_params.get("path", "")
        if restricted(request):
            device_file(root, path)
        return workbench.read(root, path)

    def sign_out_device(request, _):
        if not (device := request.scope.get("xnloom.device")):
            raise Refused("not_a_device", "this is the computer the harness runs on, not another device", 409)
        api.devices.revoke(device)

    def route_preview(request, data):
        _pick(data, text=str, images=bool)
        decision, _ = harness.route(data.get("text") or "", agent=harness.config.agent(None), images=bool(data.get("images")), needs_tools=True)
        return asdict(decision)

    async def events(request):
        task_id = p(request)
        try:
            after = int(request.query_params.get("after") or request.headers.get("last-event-id") or 0)
        except ValueError:
            return _problem("bad_field", "after must be a number", 400)
        if not await run_in_threadpool(harness.store.task, task_id):
            return _problem("no_task", "the task does not exist", 404)
        loop, queue = asyncio.get_running_loop(), asyncio.Queue()
        leave = harness.listen(task_id, lambda event: loop.call_soon_threadsafe(queue.put_nowait, event))

        async def stream():
            seq = after
            try:
                # Listening began first, so an event is in the stored part, in the queue, or in both; seq drops the copy.
                pending = await run_in_threadpool(harness.store.events, task_id, after)
                done = (await run_in_threadpool(harness.store.task, task_id))["status"] in FINISHED
                while True:
                    sent = False
                    for event in pending:
                        if event["seq"] > seq:
                            seq, sent = event["seq"], True
                            yield f"id: {seq}\nevent: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
                            if event["type"] == "finished":
                                return
                    if sent:
                        try:
                            pending = [await asyncio.wait_for(queue.get(), NUDGE_SECONDS)]
                            continue
                        except TimeoutError:
                            yield NUDGE
                    # The status is stored a moment before the last event: a task that looks done may still owe it.
                    try:
                        pending = [await asyncio.wait_for(queue.get(), 2 if done else 15)]
                    except TimeoutError:
                        if done:
                            return
                        pending = []
                        yield ": still here\n\n"
            finally:
                leave()
        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    async def terminal_output(request):
        """What a terminal shows, from `after` on: {"data": base64, "at": position}, and {"exit_code"} at the end."""
        terminal = api.terminals.get(p(request))
        if terminal is None:
            return _problem("no_terminal", "the terminal is closed", 404)
        loop, news = asyncio.get_running_loop(), asyncio.Event()
        leave = terminal.listen(lambda: loop.call_soon_threadsafe(news.set))
        position = int(request.query_params.get("after") or 0)

        async def stream():
            at, sent = position, False
            try:
                while True:
                    news.clear()
                    ended = terminal.exit_code
                    data, at = terminal.output(at)
                    if data:
                        yield f"data: {json.dumps({'data': base64.b64encode(data).decode(), 'at': at})}\n\n"
                        sent = True
                        await asyncio.sleep(0.01)     # a busy program writes many small pieces
                    elif ended is not None:
                        yield f"data: {json.dumps({'exit_code': ended})}\n\n"
                        return
                    else:
                        if sent:
                            sent = False
                            try:
                                await asyncio.wait_for(news.wait(), NUDGE_SECONDS)
                                continue
                            except TimeoutError:
                                yield NUDGE
                        try:
                            await asyncio.wait_for(news.wait(), 15)
                        except TimeoutError:
                            yield ": still here\n\n"
            finally:
                leave()
        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    async def send(profile, method: str, rest: str, params, headers: dict, content: bytes) -> httpx.Response:
        """Send a request to a connection's harness with its token, and give the answer as it streams. `rest` is the path after
        the connection's address. A refused token is renewed once; Refused or httpx.HTTPError when it cannot be sent."""
        headers = dict(headers)
        if profile.channel != "stable":     # which of its harnesses answers; one without channels answers with its only one
            headers["xnloom-channel"] = profile.channel
        ssh = profile.url.startswith("ssh://")
        failed, token = None, None
        for last in (False, True):
            if ssh:     # a broken tunnel, or a server there that started again with another token: open it anew, once
                where, token = await run_in_threadpool(api.tunnels.reach, profile.name, profile.url, failed)
                client, base = await api.nearby(profile.name, where), NEAR
            else:
                client, base, token = api.remote, profile.url, await run_in_threadpool(api.connections.token, profile, token)
            if token:
                headers["authorization"] = f"Bearer {token}"
            try:
                answer = await client.send(client.build_request(method, base + rest, params=params, headers=headers, content=content), stream=True)
            except httpx.TransportError as exc:
                # Sent again only when it cannot have arrived, or when it only asks: a change is never made twice.
                if ssh and not last and (method in ("GET", "HEAD") or isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))):
                    failed = (where, token)
                    continue
                raise
            if answer.status_code != 401 or last or not (profile.user or ssh):
                return answer
            await answer.aclose()       # refused, so not done: asked again with a new token
            failed = (where, token) if ssh else None
        raise AssertionError("unreachable")

    async def ask(profile, rest: str, params: dict | None = None):
        """GET a JSON answer from a connection's harness; Refused with its own words when it says no."""
        answer = await send(profile, "GET", rest, params or {}, {"accept": "application/json"}, b"")
        try:
            body = await answer.aread()
        finally:
            await answer.aclose()
        try:
            found = json.loads(body or b"null")
        except ValueError:
            found = None
        if answer.is_success:
            return found
        problem = found.get("error") if isinstance(found, dict) else None
        detail = found.get("detail") if isinstance(found, dict) else None
        if isinstance(problem, dict):
            raise Refused(str(problem.get("code") or "refused"), str(problem.get("message") or "refused"), answer.status_code)
        raise Refused("refused", f"{profile.name} answered {answer.status_code}{f': {detail}' if isinstance(detail, str) else ''}", answer.status_code)

    async def kind_of(profile) -> dict:
        """What a connection's harness is (`server`, `capabilities` of its /info), asked again after a minute."""
        kept = api.kinds.get(profile.name)
        if kept and kept[0] == profile.url and time.monotonic() - kept[1] < 60:
            return kept[2]
        found = await ask(profile, BASE + "/info")
        found = found if isinstance(found, dict) else {}
        api.kinds[profile.name] = (profile.url, time.monotonic(), found)
        return found

    def adapted(info: dict) -> bool:
        """Whether this server gives the agents of a harness that lacks `agents_live` itself (agents_live.OpsCenter)."""
        return info.get("server") == "ops-center" and "agents_live" not in (info.get("capabilities") or [])

    async def remote_agents(request, profile, path: list[str]):
        """GET /agents/live[/name] of a harness that has agents but not this capability: built here from its own API."""
        info = await kind_of(profile)
        if not adapted(info):
            return None
        kept = api.crews.get(profile.name)
        if kept is None or kept[0] != profile.url:
            crew = OpsCenter(lambda rest, params: ask(profile, rest, params), info.get("user") or profile.user)
            api.crews[profile.name] = kept = (profile.url, crew)
        if len(path) == 2:
            return JSONResponse(await kept[1].rows())
        return JSONResponse(await kept[1].one(path[2]))

    async def connect(request):
        """Pass a request on to the harness of a connection profile, with its token."""
        profile = next((r for r in harness.config.profiles if r.name == p(request, "profile")), None)
        if profile is None or profile.url == "local":
            return _problem("no_connection", "no such remote connection", 404)
        path = p(request, "path").split("/")
        if path == ["login"] or any(part in ("", ".", "..") for part in path):      # the answer of login holds tokens
            return _problem("not_found", "sign in through /settings/profiles/{name}/login", 404)
        rest = f"{BASE}/{'/'.join(quote(part, safe='') for part in path)}"
        headers = {k: v for k, v in request.headers.items() if k in ("content-type", "accept", "last-event-id", "idempotency-key")}
        content = await request.body()
        try:
            if request.scope.get("xnloom.device"):
                if path == ["settings"] and request.method == "PATCH":
                    try:
                        patch = json.loads(content)
                    except ValueError:
                        patch = None
                    if not isinstance(patch, dict):
                        return _problem("bad_field", "expected settings", 400)
                    content = json.dumps(device_settings(patch)).encode()
                if path[0] == "workspaces" and path[2:] in (["file"], ["git", "diff"]):
                    info = await ask(profile, BASE + "/info")
                    if not isinstance(info, dict) or "device_file_policy" not in (info.get("capabilities") or []):
                        return _problem("not_allowed", "Update the remote harness to access files from this device.", 403)
                    headers["x-xnloom-device-policy"] = "1"
            if request.method == "GET" and path == ["info"]:
                # What the harness is, kept for the agents; and the agents of one that has them only in its own API (above).
                info = await ask(profile, rest)
                if isinstance(info, dict):
                    api.kinds[profile.name] = (profile.url, time.monotonic(), info)
                    if adapted(info):
                        info = {**info, "capabilities": [*(info.get("capabilities") or []), "agents_live"]}
                return JSONResponse(info, headers={"cache-control": "no-store"})
            if request.method == "GET" and path[:2] == ["agents", "live"] and len(path) <= 3:
                made = await remote_agents(request, profile, path)
                if made is not None:
                    return made
            answer = await send(profile, request.method, rest, request.query_params, headers, content)
        except Refused as exc:
            return _problem(exc.code, str(exc), exc.status)
        except httpx.HTTPError as exc:
            return _problem("unreachable", f"{profile.name} did not answer: {type(exc).__name__}", 502)
        kept = {k: v for k, v in answer.headers.items() if k in ("content-type", "cache-control")}

        async def body():
            try:
                async for chunk in answer.aiter_bytes():
                    yield chunk
            except httpx.HTTPError:
                pass    # the client sees the stream end and asks again from its last event
            finally:
                await answer.aclose()
        return StreamingResponse(body(), answer.status_code, kept)

    s = harness.store
    activity = Activity(api)
    routes = [
        route("/info", "GET", lambda r, d: api.info(r.scope.get("xnloom.device"))),
        route("/devices", "GET", lambda r, d: api.device_list()),
        route("/devices/pairing", "POST", lambda r, d: api.start_pairing(d), 201),
        route("/devices/pair", "POST", lambda r, d: api.devices.pair(str(_pick(d, code=str, name=str).get("code") or ""), d.get("name"), r.scope["xnloom.address"]), 201),
        route("/devices/token", "POST", lambda r, d: api.devices.token(str(_pick(d, secret=str).get("secret") or ""), r.scope["xnloom.address"])),
        route("/devices/sign-out", "POST", sign_out_device),
        route("/devices/tailscale", "GET", lambda r, d: api.tailscale_state()),
        route("/devices/tailscale", "POST", lambda r, d: api.change_tailscale(d)),
        route("/devices/{id}", "PATCH", lambda r, d: api.devices.rename(p(r), str(_pick(d, name=str).get("name") or ""))),
        route("/devices/{id}", "DELETE", lambda r, d: api.devices.revoke(p(r))),
        route("/metrics", "GET", lambda r, d: metrics.read(str(s.path.parent))),
        route("/activity", "GET", lambda r, d: activity.read()),
        route("/performance", "GET", lambda r, d: s.performance(r.query_params.get("model") or None, _count(r.query_params.get("limit"), 100, 1000))),
        route("/image-models", "GET", lambda r, d: harness.image_models()),
        route("/models", "GET", lambda r, d: api.models(r.query_params.get("fresh") == "1", r.query_params.get("agent"))),
        route("/route", "POST", route_preview),
        route("/sessions", "GET", lambda r, d: api.sessions(r.query_params.get("q", ""), r.query_params.get("archived") == "1")),
        route("/sessions", "POST", lambda r, d: api.new_session(d), 201),
        route("/sessions/{id}", "GET", lambda r, d: api.session(p(r))),
        route("/sessions/{id}", "PATCH", lambda r, d: api.change_session(p(r), d)),
        route("/sessions/{id}", "DELETE", lambda r, d: api.delete_session(p(r))),
        route("/sessions/{id}/messages", "POST", lambda r, d: api.send(p(r), d, r.headers.get("idempotency-key")), 202),
        route("/sessions/{id}/attach", "POST", lambda r, d: api.attach(p(r), d)),
        route("/sessions/{id}/detach", "POST", lambda r, d: api.detach(p(r), d)),
        route("/sessions/{id}/worktree", "POST", lambda r, d: harness.worktree(p(r), _pick(d, branch=str).get("branch") or None), 201),
        route("/clients", "GET", lambda r, d: {"clients": harness.clients.all()}),
        route("/queue", "GET", lambda r, d: api.queue()),
        route("/layouts", "GET", lambda r, d: {"layouts": s.layouts()}),
        route("/layouts", "POST", lambda r, d: api.save_layout(None, d), 201),
        route("/layouts/{id}", "GET", lambda r, d: api.layout(p(r))),
        route("/layouts/{id}", "PUT", lambda r, d: api.save_layout(api.layout(p(r))["id"], d)),
        route("/layouts/{id}", "DELETE", lambda r, d: None if s.write("DELETE FROM layouts WHERE id=?", api.layout(p(r))["id"]) else None),
        route("/tasks/{id}", "GET", lambda r, d: api.task(p(r))),
        route("/tasks/{id}/cancel", "POST", lambda r, d: harness.cancel(p(r))),
        Route(BASE + "/tasks/{id}/events", events, methods=["GET"]),
        route("/tasks", "GET", lambda r, d: {"tasks": [{**t, "queue": harness.scheduler.reason(t["id"])} for t in harness.working()]}),
        route("/tasks/{id}/changes", "GET", lambda r, d: api.changes(p(r))),
        route("/tasks/{id}/undo", "POST", lambda r, d: api.undo(p(r), d)),
        route("/approvals", "GET", lambda r, d: {"approvals": harness.approvals()}),
        route("/approvals/{id}", "POST", approve),
        route("/memory", "GET", lambda r, d: {"memory": harness.memory.all(), "size": s.size()}),
        route("/agents", "GET", lambda r, d: {"agents": [asdict(a) for a in harness.config.agents]}),
        route("/agents/live", "GET", lambda r, d: local_rows(harness)),
        route("/agents/live/{id}", "GET", lambda r, d: local_one(harness, p(r))),
        route("/memory", "POST", lambda r, d: harness.memory.save(d.get("scope", "user"), d.get("scope_id") or "", d.get("key", ""), d.get("content", "")), 201),
        route("/memory/import", "POST", lambda r, d: harness.memory.load(_pick(d, memory=list).get("memory") or [])),
        route("/memory/{id}", "PATCH", lambda r, d: memory_row(harness.memory.edit(p(r), str(d.get("key") or ""), str(d.get("content") or "")))),
        route("/memory/{id}", "DELETE", forget),
        route("/workspaces", "GET", lambda r, d: {"workspaces": api.workspaces()}),
        route("/workspaces", "POST", lambda r, d: harness.open_workspace(**{"path": "", **_pick(d, path=str, name=str, mode=str)}), 201),
        route("/workspaces/{id}", "PATCH", lambda r, d: api.change_workspace(p(r), d)),
        route("/workspaces/{id}", "DELETE", delete_workspace),
        route("/workspaces/{id}/files", "GET", lambda r, d: api.files(p(r), r.query_params.get("path", ""), r.query_params.get("q", ""))),
        route("/workspaces/{id}/file", "GET", read_file),
        route("/workspaces/{id}/file", "PUT", lambda r, d: api.write_file(p(r), d, restricted(r))),
        route("/workspaces/{id}/git", "GET", lambda r, d: workbench.git(harness.context(p(r)))),
        route("/workspaces/{id}/git/diff", "GET", read_diff),
        route("/workspaces/{id}/git/commit", "POST", lambda r, d: api.commit(p(r), d), 201),
        route("/skills", "GET", lambda r, d: api.skills()),
        route("/skills", "POST", lambda r, d: {"installed": harness.library.install_from(str(d.get("source") or ""), harness.config.skill_sources)}, 201),
        route("/skills/update", "POST", lambda r, d: {"updated": harness.library.update(d.get("name") or None, harness.config.skill_sources)}),
        route("/skills/{id}", "GET", lambda r, d: api.skill(p(r))),
        route("/profiles", "GET", lambda r, d: api.profiles()),
        route("/profiles", "POST", lambda r, d: {"installed": api.install_profiles(str(d.get("source") or ""))}, 201),
        route("/profiles/update", "POST", lambda r, d: {"updated": harness.profiles.update()}),
        route("/profiles/remove", "POST", lambda r, d: harness.profiles.remove(str(d.get("source") or ""))),
        route("/skills/{id}", "PATCH", toggle_skill),
        route("/skills/{id}", "DELETE", lambda r, d: harness.library.remove(p(r))),
        route("/tools", "GET", lambda r, d: api.tools()),
        route("/mcp", "GET", lambda r, d: api.mcp_status()),
        route("/settings", "GET", lambda r, d: api.settings()),
        route("/settings", "PATCH", lambda r, d: api.change_settings(device_settings(d) if r.scope.get("xnloom.device") else d)),
        route("/settings/providers/found", "GET", lambda r, d: api.found_providers()),
        route("/search", "POST", lambda r, d: api.search(d)),
        route("/settings/providers/{name}/test", "POST", lambda r, d: api.test_provider(p(r, "name"))),
        route("/settings/providers/{name}/sign-in", "POST", lambda r, d: api.start_sign_in(p(r, "name"), d)),
        route("/settings/providers/{name}/sign-in", "GET", lambda r, d: api.sign_in_state(p(r, "name"))),
        route("/settings/profiles/{name}/login", "POST", lambda r, d: api.sign_in(p(r, "name"), d)),
        Route("/connect/{profile}" + BASE + "/{path:path}", connect, methods=["GET", "POST", "PATCH", "PUT", "DELETE"]),
    ]
    if api.terminals:
        routes += [route("/folders", "GET", lambda r, d: api.folders(r.query_params.get("path") or None)),
                   route("/terminals", "GET", lambda r, d: {"terminals": api.terminals.rows()}),
                   route("/workspaces/{id}/terminals", "POST", lambda r, d: api.open_terminal(p(r), d), 201),
                   Route(BASE + "/terminals/{id}/output", terminal_output, methods=["GET"]),
                   route("/terminals/{id}", "POST", lambda r, d: api.use_terminal(p(r), d)),
                   route("/terminals/{id}", "DELETE", lambda r, d: api.close_terminal(p(r)))]
    for kind in configuration._LISTS:
        routes += [route(f"/settings/{kind}/{{name}}", "PUT", partial(lambda k, r, d: api.put_row(k, p(r, "name"), d), kind)),
                   route(f"/settings/{kind}/{{name}}", "DELETE", partial(lambda k, r, d: api.delete_row(k, p(r, "name")), kind))]
    if ui:
        async def page(request):
            file = (ui / request.path_params["path"]).resolve()
            inside = ui.resolve() in file.parents and file.is_file()
            if not inside and request.path_params["path"].startswith("assets/"):
                return Response("not found", 404, media_type="text/plain")     # an old page's script: not the page again
            return FileResponse(file if inside else ui / "index.html", media_type="application/manifest+json" if inside and file.suffix == ".webmanifest" else None, headers={
                "Content-Security-Policy": CSP, "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                "Cache-Control": "public, max-age=31536000, immutable" if inside and "/assets/" in str(file) else "no-cache"})
        routes.append(Route("/{path:path}", page, methods=["GET"]))

    @asynccontextmanager
    async def life(_app):
        yield
        if api.terminals:
            await run_in_threadpool(api.terminals.close_all)
        await api.remote.aclose()
        for _, client in api.near.values():
            await client.aclose()
        await run_in_threadpool(api.tunnels.close_all)
        api.connections.http.close()
        await run_in_threadpool(harness.close)

    async def broken(request, exc):
        return _problem("internal", f"Internal error: {type(exc).__name__}", 500)

    return Starlette(routes=routes, lifespan=life, exception_handlers={Exception: broken}, middleware=[
        Middleware(CORSMiddleware, allow_origins=APP_ORIGINS, allow_methods=["*"], allow_headers=["authorization", "content-type", "last-event-id", "idempotency-key"]),
        Middleware(_Guard, token=token, network=api.network, devices=api.devices)])
