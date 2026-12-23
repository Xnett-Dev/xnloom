"""The command line as a user runs it, with its own background server; and MCP servers, local and broken."""
import json
import subprocess
import sys


SERVER = '''
from mcp.server.mcpserver import MCPServer
s = MCPServer("t")
@s.tool()
def add(a: int, b: int) -> str:
    """Add two numbers"""
    return str(a + b)
s.run()
'''


def test_from_nothing_to_an_answer(cli, model, project):
    assert "add a model provider" in cli("chat", "hi", expect=1).lower()
    assert "1 models" in cli("provider", "add", "mine", "--kind", "openai-compatible", "--url", model.url)
    cli("provider", "add", "ours", "--kind", "openai-compatible", "--url", "http://models.example.org/v1", "--local", expect=1)
    assert next(r for r in cli("provider").splitlines() if r.startswith("ours")).split()[3] == "local"
    cli("provider", "remove", "ours")
    assert "mine/test-model" in cli("models")
    assert "Hello from the model" in cli("chat", "hi")
    assert "Hello from the model" in cli("chat", given="from a pipe\n") and "from a pipe" in json.dumps(model.requests[-1])
    session = cli("sessions").split()[0]
    assert "Hello from the model" in cli("resume", session, "more") and "hi" in json.dumps(model.requests[-1]) + cli("sessions", "show", session)
    cli("memory", "add", "editor", "Uses Helix")
    assert json.loads(cli("memory", "export"))[0]["content"] == "Uses Helix"
    model.answer = lambda r: "ended" if r["messages"][-1]["role"] == "tool" else {"tool": "write_file", "arguments": {"path": "x", "content": "x"}}
    assert "nobody is there" in cli("chat", "write", "--folder", str(project)) and not (project / "x").exists()
    rows = [json.loads(line) for line in cli("chat", "--json", "x", "--folder", str(project)).splitlines()]
    assert any(r["type"] == "approval" for r in rows)
    assert rows[-1]["type"] == "finished" and not (project / "x").exists()
    assert "problem" not in cli("doctor")
    assert "bubblewrap" in cli("doctor") and "harness: Local Harness (this computer): xnloom 0" in cli("version")
    assert "no connection named 'gone'" in cli("--profile", "gone", "version")



