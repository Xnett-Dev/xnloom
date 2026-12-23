"""Everything the local harness remembers, in one SQLite file: sessions, tasks with their events, memory, workspaces.

Writes go through one connection behind a lock; SQLite's WAL mode lets the readers go on meanwhile. A task's events are
numbered, so a client that comes back asks for what it missed (`events(task, after)`).
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path

# Each entry brings the database one version up and is never changed afterwards. open() copies the file before upgrading.
MIGRATIONS = ["""
CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE, mode TEXT NOT NULL DEFAULT 'ask',
  rules TEXT NOT NULL DEFAULT '[]', network INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
CREATE TABLE sessions (id TEXT PRIMARY KEY, agent TEXT NOT NULL, title TEXT NOT NULL, model TEXT, workspace_id TEXT REFERENCES workspaces(id)
  ON DELETE SET NULL, pinned INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0, folder TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE tasks (id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, parent_id TEXT,
  status TEXT NOT NULL, request TEXT NOT NULL, images TEXT NOT NULL DEFAULT '[]', answer TEXT, reason TEXT, model TEXT, usage TEXT, details TEXT,
  hidden INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, started_at REAL, finished_at REAL);
CREATE INDEX tasks_session ON tasks(session_id, created_at);
CREATE TABLE events (task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE, seq INTEGER NOT NULL, at REAL NOT NULL,
  type TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY (task_id, seq)) WITHOUT ROWID;
CREATE TABLE memory (id TEXT PRIMARY KEY, scope TEXT NOT NULL, scope_id TEXT NOT NULL DEFAULT '', key TEXT NOT NULL, content TEXT NOT NULL,
  source TEXT NOT NULL, task_id TEXT, uses INTEGER NOT NULL DEFAULT 0, vector BLOB, vector_model TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL, UNIQUE (scope, scope_id, key));
CREATE VIRTUAL TABLE memory_text USING fts5(key, content, content='memory', tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER memory_in AFTER INSERT ON memory BEGIN INSERT INTO memory_text(rowid, key, content) VALUES (new.rowid, new.key, new.content); END;
CREATE TRIGGER memory_out AFTER DELETE ON memory BEGIN INSERT INTO memory_text(memory_text, rowid, key, content) VALUES ('delete', old.rowid, old.key, old.content); END;
CREATE TRIGGER memory_new AFTER UPDATE ON memory BEGIN INSERT INTO memory_text(memory_text, rowid, key, content) VALUES ('delete', old.rowid, old.key, old.content);
  INSERT INTO memory_text(rowid, key, content) VALUES (new.rowid, new.key, new.content); END;
""", """
CREATE TABLE model_calls (id INTEGER PRIMARY KEY, at REAL NOT NULL, task_id TEXT, model TEXT NOT NULL, local INTEGER NOT NULL,
  status TEXT NOT NULL, request_class TEXT, total_ms INTEGER, ttft_ms INTEGER, load_ms INTEGER, prompt_ms INTEGER, gen_ms INTEGER,
  input_tokens INTEGER, output_tokens INTEGER, cached_tokens INTEGER, gen_tps REAL, gen_source TEXT, prompt_tps REAL, e2e_tps REAL,
  harness_ms INTEGER, cost REAL, vram INTEGER);
CREATE INDEX model_calls_model ON model_calls(model, at);
""", """
CREATE INDEX model_calls_at ON model_calls(at);
CREATE INDEX events_kind ON events(type, at);
""", """
ALTER TABLE sessions ADD COLUMN settings TEXT NOT NULL DEFAULT '{}';
ALTER TABLE tasks ADD COLUMN idempotency_key TEXT;
ALTER TABLE tasks ADD COLUMN priority INTEGER NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX tasks_idempotency ON tasks(session_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE TABLE layouts (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, client TEXT NOT NULL DEFAULT '', data TEXT NOT NULL DEFAULT '{}',
  sessions TEXT NOT NULL DEFAULT '[]', created_at REAL NOT NULL, updated_at REAL NOT NULL);
""", """
CREATE TABLE devices (id TEXT PRIMARY KEY, name TEXT NOT NULL, secret_hash TEXT NOT NULL UNIQUE, created_at REAL NOT NULL,
  last_used_at REAL, last_address TEXT);
"""]
# Model calls kept for the history (no text of a conversation is in them); the oldest go beyond this.
CALLS_KEPT = 50_000
CALL_FIELDS = ("total_ms", "ttft_ms", "load_ms", "prompt_ms", "gen_ms", "input_tokens", "output_tokens", "cached_tokens", "gen_tps",
               "gen_source", "prompt_tps", "e2e_tps", "harness_ms", "cost", "vram")
LIVE = ("queued", "running", "waiting")


def new_id() -> str:
    return uuid.uuid4().hex


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path, self._lock = path, threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        os.chmod(path, 0o600)
        self._db.executescript("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000; PRAGMA synchronous=NORMAL;")
        self._migrate()

    def _migrate(self) -> None:
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(f"{self.path} was written by a newer xnloom (version {version}); update xnloom or restore a backup")
        if 0 < version < len(MIGRATIONS):
            self.backup(self.path.with_name(f"{self.path.stem}.v{version}.backup{self.path.suffix}"))
        for number, script in enumerate(MIGRATIONS[version:], version + 1):
            self._db.executescript(f"BEGIN; {script} PRAGMA user_version={number}; COMMIT;")

    def backup(self, target: Path) -> None:
        with self._lock:
            copy = sqlite3.connect(target)
            os.chmod(target, 0o600)
            with copy:
                self._db.backup(copy)
            copy.close()

    def size(self) -> int:
        return sum(f.stat().st_size for f in self.path.parent.glob(f"{self.path.name}*"))

    @contextmanager
    def atomic(self):
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            yield

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def rows(self, sql: str, *values) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, values).fetchall()]

    def one(self, sql: str, *values) -> dict | None:
        found = self.rows(sql, *values)
        return found[0] if found else None

    def write(self, sql: str, *values) -> int:
        with self._lock:
            return self._db.execute(sql, values).rowcount

    def insert(self, table: str, **values) -> dict:
        marks = ", ".join("?" * len(values))
        self.write(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})", *values.values())
        return values

    def update(self, table: str, row_id: str, **values) -> int:
        """`table` and the column names come from this package, never from a request."""
        return self.write(f"UPDATE {table} SET {', '.join(f'{k}=?' for k in values)} WHERE id=?", *values.values(), row_id)

    # -- sessions
    def create_session(self, agent: str, title: str = "New session", workspace_id: str | None = None, model: str | None = None) -> dict:
        now = time.time()
        row = self.insert("sessions", id=new_id(), agent=agent, title=title[:200], model=model, workspace_id=workspace_id,
                          created_at=now, updated_at=now)
        return self.session(row["id"])

    def session(self, session_id: str) -> dict | None:
        row = self.one("SELECT * FROM sessions WHERE id=?", session_id)
        return _settings(row) if row else None

    def sessions(self, query: str = "", archived: bool = False, limit: int = 100) -> list[dict]:
        like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = self.rows("""SELECT s.*, (SELECT count(*) FROM tasks t WHERE t.session_id=s.id AND t.parent_id IS NULL AND NOT t.hidden) AS turns,
            (SELECT status FROM tasks t WHERE t.session_id=s.id AND t.parent_id IS NULL ORDER BY created_at DESC LIMIT 1) AS last_status
            FROM sessions s WHERE archived=? AND (?='%%' OR title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM tasks t WHERE t.session_id=s.id
            AND NOT t.hidden AND (t.request LIKE ? ESCAPE '\\' OR t.answer LIKE ? ESCAPE '\\')))
            ORDER BY pinned DESC, updated_at DESC LIMIT ?""", int(archived), like, like, like, like, limit)
        return [_settings(r) for r in rows]

    def totals(self, session_ids: list[str]) -> dict[str, dict]:
        """Per session: the tokens of its answers, what its model calls cost where a price is known, and the speed of its last call."""
        if not session_ids:
            return {}
        marks = ", ".join("?" * len(session_ids))
        out = {r["session_id"]: {"input_tokens": r["i"] or 0, "output_tokens": r["o"] or 0, "cost": None, "tokens_per_second": None}
               for r in self.rows(f"SELECT session_id, sum(json_extract(usage, '$.input_tokens')) AS i, sum(json_extract(usage, '$.output_tokens')) AS o "
                                  f"FROM tasks WHERE session_id IN ({marks}) AND usage IS NOT NULL GROUP BY session_id", *session_ids)}
        for row in self.rows(f"SELECT t.session_id, sum(c.cost) AS cost FROM model_calls c JOIN tasks t ON t.id = c.task_id "
                             f"WHERE t.session_id IN ({marks}) AND c.cost IS NOT NULL GROUP BY t.session_id", *session_ids):
            out.setdefault(row["session_id"], {"input_tokens": 0, "output_tokens": 0, "tokens_per_second": None})["cost"] = round(row["cost"], 6)
        for row in self.rows(f"SELECT t.session_id, c.gen_tps FROM model_calls c JOIN tasks t ON t.id = c.task_id WHERE c.id IN "
                             f"(SELECT max(c2.id) FROM model_calls c2 JOIN tasks t2 ON t2.id = c2.task_id WHERE t2.session_id IN ({marks}) "
                             f"AND c2.gen_tps IS NOT NULL GROUP BY t2.session_id)", *session_ids):
            out.setdefault(row["session_id"], {"input_tokens": 0, "output_tokens": 0, "cost": None})["tokens_per_second"] = row["gen_tps"]
        return out

    # -- saved layouts of the clients: which sessions and folders were open, and how they were arranged
    def layouts(self) -> list[dict]:
        return [_layout(r) for r in self.rows("SELECT * FROM layouts ORDER BY name")]

    def layout(self, key: str) -> dict | None:
        row = self.one("SELECT * FROM layouts WHERE id=? OR name=?", key, key)
        return _layout(row) if row else None

    def save_layout(self, name: str, client: str, data: dict, sessions: list[str]) -> dict:
        now = time.time()
        with self._lock:
            old = self.one("SELECT id FROM layouts WHERE name=?", name)
            if old:
                self.update("layouts", old["id"], client=client, data=json.dumps(data), sessions=json.dumps(sessions), updated_at=now)
            else:
                old = self.insert("layouts", id=new_id(), name=name, client=client, data=json.dumps(data), sessions=json.dumps(sessions),
                                  created_at=now, updated_at=now)
        return self.layout(old["id"])

    # -- tasks and their events
    def create_task(self, session_id: str, request: str, images: list | None = None, parent_id: str | None = None,
                    idempotency_key: str | None = None, priority: int = 0) -> dict:
        now = time.time()
        row = self.insert("tasks", id=new_id(), session_id=session_id, parent_id=parent_id, status="queued", request=request,
                          images=json.dumps(images or []), created_at=now, idempotency_key=idempotency_key, priority=priority)
        self.update("sessions", session_id, updated_at=now)
        return self.task(row["id"])

    def task(self, task_id: str) -> dict | None:
        row = self.one("SELECT * FROM tasks WHERE id=?", task_id)
        return self._task(row) if row else None

    @staticmethod
    def _task(row: dict) -> dict:
        row["images"] = json.loads(row["images"])
        row["usage"] = json.loads(row["usage"]) if row["usage"] else None
        row["details"] = json.loads(row["details"]) if row["details"] else {}
        return row

    def turns(self, session_id: str) -> list[dict]:
        """The session's visible conversation. An edited or regenerated turn and what followed it are hidden, not deleted."""
        return [self._task(r) for r in self.rows(
            "SELECT * FROM tasks WHERE session_id=? AND parent_id IS NULL AND NOT hidden ORDER BY created_at, rowid", session_id)]

    def hide_from(self, task_id: str) -> None:
        self.write("""UPDATE tasks SET hidden=1 WHERE parent_id IS NULL AND session_id=(SELECT session_id FROM tasks WHERE id=?)
                      AND created_at>=(SELECT created_at FROM tasks WHERE id=?)""", task_id, task_id)

    # -- measurements of model calls
    def add_call(self, task_id: str | None, model: str, call: dict, request_class: str | None = None) -> None:
        with self._lock:
            number = self._db.execute(
                f"INSERT INTO model_calls (at, task_id, model, local, status, request_class, {', '.join(CALL_FIELDS)}) "
                f"VALUES (?, ?, ?, ?, ?, ?, {', '.join('?' * len(CALL_FIELDS))})",
                (time.time(), task_id, model, int(bool(call.get("local"))), call.get("status") or "ok", request_class or None,
                 *(call.get(k) for k in CALL_FIELDS))).lastrowid
            if number % 1000 == 0:
                self._db.execute("DELETE FROM model_calls WHERE id <= ?", (number - CALLS_KEPT,))

    def speed(self, model: str, last: int = 30) -> dict | None:
        """The model's usual generation speed: the median of its latest measured calls."""
        found = [r["gen_tps"] for r in self.rows("SELECT gen_tps FROM model_calls WHERE model=? AND status='ok' AND gen_tps IS NOT NULL "
                                                 "ORDER BY id DESC LIMIT ?", model, last)]
        return {"tps": round(_median(found), 1), "calls": len(found)} if found else None

    def performance(self, model: str | None = None, last: int = 100) -> dict:
        """The latest calls, newest first, and per model what its measured calls showed (medians, so one slow call does
        not hide the rest): for the history in the app, for AI Lab, and for anyone comparing models."""
        where, values = ("WHERE model=?", [model]) if model else ("", [])
        calls = self.rows(f"SELECT * FROM model_calls {where} ORDER BY id DESC LIMIT ?", *values, last)
        models = []
        for name in [r["model"] for r in self.rows(f"SELECT DISTINCT model FROM model_calls {where}", *values)]:
            rows = self.rows("SELECT * FROM model_calls WHERE model=? ORDER BY id DESC LIMIT 200", name)
            ok = [r for r in rows if r["status"] == "ok"]
            middle = {key: _middle(ok, key) for key in ("gen_tps", "ttft_ms", "prompt_tps", "total_ms", "harness_ms")}
            models.append({"model": name, "local": bool(rows[0]["local"]), "calls": len(rows), "failed": len(rows) - len(ok), **middle,
                           "input_tokens": sum(r["input_tokens"] or 0 for r in ok), "output_tokens": sum(r["output_tokens"] or 0 for r in ok),
                           "cost": round(sum(r["cost"] or 0 for r in ok), 6) if any(r["cost"] is not None for r in ok) else None,
                           "last": rows[0]["at"]})
        return {"models": sorted(models, key=lambda m: -m["last"]), "calls": calls}

    def today(self, since: float) -> dict:
        """The model calls and tool runs since a moment (the start of today): how many, how many failed, the tokens, the
        calls to remote services and what they cost where a price is set. For the monitor in the app."""
        with self._lock:
            calls = self._db.execute("SELECT count(*), coalesce(sum(status != 'ok'), 0), coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0), "
                                     "coalesce(sum(local = 0), 0), sum(cost) FROM model_calls WHERE at >= ?", (since,)).fetchone()
            tools = self._db.execute("SELECT count(*), coalesce(sum(json_extract(data, '$.status') != 'executed'), 0) FROM events "
                                     "WHERE type = 'tool_finished' AND at >= ?", (since,)).fetchone()
        return {"calls": calls[0], "failed": calls[1], "input_tokens": calls[2], "output_tokens": calls[3], "remote_calls": calls[4],
                "cost": round(calls[5], 6) if calls[5] is not None else None, "tools": tools[0], "tools_failed": tools[1]}

    def speeds(self, last: int = 50) -> list[tuple[float, float]]:
        """The latest measured speeds of model calls, oldest first: (when, tokens per second)."""
        with self._lock:
            rows = self._db.execute("SELECT at, gen_tps FROM model_calls WHERE status = 'ok' AND gen_tps IS NOT NULL ORDER BY id DESC LIMIT ?", (last,)).fetchall()
        return [(r[0], r[1]) for r in rows][::-1]

    def working_counts(self) -> dict:
        """The tasks that run or wait now: by status, the sessions and the assistants they belong to, and the helpers they started."""
        rows = self.rows(f"SELECT t.status, t.session_id, t.parent_id, s.agent FROM tasks t JOIN sessions s ON s.id = t.session_id "
                         f"WHERE t.status IN ({', '.join('?' * len(LIVE))})", *LIVE)
        top = [r for r in rows if r["parent_id"] is None]
        return {"running": sum(r["status"] == "running" for r in top), "queued": sum(r["status"] == "queued" for r in top),
                "waiting": sum(r["status"] == "waiting" for r in top), "active_sessions": len({r["session_id"] for r in top}),
                "agents": len({r["agent"] for r in top if r["status"] == "running"}),
                "helpers": sum(r["status"] == "running" for r in rows if r["parent_id"] is not None),
                "sessions": self.rows("SELECT count(*) AS n FROM sessions WHERE archived = 0")[0]["n"]}

    def measured(self, last: int = 500) -> dict[str, dict]:
        """What the latest runs showed per model: the share that completed, the median speed (of its measured model calls,
        else of its runs), and the share of input the provider read from its prompt cache (prompt caching works there when
        it is above zero). Cancelled runs do not count."""
        found: dict[str, dict] = {}
        for row in self.rows("SELECT model, status, usage FROM tasks WHERE model IS NOT NULL AND status IN ('completed', 'partial', 'failed') "
                             "ORDER BY created_at DESC LIMIT ?", last):
            entry = found.setdefault(row["model"], {"runs": 0, "done": 0, "speeds": [], "input": 0, "cached": 0})
            entry["runs"] += 1
            entry["done"] += row["status"] == "completed"
            usage = json.loads(row["usage"]) if row["usage"] else {}
            if speed := usage.get("tokens_per_second"):
                entry["speeds"].append(speed)
            entry["input"] += usage.get("input_tokens") or 0
            entry["cached"] += usage.get("cached_tokens") or 0
        out = {name: {"runs": e["runs"], "success": e["done"] / e["runs"] if e["runs"] >= 5 else None,
                      "tokens_per_second": sorted(e["speeds"])[len(e["speeds"]) // 2] if e["speeds"] else None,
                      "cached": round(min(e["cached"] / e["input"], 1), 2) if e["input"] else None} for name, e in found.items()}
        for name, speeds in self._speeds().items():
            out.setdefault(name, {"runs": 0, "success": None, "cached": None})["tokens_per_second"] = round(_median(speeds), 1)
        return out

    def _speeds(self, last: int = 2000) -> dict[str, list[float]]:
        found: dict[str, list[float]] = {}
        for row in self.rows("SELECT model, gen_tps FROM model_calls WHERE status='ok' AND gen_tps IS NOT NULL ORDER BY id DESC LIMIT ?", last):
            if len(found.setdefault(row["model"], [])) < 50:
                found[row["model"]].append(row["gen_tps"])
        return found

    def add_event(self, task_id: str, kind: str, data: dict) -> dict:
        with self._lock:
            seq = self._db.execute("SELECT coalesce(max(seq), 0) + 1 FROM events WHERE task_id=?", (task_id,)).fetchone()[0]
            event = {"seq": seq, "at": time.time(), "type": kind, "data": data}
            self._db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?)", (task_id, seq, event["at"], kind, json.dumps(data, default=str)))
        return event

    def events(self, task_id: str, after: int = 0) -> list[dict]:
        return [{**r, "data": json.loads(r["data"])} for r in
                self.rows("SELECT seq, at, type, data FROM events WHERE task_id=? AND seq>? ORDER BY seq", task_id, after)]

    def drop_deltas(self, task_id: str) -> None:
        """The pieces of a finished answer; the whole answer is in the task."""
        self.write("DELETE FROM events WHERE task_id=? AND type='delta'", task_id)

    def interrupted(self) -> list[str]:
        """Tasks a stopped process left behind. They are marked, so a client never waits for them."""
        with self._lock:
            left = [r["id"] for r in self.rows(f"SELECT id FROM tasks WHERE status IN ({','.join('?' * len(LIVE))})", *LIVE)]
            for task_id in left:
                self.update("tasks", task_id, status="interrupted", reason="xnloom stopped while this ran", finished_at=time.time())
        return left


def _settings(row: dict) -> dict:
    if isinstance(row.get("settings"), str):
        row["settings"] = json.loads(row["settings"] or "{}")
    return row


def _layout(row: dict) -> dict:
    return {**row, "data": json.loads(row["data"]), "sessions": json.loads(row["sessions"])}


def _median(values: list[float]) -> float:
    values = sorted(values)
    middle = len(values) // 2
    return values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2


def _middle(rows: list[dict], key: str) -> float | None:
    found = [r[key] for r in rows if r[key] is not None]
    return round(_median(found), 1) if found else None
