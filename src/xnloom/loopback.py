"""HTTP to the xnloom server on this computer, with the standard library only.

The command line talks to its own server over loopback for nearly every command. An HTTP client library took about a tenth
of a second to import, more than the request itself; this is all the command line needs: a request with a JSON body, and a
stream of lines.
"""
from __future__ import annotations

import http.client
import json as jsonlib
from urllib.parse import urlencode, urlsplit

# What a request to the server can fail with before it has an answer: the connection, the network, a timeout.
TRANSPORT_ERRORS = (OSError, http.client.HTTPException)


class Answer:
    def __init__(self, status: int, content: bytes):
        self.status_code, self.content = status, content

    @property
    def is_error(self) -> bool:
        return self.status_code >= 400

    def json(self):
        return jsonlib.loads(self.content)


class Loopback:
    """base_url: http://host:port of the server. Never goes through a proxy from the environment."""

    def __init__(self, base_url: str, headers: dict | None = None, timeout: float = 120):
        parts = urlsplit(base_url)
        if parts.scheme != "http" or not parts.hostname:
            raise ValueError(f"not an address of this computer's server: {base_url}")
        self.base_url, self.headers, self.timeout = base_url.rstrip("/"), dict(headers or {}), timeout
        self._host, self._port = parts.hostname, parts.port or 80

    def _open(self, method: str, path: str, data=None, params: dict | None = None, timeout: float | None = None):
        connection = http.client.HTTPConnection(self._host, self._port, timeout=timeout or self.timeout)
        headers = dict(self.headers)
        body = None
        if data is not None:
            body = jsonlib.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        query = f"?{urlencode({k: v for k, v in params.items() if v is not None})}" if params else ""
        try:
            connection.request(method, path + query, body=body, headers=headers)
            return connection, connection.getresponse()
        except BaseException:
            connection.close()
            raise

    def request(self, method: str, path: str, json=None, params: dict | None = None, timeout: float | None = None) -> Answer:
        connection, response = self._open(method, path, json, params, timeout)
        try:
            return Answer(response.status, response.read())
        finally:
            connection.close()

    def lines(self, path: str, params: dict | None = None, timeout: float | None = None):
        """(answer, iterator of the body's lines). On an error status the answer has the whole body and there are no lines."""
        connection, response = self._open("GET", path, params=params, timeout=timeout)
        if response.status >= 400:
            try:
                return Answer(response.status, response.read()), iter(())
            finally:
                connection.close()

        def read():
            try:
                for raw in response:
                    yield raw.decode("utf-8", "replace").rstrip("\r\n")
            finally:
                connection.close()
        return Answer(response.status, b""), read()
