"""Offline performance checks, including the CLI and its separate Core process."""
import json
import os
import ssl
import subprocess
import sys
import time
from pathlib import Path

import pytest

from xnloom import config
from xnloom.providers import transport
from xnloom.server import local
from xnloom.skills import engine


def test_safe_yaml_loaders_agree_on_bundled_skills_and_profiles(monkeypatch):
    import yaml

    from xnloom.routing import profiles
    skills = engine.load(engine.ROOT)
    models = profiles.read(profiles.BUILT_IN)
    assert skills and models[0]
    with pytest.raises(engine.SkillError):
        engine.parse("---\nname: !!python/object:builtins.dict {}\n---\ntext")
    monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    assert engine.load(engine.ROOT) == skills
    assert profiles.read(profiles.BUILT_IN) == models
    with pytest.raises(engine.SkillError):
        engine.parse("---\nname: !!python/object:builtins.dict {}\n---\ntext")


def test_settings_without_web_client(home):
    config.save(config.Config(search="brave"))
    subprocess.run([sys.executable, "-c", "import sys; from xnloom import config; "
                    "assert config.load().search == 'brave'; assert 'httpx' not in sys.modules"], check=True)


def test_empty_and_disabled_mcp_need_no_event_loop(monkeypatch):
    from xnloom.mcp import client
    monkeypatch.setattr(client.asyncio, "new_event_loop", lambda: pytest.fail("unexpected MCP worker"))
    mcp = client.McpTools()
    mcp.use([])
    mcp.use([config.McpConfig("example", ["example"], enabled=False)])
    assert mcp.status() == [] and mcp.tools() == []
    mcp.close()


def test_prompt_index_is_built_once(monkeypatch):
    calls = []
    original = engine._stems
    monkeypatch.setattr(engine, "_stems", lambda word: calls.append(word) or original(word))
    skills = [{"name": f"s-{i}", "mode": "auto", "triggers": [trigger]}
              for i, trigger in enumerate(["container", "playbook", "check mode", "port", ".env", "restart"])]
    result = engine.choose(skills, "kontaineren playbooken check mode support .env restaurant", None, max_full=6)
    assert [s["name"] for s in result["full"]] == ["s-0", "s-1", "s-2", "s-4"]
    assert calls and len(calls) == len(set(calls))


def test_only_direct_loopback_http_skips_the_ca_file(monkeypatch):
    monkeypatch.setattr(transport, "getproxies", lambda: {})
    options = {}
    transport._direct_http("http://127.0.0.1:8080/v1", options)
    assert options["verify"].check_hostname and options["verify"].verify_mode == ssl.CERT_REQUIRED
    for url in ("https://localhost:8080", "http://localhost:8080@example.org", "http://example.org:8080"):
        options = {}
        transport._direct_http(url, options)
        assert not options
    for options in ({"follow_redirects": True}, {"verify": True}, {"proxy": "http://proxy.example"}):
        before = options.copy()
        transport._direct_http("http://localhost:8080", options)
        assert options == before
    monkeypatch.setattr(transport, "getproxies", lambda: {"http": "http://proxy.example"})
    options = {}
    transport._direct_http("http://localhost:8080", options)
    assert not options


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="uses Linux process accounting")
def test_runtime_sample(cli, model, record_property):
    import resource

    def cpu(pid):
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        ticks = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[11:13] if pid else []
        return 1000 * (usage.ru_utime + usage.ru_stime + sum(map(int, ticks)) / os.sysconf("SC_CLK_TCK"))

    config.save(config.Config(providers=[config.ProviderConfig("test", "openai-compatible", model.url)]))
    metrics = {}
    pid = None
    for label in ("cold", "warm"):
        start, before = time.perf_counter(), cpu(pid)
        assert "Hello from the model" in cli("chat", "--no-folder", "Hello")
        elapsed = time.perf_counter() - start
        current = local.running()["pid"]
        assert pid is None or pid == current
        pid = current
        metrics[label + "_ms"] = round(elapsed * 1000, 1)
        metrics[label + "_cpu_ms"] = round(cpu(pid) - before, 1)
    assert len(model.requests) == 2
    metrics["core_rss_kib"] = int(Path(f"/proc/{pid}/status").read_text().split("VmRSS:")[1].split()[0])
    print(json.dumps(metrics))
    for key, value in metrics.items():
        record_property(key, value)
        if limit := os.environ.get("XNLOOM_MAX_" + key.upper()):
            assert value <= float(limit), (key, value, limit)


@pytest.mark.parametrize("command", ["tui", "serve"])
def test_shortcuts_follow_parser_defaults(monkeypatch, command):
    from xnloom.cli import main

    seen = []
    monkeypatch.setattr(main, command, lambda args: seen.append(vars(args)))
    main.main([command])
    assert seen == [vars(main.parser().parse_args([command]))]


@pytest.mark.parametrize("options", [
    ["--no-folder", "hello"], ["--folder", ".", "--session-mode", "read", "--json", "--", "-message"],
    ["--agent", "helper", "--model", "test/example", "--image", "image.png", "--session", "abc", "explain"],
])
def test_chat_parser_has_the_same_defaults_and_options(options):
    from xnloom.cli import main
    args = ["chat", *options]
    assert vars(main.parser(chat_only=True).parse_args(args)) == vars(main.parser().parse_args(args))


def test_cold_client_does_not_need_http_until_the_server_starts(home):
    subprocess.run([sys.executable, "-c", "import sys; import xnloom.cli.main; "
                    "assert 'xnloom.loopback' not in sys.modules"], check=True)


@pytest.mark.skipif(os.name != "posix", reason="SIGTERM is handled by Uvicorn on POSIX")
def test_stop_and_restart_do_not_reuse_stale_discovery(cli, home, model):
    config.save(config.Config(providers=[config.ProviderConfig("test", "openai-compatible", model.url)]))
    for attempt in range(2):
        assert "Hello from the model" in cli("chat", "--no-folder", f"hello {attempt}")
        assert local.running() is not None
        assert "Stopped." in cli("stop")
        assert not (home / "server.json").exists()


def test_old_server_keeps_the_replacement_address(tmp_path):
    note = tmp_path / "server.json"
    note.write_text("new")
    local._forget(note, "old")
    assert note.read_text() == "new"
    local._forget(note, "new")
    local._forget(note, "new")
    assert not note.exists()


def test_server_and_core_share_one_settings_read(home, monkeypatch):
    import uvicorn
    from unittest.mock import Mock

    settings = config.Config()
    load = Mock(return_value=settings)
    monkeypatch.setattr(config, "load", load)
    monkeypatch.setattr(local, "_warm", lambda harness: None)
    monkeypatch.setattr(uvicorn.Server, "run", lambda server, sockets: None)
    from xnloom.server import app
    create = Mock(wraps=app.create_app)
    monkeypatch.setattr(app, "create_app", create)
    local.serve(announce=lambda *_: None)
    core = create.call_args.args[0]
    try:
        load.assert_called_once_with()
        assert core.config is settings
        assert settings.network == {}
    finally:
        core.close()
