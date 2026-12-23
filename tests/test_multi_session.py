"""Several sessions on one harness: the queue and its limits, clients that attach and detach, a message sent twice, settings
per session, files that two sessions want to change, a worktree of its own, and saved layouts."""
import subprocess
import threading
import time

from conftest import BASE, last_text, wait

from xnloom.server.presence import Clients
from xnloom.server.scheduler import BACKGROUND, Entry, Scheduler, Waited


def session(server, **values):
    return server.ok("POST", "/sessions", json=values)["id"]


def send(server, session_id, text, **values):
    return server.ok("POST", f"/sessions/{session_id}/messages", json={"text": text, **values})


def slow(model, pieces=8, delay=0.1):
    model.answer = lambda r: [f"{n} " for n in range(pieces)]
    model.delay = delay


def test_a_message_sent_twice_with_its_key_makes_one_task(server, model):
    first = session(server)
    one = send(server, first, "hi", idempotency_key="msg-1")
    again = send(server, first, "hi", idempotency_key="msg-1")
    assert again["id"] == one["id"] and again["repeated"] is True
    server.events(one["id"])
    header = server.ok("POST", f"/sessions/{first}/messages", json={"text": "more"}, headers={"Idempotency-Key": "msg-2"})
    server.events(header["id"])
    assert server.ok("POST", f"/sessions/{first}/messages", json={"text": "more"}, headers={"Idempotency-Key": "msg-2"})["id"] == header["id"]
    assert len(model.requests) == 2 and len(server.ok("GET", f"/sessions/{first}")["turns"]) == 2


