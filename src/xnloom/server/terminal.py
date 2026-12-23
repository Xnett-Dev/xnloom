"""The person's own shell in an open folder, shown in the interface. It is not the assistant's: no model sees or uses it.

The shell runs as the user, like any terminal window, so it is offered only where the server listens on this computer alone.
Output is numbered by its position, so a window that comes back reads on from where it was.
"""
from __future__ import annotations

import os
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable

from xnloom.sessions.store import new_id

KEEP = 400_000      # bytes of output a window that comes back can still get
AT_ONCE = 8
# A shell needs its own session with this terminal as the controlling one. A small program does that after the start: doing it
# between fork and exec is not safe in a process with threads.
_START = "import fcntl,os,sys,termios; os.setsid(); fcntl.ioctl(0, termios.TIOCSCTTY, 0); os.execvp(sys.argv[1], sys.argv[1:])"


def possible() -> bool:
    return os.name == "posix" and not getattr(sys, "frozen", False)


class Terminal:
    def __init__(self, workspace_id: str, folder: str, columns: int, rows: int):
        import pty
        self.id, self.workspace_id, self.folder, self.exit_code = new_id(), workspace_id, folder, None
        self.started_at = time.time()
        self._changed, self._data, self._dropped, self._listeners = threading.Condition(), bytearray(), 0, set()
        self._master, slave = pty.openpty()
        self.resize(columns, rows)
        shell = os.environ.get("SHELL") or "/bin/sh"
        try:
            self._process = subprocess.Popen([sys.executable, "-I", "-c", _START, shell], cwd=folder, stdin=slave, stdout=slave, stderr=slave,
                                             env={**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"})
        finally:
            os.close(slave)
        threading.Thread(target=self._read, daemon=True, name="terminal").start()

    def row(self) -> dict:
        return {"id": self.id, "workspace_id": self.workspace_id, "folder": self.folder, "exit_code": self.exit_code,
                "host": socket.gethostname(), "started_at": self.started_at}

    def _read(self) -> None:
        while True:
            # Programs left in the background keep the terminal open; it ends with the shell, as a terminal window does.
            ended = self._process.poll() is not None
            if not select.select([self._master], [], [], 0 if ended else 0.5)[0]:
                if ended:
                    break
                continue
            try:
                data = os.read(self._master, 65536)
            except OSError:     # the last program that used the terminal is gone
                data = b""
            if not data:
                break
            with self._changed:
                self._data += data
                if (extra := len(self._data) - KEEP) > 0:
                    del self._data[:extra]
                    self._dropped += extra
            self._tell()
        code = self._process.wait()
        with self._changed:
            self.exit_code = code
            os.close(self._master)      # tells what is left in it to end
        self._tell()

    def _tell(self) -> None:
        for tell in list(self._listeners):
            tell()

    def listen(self, tell: Callable) -> Callable:
        self._listeners.add(tell)
        return lambda: self._listeners.discard(tell)

    def output(self, after: int) -> tuple[bytes, int]:
        """What came after that position, and the position it ends at."""
        with self._changed:
            return bytes(self._data[max(0, after - self._dropped):]), self._dropped + len(self._data)

    def write(self, text: str) -> None:
        data, patience = text.encode(), time.monotonic() + 10
        while data:
            with self._changed:
                if self.exit_code is not None:
                    return
                # Never waits for a program that does not read: the lock is also what the output needs.
                sent = os.write(self._master, data[:1024]) if select.select([], [self._master], [], 0)[1] else 0
            data = data[sent:]
            if not sent:
                if time.monotonic() > patience:
                    raise ValueError("the program in the terminal takes no input now")
                time.sleep(0.01)

    def resize(self, columns: int, rows: int) -> None:
        import fcntl
        import termios
        with self._changed:
            if self.exit_code is None:
                fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", min(max(rows, 2), 500), min(max(columns, 2), 1000), 0, 0))

    def close(self) -> None:
        """What a terminal window does when it is closed: everything in it is told to end."""
        if self._process.poll() is None:
            for which in (signal.SIGHUP, signal.SIGKILL):
                try:
                    os.killpg(self._process.pid, which)
                    self._process.wait(timeout=2)
                    break
                except ProcessLookupError:
                    break
                except subprocess.TimeoutExpired:
                    continue


class Terminals:
    def __init__(self):
        self._all: dict[str, Terminal] = {}

    def open(self, workspace_id: str, folder: str, columns: int, rows: int) -> Terminal:
        if len(self._all) >= AT_ONCE:
            raise ValueError(f"at most {AT_ONCE} terminals at once; close one first")
        made = Terminal(workspace_id, folder, columns, rows)
        self._all[made.id] = made
        return made

    def get(self, terminal_id: str) -> Terminal | None:
        return self._all.get(terminal_id)

    def rows(self) -> list[dict]:
        return [t.row() for t in self._all.values()]

    def close(self, terminal_id: str) -> None:
        self._all.pop(terminal_id).close()

    def close_all(self) -> None:
        for terminal_id in list(self._all):
            self.close(terminal_id)
