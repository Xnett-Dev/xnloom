"""The whole path over HTTP: a client, the protocol server, the runtime, tools and a model server."""
import base64
import json
import threading
import time

from conftest import BASE, last_text, wait

from xnloom import config

def test_only_with_the_token(server):
    for headers in ({"Authorization": ""}, {"Authorization": "Bearer wrong"}):
        assert server.get(BASE + "/sessions", headers=headers).status_code == 401
        assert server.get("/connect/x" + BASE + "/info", headers=headers).status_code == 401
    other = server.options(BASE + "/sessions", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in other.headers


def test_a_conversation_streams_and_is_kept(server, model):
    model.answer = lambda r: ["Hel", "lo ", "there"]
    model.delay = 0.1
    session, task = server.say("hi")
    events = server.events(task)
    assert "".join(e["data"]["text"] for e in events if e["type"] == "delta") == "Hello there"
    assert len([e for e in events if e["type"] == "delta"]) > 1          # it really streams
    assert [e["seq"] for e in events] == sorted({e["seq"] for e in events})
    end = events[-1]["data"]
    assert end["status"] == "completed" and end["usage"]["input_tokens"] == 100 and end["model"] == "test/test-model"
    model.answer = lambda r: "second"
    server.events(server.say("again", session)[1])
    sent = [m["content"] for m in model.requests[-1]["messages"][1:]]
    assert sent == ["hi", "Hello there", "again"]
    row = server.ok("GET", f"/sessions/{session}")
    assert row["title"] == "hi" and [t["answer"] for t in row["turns"]] == ["Hello there", "second"]
    assert server.events(task)[-1]["type"] == "finished"                 # a finished task can still be read


def test_a_client_that_comes_back_gets_what_it_missed(server, model):
    model.answer = lambda r: [f"{n} " for n in range(12)]
    model.delay = 0.1
    _, task = server.say("count")
    first = server.events(task, until="delta")
    rest = server.events(task, after=first[-1]["seq"])
    text = "".join(e["data"]["text"] for e in first + rest if e["type"] == "delta")
    assert text == "".join(f"{n} " for n in range(12))


def test_the_assistant_asks_to_open_a_folder(server, model, project, monkeypatch):
    """Without a folder there are no file tools. Allowed, the same run goes on with them, and so does the session."""
    monkeypatch.setenv("HOME", str(project.parent))
    offered = []

    def answer(request):
        offered.append({t["function"]["name"] for t in request.get("tools", [])})
        results = [m for m in request["messages"] if m["role"] == "tool"]
        steps = [{"tool": "open_folder", "arguments": {"path": project.name}}, {"tool": "read_file", "arguments": {"path": "main.py"}}]
        return steps[len(results)] if len(results) < 2 else "read: " + last_text(request)
    model.answer = answer
    session, task = server.say(f"do you have access to {project.name}?")
    asked = server.events(task, until="approval")[-1]["data"]["approval"]
    assert asked["tool"] == "open_folder" and str(project.resolve()) in asked["reason"] and asked["rule"] is None
    assert "read_file" not in offered[0] and not server.ok("GET", "/workspaces")["workspaces"]
    server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "allow"})
    assert "print('one')" in server.events(task)[-1]["data"]["answer"]
    assert "read_file" in offered[1] and "open_folder" not in offered[1]
    assert server.ok("GET", f"/sessions/{session}")["workspace"]["path"] == str(project.resolve())


def test_a_stream_lets_go_of_what_came_last_soon_after_it(server, model, project, monkeypatch):
    # WebKit keeps the end of what came last until more arrives: a short comment must follow a question well before "still here".
    monkeypatch.setenv("HOME", str(project.parent))
    model.answer = lambda r: "done" if r["messages"][-1]["role"] == "tool" else {"tool": "open_folder", "arguments": {"path": project.name}}
    _, task = server.say("open it")
    with server.stream("GET", f"{BASE}/tasks/{task}/events", timeout=20) as response:
        lines = response.iter_lines()
        for line in lines:
            if line.startswith("event: approval"):
                break
        began = time.monotonic()
        after = [next(lines) for _ in range(3)]       # its data, the empty line, and then the comment
    assert after[0].startswith("data: ") and after[1] == "" and after[2] == ":" and time.monotonic() - began < 2
    server.ok("POST", f"/approvals/{json.loads(after[0][6:])['data']['approval']['id']}", json={"decision": "deny"})
    assert server.events(task)[-1]["type"] == "finished"


