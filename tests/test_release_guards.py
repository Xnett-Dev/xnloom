"""Synthetic checks for release boundaries. No external inference or credentials."""
import json
from array import array
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from conftest import BASE

from xnloom import config
from xnloom.cli import client, main
from xnloom.tools.code import search_code


@pytest.mark.parametrize("global_only,agent_only,local", [(True, False, False), (False, True, False), (True, True, True)])
def test_embedding_policy_at_call_time(server, harness, project, monkeypatch, global_only, agent_only, local):
    seen = []

    def spy(url, name, texts, key):
        seen.extend(texts)
        return [array("f", [1., 0.]) for _ in texts]

    monkeypatch.setattr("xnloom.server.runtime.embed", spy)
    workspace = server.ok("POST", "/workspaces", json={"path": str(project)})
    harness.config.embedding_model = "test/vector"
    harness.config.local_only = global_only
    harness._set_memory()
    harness.memory.save("user", "", "sample", "synthetic sample")
    harness.memory.save("session", "another", "sample", "outside scope")
    agent = config.AgentConfig(local_only=agent_only)
    session = harness.store.create_session(agent.name, workspace_id=workspace["id"])
    task = harness.store.create_task(session["id"], "sample")
    harness.config.provider("test").local = local
    # Keep chat selection local regardless of the embedding endpoint.
    from xnloom.routing.router import Model
    monkeypatch.setattr(harness, "models", lambda: ([Model("test", "chat", local=True)], []))
    _, host, _ = harness._prepare(task, session, agent, None)
    assert all("outside scope" not in t for t in seen)
    assert bool(seen) == local
    seen.clear()
    assert host.context.memory.search("synthetic", host.context.scope)
    assert bool(seen) == local
    seen.clear()
    result = search_code(host.context, "print")
    assert result["results"] and bool(seen) == local
    assert result["method"] == ("meaning" if local else "words")


def test_concurrent_edit_and_busy_rejection(server, harness):
    sid, first = server.say("original")
    server.events(first)
    active = harness.store.create_task(sid, "working")
    path = f"/sessions/{sid}/messages"
    payload = {"text": "replacement", "replace": first, "idempotency_key": "same"}
    server.ok("POST", path, json=payload, expect=(409,))
    assert [r["request"] for r in harness.store.turns(sid)] == ["original", "working"]
    harness.store.update("tasks", active["id"], status="completed")
    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(lambda _: server.post(BASE + path, json=payload).json()["id"], range(2)))
    assert ids[0] == ids[1]
    server.events(ids[0])
    assert server.ok("POST", path, json=payload)["repeated"]
    assert [r["request"] for r in harness.store.turns(sid)] == ["replacement"]


def test_approval_is_json_lines(capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    approval = dict(id="id", tool="write_file", where="here", arguments={}, reason="test")
    events = [{"type": "approval", "data": {"approval": approval}}, {"type": "finished", "data": {"status": "completed"}}]
    fake = SimpleNamespace(events=lambda task: events, call=lambda *args: None)
    main._follow(fake, "task", True)
    assert [json.loads(line) for line in capsys.readouterr().out.splitlines()] == events


def test_clean_eof_is_bounded(monkeypatch):
    monkeypatch.setattr(client.time, "sleep", lambda delay: None)
    fake = SimpleNamespace(prefix="", call=lambda *args: {"status": "running"}, http=SimpleNamespace(lines=lambda *a, **kw: (SimpleNamespace(is_error=False), [])))
    with pytest.raises(client.HarnessError, match="final result"):
        list(client.Client.events(fake, "task"))
    fake.call = lambda *args: {"status": "cancelled"}
    assert list(client.Client.events(fake, "task"))[-1]["data"]["status"] == "cancelled"


def test_provider_attempts_include_retries_and_use_the_active_provider(harness, monkeypatch):
    from xnloom.providers import transport
    from xnloom.server.runtime import _Host
    host = _Host(harness, {"id": "synthetic"}, None, {})
    harness.config.limits = {"per_minute": {"first": 3, "other": 2}}
    responses = iter([429, 200, 200, 200])
    monkeypatch.setattr(transport.httpx, "post", lambda *a, **kw: SimpleNamespace(status_code=next(responses)))
    for provider in ["first", "other", "unlimited"]:
        run = SimpleNamespace(target=SimpleNamespace(name=provider))
        host.call_model(run, lambda: transport.post("https://example.org"))
    assert {k: len(v) for k, v in harness.scheduler._calls.items()} == {"first": 2, "other": 1}
