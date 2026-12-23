"""Your other devices (a phone): signing them in, and telling their requests from those of this computer.

A request is from **this computer** when it comes from a loopback address, without any header a proxy adds, not for the
public address, and not on the listener for Tailscale. Everything else is from **another device**: it never gets the token of
this computer's server, only a device's own access token.

`tailscale serve` passes requests on from 127.0.0.1, like a program of this computer. So it gets a listener of its own
(`Network.tailscale_listener`, which only it is told about), and every request on that listener is another device's, whatever
its headers say. Its headers (X-Forwarded-For, Tailscale-User-Login and the like) are used for what is shown and for counting
wrong attempts, never to trust a request.

A device is paired once, with a code made on this computer: short, for ten minutes, for one use. Pairing gives it a long
secret, kept on the device and stored here only as a hash. The device trades the secret for an access token that lasts a
quarter of an hour and is held in memory only, so a restart of the server costs it nothing but one more trade. Removing the
device ends its secret, its access tokens and its open streams at once.
"""
from __future__ import annotations

import hashlib
import ipaddress
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from xnloom.server.runtime import Refused
from xnloom.sessions.store import new_id

PAIRING_SECONDS = 600
TOKEN_SECONDS = 900
MOST_PAIRINGS = 5               # codes waiting at once
MOST_DEVICES = 50
FAILURE_WINDOW = 600            # failed attempts are counted over ten minutes:
FAILURES_PER_ADDRESS = 5        # from one address,
FAILURES_IN_ALL = 20            # and from all of them, after which every waiting code is cancelled
SEEN_EVERY = 60                 # last_used_at is written at most this often per device
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O or 1/I: read from one screen and typed on another
CODE_LENGTH = 8                 # 40 bits
SECRET_PREFIX = "xnd_"
# Headers that only a proxy sets. A request with one of them came through a proxy, so it is from another device.
# Tailscale's: tailscaled removes these from what a device sends and sets them itself (Funnel: Tailscale-Funnel-Request).
TAILSCALE = (b"tailscale-user-login", b"tailscale-user-name", b"tailscale-user-profile-pic", b"tailscale-headers-info",
             b"tailscale-app-capabilities", b"tailscale-funnel-request")
FORWARDED = (b"forwarded", b"x-forwarded-for", b"x-forwarded-host", b"x-forwarded-proto", b"x-real-ip", *TAILSCALE)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _loopback(address: str | None) -> bool:
    try:
        found = ipaddress.ip_address((address or "").split("%")[0])
    except ValueError:
        return False
    return found.is_loopback or bool(getattr(found, "ipv4_mapped", None) and found.ipv4_mapped.is_loopback)


