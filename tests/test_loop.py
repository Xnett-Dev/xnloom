"""The agent loop against a scripted provider: what a run does when models and tools behave badly."""
import time

import httpx
import pytest

from xnloom.harness import verification
from xnloom.harness.loop import BudgetExceeded, Cancelled, Host, Limits, RunSpec, Target, context_overflow, run
from xnloom.harness.roles import ToolRoles
from xnloom.providers.base import AIProvider, ProviderError, ProviderResult, ToolCall
from xnloom.providers.transport import DEADLINE

READ = {"name": "read_file", "description": "Read", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "lines": {"type": "integer"}}}}
WRITE = {"name": "write_file", "description": "Write", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}


def say(text, stop="stop"):
    return ProviderResult(text, stop_reason=stop, assistant_message={"role": "assistant", "content": text}, input_tokens=10, output_tokens=5)


def use(*calls):
    calls = [ToolCall(f"c{i}", name, args) for i, (name, args) in enumerate(calls)]
    return ProviderResult("", calls, "tool_use", {"role": "assistant", "content": "", "tool_calls": [
        {"id": c.id, "function": {"name": c.name, "arguments": "{}"}} for c in calls]}, input_tokens=10, output_tokens=5)


def failing(status, message="server error"):
    response = httpx.Response(status, request=httpx.Request("POST", "http://model"), text=message)
    error = ProviderError(message)
    error.__cause__ = httpx.HTTPStatusError(message, request=response.request, response=response)
    return error


class Scripted(AIProvider):
    def __init__(self, *steps):
        self.steps, self.seen = list(steps), []

    def chat(self, *, system, messages, tools, model, max_tokens=4096, on_delta=None):
        self.seen.append({"messages": [dict(m) for m in messages], "tools": [t["name"] for t in tools]})
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            raise step
        if step.text and on_delta:
            on_delta("text", step.text)
        return step

    def tool_result_messages(self, calls, results):
        return [{"role": "tool", "tool_call_id": c.id, "content": r} for c, r in zip(calls, results)]


class Recorder(Host):
    def __init__(self, tool=lambda call: {"ok": True}):
        self.tool, self.calls, self.events, self.stop = tool, [], [], False

    def emit(self, event, **data):
        self.events.append((event, data))

    def cancelled(self):
        return self.stop

    def call_tool(self, call):
        self.calls.append((call.name, call.arguments))
        return self.tool(call)

    def names(self):
        return [name for name, _ in self.events]


def spec(provider, *, local=True, tools=(READ, WRITE), **kw):
    return RunSpec(Target(provider, "test", local=local), "You help.", [{"role": "user", "content": "Do it"}], list(tools), **kw)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("xnloom.harness.loop.time.sleep", lambda _s: None)


def test_tool_then_answer():
    host, provider = Recorder(), Scripted(use(("read_file", {"path": "a"})), say("It says hello."))
    result = run(spec(provider), host)
    assert (result.text, result.status, result.usage.model_calls) == ("It says hello.", "completed", 2)
    assert host.calls == [("read_file", {"path": "a"})]
    assert provider.seen[1]["messages"][-1]["role"] == "tool"


def test_small_model_slips_are_repaired_before_the_tool_runs():
    host = Recorder()
    run(spec(Scripted(use(("functions.Read-File", {"Path": "a", "lines": "20"})), say("Done reading."))), host)
    assert host.calls == [("read_file", {"path": "a", "lines": 20})]


def test_a_tool_that_is_not_offered_never_reaches_the_host():
    host = Recorder()
    result = run(spec(Scripted(use(("format_disk", {})), say("I cannot do that."))), host)
    assert host.calls == [] and result.tools[0]["status"] == "failed"


def test_a_run_that_repeats_itself_is_closed():
    provider = Scripted(use(("read_file", {"path": "same"})))
    host = Recorder()
    result = run(spec(provider), host)
    assert result.status == "partial" and "repeating" in result.reason
    assert len(host.calls) < 15 and provider.seen[-1]["tools"] == []


