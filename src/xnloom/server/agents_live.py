"""What the harness's agents do now (capability `agents_live`, docs/protocol.md "Agents at work"), for the Agents panel.

Two sources give the same rows:

- `local_rows` and `local_one`: xnloom's own assistants. Their work is the tasks of the sessions that use them, and a step is
  the newest event of a task that says what it does (a tool, a question, a model call).
- `OpsCenter`: a harness that names itself `ops-center` in `/info` and has its agents behind its own API, next to the
  Harness Protocol at the same address. Read only, with the connection's own token: the agents (`GET /ai/agents`), the
  newest tasks (`GET /ai/tasks?view=summary`), the questions that wait (`GET /ai/actions?status=pending`) and the steps a
  running task recorded (`GET /ai/tasks/{id}/activity?after=N`). It sees what that user may see there, nothing more.

Every value comes from the harness; one that is not known is None, never guessed.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime
from collections.abc import Awaitable, Callable

from xnloom.server.runtime import Refused
from xnloom.sessions.store import LIVE

STATES = ("idle", "queued", "working", "waiting", "failed", "off")
STEPS = 30          # steps of a task kept and given in the detail
RECENT = 5          # finished tasks given in the detail
FAILED_FOR = 600    # seconds an agent whose last task failed is shown as failed, as Ops Center settles an error
TITLE = 160         # characters of a request shown as the task's title
FRESH = 2.0         # seconds the rows of a remote harness are reused, however many windows ask
ORDER = {"waiting": 0, "working": 1, "queued": 2, "failed": 3, "idle": 4, "off": 5}

# The events of a task that say what it does, and how each is told.
_STEP_EVENTS = ("queued", "routed", "status", "model_call", "tool_started", "tool_finished", "approval", "approval_done",
                "helper_started", "helper_finished", "answer_check", "file_changed", "finished")


def _cut(text: str | None, most: int = TITLE) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= most else text[:most - 1] + "…"


def _sorted(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (ORDER.get(r["state"], 9), str(r["title"]).lower()))


def _what(arguments) -> str:
    """The one argument that tells what a tool works on: a path, a command, a query or an address."""
    if not isinstance(arguments, dict):
        return ""
    for key in ("path", "command", "query", "url", "pattern", "name"):
        if isinstance(arguments.get(key), str) and arguments[key].strip():
            return _cut(arguments[key], 80)
    return ""


def local_step(event: dict) -> dict | None:
    """One event of an xnloom task as a step: `at`, `text`, `tool` (or None) and `kind` (step, tool, question, problem, done)."""
    kind, data, at = event["type"], event.get("data") or {}, event["at"]
    helper = f"{data['helper']}: " if data.get("helper") else ""
    tool = data.get("tool")
    if kind == "tool_started":
        what = _what(data.get("arguments"))
        return {"at": at, "text": f"{helper}{str(tool).replace('_', ' ')}{f' {what}' if what else ''}", "tool": tool, "kind": "tool"}
    if kind == "tool_finished":
        status = data.get("status")
        if status == "executed":
            return {"at": at, "text": f"{helper}{str(tool).replace('_', ' ')} done", "tool": tool, "kind": "tool"}
        return {"at": at, "text": f"{helper}{str(tool).replace('_', ' ')} {status}", "tool": tool, "kind": "problem"}
    if kind == "approval":
        row = data.get("approval") or {}
        return {"at": at, "text": f"Asks you: {str(row.get('tool') or 'a tool').replace('_', ' ')}", "tool": row.get("tool"), "kind": "question"}
    if kind == "approval_done":
        return {"at": at, "text": f"You answered: {data.get('decision')}", "tool": None, "kind": "step"}
    if kind == "model_call":
        return {"at": at, "text": f"{helper}Asks {data.get('model')}", "tool": None, "kind": "step"}
    if kind == "routed":
        return {"at": at, "text": f"Chose {data.get('model')}", "tool": None, "kind": "step"}
    if kind in ("status", "queued"):
        text = data.get("text") or data.get("reason")
        return {"at": at, "text": _cut(text, 200), "tool": None, "kind": "step"} if text else None
    if kind == "helper_started":
        return {"at": at, "text": f"Helper {data.get('helper')}: {_cut(data.get('request'), 100)}", "tool": None, "kind": "step"}
    if kind == "helper_finished":
        return {"at": at, "text": f"Helper {data.get('helper')} {data.get('status') or 'finished'}", "tool": None, "kind": "step"}
    if kind == "answer_check":
        return {"at": at, "text": "Runs the tests" if data.get("check") == "tests" else "Checks the answer", "tool": None, "kind": "step"}
    if kind == "file_changed":
        return {"at": at, "text": f"{helper}Changed {data.get('path')}", "tool": None, "kind": "tool"}
    if kind == "finished":
        status = data.get("status")
        return {"at": at, "text": f"Finished: {status}", "tool": None, "kind": "done" if status in ("completed", "partial") else "problem"}
    return None


def _local_tasks(h, agent: str, live_only: bool, limit: int = RECENT) -> list[dict]:
    where = f" AND t.status IN ({','.join('?' * len(LIVE))})" if live_only else ""
    return h.store.rows(
        "SELECT t.id, t.session_id, t.status, t.request, t.model, t.reason, t.created_at, t.started_at, t.finished_at, s.title "
        f"FROM tasks t JOIN sessions s ON s.id=t.session_id WHERE t.parent_id IS NULL AND s.agent=?{where} "
        "ORDER BY t.created_at DESC LIMIT ?", agent, *(LIVE if live_only else ()), limit)


def _local_task(row: dict) -> dict:
    return {"id": row["id"], "title": _cut(row["request"]) or row["title"], "status": row["status"], "session_id": row["session_id"],
            "session": row["title"], "model": row["model"], "started_at": row["started_at"] or row["created_at"],
            "ended_at": row["finished_at"], "reason": row["reason"]}


def _local_steps(h, task_id: str, most: int) -> list[dict]:
    rows = h.store.rows(f"SELECT seq, at, type, data FROM events WHERE task_id=? AND type IN ({','.join('?' * len(_STEP_EVENTS))}) "
                        "ORDER BY seq DESC LIMIT ?", task_id, *_STEP_EVENTS, most * 2)
    steps = [s for s in (local_step({**r, "data": json.loads(r["data"])}) for r in rows) if s]
    return list(reversed(steps[:most]))


def _local_row(h, agent) -> dict:
    live = _local_tasks(h, agent.name, True, 50)
    last = None if live else next(iter(_local_tasks(h, agent.name, False, 1)), None)
    running = [t for t in live if t["status"] in ("running", "waiting")]
    current = (running or live or [None])[-1]       # the oldest that runs: the one that started first
    if any(t["status"] == "waiting" for t in live):
        state = "waiting"
    elif running:
        state = "working"
    elif live:
        state = "queued"
    elif last and last["status"] == "failed" and time.time() - (last["finished_at"] or 0) < FAILED_FOR:
        state = "failed"
    else:
        state = "idle"
    step = next(iter(_local_steps(h, current["id"], 1)), None) if current else None
    active = max((t["started_at"] or t["created_at"] for t in live), default=None) or (last and (last["finished_at"] or last["created_at"]))
    return {"name": agent.name, "title": agent.title, "description": _cut(agent.instructions.split("\n")[0], 200) or None,
            "model": (current or {}).get("model") or agent.model, "state": state,
            "task": _local_task(current) if current else None,
            "running": len(running), "queued": len(live) - len(running), "step": step, "active_at": active,
            "problem": _cut(last["reason"], 300) if state == "failed" and last else None}


def local_rows(h) -> dict:
    """Every assistant of this harness, with what it does now."""
    return {"agents": _sorted([_local_row(h, a) for a in h.config.agents]), "at": time.time(), "source": "xnloom"}


def local_one(h, name: str) -> dict:
    """One assistant with the steps of its task (the one that runs, else the last one) and its last tasks."""
    agent = next((a for a in h.config.agents if a.name == name), None)
    if agent is None:
        raise Refused("not_found", f"no assistant named {name!r}", 404)
    row = _local_row(h, agent)
    recent = _local_tasks(h, name, False, RECENT + 1)
    shown = row["task"]["id"] if row["task"] else (recent[0]["id"] if recent else None)
    return {**row, "steps": _local_steps(h, shown, STEPS) if shown else [],
            "recent": [_local_task(t) for t in recent if not row["task"] or t["id"] != row["task"]["id"]][:RECENT], "at": time.time()}


# -- Ops Center

def _seconds(value) -> float | None:
    """A time as Ops Center gives it (ISO 8601, or seconds) in seconds since 1970."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def ops_step(entry: dict) -> dict | None:
    """One entry of an Ops Center run's activity as a step."""
    text, tool = entry.get("text"), entry.get("tool")
    if not text and not tool:
        return None
    phase = str(entry.get("phase") or "")
    kind = "question" if "approval" in phase or entry.get("status") == "waiting" else "problem" if entry.get("status") in ("error", "failed") \
        else "tool" if tool else "step"
    return {"at": _seconds(entry.get("ts")), "text": _cut(text or str(tool).replace("_", " "), 200), "tool": tool, "kind": kind}