def test_a_development_harness_is_one_connection_away(cli, tmp_path):
    """A second xnloom, such as a development build, beside the one in use: connect to it, see which answers, go back."""
    import os
    other = tmp_path / "development"
    server = subprocess.Popen([sys.executable, "-m", "xnloom", "serve", "--port", "0"], env={**os.environ, "XNLOOM_HOME": str(other), "PYTHONUNBUFFERED": "1"},
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        url = server.stdout.readline().split()[-1]
        token = next(json.loads(p.read_text())["token"] for p in other.rglob("*.json") if '"token"' in p.read_text())
        assert "Connected to Development, which calls itself Local Harness," in cli("connect", "Development", url, given=token + "\n")
        assert f"harness: Development ({url}): xnloom" in cli("version")
        cli("connect", "Local Harness")
        assert "harness: Local Harness (this computer)" in cli("version")
        assert f"harness: Development ({url})" in cli("--profile", "Development", "version")
    finally:
        server.terminate()
        server.wait(10)

def test_terminal_codes_from_a_model_are_removed(cli, model):
    cli("provider", "add", "mine", "--kind", "openai-compatible", "--url", model.url)
    model.answer = lambda r: "a\x1b]0;owned\x07b"
    assert "\x1b" not in cli("chat", "x")


def test_mcp_servers(cli, model, tmp_path):
    cli("provider", "add", "mine", "--kind", "openai-compatible", "--url", model.url)
    (tmp_path / "server.py").write_text(SERVER)
    cli("mcp", "add", "broken", "/no/such/program")
    shown = cli("mcp", "add", "sums", sys.executable, str(tmp_path / "server.py"))
    assert "connected" in shown and "add" in shown and "failed" in shown
    cli("chat", "x")
    assert "sums__add" in {t["function"]["name"] for t in model.requests[-1]["tools"]}


def test_an_mcp_tool_runs_after_approval(harness, model, tmp_path):
    from conftest import last_text, wait

    from xnloom import config
    (tmp_path / "server.py").write_text(SERVER)
    harness.config.mcp = [config.McpConfig("sums", [sys.executable, str(tmp_path / "server.py")])]
    model.answer = lambda r: "sum " + last_text(r) if r["messages"][-1]["role"] == "tool" else {"tool": "sums__add", "arguments": {"a": 2, "b": 40}}
    task = harness.submit(harness.store.create_session("assistant")["id"], "add")
    wait(harness, task["id"], "waiting")
    harness.answer(harness.approvals()[0]["id"], "allow")
    assert "42" in wait(harness, task["id"])["answer"]


def test_chat_mode_requires_local_confirmation_before_sending():
    from types import SimpleNamespace

    import pytest

    from xnloom.cli.main import HarnessError, _session, parser
    args = parser().parse_args(["chat", "--folder", ".", "--session-mode", "read", "hi"])
    client = SimpleNamespace(remote=True)
    with pytest.raises(HarnessError, match="new local chat"):
        _session(client, args)
    client.remote = False
    client.call = lambda *a: {"id": "test"}
    with pytest.raises(HarnessError, match="did not confirm"):
        _session(client, args)


def test_chat_mode_applies_to_one_session_only(cli, model, project):
    cli("provider", "add", "mine", "--kind", "openai-compatible", "--url", model.url)
    cli("workspace", "open", str(project), "--mode", "ask")
    model.answer = lambda r: "Done" if r["messages"][-1]["role"] == "tool" else {
        "tool": "write_file", "arguments": {"path": "result", "content": "written"}}
    cli("chat", "--folder", str(project), "--session-mode", "edit", "write")
    assert (project / "result").read_text() == "written"
    assert "Read and edit files freely" in model.requests[0]["messages"][0]["content"]
    assert "ask" in cli("workspace")
    model.answer = lambda r: "Done" if r["messages"][-1]["role"] == "tool" else {
        "tool": "write_file", "arguments": {"path": "blocked", "content": "blocked"}}
    cli("chat", "--folder", str(project), "--session-mode", "read", "write")
    assert not (project / "blocked").exists()
    assert "search for the specific term" in model.requests[-1]["messages"][0]["content"]
    assert "ask" in cli("workspace")
    for options in [[], ["--folder", str(project), "--session", "a"], ["--folder", str(project), "--no-folder"]]:
        assert "requires a new local chat" in cli("chat", *options, "--session-mode", "auto", "write", expect=1)


def test_chat_works_in_the_folder_it_is_started_in(cli, model, tmp_path):
    cli("provider", "add", "mine", "--kind", "openai-compatible", "--url", model.url)

    def workspace(*extra):
        rows = [json.loads(line) for line in cli("chat", "--json", *extra, "x").splitlines() if line.startswith("{")]
        context = next(r for r in rows if r["type"] == "context")
        return context.get("data", context)["where"].get("workspace")

    assert workspace() == str(tmp_path)
    assert not workspace("--no-folder")


def test_sessions_live_in_the_harness_and_are_managed_from_the_command_line(cli, model, project):
    cli("provider", "add", "mine", "--kind", "openai-compatible", "--url", model.url)
    made = cli("session", "new", "Research", "--folder", str(project)).split()[0]
    assert "Research" in cli("session") and "idle" in cli("session", "list")
    cli("chat", "--session", made, "hi")
    info = cli("session", "info", "research")
    assert "completed" in info and str(project) in info and "20 out" in info
    cli("session", "rename", made, "Deep", "research")
    assert "Deep research" in cli("session")
    assert "not working" in cli("session", "stop", made)
    assert "0 clients detached" in cli("session", "detach", made)
    assert "Nothing runs now." in cli("ps") and "At most 4 tasks at once, 1 per local model" in cli("ps")
    assert "no session is called 'nothing'" in cli("session", "info", "nothing", expect=1)
    assert "Saved dev: 1 session." in cli("workspace", "save", "dev", "--session", made)
    listed = cli("workspace", "list")
    assert "dev  1 session" in listed and "project  /" in listed
    restored = cli("workspace", "restore", "dev", "--print")
    assert "Deep research" in restored and "Nothing is started" in restored and len(model.requests) == 1
    assert "Open: project" in cli("workspace", "open", str(project), "--mode", "edit") and "edit" in cli("workspace")


def test_stop_returns_once_the_server_has_ended():
    from xnloom.server import local
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert not local.ended(process.pid, seconds=0.2)
        process.terminate()
        assert local.ended(process.pid, seconds=5)      # a child not yet waited for is gone all the same
    finally:
        process.kill()
        process.wait()