def test_a_claimed_change_is_sent_back_and_then_corrected():
    claim = "I have updated config.yml with the new port."
    host = Recorder()
    result = run(spec(Scripted(say(claim))), host)
    assert result.usage.model_calls == 2 and "No file was changed" in result.text and "discard" in host.names()


def test_a_real_change_is_not_questioned():
    result = run(spec(Scripted(use(("write_file", {"path": "config.yml"})), say("I have updated config.yml."))), Recorder())
    assert result.text == "I have updated config.yml." and result.usage.model_calls == 2


def test_a_refused_change_is_no_evidence():
    host = Recorder(lambda call: {"error": "The user said no", "status": "denied"})
    result = run(spec(Scripted(use(("write_file", {"path": "config.yml"})), say("I have updated config.yml."))), host)
    assert "No file was changed" in result.text and result.tools[0]["status"] == "denied"


@pytest.mark.parametrize("answer", [
    "Himmelen er no endra til solnedgang. Det nye bildet er lagra som `images/kajakk-2.png`.",
    "Bildet er lagret som images/kajakk.png.",
    "I have saved the picture as images/fjord.webp.",
    "The edited image has been saved: images/fjord-2.png",
])
def test_a_picture_claimed_without_an_image_tool_is_questioned(answer):
    from xnloom.harness import claims
    assert claims.unsupported(answer, [])
    assert not claims.unsupported(answer, [{"tool": "edit_image", "status": "executed"}])
    assert not claims.unsupported(answer, [{"tool": "generate_image", "status": "executed"}])
    assert claims.unsupported(answer, [{"tool": "edit_image", "status": "denied"}])


@pytest.mark.parametrize("answer", [
    "config.yml ble endret i går av deg.",
    "Bildet images/logo.png er laget av designeren.",
    "Skal jeg lagre bildet som images/kajakk.png?",
    "I can save it as images/kajakk.png if you want.",
])
def test_history_questions_and_offers_about_pictures_are_not_claims(answer):
    from xnloom.harness import claims
    assert not claims.unsupported(answer, [])


def test_busy_server_is_retried_then_the_fallback_answers():
    first, second = Scripted(failing(503)), Scripted(say("Hello from the second."))
    host = Recorder()
    result = run(spec(first, fallbacks=[Target(second, "second")]), host)
    assert result.text == "Hello from the second." and result.model == "second"
    assert len(first.seen) == 6 and "fallback" in host.names()


def test_no_model_at_all_is_an_error():
    with pytest.raises(ProviderError):
        run(spec(Scripted(failing(401, "bad key"))), Recorder())


def test_a_failed_call_after_work_reports_the_work():
    result = run(spec(Scripted(use(("read_file", {"path": "a"})), failing(400, "bad request"))), Recorder())
    assert result.status == "partial" and "read_file" in result.text


def test_tool_limit_applies_to_remote_models_only():
    calls = [use(("read_file", {"path": str(i)})) for i in range(5)]
    limits = Limits(tool_calls=3)
    changing = lambda call: {"text": call.arguments["path"] * 500}   # noqa: E731
    assert run(spec(Scripted(*calls, say("ok")), local=False, limits=limits), Recorder(changing)).status == "partial"
    assert run(spec(Scripted(*calls, say("ok")), limits=limits), Recorder(changing)).text == "ok"


def test_long_answer_is_continued_and_joined():
    assert run(spec(Scripted(say("One, ", "length"), say("two."))), Recorder()).text == "One, two."


def test_a_turn_cut_off_among_its_tool_calls_is_not_continued():
    cut = use(("read_file", {"path": "a"}))
    cut.text, cut.stop_reason = "Let me look at", "length"
    provider = Scripted(cut, say("never asked for"))
    result = run(spec(provider), Recorder())
    assert (result.status, result.text, len(provider.seen)) == ("partial", "Let me look at", 1)


