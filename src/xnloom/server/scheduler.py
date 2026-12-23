"""Which task may call its model now: a limit for the whole harness, one per model, requests a minute per provider, and an
optional check of the machine's memory. A task that has to wait says why ("model X is busy with session Y").

A request typed by a person (interactive) goes before work that runs in the background; within each, the earlier first. A
task that could run is never held back by an earlier one that waits for another model.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

RESUMING, INTERACTIVE, BACKGROUND = -1, 0, 1     # RESUMING: a task that let its model go while it waited for a person
RUNNING = 4         # tasks that call models at the same time, unless the settings say otherwise
LOCAL_MODEL = 1     # tasks per model on your own hardware: a second one would wait for it anyway, or load the model twice


class Waited(Exception):
    """The task was stopped while it waited."""


@dataclass
class Entry:
    task_id: str
    session_id: str
    title: str
    model: str                  # "<provider>/<id>"
    provider: str
    local: bool
    priority: int = INTERACTIVE
    since: float = field(default_factory=time.monotonic)
    reason: str | None = None


class Scheduler:
    """limits() gives the settings as they are now: {"running", "local_model", "models": {name: n}, "per_minute":
    {provider: n}}, each optional. budget(model, local) may return why a model cannot be started now (memory, a GPU), or
    None; a platform that embeds the harness sets it."""

    def __init__(self, limits: Callable[[], dict], budget: Callable[[str, bool], str | None] | None = None):
        self.limits, self.budget = limits, budget
        self._lock = threading.Condition()
        self._running: dict[str, Entry] = {}
        self._waiting: list[Entry] = []
        self._calls: dict[str, deque] = {}       # per provider: when requests started

    # -- the limits as they are now
    def _limit(self, entry: Entry) -> int | None:
        found = self.limits() or {}
        if entry.model in (found.get("models") or {}):
            return found["models"][entry.model]
        return found.get("local_model", LOCAL_MODEL) if entry.local else None

    def _why(self, entry: Entry) -> str | None:
        """Why this one cannot start now, or None."""
        found = self.limits() or {}
        most = found.get("running", RUNNING)
        if most and len(self._running) >= most:
            return f"the limit of {most} task{'s' * (most != 1)} at once is reached"
        limit = self._limit(entry)
        if limit:
            busy = [e for e in self._running.values() if e.model == entry.model]
            if len(busy) >= limit:
                return f"{entry.model} is busy with the session “{busy[0].title}”"
        per_minute = (found.get("per_minute") or {}).get(entry.provider)
        if per_minute:
            recent = self._calls.get(entry.provider, deque())
            while recent and recent[0] < time.monotonic() - 60:
                recent.popleft()
            if len(recent) >= per_minute:
                return f"{entry.provider} allows {per_minute} request{'s' * (per_minute != 1)} a minute"
        if self.budget and (why := self.budget(entry.model, entry.local)):
            return why
        return None

    def _order(self) -> list[Entry]:
        return sorted(self._waiting, key=lambda e: (e.priority, e.since))

    def _turn(self, entry: Entry) -> str | None:
        why = self._why(entry)
        if why:
            return why
        # An earlier one that could start as well goes first.
        for other in self._order():
            if other is entry:
                return None
            if self._why(other) is None:
                return f"waiting behind the session “{other.title}”"
        return None

    # -- a task's way through
    def wait(self, entry: Entry, cancelled: Callable[[], bool], tell: Callable[[str, int], None]) -> None:
        """Blocks until the task may run. tell(reason, position) is called each time the reason changes. Raises Waited
        when cancelled() turns true meanwhile."""
        with self._lock:
            self._waiting.append(entry)
            try:
                while True:
                    if cancelled():
                        raise Waited()
                    why = self._turn(entry)
                    if why is None:
                        break
                    if why != entry.reason:
                        entry.reason = why
                        position = self._order().index(entry) + 1
                        self._lock.release()        # the event is stored and sent without holding up the others
                        try:
                            tell(why, position)
                        finally:
                            self._lock.acquire()
                    self._lock.wait(0.5)
            finally:
                self._waiting.remove(entry)
                self._lock.notify_all()
            entry.reason = None
            self._running[entry.task_id] = entry

    def request(self, provider, cancelled, tell):
        """Reserve one actual provider attempt, including calls made by helpers and retries."""
        notified = False
        while True:
            if cancelled():
                raise Waited()
            with self._lock:
                limit = ((self.limits() or {}).get("per_minute") or {}).get(provider)
                if not limit:
                    self._calls.pop(provider, None)
                    return
                recent = self._calls.setdefault(provider, deque())
                now = time.monotonic()
                while recent and recent[0] <= now - 60:
                    recent.popleft()
                if len(recent) < limit:
                    recent.append(now)
                    return
                if notified:
                    self._lock.wait(min(0.5, 60 + recent[0] - now))
                    continue
            tell(f"{provider} allows {limit} request{'s' * (limit != 1)} a minute")
            notified = True

    def release(self, task_id: str) -> Entry | None:
        """The task no longer uses its model; what it held, if anything."""
        with self._lock:
            held = self._running.pop(task_id, None)
            if held:
                self._lock.notify_all()
            return held

    def poke(self) -> None:
        """The settings changed: every waiting task looks again."""
        with self._lock:
            self._lock.notify_all()

    # -- what is going on
    def reason(self, task_id: str) -> str | None:
        with self._lock:
            return next((e.reason for e in self._waiting if e.task_id == task_id), None)

    def state(self) -> dict:
        with self._lock:
            order = self._order()
            found = self.limits() or {}
            return {"running": [_row(e) for e in self._running.values()],
                    "waiting": [{**_row(e), "reason": e.reason, "position": i} for i, e in enumerate(order, 1)],
                    "limits": {"running": found.get("running", RUNNING), "local_model": found.get("local_model", LOCAL_MODEL),
                               "models": found.get("models") or {}, "per_minute": found.get("per_minute") or {}}}


def _row(entry: Entry) -> dict:
    return {"task_id": entry.task_id, "session_id": entry.session_id, "title": entry.title, "model": entry.model, "local": entry.local,
            "priority": "background" if entry.priority == BACKGROUND else "interactive"}