def test_the_text_before_a_pause_of_the_model_is_sent_without_waiting_for_more(server, model, harness):
    go_on = threading.Event()

    def answer(request):
        yield from ["Hel", "lo"]          # within the 60 ms in which pieces are gathered
        go_on.wait(10)
        yield " there"
    model.answer = answer
    _, task = server.say("hello")
    began, text = time.monotonic(), ""
    while text != "Hello" and time.monotonic() - began < 5:
        text = "".join(e["data"]["text"] for e in harness.store.events(task, 0) if e["type"] == "delta")
        time.sleep(0.02)
    go_on.set()
    assert text == "Hello" and time.monotonic() - began < 2
    assert server.events(task)[-1]["data"]["answer"] == "Hello there"


def test_the_question_says_what_was_allowed_there_before(server, model, project):
    known = server.ok("POST", "/workspaces", json={"path": str(project), "mode": "auto"})
    server.ok("PATCH", f"/workspaces/{known['id']}", json={"network": True})
    link = project.parent / "link"
    link.symlink_to(project)
    model.answer = lambda r: "end: " + last_text(r) if r["messages"][-1]["role"] == "tool" else {"tool": "open_folder", "arguments": {"path": str(link)}}
    session, task = server.say("open it")
    asked = server.events(task, until="approval")[-1]["data"]["approval"]
    assert "without asking" in asked["reason"] and "use the network" in asked["reason"]
    assert asked["arguments"] == {"path": str(project.resolve())}      # the real folder, not the link
    link.unlink()
    link.symlink_to("/etc")        # too late to matter
    server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "allow"})
    server.events(task)
    assert server.ok("GET", f"/sessions/{session}")["workspace"]["path"] == str(project.resolve())


def test_folders_that_are_never_opened(server, project, monkeypatch):
    home = project.parent / "people" / "me"
    (home / ".ssh" / "old").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    for path in ("/", home, home.parent, home / ".ssh", home / ".ssh" / "old"):
        server.ok("POST", "/workspaces", json={"path": str(path)}, expect=(400,))


def test_a_folder_that_is_refused_stays_closed(server, model, project):
    model.answer = lambda r: "no: " + last_text(r) if r["messages"][-1]["role"] == "tool" else {"tool": "open_folder", "arguments": {"path": str(project)}}
    session, task = server.say("open it")
    asked = server.events(task, until="approval")[-1]["data"]["approval"]
    server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "deny"})
    assert "did not allow" in server.events(task)[-1]["data"]["answer"]
    assert server.ok("GET", f"/sessions/{session}")["workspace"] is None


def test_a_tool_is_asked_about_and_the_rule_is_remembered(server, model, project):
    workspace = server.ok("POST", "/workspaces", json={"path": str(project)})
    model.answer = lambda r: "done: " + last_text(r)[:200] if r["messages"][-1]["role"] == "tool" else {"tool": "run_command", "arguments": {"command": "cat main.py"}}
    session = server.ok("POST", "/sessions", json={"workspace_id": workspace["id"]})["id"]
    _, task = server.say("run it", session)
    asked = server.events(task, until="approval")[-1]["data"]["approval"]
    assert asked["tool"] == "run_command" and server.ok("GET", f"/tasks/{task}")["status"] == "waiting"
    server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "always"})
    assert "print('one')" in server.events(task)[-1]["data"]["answer"]
    assert server.ok("GET", "/workspaces")["workspaces"][0]["rules"] == [asked["rule"]]
    events = server.events(server.say("again", session)[1])
    assert not [e for e in events if e["type"] == "approval"]
    server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "allow"}, expect=(409,))