def test_cancel_stops_before_the_next_tool():
    host = Recorder()
    host.tool = lambda call: setattr(host, "stop", True) or {"ok": True}
    with pytest.raises(Cancelled):
        run(spec(Scripted(use(("read_file", {"path": "a"}), ("write_file", {"path": "b"})))), host)
    assert host.calls == [("read_file", {"path": "a"})]


def test_old_results_are_shortened_inside_a_small_context():
    big = lambda call: {"text": call.arguments["path"] * 7000}   # noqa: E731
    provider = Scripted(*[use(("read_file", {"path": c})) for c in "abcdef"], say("ok"))
    task = spec(provider)
    task.target.context = 8192
    run(task, Recorder(big))
    last = [m["content"] for m in provider.seen[-1]["messages"] if m["role"] == "tool"]
    assert last[0].startswith("[trimmed") and not last[-1].startswith("[trimmed")


@pytest.mark.parametrize("extra", [0, 1])
def test_compaction_stops_on_the_exact_encoded_round_boundary(extra, monkeypatch):
    from copy import deepcopy
    from unittest.mock import Mock
    from xnloom.context import compaction

    text = 'é🙂"\t\n\\' * 400
    shared = {"type": "tool_result", "content": text}
    first = {"role": "user", "content": [shared, shared, {"type": "tool_result", "content": text}]}
    second = {"role": "tool", "content": text, "images": ["picture"]}
    last = {"role": "tool", "content": text}
    between = {"role": "assistant", "content": "next"}
    history = [first, between, second, between, last]
    expected = deepcopy(history)
    for block in expected[0]["content"]:
        block["content"] = compaction._trim(text)
    boundary = compaction.input_bound("system", expected, [READ])
    measure = Mock(wraps=compaction.input_bound)
    monkeypatch.setattr(compaction, "input_bound", measure)
    assert compaction.compact_history("system", history, [READ], at=boundary + 10, to=boundary - extra)
    assert measure.call_count == 1
    assert first == expected[0]
    assert second["content"] == (compaction._trim(text) if extra else text)
    assert last["content"] == text


def test_a_history_that_cannot_get_below_the_bound_is_not_cut_before_every_call(monkeypatch):
    # Writes stay in the history (calls are never shortened), so trimming results cannot reach the target: then the history
    # grows by a step before it is cut again, and the prefix the model server cached stays the same meanwhile.
    def write(n):
        return ProviderResult("", [ToolCall(f"w{n}", "write_file", {"path": f"a{n}"})], "tool_use", {
            "role": "assistant", "content": "", "tool_calls": [{"id": f"w{n}", "function": {"name": "write_file", "arguments": "x" * 2000}}]})

    def compactions():
        provider = Scripted(*[write(n) for n in range(40)], say("ok"))
        task = spec(provider)            # a local model whose context is not known: the bound is the fallback
        host = Recorder(lambda call: {"text": "r" * 1000})
        run(task, host)
        return host.names().count("compacted")
    now = compactions()
    monkeypatch.setattr("xnloom.harness.loop.Run.compact_at", lambda run, bound: bound)
    before = compactions()
    assert 1 <= now <= before // 3, (now, before)


def test_a_time_dependent_answer_without_a_source_is_marked():
    plan = verification.classify("What is the latest version of Fedora?")
    result = run(spec(Scripted(say("Fedora 45.")), verify=plan), Recorder())
    assert plan.mode == "verified" and result.verification["level"] == "high"


# -- a platform that embeds the loop: its own tools, names, limits and endings

SUBMIT = {"name": "submit", "description": "Hand in", "parameters": {"type": "object", "properties": {}}}


