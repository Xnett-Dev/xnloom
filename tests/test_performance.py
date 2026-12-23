"""What a model call measured: by the model server where it says, else by the harness's own clock; never an estimate."""
import threading
import time

from test_loop import READ, Recorder, Scripted, failing, say, use

from xnloom.harness.loop import Limits, RunSpec, Target, run
from xnloom.providers.base import server_timings


def measured(events):
    return [data for kind, data in events if kind == "measured"]


def test_the_servers_own_times_are_used_and_named():
    answer = say("Done")
    answer.output_tokens, answer.timings = 40, server_timings(1500, 50, 800, prompt_n=400)
    host = Recorder()
    run(RunSpec(Target(Scripted(answer), "m", "lab", local=True), "", [{"role": "user", "content": "hi"}], []), host)
    [call] = measured(host.events)
    assert call["gen_tps"] == 50.0 and call["gen_source"] == "server"        # 40 tokens in 800 ms
    assert call["prompt_tps"] == 8000.0 and call["prompt_ms"] == 50 and call["load_ms"] == 1500
    assert call["status"] == "ok" and call["input_tokens"] == 10 and call["pieces"] == 1 and call["ttft_ms"] is not None
    assert "cost" not in call      # a local model costs nothing but time


def test_without_the_servers_times_nothing_is_guessed():
    host = Recorder()
    host.streams = False      # no pieces arrive, so there is no first and last piece to measure between
    run(RunSpec(Target(Scripted(say("Done")), "m", "lab"), "", [{"role": "user", "content": "hi"}], []), host)
    [call] = measured(host.events)
    assert call["gen_tps"] is None and call["gen_source"] is None and call["ttft_ms"] is None and "prompt_tps" not in call


def test_a_remote_call_has_its_cost_from_the_price_and_a_failed_call_is_measured_too():
    answer = say("Done")
    answer.input_tokens, answer.output_tokens = 1_000_000, 100_000
    host = Recorder()
    target = Target(Scripted(failing(400), answer), "m", "cloud", local=False, price=(3.0, 15.0))
    run(RunSpec(target, "", [{"role": "user", "content": "hi"}], [], fallbacks=[target]), host)
    failed, done = measured(host.events)
    assert failed["status"] == "error" and "input_tokens" not in failed
    assert done["status"] == "ok" and done["cost"] == 4.5      # 3 dollars for the input, 1.50 for the output


def test_the_harness_time_leaves_out_tools_and_questions():
    def slow(call):
        time.sleep(0.4)    # a tool, or a person deciding: not the harness's own time
        return {"ok": True}
    host = Recorder(tool=slow)
    run(RunSpec(Target(Scripted(use(("read_file", {"path": "a"})), say("Done")), "m", "lab"), "", [{"role": "user", "content": "hi"}], [READ],
                limits=Limits()), host)
    first, second = measured(host.events)
    assert second["harness_ms"] < 200 and first["harness_ms"] < 200


def test_the_history_keeps_every_call_and_tells_the_usual_speed(server, model, harness, monkeypatch):
    # Completed tasks retain the answer, not its deltas. Start each response only once the live listener
    # has taken its initial history snapshot, even on a busy runner with an instant model.
    subscribed = threading.Event()
    history = harness.store.events

    def snapshot(task_id, after=0):
        events = history(task_id, after)
        subscribed.set()
        return events

    def answer(request):
        assert subscribed.wait(10)
        return ["Hel", "lo ", "the", "re"]

    monkeypatch.setattr(harness.store, "events", snapshot)
    model.timings = {"prompt_n": 80, "prompt_ms": 40.0, "predicted_n": 20, "predicted_ms": 400.0}
    model.answer = answer
    for _ in range(2):
        subscribed.clear()
        _, task = server.say("hello")
        events = server.events(task)
        assert sum(e["data"].get("pieces", 0) for e in events if e["type"] == "delta") == 4
        assert events[-1]["data"]["answer"] == "Hello there"
    calls = [e["data"] for e in events if e["type"] == "measured"]
    assert len(calls) == 1 and calls[0]["gen_tps"] == 50.0 and calls[0]["prompt_tps"] == 2000.0 and calls[0]["where"] == "this computer"
    assert calls[0]["average_tps"] == 50.0 and calls[0]["average_of"] == 2
    assert calls[0]["pieces"] == 4
    assert events[-1]["data"]["details"]["calls"][0]["gen_tps"] == 50.0
    found = server.ok("GET", "/performance")
    [row] = found["models"]
    assert row["model"] == "test/test-model" and row["calls"] == 2 and row["gen_tps"] == 50.0 and row["failed"] == 0
    assert len(found["calls"]) == 2 and found["calls"][0]["request_class"]
    assert server.ok("GET", "/performance", params={"model": "other/model"}) == {"models": [], "calls": []}
    server.ok("GET", "/performance", params={"limit": "0"}, expect=(400,))
    assert "performance" in server.ok("GET", "/info")["capabilities"]


