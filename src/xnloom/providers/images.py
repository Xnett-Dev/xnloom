"""Pictures from any server with the OpenAI images API: POST /v1/images/generations, and /v1/images/edits with a mask.

A picture can take minutes on your own hardware, and a server may make one picture at a time; so nothing here is tried
again by itself, and a refusal says why and when to try again. The answer may hold the picture itself (b64_json) or an
address to fetch it from (url); either way the bytes come back here and never go to a chat model.
"""
from __future__ import annotations

import base64
import email.utils
import ipaddress
import json
import re
import socket
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit, urlunsplit

import httpx

from xnloom import __version__, brand

MAX_PICTURE = 50_000_000         # one picture as the server gives it
MAX_COUNT = 4
MAX_ANSWER = MAX_COUNT * MAX_PICTURE * 4 // 3 + 1_000_000     # an answer with every picture in base64, read before it is parsed
MAX_ERROR = 64_000               # what is read of a refusal
SIZE = re.compile(r"^(\d{2,4})x(\d{2,4})$")
# Families of models that make pictures, by the names servers list them with. A model whose name says nothing is chosen by hand.
FAMILIES = re.compile(r"dall-e|gpt-image|stable-diffusion|sdxl|sd3|flux|qwen-image|imagen|kandinsky|hidream|playground-v|z-image", re.I)


class ImageError(Exception):
    """A picture that was not made. kind: not_configured, not_allowed, busy, timeout, refused, cancelled or failed."""

    def __init__(self, message: str, kind: str = "failed", retry_after: int | None = None):
        super().__init__(message)
        self.kind, self.retry_after = kind, retry_after


def picture_type(data: bytes) -> str | None:
    """The kind of picture by its first bytes: png, jpg, webp or gif; None for anything else."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return None


def _decoded(text: str, label: str) -> bytes:
    """base64 text as bytes, refused before it is decoded when it would be larger than a picture may be."""
    if len(text) > MAX_PICTURE * 4 // 3 + 8:
        raise ImageError(f"a picture from {label} is larger than {MAX_PICTURE // 1_000_000} MB", "failed")
    try:
        return base64.b64decode(text, validate=False)
    except (ValueError, TypeError) as exc:
        raise ImageError(f"{label} gave a picture that is not valid base64", "failed") from exc


def _private(address) -> bool:
    return (address.is_private or address.is_loopback or address.is_link_local or address.is_reserved or address.is_multicast
            or address.is_unspecified or bool(getattr(address, "ipv4_mapped", None) and _private(address.ipv4_mapped)))


def makes_pictures(model_id: str) -> bool:
    """Whether a model's name says that it makes pictures."""
    return bool(FAMILIES.search(model_id or ""))


def root(base_url: str) -> str:
    """The address the OpenAI paths go under: with /v1 added where the server's address does not end in it."""
    address = base_url.rstrip("/")
    return address if address.endswith(("/v1", "/openai")) else address + "/v1"


def _retry_after(response: httpx.Response) -> int | None:
    value = (response.headers.get("retry-after") or "").strip()
    if value.isdigit():
        return int(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0, round(when.timestamp() - time.time())) if when else None


def _reason(response: httpx.Response) -> str:
    try:
        body = response.json()
        error = body.get("error") if isinstance(body, dict) else None
        text = (error.get("message") if isinstance(error, dict) else error if isinstance(error, str) else None) or \
            (body.get("detail") if isinstance(body, dict) else None) or ""
    except ValueError:
        text = response.text
        if title := re.search(r"<title>(.*?)</title>", text, re.I | re.S):      # a proxy's error page: its title says it
            text = f"{title.group(1).strip()} (from a proxy in front of the server)"
    text = " ".join(str(text or "").split())[:300]
    return f": {text}" if text else ""