def test_the_final_tool_gets_a_closing_turn_when_the_calls_are_used_up():
    reads = [use(("read_file", {"path": str(i)})) for i in range(3)]
    provider = Scripted(*reads, use(("submit", {})), say("Handed in."))
    host = Recorder(lambda call: {"text": call.arguments.get("path", "") * 500})
    result = run(spec(provider, local=False, tools=(READ, SUBMIT), limits=Limits(tool_calls=2), final_tool="submit"), host)
    assert result.status == "completed" and [name for name, _ in host.calls] == ["read_file", "read_file", "submit"]
    assert provider.seen[3]["tools"] == ["submit"] and "Only submit is available" in provider.seen[3]["messages"][-1]["content"]
    other = run(spec(Scripted(*reads, *reads), local=False, tools=(READ, SUBMIT), limits=Limits(tool_calls=2), final_tool="submit"), Recorder())
    assert other.status == "partial" and "limit of 2" in other.reason


def test_a_repeating_run_keeps_only_its_final_tool():
    provider = Scripted(*[use(("read_file", {"path": "same"})) for _ in range(8)], use(("submit", {})), say("Handed in."))
    host = Recorder()
    result = run(spec(provider, tools=(READ, SUBMIT), final_tool="submit"), host)
    assert result.text == "Handed in." and host.calls[-1][0] == "submit" and provider.seen[-1]["tools"] == ["submit"]


def test_the_checks_go_by_the_hosts_own_tools_and_name():
    class Platform(Recorder):
        product = "Platform"

    roles = ToolRoles(edit=frozenset({"repo_edit"}), commit=frozenset({"repo_push"}), explore=frozenset({"look"}))
    edit = {"name": "repo_edit", "description": "Edit", "parameters": {"type": "object", "properties": {}}}
    done = run(spec(Scripted(use(("repo_edit", {})), say("I have updated config.yml.")), tools=(edit,), roles=roles), Platform())
    assert done.text == "I have updated config.yml."
    claimed = run(spec(Scripted(say("I have updated config.yml.")), tools=(edit,), roles=roles), Platform())
    assert "**Platform:** No file was changed" in claimed.text
    provider = Scripted(*[use(("repo_edit", {})) for _ in range(4)], say("ok"))
    run(spec(provider, tools=(edit,), roles=roles), Platform())
    assert "[Platform: no progress" in provider.seen[-1]["messages"][-1]["content"]


def test_a_host_sees_calls_to_tools_that_were_not_offered_and_its_errors_end_the_run():
    class Strict(Recorder):
        any_tool, tool_failures = True, ()

    host = Strict()
    run(spec(Scripted(use(("old_name", {})), say("ok"))), host)
    assert host.calls == [("old_name", {})]

    def broken(call):
        raise LookupError("the database is gone")

    with pytest.raises(LookupError):
        run(spec(Scripted(use(("read_file", {"path": "a"})), say("ok"))), Strict(broken))


def test_a_host_keeps_the_deadline_the_calls_and_the_waiting_itself():
    class Platform(Recorder):
        streams, waits = False, []

        def check(self, run, step):
            self.events.append((step, {"deadline": DEADLINE.get()}))

        def call_model(self, run, invoke):
            run.options["max_tokens"] = 77
            return invoke()

        def wait(self, run, seconds):
            self.waits.append(seconds)

    class Plain(Scripted):
        def chat(self, *, system, messages, tools, model, max_tokens):   # no on_delta: nothing is streamed
            assert max_tokens == 77
            return super().chat(system=system, messages=messages, tools=tools, model=model)

    host, token = Platform(), DEADLINE.set(time.monotonic() + 500)
    try:
        deadline = DEADLINE.get()
        steps = [failing(503), use(("read_file", {"path": "a"})), failing(503), failing(503)]
        limits = Limits(seconds=None, retries=(2, 2), retry_wait=(10, 3), retries_in_total=True)
        result = run(spec(Plain(*steps), limits=limits), host)
    finally:
        DEADLINE.reset(token)
    assert host.waits == [10, 20] and result.status == "partial"     # the third failure of the run is not retried
    assert [name for name, data in host.events if "deadline" in data] == ["call", "call", "tool", "call", "call"]
    assert all(data["deadline"] == deadline for _, data in host.events if "deadline" in data)