def test_a_deleted_session_leaves_its_measurements(server, model):
    session, task = server.say("hello")
    server.events(task)
    server.ok("DELETE", f"/sessions/{session}")
    assert server.ok("GET", "/performance")["models"][0]["calls"] == 1      # numbers only: no text of the conversation is kept


def test_the_command_line_lists_the_models(cli, model):
    cli("provider", "add", "test", "--kind", "openai-compatible", "--url", model.url)
    cli("chat", "hello")
    shown = cli("performance")
    assert "test/test-model" in shown and "Tokens/s" in shown
    assert "ok" in cli("performance", "--model", "test/test-model")


def test_an_old_model_list_is_used_at_once_and_asked_for_again_meanwhile(harness, monkeypatch):
    """A platform with many models can take a second to list them: a request does not wait for that once a list is known."""
    from xnloom.server import runtime
    kind = type(harness.config.providers[0].connect())
    real, asked = kind.models, []

    def slow(self):
        asked.append(self)
        time.sleep(0.5)
        return real(self)
    monkeypatch.setattr(kind, "models", slow)
    assert harness.models()[0] and len(asked) == 1          # nothing known yet: the first one waits
    monkeypatch.setattr(runtime, "MODELS_FRESH", 0)
    began = time.monotonic()
    found, problems = harness.models()
    assert found and not problems and time.monotonic() - began < 0.3
    until = time.monotonic() + 5
    while len(asked) < 2 and time.monotonic() < until:
        time.sleep(0.02)
    assert len(asked) == 2


def test_a_provider_that_did_not_answer_is_asked_again_once_a_minute_not_at_every_request(harness, monkeypatch):
    from xnloom.config import ProviderConfig
    harness.config.providers.append(ProviderConfig("down", "openai-compatible", "http://127.0.0.1:9/v1"))
    harness.save_config()
    kind = type(harness.config.providers[0].connect())
    real, asked = kind.models, []
    monkeypatch.setattr(kind, "models", lambda self: asked.append(self._base_url) or real(self))
    assert "down" in harness.models()[1]
    assert "down" in harness.models()[1]
    assert asked.count("http://127.0.0.1:9/v1") == 1


def test_an_address_is_never_sent_the_key_given_for_another(harness, monkeypatch):
    """A provider's address and key are changed together under the harness's lock, as Api.put_row does; whoever connects
    meanwhile (a model list asked for in the background, say) waits, and gets the new address with the new key."""
    import threading
    from dataclasses import replace as changed

    from xnloom import config as configuration
    row = harness.config.providers[0]
    configuration.set_secret(f"provider:{row.name}", "old key")
    begun, got = threading.Event(), []

    def change():
        with harness._lock:
            begun.set()
            configuration.set_secret(f"provider:{row.name}", "new key")
            time.sleep(0.3)
            harness.config.providers[0] = changed(row, base_url="http://127.0.0.1:9/v1")
    worker = threading.Thread(target=change)
    worker.start()
    begun.wait(5)
    monkeypatch.setattr(configuration.ProviderConfig, "connect", lambda self: got.append((self.base_url, configuration.get_secret(f"provider:{self.name}"))))
    harness.connect(row.name)
    worker.join()
    assert got == [("http://127.0.0.1:9/v1", "new key")]


def test_the_monitor_counts_today_and_tells_the_health_of_each_part(server, harness, model):
    model.timings = {"prompt_n": 80, "prompt_ms": 40.0, "predicted_n": 20, "predicted_ms": 400.0}
    model.answer = lambda r: ["Hel", "lo"]
    _, task = server.say("hello")
    server.events(task)
    harness.store.add_event(task, "tool_finished", {"id": 1, "tool": "read_file", "status": "executed"})
    harness.store.add_event(task, "tool_finished", {"id": 2, "tool": "run_command", "status": "denied"})
    found = server.ok("GET", "/activity")
    assert found["today"]["calls"] == 1 and found["today"]["output_tokens"] > 0 and found["today"]["remote_calls"] == 0
    assert found["today"]["cost"] is None       # nothing priced: no cost, rather than $0 that nobody measured
    assert found["speeds"][-1][1] == 50.0 and found["average_tps"] == 50.0
    work = found["activity"]
    assert work["sessions"] == 1 and work["running"] == 0 and work["tools_today"] == 2 and work["tools_failed_today"] == 1
    assert work["models_loaded"] is None and work["mcp_servers"] == 0     # the test model server does not say what it holds
    assert found["learning"]["engine"] is False and found["learning"]["facts"] == 0
    health = {h["key"]: h["state"] for h in found["health"]}
    assert health["harness"] == "ok" and health["providers"] == "ok" and health["mcp"] == "off" and health["learning"] == "off"
    assert set(health) == {"harness", "memory", "providers", "router", "skills", "tools", "mcp", "learning"}
    assert found["resources"]["disk_total"] > 0 and "activity" in server.ok("GET", "/info")["capabilities"]