def test_a_refusal_reaches_the_model_and_nothing_changes(server, model, project):
    workspace = server.ok("POST", "/workspaces", json={"path": str(project)})
    model.answer = lambda r: "ok, left alone" if r["messages"][-1]["role"] == "tool" else {"tool": "write_file", "arguments": {"path": "main.py", "content": "gone"}}
    session = server.ok("POST", "/sessions", json={"workspace_id": workspace["id"]})["id"]
    _, task = server.say("overwrite", session)
    asked = server.events(task, until="approval")[-1]["data"]["approval"]
    assert "-print('one')" in asked["preview"]["diff"]
    server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "deny", "note": "keep it"})
    server.events(task)
    assert "keep it" in last_text(model.requests[-1]) and "one" in (project / "main.py").read_text()


def test_stopping_keeps_what_was_written(server, model, harness):
    model.answer = lambda r: ["word "] * 200
    model.delay = 0.05
    session, task = server.say("long")
    server.events(task, until="delta")
    server.ok("POST", f"/sessions/{session}/messages", json={"text": "x"}, expect=(409,))
    began = time.monotonic()
    server.ok("POST", f"/tasks/{task}/cancel", json={})
    row = wait(harness, task)
    assert row["status"] == "cancelled" and row["answer"].startswith("word ") and time.monotonic() - began < 3


def test_stopping_while_a_question_is_open(server, model, harness, project):
    workspace = server.ok("POST", "/workspaces", json={"path": str(project)})
    model.answer = lambda r: {"tool": "run_command", "arguments": {"command": "ls"}}
    _, task = server.say("x", server.ok("POST", "/sessions", json={"workspace_id": workspace["id"]})["id"])
    server.events(task, until="approval")
    server.ok("POST", f"/tasks/{task}/cancel", json={})
    assert wait(harness, task)["status"] == "cancelled" and server.ok("GET", "/approvals") == {"approvals": []}


def test_edit_a_message_puts_the_rest_aside(server, model):
    model.answer = lambda r: "answer to " + last_text(r)
    session, first = server.say("one")
    server.events(first)
    server.events(server.say("two", session)[1])
    server.events(server.say("uno", session, replace=first)[1])
    assert [t["request"] for t in server.ok("GET", f"/sessions/{session}")["turns"]] == ["uno"]


def test_helpers_run_side_by_side_and_only_read(server, model, project):
    workspace = server.ok("POST", "/workspaces", json={"path": str(project), "mode": "auto"})
    names = []

    def answer(r):
        text = json.dumps(r["messages"])
        if "You are a helper" in text:
            names.append({t["function"]["name"] for t in r["tools"]})
            return "found by helper"
        return "both came back" if r["messages"][-1]["role"] == "tool" else {"tool": "delegate", "arguments": {"tasks": ["look at a", "look at b"]}}
    model.answer = answer
    session = server.ok("POST", "/sessions", json={"workspace_id": workspace["id"]})["id"]
    events = server.events(server.say("research", session)[1])
    assert [e["type"] for e in events].count("helper_finished") == 2 and events[-1]["data"]["answer"] == "both came back"
    assert all("read_file" in n and not n & {"write_file", "run_command", "delegate", "remember"} for n in names)
    assert len(server.ok("GET", f"/sessions/{session}")["turns"][0]["helpers"]) == 2


def test_images_memory_and_settings(server, model):
    picture = {"media_type": "image/png", "data": base64.b64encode(b"x").decode()}
    server.events(server.say("what is this", images=[picture])[1])
    assert "data:image/png;base64," in json.dumps(model.requests[-1]["messages"])
    server.ok("POST", "/sessions/x/messages", json={"text": "a", "images": [{"media_type": "text/html", "data": ""}]}, expect=(400, 404))
    server.ok("POST", "/memory", json={"key": "city", "content": "Lives in Bergen"})
    server.events(server.say("weather in my city")[1])
    assert "Lives in Bergen" in model.requests[-1]["messages"][0]["content"]
    settings = server.ok("PUT", "/settings/providers/cloud", json={"kind": "openai", "secret": "sk-top-secret"})
    assert "sk-top-secret" not in json.dumps(settings) and next(p for p in settings["providers"] if p["name"] == "cloud")["has_key"]
    server.ok("PUT", "/settings/providers/cloud", json={"kind": "openai", "base_url": "https://other.example"})
    assert config.get_secret("provider:cloud") is None        # the key does not follow to another address
    server.ok("PUT", "/settings/profiles/Far", json={"url": "http://harness.example.org"}, expect=(400,))


