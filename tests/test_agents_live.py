"""The agents of the harness at work (capability agents_live): xnloom's own assistants, and Ops Center's agents read from its
own API with the connection's token, as recorded in tests/recorded/ops_center_agents.json."""
import copy
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import BASE, last_text, wait

from xnloom.server import agents_live
from xnloom.server.app import _device_may

RECORDED = json.loads((Path(__file__).parent / "recorded" / "ops_center_agents.json").read_text())


class FakeOps:
    """Ops Center as it answers: the Harness Protocol under /api/harness/v1 and its own API under /api. The test changes
    `agents`, `tasks`, `actions` and `steps` while it runs, as the agents there start and do their work."""

    def __init__(self, server="ops-center"):
        self.info = {**RECORDED["info"], "server": server}
        self.agents = copy.deepcopy(RECORDED["agents"])
        self.tasks, self.actions, self.steps, self.asked, self.no_actions = [], [], {}, [], False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, data):
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                outer.asked.append(("POST", self.path))
                if self.path != "/api" + BASE + "/login":
                    return self.reply(404, {"detail": "Not Found"})
                self.reply(200, {"token": "access-1", "refresh": "refresh-1", "expires_in": 900, "user": "kari"})

            def do_GET(self):
                outer.asked.append(("GET", self.path))
                if self.headers.get("Authorization") != "Bearer access-1":
                    return self.reply(401, {"detail": "not authenticated"})
                url = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                path = url.path.removeprefix("/api")
                if path == BASE + "/info":
                    return self.reply(200, outer.info)
                if path == "/ai/agents":
                    return self.reply(200, outer.agents)
                if path == "/ai/tasks":
                    rows = [t for t in reversed(outer.tasks) if not query.get("agent") or
                            next(a["slug"] for a in outer.agents if a["id"] == t["agent_id"]) == query["agent"]]
                    return self.reply(200, rows[:int(query.get("limit", 50))])
                if path == "/ai/actions":
                    if outer.no_actions:
                        return self.reply(403, {"detail": "not for this role"})
                    return self.reply(200, [a for a in outer.actions if a["status"] == query.get("status", a["status"])])
                if path.startswith("/ai/tasks/") and path.endswith("/activity"):
                    task_id, after = path.split("/")[3], int(query.get("after", 0))
                    entries = outer.steps.get(task_id, [])
                    return self.reply(200, {**RECORDED["activity"], "task_id": task_id, "after": after, "next": len(entries), "entries": entries[after:]})
                self.reply(404, {"detail": "Not Found"})

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def agent(self, slug):
        return next(a for a in self.agents if a["slug"] == slug)


@pytest.fixture
def ops(monkeypatch):
    monkeypatch.setattr(agents_live, "FRESH", 0)       # every request reads Ops Center again
    found = FakeOps()
    yield found
    found.http.shutdown()


def connect(server, ops):
    server.ok("POST", "/settings/profiles/Ops/login", json={"url": ops.url, "user": "kari", "password": "pass phrase"})
    return lambda path: server.get("/connect/Ops" + BASE + path)


def test_the_recording_has_what_the_panel_reads():
    """The fields the adapter reads, as Ops Center sent them: a change there shows up here first."""
    for agent in RECORDED["agents"]:
        assert {"id", "slug", "name", "description", "responsibility", "status", "current_task", "error_message", "model", "enabled",
                "lifecycle", "last_activity_at", "running_tasks", "queued_tasks", "on_floor"} <= set(agent)
    assert {"id", "agent_id", "requested_by", "source", "conversation_key", "input_message", "status", "error_message", "started_at",
            "completed_at", "created_at", "model_used"} <= set(RECORDED["task"])
    assert {"next", "entries"} <= set(RECORDED["activity"]) and {"ts", "text", "phase", "status"} <= set(RECORDED["activity"]["entries"][0])
    assert {"task_id", "status"} <= set(RECORDED["action"])


