"""Who looks at a session now, and which files a running task is changing.

Both are kept in memory only: they describe the running server. After a restart no client is attached and no file is held.
"""
from __future__ import annotations

import threading
import time

KINDS = ("desktop", "tui", "cli", "web", "other")
EXPIRY = 90.0       # seconds without a sign of life before an attached client counts as gone


class Clients:
    """Clients attach to a session, say they are still there now and then (attach again), and detach when they close. One
    that stops saying so is dropped after EXPIRY."""

    def __init__(self):
        self._lock = threading.Lock()
        self._rows: dict[tuple[str, str], dict] = {}

    def attach(self, session_id: str, client_id: str, kind: str, name: str = "") -> dict:
        now = time.time()
        with self._lock:
            row = self._rows.get((session_id, client_id))
            if row is None:
                row = self._rows[(session_id, client_id)] = {"id": client_id, "kind": kind if kind in KINDS else "other",
                                                             "name": name[:80], "since": now}
            row["seen"] = now
            return dict(row)

    def detach(self, session_id: str, client_id: str | None = None) -> int:
        """One client, or every client of the session; how many were attached."""
        with self._lock:
            gone = [k for k in self._rows if k[0] == session_id and client_id in (None, k[1])]
            for key in gone:
                del self._rows[key]
            return len(gone)

    def _fresh(self) -> None:
        cut = time.time() - EXPIRY
        for key in [k for k, r in self._rows.items() if r["seen"] < cut]:
            del self._rows[key]

    def of(self, session_id: str) -> list[dict]:
        with self._lock:
            self._fresh()
            return [dict(r) for (s, _), r in self._rows.items() if s == session_id]

    def all(self) -> dict[str, list[dict]]:
        with self._lock:
            self._fresh()
            out: dict[str, list[dict]] = {}
            for (session_id, _), row in self._rows.items():
                out.setdefault(session_id, []).append(dict(row))
            return out


class FileLocks:
    """A file that a task changes is held by that task until it ends. Another session that wants to change it is told who
    holds it, instead of overwriting what the first one is doing."""

    def __init__(self):
        self._lock = threading.Lock()
        self._held: dict[str, dict] = {}        # full path -> {task_id, session_id, title}

    def take(self, path: str, task_id: str, session_id: str, title: str) -> dict | None:
        """None when the task holds the file now; else who does."""
        with self._lock:
            holder = self._held.get(path)
            if holder and holder["session_id"] != session_id:
                return dict(holder)
            self._held[path] = {"task_id": task_id, "session_id": session_id, "title": title, "since": time.time()}
            return None

    def release(self, task_id: str) -> None:
        with self._lock:
            for path in [p for p, h in self._held.items() if h["task_id"] == task_id]:
                del self._held[path]

    def rows(self) -> list[dict]:
        with self._lock:
            return [{"path": p, **h} for p, h in self._held.items()]