def test_a_second_message_while_one_runs_is_refused_or_waits_its_turn(server, model):
    slow(model)
    first = session(server)
    one = send(server, first, "count")
    refused = server.post(BASE + f"/sessions/{first}/messages", json={"text": "again"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "busy" and "queue" in refused.json()["error"]["message"]
    two = send(server, first, "and then", queue=True)
    events = server.events(two["id"])
    assert any(e["type"] == "queued" and "message before it" in e["data"]["reason"] for e in events)
    assert events[-1]["data"]["status"] == "completed"
    one_row, two_row = server.ok("GET", f"/tasks/{one['id']}"), server.ok("GET", f"/tasks/{two['id']}")
    assert one_row["finished_at"] <= two_row["started_at"]
    # The second turn was told the first one's answer.
    assert [m["content"] for m in model.requests[-1]["messages"][1:]] == ["count", "0 1 2 3 4 5 6 7", "and then"]


def test_the_queue_says_why_a_task_waits(server, model, harness):
    slow(model, 10)
    harness.config.limits = {"running": 1}
    a, b = session(server, title="Alpha"), session(server, title="Beta")
    one = send(server, a, "count")
    server.events(one["id"], until="delta")
    two = send(server, b, "count too")
    queued = server.events(two["id"], until="queued")[-1]["data"]
    assert queued["reason"] == "the limit of 1 task at once is reached" and queued["position"] == 1
    state = server.ok("GET", "/queue")
    assert [r["session_id"] for r in state["running"]] == [a] and state["waiting"][0]["reason"] == queued["reason"]
    rows = {r["id"]: r for r in server.ok("GET", "/sessions")["sessions"]}
    assert rows[b]["status"] == "queued" and rows[b]["queue"] == queued["reason"] and rows[a]["status"] in ("generating", "thinking")
    assert server.ok("GET", f"/tasks/{two['id']}")["queue"] == queued["reason"]
    assert server.events(two["id"])[-1]["data"]["status"] == "completed"
    assert server.ok("GET", "/queue")["waiting"] == []


def test_a_local_model_serves_one_session_at_a_time(server, model, harness):
    slow(model, 10)
    a, b = session(server, title="Alpha"), session(server, title="Beta")
    one = send(server, a, "count")
    server.events(one["id"], until="delta")
    two = send(server, b, "count too")
    assert server.events(two["id"], until="queued")[-1]["data"]["reason"] == "test/test-model is busy with the session “Alpha”"
    server.events(two["id"])
    # With a limit of two for this model, they run side by side.
    harness.config.limits = {"models": {"test/test-model": 2}}
    three, four = send(server, a, "count"), send(server, b, "count")
    assert not any(e["type"] == "queued" for e in server.events(four["id"]) + server.events(three["id"]))


def test_a_queued_task_can_be_stopped(server, model, harness):
    slow(model, 10)
    harness.config.limits = {"running": 1}
    one = send(server, session(server), "count")
    server.events(one["id"], until="delta")
    two = send(server, session(server), "wait")
    server.events(two["id"], until="queued")
    server.ok("POST", f"/tasks/{two['id']}/cancel", json={})
    assert server.events(two["id"])[-1]["data"]["status"] == "cancelled"
    assert server.events(one["id"])[-1]["data"]["status"] == "completed"


def test_people_go_before_background_work():
    limits = {"running": 1}
    scheduler = Scheduler(lambda: limits)
    order, started = [], threading.Event()

    def task(name, priority):
        entry = Entry(name, name, name, "p/m", "p", False, priority)
        scheduler.wait(entry, lambda: False, lambda reason, position: started.set())
        order.append(name)
        scheduler.release(name)

    scheduler.wait(Entry("first", "s", "First", "p/m", "p", False), lambda: False, lambda *a: None)
    background = threading.Thread(target=task, args=("background", BACKGROUND))
    background.start()
    started.wait(5)
    started.clear()
    person = threading.Thread(target=task, args=("person", 0))
    person.start()
    started.wait(5)
    assert [w["task_id"] for w in scheduler.state()["waiting"]] == ["person", "background"]
    scheduler.release("first")
    background.join(5)
    person.join(5)
    assert order == ["person", "background"]


def test_the_scheduler_follows_the_rate_and_budget_limits():
    limits = {"running": 0, "per_minute": {"p": 1}}
    scheduler = Scheduler(lambda: limits, budget=lambda model, local: "not enough GPU memory" if model == "p/big" else None)
    scheduler.wait(Entry("a", "s", "S", "p/m", "p", False), lambda: False, lambda *a: None)
    assert not scheduler._calls
    scheduler.request("p", lambda: False, lambda reason: None)
    told = []
    stop = threading.Event()
    waiter = threading.Thread(target=lambda: _expect_waited(scheduler, Entry("b", "s", "S", "p/m", "p", False), stop, told))
    waiter.start()
    time.sleep(0.3)
    stop.set()
    waiter.join(5)
    assert told == ["p allows 1 request a minute"]
    limits["per_minute"] = {}
    told.clear()
    stop.clear()
    waiter = threading.Thread(target=lambda: _expect_waited(scheduler, Entry("c", "s", "S", "p/big", "p", True), stop, told))
    waiter.start()
    time.sleep(0.3)
    stop.set()
    waiter.join(5)
    assert told == ["not enough GPU memory"]


def _expect_waited(scheduler, entry, stop, told):
    try:
        scheduler.wait(entry, stop.is_set, lambda reason, position: told.append(reason))
    except Waited:
        return
    raise AssertionError("it should have waited")


def test_clients_attach_detach_and_expire(server, monkeypatch):
    first = session(server)
    attached = server.ok("POST", f"/sessions/{first}/attach", json={"client_id": "window-1", "kind": "desktop"})
    assert [c["id"] for c in attached["clients"]] == ["window-1"] and attached["status"] == "idle"
    server.ok("POST", f"/sessions/{first}/attach", json={"client_id": "term-1", "kind": "tui", "name": "build-box"})
    row = server.ok("GET", f"/sessions/{first}")
    assert {c["kind"] for c in row["clients"]} == {"desktop", "tui"} and row["status"] == "idle"
    assert len(server.ok("GET", "/clients")["clients"][first]) == 2
    assert server.ok("POST", f"/sessions/{first}/detach", json={"client_id": "window-1"})["detached"] == 1
    assert [c["id"] for c in server.ok("GET", "/sessions")["sessions"][0]["clients"]] == ["term-1"]
    assert server.post(BASE + f"/sessions/{first}/attach", json={"kind": "tui"}).status_code == 400
    clients = Clients()
    clients.attach("s", "c", "web")
    monkeypatch.setattr("xnloom.server.presence.EXPIRY", -1)
    assert clients.of("s") == []


def test_a_session_has_its_own_settings(server, model, project):
    seen = []
    model.answer = lambda r: seen.append(r) or "ok"
    workspace = server.ok("POST", "/workspaces", json={"path": str(project), "mode": "ask"})["id"]
    first = session(server, workspace_id=workspace, settings={"instructions": "Answer like a pirate.", "tools": ["read_file", "list_files"], "mode": "read"})
    row = server.ok("GET", f"/sessions/{first}")
    assert row["settings"] == {"instructions": "Answer like a pirate.", "tools": ["read_file", "list_files"], "mode": "read"}
    server.events(send(server, first, "hi")["id"])
    assert "Answer like a pirate." in seen[-1]["messages"][0]["content"]
    assert {t["function"]["name"] for t in seen[-1]["tools"]} == {"read_file", "list_files"}
    server.ok("PATCH", f"/sessions/{first}", json={"settings": {"tools": None, "memory": False}})
    assert server.ok("GET", f"/sessions/{first}")["settings"] == {"instructions": "Answer like a pirate.", "mode": "read", "memory": False}
    server.events(send(server, first, "again")["id"])
    assert "write_file" in {t["function"]["name"] for t in seen[-1]["tools"]}
    bad = server.patch(BASE + f"/sessions/{first}", json={"settings": {"mode": "everything"}})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "bad_mode"
    assert server.patch(BASE + f"/sessions/{first}", json={"settings": {"colour": "red"}}).status_code == 400


def test_a_session_in_read_mode_changes_nothing(server, model, project):
    model.answer = lambda r: "done" if r["messages"][-1]["role"] == "tool" else {"tool": "write_file", "arguments": {"path": "x.txt", "content": "x"}}
    workspace = server.ok("POST", "/workspaces", json={"path": str(project), "mode": "auto"})["id"]
    first = session(server, workspace_id=workspace, settings={"mode": "read"})
    events = server.events(send(server, first, "write")["id"])
    assert next(e for e in events if e["type"] == "tool_finished")["data"]["status"] == "denied" and not (project / "x.txt").exists()


def test_two_sessions_never_change_one_file_at_once(server, model, project, harness):
    harness.config.limits = {"local_model": 0}
    workspace = server.ok("POST", "/workspaces", json={"path": str(project), "mode": "auto"})["id"]
    release = threading.Event()

    def answer(request):
        if request["messages"][-1]["role"] != "tool":
            return {"tool": "write_file", "arguments": {"path": "main.py", "content": f"print('{last_text(request)}')\n"}}
        if "First" in request["messages"][0]["content"] or "first" in request["messages"][1]["content"]:
            release.wait(20)       # the first session still works, and holds main.py
        return "done: " + last_text(request)
    model.answer = answer
    a, b = session(server, workspace_id=workspace, title="First"), session(server, workspace_id=workspace, title="Second")
    one = send(server, a, "first")
    server.events(one["id"], until="tool_finished")
    assert [f["path"] for f in server.ok("GET", "/queue")["files"]] == [str(project / "main.py")]
    assert [x["id"] for x in server.ok("GET", f"/sessions/{b}")["shared_with"]] == [a]
    second = server.events(send(server, b, "second")["id"])
    refused = next(e for e in second if e["type"] == "tool_finished")["data"]
    assert refused["status"] == "denied" and "being changed by the session “First”" in refused["output"]
    release.set()
    server.events(one["id"])
    assert server.ok("GET", "/queue")["files"] == [] and (project / "main.py").read_text() == "print('first')\n"
    again = server.events(send(server, b, "second")["id"])
    assert next(e for e in again if e["type"] == "tool_finished")["data"]["status"] == "executed"


def test_a_session_gets_a_worktree_of_its_own(server, project):
    git = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org"]
    subprocess.run([*git, "init", "-q", str(project)], check=True)
    subprocess.run([*git, "-C", str(project), "add", "main.py"], check=True)
    subprocess.run([*git, "-C", str(project), "commit", "-qm", "first"], check=True)
    workspace = server.ok("POST", "/workspaces", json={"path": str(project), "mode": "edit"})["id"]
    first = session(server, workspace_id=workspace)
    made = server.ok("POST", f"/sessions/{first}/worktree", json={})
    assert made["path"] != str(project) and made["mode"] == "edit" and (made["path"] + "/main.py")
    row = server.ok("GET", f"/sessions/{first}")
    assert row["workspace_id"] == made["id"] and row["settings"]["worktree"]["branch"] == f"xnloom/{first[:8]}"
    branches = subprocess.run(["git", "-C", str(project), "branch", "--list"], capture_output=True, text=True).stdout
    assert f"xnloom/{first[:8]}" in branches
    assert server.post(BASE + f"/sessions/{first}/worktree", json={"branch": "../bad"}).status_code == 400
    plain = session(server)
    assert server.post(BASE + f"/sessions/{plain}/worktree", json={}).json()["error"]["code"] == "no_workspace"


def test_layouts_are_saved_and_restored_without_starting_anything(server, model):
    first = session(server)
    saved = server.ok("POST", "/layouts", json={"name": "dev", "client": "desktop", "data": {"tree": {"pane": "chat"}}, "sessions": [first]})
    assert server.ok("GET", "/layouts")["layouts"][0]["name"] == "dev"
    assert server.ok("GET", "/layouts/dev")["data"] == {"tree": {"pane": "chat"}}
    server.ok("PUT", f"/layouts/{saved['id']}", json={"name": "work", "sessions": []})
    assert server.ok("GET", f"/layouts/{saved['id']}")["name"] == "work"
    server.ok("POST", "/layouts", json={"name": "other"})
    assert server.put(BASE + f"/layouts/{saved['id']}", json={"name": "other"}).status_code == 409
    server.ok("DELETE", f"/layouts/{saved['id']}")
    assert server.get(BASE + "/layouts/work").status_code == 404 and not model.requests


def test_a_session_says_what_it_is_doing(server, model, harness, project, monkeypatch):
    slow(model, 20)
    first = session(server)
    assert server.ok("GET", f"/sessions/{first}")["status"] == "idle"
    task = send(server, first, "count")
    server.events(task["id"], until="delta")
    assert server.ok("GET", f"/sessions/{first}")["status"] == "generating"
    server.events(task["id"])
    row = next(r for r in server.ok("GET", "/sessions")["sessions"] if r["id"] == first)
    assert row["status"] == "completed" and row["usage"]["output_tokens"] == 20 and row["usage"]["tokens_per_second"]
    monkeypatch.setenv("HOME", str(project.parent))
    model.delay = 0
    model.answer = lambda r: "ok" if r["messages"][-1]["role"] == "tool" else {"tool": "open_folder", "arguments": {"path": project.name}}
    task = send(server, first, "open it")
    asked = server.events(task["id"], until="approval")[-1]["data"]["approval"]
    assert server.ok("GET", f"/sessions/{first}")["status"] == "waiting_approval"
    activity = server.ok("GET", "/activity")["sessions"]
    assert activity["rows"][0]["status"] == "waiting_approval" and activity["limits"]["running"] == 4
    server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "deny"})
    wait(harness, task["id"])


def test_a_restart_is_told_apart_from_a_lost_connection(server):
    info = server.ok("GET", "/info")
    assert info["started_at"] <= time.time() and {"queue", "attach", "session_settings", "layouts", "worktree"} <= set(info["capabilities"])
    assert server.ok("GET", "/info")["started_at"] == info["started_at"]


def test_a_task_that_asks_the_user_lets_its_model_go_meanwhile(server, model, project, monkeypatch):
    monkeypatch.setenv("HOME", str(project.parent))
    model.answer = lambda r: "opened" if r["messages"][-1]["role"] == "tool" else (
        {"tool": "open_folder", "arguments": {"path": project.name}} if "open" in last_text(r) else "plain answer")
    asking = send(server, session(server), "open it")
    asked = server.events(asking["id"], until="approval")[-1]["data"]["approval"]
    other = server.events(send(server, session(server), "something else")["id"])
    assert other[-1]["data"]["status"] == "completed" and not any(e["type"] == "queued" for e in other)
    server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "allow"})
    assert server.events(asking["id"])[-1]["data"]["status"] == "completed"