def test_a_host_can_take_failures_and_limits_as_errors():
    work = use(("read_file", {"path": "a"}))
    with pytest.raises(ProviderError):
        run(spec(Scripted(work, failing(400, "bad request")), keep_partial=False), Recorder())
    with pytest.raises(BudgetExceeded):
        run(spec(Scripted(work, work), local=False, limits=Limits(tool_calls=1), keep_partial=False), Recorder())


def test_only_a_size_refusal_shortens_the_history():
    assert context_overflow(failing(400, "This model's maximum context length is 32768 tokens"))
    assert not context_overflow(failing(429, "too many tokens per minute")) and not context_overflow(failing(500, "context window"))
    read = use(("read_file", {"path": "a"}))
    provider = Scripted(read, use(("read_file", {"path": "b"})), failing(400, "the request exceeds the available context size"), say("ok"))
    host = Recorder(lambda call: {"text": call.arguments["path"] * 7000})
    assert run(spec(provider), host).text == "ok"
    assert [data["cause"] for name, data in host.events if name == "retry"] == ["size"]
    assert provider.seen[-1]["messages"][2]["content"].startswith("[trimmed")


def test_text_written_before_a_tool_call_is_not_part_of_the_answer():
    result = run(spec(Scripted(say("Let me see, ", "length"), use(("read_file", {"path": "a"})), say("It says hello."))), Recorder())
    assert result.text == "It says hello."


def test_a_review_that_keeps_finding_new_things_is_not_stopped():
    search = {"name": "search_code", "description": "Search", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}
    steps = [use(("search_code", {"query": f"symbol_{n}"})) for n in range(90)]
    host = Recorder(lambda call: {"matches": [f"src/module_{len(host.calls)}.py:{len(host.calls)}: found here"]})
    result = run(spec(Scripted(*steps, say("Reviewed.")), tools=(search,)), host)
    assert result.text == "Reviewed." and len(host.calls) == 90
    assert not [data for name, data in host.events if name == "loop_detected"]


def test_searches_that_find_nothing_new_are_still_noticed():
    search = {"name": "search_code", "description": "Search", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}
    # Each search is different and answers at length, so only the exploring pattern can see that nothing new comes back.
    steps = [use(("search_code", {"query": f"symbol_{n}"})) for n in range(45)]
    host = Recorder(lambda call: {"query": call.arguments["query"], "matches": [], "note": "nothing found " * 40})
    run(spec(Scripted(*steps, say("Nothing.")), tools=(search,)), host)
    found = [data for name, data in host.events if name == "loop_detected"]
    assert [d["pattern"] for d in found] == ["exploring"] and "found nothing new" in found[0]["what"]


def test_parallel_reads_share_results_but_mutations_invalidate_them():
    read = ("read_file", {"path": "a"})
    other = ("read_file", {"path": "b"})
    write = ("write_file", {"path": "a"})
    host = Recorder()
    provider = Scripted(use(read, read, other), use(other, read), use(write), use(read), say("Done"))
    group = frozenset({"read_file"})
    run(spec(provider, parallel=group, cacheable=group, changes=frozenset({"write_file"})), host)
    assert host.calls.count(read) == 2 and host.calls.count(other) == 1 and host.calls.count(write) == 1
    assert [m["tool_call_id"] for m in provider.seen[1]["messages"] if m["role"] == "tool"] == ["c0", "c1", "c2"]


def test_a_failed_parallel_read_is_not_reused():
    read = ("read_file", {"path": "a"})
    host = Recorder(lambda _: {"error": "temporary failure"})
    group = frozenset({"read_file"})
    run(spec(Scripted(use(read, read), say("Unavailable")), parallel=group, cacheable=group), host)
    assert host.calls == [read, read]
