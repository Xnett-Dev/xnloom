"""The command line's side of the Harness Protocol: the local server, or a remote harness through it."""
from __future__ import annotations

import json
import time
from urllib.parse import quote

from xnloom import config
from xnloom.server import local
from xnloom.server import BASE


class HarnessError(RuntimeError):
    pass


class Client:
    def __init__(self, profile: str | None = None):
        server, settings = local.ensure(), config.load()
        self.loomi = settings.loomi
        name = profile or settings.profile
        row = next((p for p in settings.profiles if p.name == name), None)
        if row is None:
            raise HarnessError(f"no connection named {name!r}; known: {', '.join(p.name for p in settings.profiles)}")
        self.profile, self.remote = name, row.url != "local"
        from xnloom.loopback import Loopback
        self.http = Loopback(server["url"], {"Authorization": f"Bearer {server['token']}"}, timeout=120)
        self.prefix = (f"/connect/{quote(name)}" if self.remote else "") + BASE

    def call(self, method: str, path: str, data=None, *, local_only: bool = False, **params):
        """local_only: settings of this computer, also when a remote harness is chosen."""
        answer = self.http.request(method, (BASE if local_only else self.prefix) + path, json=data, params=params or None)
        return _read(answer)

    def events(self, task: str):
        """Every event of a task until it ends. A dropped connection is picked up where it stopped."""
        from xnloom.loopback import TRANSPORT_ERRORS
        seq, misses = 0, 0
        while True:
            try:
                # The server says ": still here" while it waits, so 40 s without a line means the connection is gone.
                answer, lines = self.http.lines(f"{self.prefix}/tasks/{task}/events", params={"after": seq}, timeout=40)
                if answer.is_error:
                    _read(answer)
                for line in lines:
                    if line.startswith("data: "):
                        event = json.loads(line[6:])
                        if event["seq"] <= seq:
                            continue
                        seq, misses = event["seq"], 0
                        yield event
                        if event["type"] == "finished":
                            return
                misses += 1
                if misses > 5:
                    row = self.call("GET", f"/tasks/{task}")
                    if row.get("status") in ("completed", "partial", "cancelled", "failed", "interrupted"):
                        yield {"type": "finished", "seq": seq + 1, "data": row}
                        return
                    raise HarnessError("the task stream ended without a final result")
                time.sleep(min(0.1 * 2 ** misses, 2))
            except TRANSPORT_ERRORS as exc:
                misses += 1
                if misses > 10:
                    raise HarnessError("the connection to the harness was lost; the task goes on there") from exc


def _read(answer):
    data = None
    if answer.content:
        try:
            data = answer.json()
        except ValueError:
            data = {"error": {"message": f"unexpected answer ({answer.status_code}); is this a harness?"}}
    if answer.is_error or isinstance(data, dict) and isinstance(data.get("error"), dict):
        raise HarnessError(((data or {}).get("error") or {}).get("message") or f"the harness answered {answer.status_code}")
    return data