def test_ops_center_agents_start_and_work_live(server, ops):
    get = connect(server, ops)
    info = get("/info").json()
    assert "agents_live" in info["capabilities"] and info["server"] == "ops-center"

    rows = get("/agents/live").json()
    assert rows["source"] == "ops-center"
    assert [(r["name"], r["state"]) for r in rows["agents"]] == [("coordinator", "idle"), ("linux", "idle")]     # the retired one is left out
    linux = rows["agents"][1]
    assert linux["title"] == "Linux Engineer" and linux["description"].startswith("Patches") and linux["model"] == "qwen-test-35b"
    assert linux["task"] is None and linux["step"] is None

    # A task of the person's own chat starts on the Linux agent: queued first, then running with its steps.
    task = copy.deepcopy(RECORDED["task"]) | {"status": "queued", "started_at": None}
    ops.tasks.append(task)
    ops.agent("linux").update(queued_tasks=1)
    linux = next(r for r in get("/agents/live").json()["agents"] if r["name"] == "linux")
    assert linux["state"] == "queued" and linux["task"]["title"] == task["input_message"]

    task["status"], task["started_at"] = "running", RECORDED["task"]["started_at"]
    ops.agent("linux").update(status="working", running_tasks=1, queued_tasks=0, current_task="Checking disk usage")
    ops.steps[task["id"]] = copy.deepcopy(RECORDED["activity"]["entries"])
    rows = get("/agents/live").json()["agents"]
    linux = rows[0]
    assert linux["name"] == "linux" and linux["state"] == "working"     # working agents come first
    assert linux["task"]["session_id"] == task["conversation_key"]       # the person's own chat opens as a session here
    assert linux["task"]["started_at"] == pytest.approx(1797674700.0)
    assert linux["step"] == {"at": 1797674702.0, "text": "Checking disk usage", "tool": "run_command", "kind": "tool"}

    # The next poll reads only the new steps.
    ops.steps[task["id"]].append({"ts": 1797674710.0, "status": "working", "event": "tool_result", "phase": "tool", "text": "Found 40 GB of logs"})
    assert next(r for r in get("/agents/live").json()["agents"] if r["name"] == "linux")["step"]["text"] == "Found 40 GB of logs"
    assert ("GET", f"/api/ai/tasks/{task['id']}/activity?after=2") in ops.asked

    # It asks before it changes something.
    ops.actions.append(copy.deepcopy(RECORDED["action"]))
    detail = get("/agents/live/linux").json()
    assert detail["state"] == "waiting" and [s["text"] for s in detail["steps"]] == ["Thinking about the request", "Checking disk usage", "Found 40 GB of logs"]

    # It ends: the agent is idle again, and its last task is in the detail with its steps.
    ops.actions.clear()
    task.update(status="completed", completed_at="2026-12-19T10:07:00Z")
    ops.agent("linux").update(status="idle", running_tasks=0, current_task=None)
    detail = get("/agents/live/linux").json()
    assert detail["state"] == "idle" and detail["task"] is None
    assert detail["recent"][0]["id"] == task["id"] and detail["recent"][0]["status"] == "completed" and len(detail["steps"]) == 3

    assert get("/agents/live/nobody").status_code == 404
    everything = json.dumps([get("/agents/live").json(), get("/agents/live/linux").json()])
    assert "NOT FOR CLIENTS" not in everything and "access-1" not in everything     # no prompt, no token reaches a page
    assert {method for method, path in ops.asked if not path.endswith(BASE + "/login")} == {"GET"}   # it only reads


def test_someone_elses_task_is_shown_but_not_opened(server, ops):
    get = connect(server, ops)
    ops.tasks.append(copy.deepcopy(RECORDED["task"]) | {"requested_by": "ola"})
    ops.agent("linux").update(status="working", running_tasks=1)
    linux = next(r for r in get("/agents/live").json()["agents"] if r["name"] == "linux")
    assert linux["state"] == "working" and linux["task"]["session_id"] is None


def test_an_agent_that_failed(server, ops):
    get = connect(server, ops)
    ops.agent("coordinator").update(status="error", error_message="The model server did not answer")
    row = next(r for r in get("/agents/live").json()["agents"] if r["name"] == "coordinator")
    assert row["state"] == "failed" and row["problem"] == "The model server did not answer"


def test_without_the_questions_the_rows_still_come(server, ops):
    get = connect(server, ops)
    ops.no_actions = True
    ops.tasks.append(copy.deepcopy(RECORDED["task"]))
    ops.agent("linux").update(status="working", running_tasks=1)
    ops.steps[RECORDED["task"]["id"]] = [{"ts": 1797674700.0, "text": "../../etc", "status": "working"}]
    assert next(r for r in get("/agents/live").json()["agents"] if r["name"] == "linux")["state"] == "working"
    # A task id that is not one is never put into a path.
    ops.tasks.append(copy.deepcopy(RECORDED["task"]) | {"id": "../../harness/v1/sessions"})
    get("/agents/live")
    assert not any("/harness/v1/sessions" in p for _, p in ops.asked)