def ops_task(task: dict, user: str | None) -> dict:
    """An Ops Center task. It opens as a session here only when it is the person's own web conversation, which the Harness
    Protocol serves as a session with the same key."""
    own = bool(user) and task.get("requested_by") == user and task.get("source") == "web" and task.get("conversation_key")
    used = task.get("model_used") or {}
    return {"id": str(task["id"]), "title": _cut(task.get("input_message")), "status": task.get("status"),
            "session_id": task["conversation_key"] if own else None, "session": None,
            "model": used.get("model") if isinstance(used, dict) else None,
            "started_at": _seconds(task.get("started_at")) or _seconds(task.get("created_at")),
            "ended_at": _seconds(task.get("completed_at")), "reason": _cut(task.get("error_message"), 300) or None}


def ops_row(agent: dict, tasks: list[dict], asking: set[str], steps: dict[str, list[dict]], user: str | None) -> dict:
    """One agent of Ops Center from its row in /ai/agents, the newest tasks, the ids of tasks with a question open, and the
    steps read so far per task id."""
    mine = [t for t in tasks if str(t.get("agent_id")) == str(agent["id"])]
    live = [t for t in mine if t.get("status") in ("running", "queued")]
    current = next((t for t in reversed(live) if t["status"] == "running"), None) or (live[-1] if live else None)
    status = str(agent.get("status") or "idle")
    running, queued = int(agent.get("running_tasks") or 0), int(agent.get("queued_tasks") or 0)
    if not agent.get("enabled", True) or status == "disabled" or agent.get("lifecycle") == "retired":
        state = "off"
    elif status == "waiting" or any(str(t["id"]) in asking for t in live):
        state = "waiting"
    elif running or status in ("working", "investigating", "thinking"):
        state = "working"
    elif queued or live:
        state = "queued"
    elif status == "error":
        state = "failed"
    else:
        state = "idle"
    kept = steps.get(str(current["id"])) if current else None
    step = kept[-1] if kept else ({"at": _seconds(agent.get("last_activity_at")), "text": _cut(agent["current_task"], 200), "tool": None,
                                    "kind": "step"} if agent.get("current_task") and state in ("working", "waiting", "queued") else None)
    task = ops_task(current, user) if current else None
    return {"name": agent["slug"], "title": agent.get("name") or agent["slug"],
            "description": _cut(agent.get("responsibility") or agent.get("description"), 200) or None,
            "model": (task or {}).get("model") or agent.get("model"), "state": state, "task": task,
            "running": running, "queued": queued, "step": step, "active_at": _seconds(agent.get("last_activity_at")),
            "problem": (_cut(agent.get("error_message"), 300) or None) if state == "failed" else None}