def normal_code(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def _origin(url: str | None) -> tuple[str | None, str | None]:
    """(origin, host name) of an address."""
    if not url:
        return None, None
    address = urlsplit(url)
    return f"{address.scheme}://{address.netloc}".lower(), (address.hostname or "").lower() or None


def _host(value: bytes) -> str:
    return value.decode("latin-1").split(",")[0].strip().rsplit(":", 1)[0].strip("[]").lower()


@dataclass
class Network:
    """How other devices reach this server: through your proxy (the address they open, and the proxies in front of it), and
    through Tailscale (its https address in your tailnet, and xnloom's listener that `tailscale serve` passes requests to)."""
    public_url: str | None = None
    trusted_proxies: list = field(default_factory=lambda: ["127.0.0.1/32", "::1/128"])
    tailscale_url: str | None = None
    tailscale_listener: tuple | None = None     # (address, port) of the listener for Tailscale, once the server listens there
    opener: object = None                       # the running server's way to listen on one more socket (local.serve)
    earlier: set = field(default_factory=set)   # listeners for Tailscale before this one: still Tailscale's while they are open

    def __post_init__(self):
        self._proxies = [ipaddress.ip_network(p, strict=False) for p in self.trusted_proxies]
        self.origin, self.host = _origin(self.public_url)
        self._lock = threading.Lock()
        self._open: set = set()                 # (loop, event) of every request through Tailscale that is still open
        self.set_tailscale(self.tailscale_url)

    def set_tailscale(self, url: str | None) -> None:
        """Turn Tailscale on (its address) or off (None) for a running server. Off, its listener refuses everything, and every
        request through it that is still open (an event stream) ends at once."""
        with self._lock:
            self.tailscale_url = url
            self.tailscale_origin, self.tailscale_host = _origin(url)
            ending = [] if url else list(self._open)
        for loop, event in ending:
            loop.call_soon_threadsafe(event.set)

    def watch_tailscale(self, loop, event):
        """event is set when Tailscale is turned off; call what is returned when the request has ended. None: it is off."""
        with self._lock:
            if not self.tailscale_url:
                return None
            self._open.add((loop, event))

        def leave():
            with self._lock:
                self._open.discard((loop, event))
        return leave

    @classmethod
    def from_config(cls, settings: dict | None) -> Network:
        settings = settings or {}
        url = settings.get("public_url")
        if url and not url.endswith("/"):
            url += "/"
        return cls(url, settings.get("trusted_proxies") or ["127.0.0.1/32", "::1/128"],
                   settings.get("tailscale_url") if settings.get("tailscale") else None)

    @property
    def proxy(self) -> bool:
        """Other devices come through your own TLS proxy."""
        return bool(self.public_url)

    @property
    def tailscale(self) -> bool:
        return bool(self.tailscale_url)

    @property
    def enabled(self) -> bool:
        """Other devices may use this harness, one way or the other."""
        return self.proxy or self.tailscale

    def addresses(self) -> list[dict]:
        """The addresses other devices open, the easy way first."""
        return [{"via": via, "url": url} for via, url in (("tailscale", self.tailscale_url), ("proxy", self.public_url)) if url]

    def trusted(self, address: str | None) -> bool:
        try:
            found = ipaddress.ip_address((address or "").split("%")[0])
        except ValueError:
            return False
        return any(found in net for net in self._proxies)

    def listen_for_tailscale(self, address: tuple) -> None:
        """Called before the socket at address takes any request: from then on, every request on it is another device's."""
        address = tuple(address)[:2]
        if self.tailscale_listener is not None and tuple(self.tailscale_listener)[:2] != address:
            self.earlier.add(tuple(self.tailscale_listener)[:2])
        self.tailscale_listener = address

    def through_tailscale(self, scope) -> bool:
        """Whether the request came in on a listener for Tailscale: by the socket it came in on, not by anything it says."""
        server = scope.get("server")
        if server is None:
            return False
        server = tuple(server)[:2]
        return (self.tailscale_listener is not None and server == tuple(self.tailscale_listener)[:2]) or server in self.earlier

    def look(self, scope) -> tuple[bool, str]:
        """(from this computer, the address of the device). X-Forwarded-For is believed from a trusted proxy only, and from
        Tailscale only to show it and to count wrong attempts."""
        peer = (scope.get("client") or ("", 0))[0] or ""
        headers = dict(scope.get("headers") or [])
        if self.through_tailscale(scope):
            chain = [a.strip() for a in headers.get(b"x-forwarded-for", b"").decode("latin-1").split(",") if a.strip()]
            try:
                return False, str(ipaddress.ip_address(chain[-1]))
            except (IndexError, ValueError):
                return False, "tailscale"
        proxied = any(name in headers for name in FORWARDED)
        host = _host(headers.get(b"host", b""))
        public = {h for h in (self.host, self.tailscale_host) if h and h not in ("127.0.0.1", "::1", "localhost")}
        here = _loopback(peer) and not proxied and host not in public
        address = peer
        if proxied and self.trusted(peer):
            chain = [a.strip() for a in headers.get(b"x-forwarded-for", b"").decode("latin-1").split(",") if a.strip()]
            address = chain[-1] if chain else peer
        return here, address

    def refuses(self, scope, peer: str) -> str | None:
        """Why a request from another device is not taken, or None."""
        headers = dict(scope.get("headers") or [])
        if b"tailscale-funnel-request" in headers:
            return "this harness is never served on the public internet (Tailscale Funnel); use it inside your tailnet"
        origin = headers.get(b"origin", b"").decode("latin-1").lower()
        forwarded_host = _host(headers.get(b"x-forwarded-host", b""))
        if self.through_tailscale(scope):
            if not self.tailscale:
                return "Tailscale is off for this harness; turn it on on the computer, in Settings > Devices"
            if not _loopback(peer):
                return "requests through Tailscale come from this computer's tailscaled only"
            # tailscaled's proxy always sets these two (ipnlocal/serve.go, addProxyForwardedHeaders); without them it is not it.
            if not forwarded_host or headers.get(b"x-forwarded-proto", b"").decode("latin-1").strip().lower() != "https":
                return "requests through Tailscale come through tailscale serve only"
            if origin and origin != self.tailscale_origin:
                return "this page may not use the harness"
            if forwarded_host and forwarded_host != self.tailscale_host:
                return "this address is not the harness's address in your tailnet"
            return None
        if not self.proxy:
            return "this harness takes requests from this computer only; see “On your phone” in the guide"
        if not self.trusted(peer):
            return "requests from other devices must come through your proxy"
        if origin and origin != self.origin:
            return "this page may not use the harness"
        if forwarded_host and forwarded_host != self.host:
            return "this address is not the harness's public address"
        return None


class Devices:
    """Paired devices (in the database), pairing codes and access tokens (in memory), and who is watching for a removal."""

    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock
        self._lock = threading.Lock()
        self._codes: dict[str, tuple[str, float]] = {}          # hash of a code: the device's name, when it ends
        self._tokens: dict[str, tuple[str, float]] = {}         # hash of an access token: device id, when it ends
        self._failures: dict[str, deque] = {"pair": deque(), "token": deque()}     # (when, address)
        self._seen: dict[str, float] = {}
        self._watchers: dict[str, set] = {}                     # device id: {(loop, event)}

    # -- pairing, on this computer
    def start(self, name: str) -> dict:
        name = (name or "").strip()[:60] or "Phone"
        now = self.clock()
        with self._lock:
            self._codes = {k: v for k, v in self._codes.items() if v[1] > now}
            if len(self._codes) >= MOST_PAIRINGS:
                raise Refused("too_many", "several codes wait already; use one, or wait ten minutes", 409)
            if self.count() >= MOST_DEVICES:
                raise Refused("too_many", f"at most {MOST_DEVICES} devices; remove one first", 409)
            code = "".join(secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH))
            self._codes[_hash(code)] = (name, now + PAIRING_SECONDS)
        return {"code": f"{code[:4]}-{code[4:]}", "name": name, "expires_at": now + PAIRING_SECONDS}

    # -- on the device, without a token
    def pair(self, code: str, name: str | None, address: str) -> dict:
        """A device that gives a waiting code becomes a paired device; the code is used up. Answers with its secret."""
        now = self.clock()
        with self._lock:
            self._limit("pair", address, now)
            waiting = self._codes.pop(_hash(normal_code(code or "")), None)
            if waiting is None or waiting[1] <= now:
                self._fail("pair", address, now)
                raise Refused("bad_code", "this code is not valid; make a new one on the computer", 401)
            secret = SECRET_PREFIX + secrets.token_urlsafe(32)
            row = {"id": new_id(), "name": ((name or "").strip() or waiting[0])[:60], "secret_hash": _hash(secret), "created_at": now,
                   "last_used_at": now, "last_address": address[:64]}
            self.store.insert("devices", **row)
        return {"device": _shown(row), "secret": secret}

    def token(self, secret: str, address: str) -> dict:
        now = self.clock()
        with self._lock:
            self._limit("token", address, now)
            row = self.store.one("SELECT * FROM devices WHERE secret_hash=?", _hash(secret or "")) if (secret or "").startswith(SECRET_PREFIX) else None
            if row is None:
                self._fail("token", address, now)
                raise Refused("signed_out", "this device is not signed in; pair it again", 401)
            self._tokens = {k: v for k, v in self._tokens.items() if v[1] > now}
            token = secrets.token_urlsafe(32)
            self._tokens[_hash(token)] = (row["id"], now + TOKEN_SECONDS)
            self._saw(row["id"], address, now, force=True)
        return {"token": token, "expires_in": TOKEN_SECONDS, "device": _shown(row)}

    def check(self, token: bytes, address: str, locked: bool = False) -> dict | None:
        """The device an access token belongs to, or None. locked: the caller holds the lock."""
        now = self.clock()
        try:
            key = _hash(token.decode("ascii"))
        except UnicodeDecodeError:
            return None
        if not locked:
            with self._lock:
                return self.check(token, address, locked=True)
        found = self._tokens.get(key)
        if found is None or found[1] <= now:
            return None
        self._saw(found[0], address, now)
        return {"id": found[0]}

    # -- on this computer
    def all(self) -> list[dict]:
        return [_shown(r) for r in self.store.rows("SELECT * FROM devices ORDER BY created_at")]

    def get(self, device_id: str) -> dict:
        row = self.store.one("SELECT * FROM devices WHERE id=?", device_id)
        if row is None:
            raise Refused("not_found", "no such device", 404)
        return _shown(row)

    def count(self) -> int:
        return self.store.one("SELECT count(*) AS n FROM devices")["n"]

    def rename(self, device_id: str, name: str) -> dict:
        name = (name or "").strip()[:60]
        if not name:
            raise Refused("bad_field", "give the device a name")
        self.get(device_id)
        self.store.update("devices", device_id, name=name)
        return self.get(device_id)

    def revoke(self, device_id: str) -> None:
        """At once: its secret, its access tokens and every request of it that is still open (event streams)."""
        with self._lock:
            if not self.store.write("DELETE FROM devices WHERE id=?", device_id):
                raise Refused("not_found", "no such device", 404)
            self._tokens = {k: v for k, v in self._tokens.items() if v[0] != device_id}
            self._seen.pop(device_id, None)
            watching = list(self._watchers.get(device_id, ()))
        for loop, event in watching:
            loop.call_soon_threadsafe(event.set)

    def enter(self, token: bytes, address: str, loop, event):
        """check() and watch() at once, so no removal can come between them: (device id, leave) or None."""
        with self._lock:
            found = self.check(token, address, locked=True)
            return None if found is None else (found["id"], self._watch(found["id"], loop, event))

    def watch(self, device_id: str, loop, event):
        """event is set when the device is removed; call what is returned when the request has ended."""
        with self._lock:
            return self._watch(device_id, loop, event)

    def _watch(self, device_id: str, loop, event):
        self._watchers.setdefault(device_id, set()).add((loop, event))

        def leave():
            with self._lock:
                rows = self._watchers.get(device_id)
                if rows is not None:
                    rows.discard((loop, event))
                    if not rows:
                        del self._watchers[device_id]
        return leave

    # -- limits
    def _limit(self, kind: str, address: str, now: float) -> None:
        rows = self._failures[kind]
        while rows and rows[0][0] <= now - FAILURE_WINDOW:
            rows.popleft()
        # Codes are short, so wrong ones are also counted in all; secrets are long, so only per address (no one locks others out).
        if (kind == "pair" and len(rows) >= FAILURES_IN_ALL) or sum(1 for _, a in rows if a == address) >= FAILURES_PER_ADDRESS:
            raise Refused("too_many_attempts", "too many wrong attempts; try again in ten minutes", 429)

    def _fail(self, kind: str, address: str, now: float) -> None:
        rows = self._failures[kind]
        rows.append((now, address))
        if kind == "pair" and len(rows) >= FAILURES_IN_ALL:
            self._codes.clear()         # someone is guessing: no code waits any longer

    def _saw(self, device_id: str, address: str, now: float, force: bool = False) -> None:
        if force or now - self._seen.get(device_id, 0) >= SEEN_EVERY:
            self._seen[device_id] = now
            self.store.update("devices", device_id, last_used_at=now, last_address=address[:64])


def _shown(row: dict) -> dict:
    return {k: row[k] for k in ("id", "name", "created_at", "last_used_at", "last_address")}