def test_a_harness_without_agents_is_passed_on_as_it_is(server, monkeypatch):
    other = FakeOps(server="someone-else")
    try:
        get = connect(server, other)
        assert "agents_live" not in get("/info").json()["capabilities"]
        assert get("/agents/live").status_code == 404
        assert ("GET", "/api" + BASE + "/agents/live") in other.asked and not any(p.startswith("/api/ai/") for _, p in other.asked)
    finally:
        other.http.shutdown()


def test_a_device_may_read_the_agents():
    assert _device_may("GET", BASE + "/agents/live") and _device_may("GET", BASE + "/agents/live/assistant")
    assert _device_may("GET", "/connect/Ops" + BASE + "/agents/live/linux")
    assert not _device_may("POST", BASE + "/agents/live")


# -- xnloom's own assistants

def test_the_assistants_of_this_harness_at_work(server, model, harness, project, monkeypatch):
    assert "agents_live" in server.ok("GET", "/info")["capabilities"]
    rows = server.ok("GET", "/agents/live")
    assert rows["source"] == "xnloom" and [(r["name"], r["state"], r["task"]) for r in rows["agents"]] == [("assistant", "idle", None)]

    model.answer = lambda r: [f"{n} " for n in range(30)]
    model.delay = 0.05
    session = server.ok("POST", "/sessions", json={"title": "Counting"})["id"]
    task = server.ok("POST", f"/sessions/{session}/messages", json={"text": "count to thirty"})
    server.events(task["id"], until="delta")
    row = server.ok("GET", "/agents/live")["agents"][0]
    assert row["state"] == "working" and row["running"] == 1 and row["task"]["id"] == task["id"]
    assert row["task"]["session_id"] == session and row["task"]["title"] == "count to thirty" and row["task"]["started_at"] <= time.time()
    assert row["step"]["text"].startswith("Asks ")
    wait(harness, task["id"])
    detail = server.ok("GET", "/agents/live/assistant")
    assert detail["state"] == "idle" and detail["task"] is None and detail["recent"][0]["id"] == task["id"]
    assert detail["steps"][-1] == {"at": pytest.approx(time.time(), abs=30), "text": "Finished: completed", "tool": None, "kind": "done"}

    # A question to the person: the assistant waits for it.
    monkeypatch.setenv("HOME", str(project.parent))
    model.delay = 0
    model.answer = lambda r: "opened" if r["messages"][-1]["role"] == "tool" else {"tool": "open_folder", "arguments": {"path": project.name}}
    asking = server.ok("POST", f"/sessions/{session}/messages", json={"text": "open it"})
    asked = server.events(asking["id"], until="approval")[-1]["data"]["approval"]
    row = server.ok("GET", "/agents/live")["agents"][0]
    assert row["state"] == "waiting" and row["step"] == {"at": pytest.approx(time.time(), abs=30), "text": "Asks you: open folder", "tool": "open_folder", "kind": "question"}
    server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "deny"})
    wait(harness, asking["id"])

    # A run that fails is shown as failed, with why.
    model.answer = lambda r: 400 if "break" in last_text(r) else "fine"
    broken = server.ok("POST", f"/sessions/{session}/messages", json={"text": "break"})
    wait(harness, broken["id"], seconds=60)
    row = server.ok("GET", "/agents/live")["agents"][0]
    assert row["state"] == "failed" and row["problem"]
    assert server.get(BASE + "/agents/live/nobody").status_code == 404


def test_each_assistant_has_its_own_row(server, model, harness):
    server.ok("PUT", "/settings/agents/writer", json={"title": "Writer", "instructions": "Writes the release notes.\nShort ones."})
    rows = server.ok("GET", "/agents/live")["agents"]
    assert [(r["name"], r["description"]) for r in rows] == [("assistant", None), ("writer", "Writes the release notes.")]
    session = server.ok("POST", "/sessions", json={"agent": "writer"})["id"]
    model.answer = lambda r: [f"{n} " for n in range(30)]
    model.delay = 0.05
    task = server.ok("POST", f"/sessions/{session}/messages", json={"text": "notes"})
    server.events(task["id"], until="delta")
    rows = server.ok("GET", "/agents/live")["agents"]
    assert [(r["name"], r["state"]) for r in rows] == [("writer", "working"), ("assistant", "idle")]
    wait(harness, task["id"])