def refusal(response: httpx.Response, label: str) -> ImageError:
    """What a refusal of the image server means for the person, in words."""
    code, why = response.status_code, _reason(response)
    if code in (401, 403):
        return ImageError(f"{label} did not allow this ({code}){why}. The key needs permission to make pictures.", "not_allowed")
    if code in (429, 503):
        wait = _retry_after(response)
        later = f" Try again in {wait} s." if wait is not None else " Try again later."
        return ImageError(f"{label} is busy ({code}){why}.{later}", "busy", wait)
    if code in (408, 504):
        return ImageError(f"{label} took too long ({code}){why}.", "timeout")
    if code == 404:
        return ImageError(f"{label} has no images API at this address (404){why}.", "failed")
    if code in (400, 413, 415, 422):
        return ImageError(f"{label} refused the request ({code}){why}.", "refused")
    return ImageError(f"{label} answered {code}{why}.", "failed")


class ImageClient:
    """One model of one server. seconds: the most one picture request may take, queueing included. local: the server is on
    your own computer or network, so a link it gives may lead there too; local_only: only such addresses may be reached."""

    def __init__(self, base_url: str, model: str, api_key: str | None = None, seconds: float = 900, label: str = "The image server",
                 local: bool = False, local_only: bool = False):
        self.url, self.model, self.seconds, self.label = root(base_url), model, seconds, label
        self.local, self.local_only = local, local_only
        self._headers = {"User-Agent": f"{brand.NAME}/{__version__}", **({"Authorization": f"Bearer {api_key}"} if api_key else {})}

    def generate(self, prompt: str, size: str | None = None, n: int = 1, cancelled: Callable = lambda: False) -> list[bytes]:
        body = {"model": self.model, "prompt": prompt, "n": n, **({"size": size} if size else {})}
        return self._ask(lambda http: http.build_request("POST", f"{self.url}/images/generations", json=body), cancelled)

    def edit(self, image: bytes, prompt: str, *, media_type: str = "image/png", mask: bytes | None = None, size: str | None = None,
             n: int = 1, cancelled: Callable = lambda: False) -> list[bytes]:
        kind = media_type.split("/")[-1].replace("jpeg", "jpg")
        files = [("image", (f"image.{kind}", image, media_type)), *([("mask", ("mask.png", mask, "image/png"))] if mask else [])]
        fields = {"model": self.model, "prompt": prompt, "n": str(n), **({"size": size} if size else {})}
        return self._ask(lambda http: http.build_request("POST", f"{self.url}/images/edits", data=fields, files=files), cancelled)

    def _ask(self, build: Callable, cancelled: Callable) -> list[bytes]:
        """The request runs in a thread of its own, so that it can be left when the person stops the task. The answer is read
        as it comes, and no more of it than every picture it may hold."""
        http = httpx.Client(timeout=httpx.Timeout(self.seconds, connect=15.0), headers=self._headers, trust_env=True)
        box: dict = {}

        def work():
            try:
                response = http.send(build(http), stream=True)
                try:
                    data = _read(response, MAX_ERROR if response.is_error else MAX_ANSWER, self.label)
                finally:
                    response.close()
                if response.is_error:
                    box["refusal"] = httpx.Response(response.status_code, headers=response.headers, content=data)
                    return
                box["pictures"] = self._pictures(http, json.loads(data))
            except Exception as exc:  # noqa: BLE001 - handed to the caller below
                box["error"] = exc

        thread = threading.Thread(target=work, daemon=True, name="image")
        thread.start()
        try:
            while thread.is_alive():
                thread.join(0.25)
                if cancelled():
                    raise ImageError("stopped; the server may still finish the picture, which is then not saved", "cancelled")
        finally:
            http.close()        # also the open connection of a request that is left: the thread ends with it
        if "pictures" in box:
            return box["pictures"]
        if "refusal" in box:
            raise refusal(box["refusal"], self.label)
        error = box.get("error")
        if isinstance(error, httpx.TimeoutException):
            raise ImageError(f"{self.label} gave no picture within {self.seconds:g} s.", "timeout") from error
        if isinstance(error, httpx.HTTPError):
            raise ImageError(f"{self.label} does not answer: {error}", "failed") from error
        if isinstance(error, ImageError):
            raise error
        raise ImageError(f"{self.label} gave an answer xnloom does not understand", "failed") from error

    def _pictures(self, http: httpx.Client, body) -> list[bytes]:
        rows = body.get("data") if isinstance(body, dict) else None
        if not isinstance(rows, list) or not rows:
            raise ImageError(f"{self.label} answered without a picture", "failed")
        out = []
        for row in rows[:MAX_COUNT]:
            if isinstance(row, dict) and isinstance(row.get("b64_json"), str):
                data = _decoded(row["b64_json"], self.label)
            elif isinstance(row, dict) and isinstance(row.get("url"), str):
                data = self._fetch(http, row["url"])
            else:
                raise ImageError(f"{self.label} answered with neither b64_json nor url", "failed")
            if len(data) > MAX_PICTURE:
                raise ImageError(f"a picture from {self.label} is larger than {MAX_PICTURE // 1_000_000} MB", "failed")
            if picture_type(data) is None:
                raise ImageError(f"{self.label} gave something that is not a PNG, JPEG, WebP or GIF picture", "failed")
            out.append(data)
        return out

    def _fetch(self, http: httpx.Client, url: str) -> bytes:
        if url.startswith("data:"):
            return _decoded(url.split(",", 1)[-1], self.label)
        address = urlsplit(url)
        if address.scheme not in ("https", "http") or not address.hostname:
            raise ImageError(f"{self.label} gave a link xnloom does not fetch", "failed")
        if (address.scheme, address.netloc) == tuple(urlsplit(self.url)[:2]):
            # The server's own address, with its key: the place the person chose.
            with http.stream("GET", url, follow_redirects=False) as response:
                return self._body(response)
        return self._elsewhere(address)

    def _elsewhere(self, address) -> bytes:
        """A link to another place (the provider's storage), fetched without the key. Its name is looked up once and the
        address found is the one connected to, so that it cannot be changed in between; an address on this computer or a
        private network is refused unless the server itself is on one, and with only local models any other is refused."""
        host = address.hostname
        try:
            found = {ipaddress.ip_address(info[4][0].split("%")[0]) for info in socket.getaddrinfo(host, address.port or None, type=socket.SOCK_STREAM)}
        except (OSError, ValueError) as exc:
            raise ImageError(f"the picture's link leads to {host}, which cannot be found", "failed") from exc
        private = [a for a in found if _private(a)]
        if private and not self.local:
            raise ImageError(f"the picture's link leads to {host}, an address on this computer or a private network; it is not fetched", "failed")
        if self.local_only and len(private) < len(found):
            raise ImageError(f"the picture's link leads to {host}, outside your own network, and only local models are allowed here", "failed")
        chosen = sorted(found, key=lambda a: a.version)[0]
        literal = f"[{chosen}]" if chosen.version == 6 else str(chosen)
        target = urlunsplit((address.scheme, f"{literal}:{address.port}" if address.port else literal, address.path or "/", address.query, ""))
        port = f":{address.port}" if address.port else ""
        with httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0), trust_env=False, headers={"User-Agent": self._headers["User-Agent"]}) as other:
            with other.stream("GET", target, headers={"Host": f"{host}{port}"}, follow_redirects=False,
                              extensions={"sni_hostname": host} if address.scheme == "https" else {}) as response:
                return self._body(response)

    def _body(self, response: httpx.Response) -> bytes:
        if response.is_error or response.is_redirect:
            raise ImageError(f"the picture's link answered {response.status_code}", "failed")
        return _read(response, MAX_PICTURE, self.label)


def _read(response: httpx.Response, most: int, label: str) -> bytes:
    """A streamed answer's body, given up as soon as it is larger than `most`."""
    data = bytearray()
    for chunk in response.iter_bytes():
        data += chunk
        if len(data) > most:
            raise ImageError(f"{label} sent more than xnloom reads ({most // 1_000_000} MB)", "failed")
    return bytes(data)