def ops_shown(agent: dict) -> bool:
    """The agents Ops Floor shows: enabled, not retired, and a worker-only one only while it runs."""
    return bool(agent.get("enabled", True)) and agent.get("on_floor", True) is not False and agent.get("lifecycle") != "retired"


Get = Callable[[str, dict], Awaitable[object]]
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")     # a task id from the harness, before it goes into a path


class OpsCenter:
    """Ops Center's agents through its own API. `get(path, params)` answers with the JSON of `<connection address><path>`."""

    def __init__(self, get: Get, user: str | None):
        self.get, self.user = get, user
        self._kept: tuple[float, dict] | None = None
        self._steps: dict[str, tuple[int, list[dict]]] = {}     # task id: the cursor of its activity, its steps so far
        self._lock = asyncio.Lock()

    async def _read_steps(self, task_id: str) -> list[dict]:
        if not _ID.match(task_id):
            return []
        cursor, kept = self._steps.get(task_id, (0, []))
        found = await self.get(f"/ai/tasks/{task_id}/activity", {"after": cursor})
        if isinstance(found, dict):
            new = [s for s in (ops_step(e) for e in found.get("entries") or [] if isinstance(e, dict)) if s]
            kept = (kept + new)[-STEPS:]
            self._steps[task_id] = (int(found.get("next") or cursor), kept)
        return kept

    async def _state(self) -> tuple[list[dict], list[dict], set[str]]:
        # The agents are needed; without the tasks or the questions (a role that may not read them) the rows say less.
        agents, tasks, actions = await asyncio.gather(self.get("/ai/agents", {}), self.get("/ai/tasks", {"view": "summary", "limit": 100}),
                                                      self.get("/ai/actions", {"status": "pending", "limit": 200}), return_exceptions=True)
        if isinstance(agents, BaseException):
            raise agents
        agents = [a for a in agents if isinstance(a, dict) and ops_shown(a)] if isinstance(agents, list) else []
        tasks = [t for t in tasks if isinstance(t, dict)] if isinstance(tasks, list) else []
        tasks.reverse()     # oldest first, as rows of a list are read
        asking = {str(a.get("task_id")) for a in actions if isinstance(a, dict) and a.get("task_id")} if isinstance(actions, list) else set()
        return agents, tasks, asking

    async def rows(self) -> dict:
        async with self._lock:
            if self._kept and time.monotonic() - self._kept[0] < FRESH:
                return self._kept[1]
            agents, tasks, asking = await self._state()
            live = {str(t["id"]) for t in tasks if t.get("status") in ("running", "queued")}
            for task_id in live:
                try:
                    await self._read_steps(task_id)
                except Exception:   # noqa: BLE001 - a run whose steps cannot be read still shows; its last step is unknown
                    pass
            self._steps = {k: v for k, v in self._steps.items() if k in live}
            steps = {k: v[1] for k, v in self._steps.items()}
            found = {"agents": _sorted([ops_row(a, tasks, asking, steps, self.user) for a in agents]), "at": time.time(), "source": "ops-center"}
            self._kept = (time.monotonic(), found)
            return found

    async def one(self, name: str) -> dict:
        row = next((r for r in (await self.rows())["agents"] if r["name"] == name), None)
        if row is None:
            raise Refused("not_found", f"no agent named {name!r}", 404)
        recent = await self.get("/ai/tasks", {"view": "summary", "limit": RECENT + 1, "agent": name})
        recent = [ops_task(t, self.user) for t in recent if isinstance(t, dict)] if isinstance(recent, list) else []
        shown = row["task"]["id"] if row["task"] else (recent[0]["id"] if recent else None)
        steps: list[dict] = []
        if shown:
            async with self._lock:
                steps = self._steps[shown][1] if shown in self._steps else await self._read_once(shown)
        return {**row, "steps": steps, "recent": [t for t in recent if not row["task"] or t["id"] != row["task"]["id"]][:RECENT], "at": time.time()}

    async def _read_once(self, task_id: str) -> list[dict]:
        """The steps of a task that does not run now: read whole, not kept."""
        if not _ID.match(task_id):
            return []
        found = await self.get(f"/ai/tasks/{task_id}/activity", {"after": 0})
        if not isinstance(found, dict):
            return []
        return [s for s in (ops_step(e) for e in found.get("entries") or [] if isinstance(e, dict)) if s][-STEPS:]
