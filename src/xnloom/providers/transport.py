"""Bounded provider retries; retries only explicit throttling/transient server responses."""

import json
import ssl
import time
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.request import getproxies

import httpx

BEFORE_REQUEST = ContextVar("before_provider_request", default=None)


def _reserve():
    if reserve := BEFORE_REQUEST.get():
        reserve()


DEADLINE = ContextVar("agent_deadline", default=None)
BUDGETED_CALL = ContextVar("budgeted_provider_call", default=False)
# Background jobs call providers outside an agent run, where post() would cap each request at 120 s; a local model can
# need several minutes for one long answer. A job starts another call only while a full call still fits in
# BACKGROUND_TASK_SECONDS.
BACKGROUND_CALL_SECONDS = 540
BACKGROUND_TASK_SECONDS = 1100


@contextmanager
def deadline(seconds=BACKGROUND_CALL_SECONDS):
    token = DEADLINE.set(time.monotonic() + seconds)
    try:
        yield
    finally:
        DEADLINE.reset(token)


def call_fits(started: float) -> bool:
    """Whether one more background provider call fits in this task (started = time.monotonic())."""
    return time.monotonic() - started + BACKGROUND_CALL_SECONDS <= BACKGROUND_TASK_SECONDS


# A model call needs at least this long to be useful; with less time left, it is
# not started and the run ends with its evidence instead of a timeout.
MIN_CALL_SECONDS = 15


def output_timeout(max_tokens: int) -> float:
    """Read timeout for one provider call, scaled by the output it may produce."""
    return max(60.0, 30.0 + max_tokens / 30.0)


def _direct_http(url, options):
    """Avoid reading the CA bundle for every plain HTTP call to a local model.

    Keep HTTPX defaults for TLS, proxies, redirects and custom transports. The
    empty client context still requires verified certificates if TLS is attempted.
    """
    if not isinstance(url, str) or not url.startswith(("http://127.0.0.1:", "http://[::1]:", "http://localhost:")):
        return
    if options.keys() & {"verify", "proxy", "cert"} or options.get("follow_redirects") or getproxies():
        return
    target = httpx.URL(url)
    if target.host in ("127.0.0.1", "::1", "localhost") and not target.userinfo:
        options["verify"] = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def post(url, **kwargs):
    _direct_http(url, kwargs)
    for attempt in range(1 if BUDGETED_CALL.get() else 2):
        _reserve()
        deadline = DEADLINE.get()
        remaining = (deadline - time.monotonic()) if deadline is not None else 120
        if remaining <= 0 or (deadline is not None and remaining < MIN_CALL_SECONDS):
            # Imported here: the adapters in that package import this module.
            from xnloom.providers.base import ProviderCallNotStarted
            raise ProviderCallNotStarted("Agent time budget exhausted before a provider request was started")
        kwargs["timeout"] = min(float(kwargs.get("timeout", 60)), remaining)
        response = httpx.post(url, **kwargs)
        if response.status_code not in (429, 502, 503, 504) or attempt or BUDGETED_CALL.get():
            return response
        # Never retry an uncertain timeout: the provider may have processed it.
        if remaining < 3:
            return response
        time.sleep(1)
    return response


def stream(url, **kwargs):
    """Yield the response's text lines as they arrive. The read timeout is per chunk; the run's deadline is checked on
    every line. Raises httpx.HTTPStatusError with the body read, so callers can show the server's reason."""
    _reserve()
    limit = DEADLINE.get()
    if limit is not None and limit - time.monotonic() < MIN_CALL_SECONDS:
        from xnloom.providers.base import ProviderCallNotStarted
        raise ProviderCallNotStarted("Agent time budget exhausted before a provider request was started")
    read = float(kwargs.pop("timeout", 600))
    _direct_http(url, kwargs)
    with httpx.stream("POST", url, timeout=httpx.Timeout(read, connect=10.0), **kwargs) as response:
        if response.status_code >= 400:
            response.read()
            response.raise_for_status()
        for line in response.iter_lines():
            if limit is not None and time.monotonic() > limit:
                raise httpx.ReadTimeout("the run's time budget ended during the answer")
            yield line


SSE_DONE = object()


def sse(lines, *, include_done=False):
    """Decode SSE. The adapter checks its own final event, including [DONE] where supported."""
    started = False
    try:
        for line in lines:
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                if include_done:
                    yield SSE_DONE
                return
            if payload:
                chunk = json.loads(payload)
                started = True
                yield chunk
    except (httpx.TransportError, json.JSONDecodeError):
        # A broken connection or a truncated last frame after a valid event is the same as early EOF.
        # Preserve the ordinary provider error path for failures before any event.
        if not started:
            raise