def test_a_remote_harness_through_the_local_one(server, model):
    """This server stands in for the remote one, reached through a connection profile."""
    server.ok("PUT", "/settings/profiles/Away", json={"url": str(server.base_url), "secret": "right-token"})
    assert server.get("/connect/Away" + BASE + "/info").json()["protocol"] == 1
    task = server.say("hi")[1]
    with server.stream("GET", f"/connect/Away{BASE}/tasks/{task}/events") as response:
        assert "event: finished" in response.read().decode()
    server.ok("PUT", "/settings/profiles/Away", json={"url": "http://127.0.0.1:1"})
    assert server.get("/connect/Away" + BASE + "/info").json()["error"]["code"] == "unreachable"
    assert config.get_secret("connection:Away") is None


def test_clear_problems(server, model, harness):
    model.answer = lambda r: 400
    _, task = server.say("x")
    assert server.events(task)[-1]["data"]["status"] == "failed"
    assert server.ok("PATCH", "/settings", json={"max_cost": 2.5, "prices": {"test/none": [1, 2]}})["max_cost"] == 2.5
    server.ok("PATCH", "/settings", json={"prices": {"test/none": [1]}}, expect=(400,))
    server.ok("PATCH", "/settings", json={"max_cost": True}, expect=(400,))
    assert server.ok("PATCH", "/settings", json={"max_cost": None})["max_cost"] is None
    # Numbers that cannot be stored or sent back, and empty values where a list or table belongs, are refused.
    for bad in ({"max_cost": float("inf")}, {"max_cost": float("nan")}, {"max_cost": -1}, {"prices": {"test/none": [float("inf"), 0]}},
                {"prices": {"test/none": [True, 1]}}, {"prices": None}, {"routes": None}, {"skill_sources": None}, {"local_only": None}):
        server.ok("PATCH", "/settings", content=json.dumps(bad), headers={"content-type": "application/json"}, expect=(400,))
    assert server.ok("GET", "/settings")["prices"] == {"test/none": [1, 2]}
    server.ok("GET", "/models")
    assert server.ok("GET", "/models")["default"] == "auto"
    server.ok("PATCH", "/settings", json={"default_model": "test/none"})
    assert server.ok("GET", "/models?agent=gone")["default"] == "test/none"
    _, task = server.say("x")
    assert "test/none is not available" in server.events(task)[-1]["data"]["reason"]
    server.ok("POST", "/workspaces", json={"path": "/"}, expect=(400,))
    assert server.ok("POST", "/sessions", json={"nope": 1}, expect=(400,))["error"]["code"] == "unknown_field"
    assert server.ok("GET", "/metrics")["cpu"] is not None


def test_the_last_event_arrives_when_the_task_ends_while_the_stream_opens(server, harness, monkeypatch):
    _, task = server.say("hello")
    stored = server.events(task)
    sent = []

    def without_the_last(task_id, after=0):
        threading.Timer(0.2, lambda: [tell(stored[-1]) for tell in list(harness._listeners.get(task_id, ()))]).start()
        sent.append(task_id)
        return stored[:-1]
    monkeypatch.setattr(harness.store, "events", without_the_last)
    assert server.events(task)[-1]["type"] == "finished" and sent == [task]


def test_local_only_never_reaches_a_remote_model(server, model, harness):
    harness.config.providers[0].local = False
    server.ok("PATCH", "/settings", json={"local_only": True})
    before = len(model.requests)
    for chosen in (None, "test/test-model"):
        assert server.events(server.say("x", **({"model": chosen} if chosen else {}))[1])[-1]["data"]["status"] == "failed"
    assert len(model.requests) == before
