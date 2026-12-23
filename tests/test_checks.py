"""Check before done: a run that changed files has the project's tests run before its answer, as the folder allows."""
import json
import os

import pytest
from conftest import last_text

from xnloom import __version__

CALC = {"calc.py": "def add(a, b):\n    return a + b\n", "tests/__init__.py": "",
        "tests/test_calc.py": "import unittest\n\nfrom calc import add\n\n\nclass Add(unittest.TestCase):\n    def test_add(self):\n"
                              "        self.assertEqual(add(2, 3), 5)\n"}
BROKEN = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
RULE = "run:python3 -m unittest"


@pytest.fixture
def calc(tmp_path):
    folder = tmp_path / "calc"
    for name, text in CALC.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    return folder


def session_in(server, harness, folder, mode="edit", rules=()):
    workspace = server.ok("POST", "/workspaces", json={"path": str(folder), "mode": mode})
    if rules:
        harness.store.update("workspaces", workspace["id"], rules=json.dumps(list(rules)))
    return server.ok("POST", "/sessions", json={"workspace_id": workspace["id"]})["id"]


def script(*steps):
    """The model's turns in order: a tool call, or the text of an answer. A note of xnloom's is answered by the steps after "NOTE"."""
    def answer(request):
        turns = [m for m in request["messages"] if m["role"] == "assistant"]
        return steps[len(turns)] if len(turns) < len(steps) else "out of steps"
    return answer


def write(content):
    return {"tool": "write_file", "arguments": {"path": "calc.py", "content": content}}


def test_failing_tests_send_the_model_back_once_and_the_fix_is_reported(server, model, harness, calc):
    model.answer = script(write(BROKEN), "Done.", write(FIXED), "Fixed it: add adds again.")
    session = session_in(server, harness, calc, rules=[RULE])
    _, task = server.say("change add", session)
    events = server.events(task)
    note = next(r for r in model.requests if "they fail" in last_text(r))
    assert "python3 -m unittest" in last_text(note) and "FAILED" in last_text(note)
    checks = [e["data"] for e in events if e["type"] == "answer_check"]
    assert [c["check"] for c in checks] == ["tests", "tests", "tests"]
    runs = [e["data"] for e in events if e["type"] == "tool_finished" and e["data"].get("check") == "tests"]
    assert [json.loads(r["output"])["exit_code"] for r in runs] == [1, 0]
    end = events[-1]["data"]
    assert end["answer"] == "Fixed it: add adds again." and calc.joinpath("calc.py").read_text() == FIXED
    tests = end["details"]["checks"]["tests"]
    assert tests["status"] == "passed" and tests["fixed"] and tests["rounds"] == 2 and tests["by"] == "xnloom"
    assert end["details"]["outcome"] == {"answer": "answered", "verification": "tests_passed"}


def test_tests_that_still_fail_are_said_in_the_answer(server, model, harness, calc):
    model.answer = script(write(BROKEN), "Done.", "I could not find the cause.")
    session = session_in(server, harness, calc, rules=[RULE])
    end = server.events(server.say("change add", session)[1])[-1]["data"]
    assert end["answer"].startswith("I could not find the cause.") and "the project's tests still fail" in end["answer"]
    assert end["details"]["checks"]["tests"]["status"] == "failed" and len(model.requests) == 3
    assert end["details"]["outcome"] == {"answer": "answered", "verification": "tests_failed"}


def test_the_tests_are_asked_about_like_any_command(server, model, harness, calc):
    model.answer = script(write(FIXED + "\n"), "Done.")
    session = session_in(server, harness, calc)
    _, task = server.say("tidy add", session)
    asked = server.events(task, until="approval")[-1]["data"]["approval"]
    assert asked["tool"] == "run_command" and asked["arguments"]["command"] == "python3 -m unittest"
    assert "checks the change with the project's tests" in asked["reason"]
    server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "deny"})
    end = server.events(task)[-1]["data"]
    assert end["answer"].startswith("Done.") and "were not run: The user did not allow this" in end["answer"]
    assert end["details"]["checks"]["tests"]["status"] == "not_run"


@pytest.mark.parametrize("suffix", ["", pytest.param(" 2>&1", marks=pytest.mark.skipif(os.name != "posix", reason="POSIX redirect"))])
def test_tests_the_model_ran_after_its_change_are_not_run_again(server, model, harness, calc, suffix):
    run = {"tool": "run_command", "arguments": {"command": "python3  -m unittest" + suffix}}
    model.answer = script(write(FIXED + "\n"), run, "Done, the tests pass.")
    session = session_in(server, harness, calc, rules=[RULE])
    _, task = server.say("tidy add", session)
    if suffix:
        # Redirection needs a one-time decision even when the plain command has a rule.
        asked = server.events(task, until=("approval", "finished"))[-1]["data"]["approval"]
        assert asked["tool"] == "run_command" and asked["arguments"] == run["arguments"]
        assert asked["rule"] is None
        server.ok("POST", f"/approvals/{asked['id']}", json={"decision": "allow"})
    events = server.events(task)
    assert not [e for e in events if e["type"] == "answer_check"]
    assert events[-1]["data"]["details"]["checks"]["tests"] == {"status": "passed", "command": "python3 -m unittest", "by": "assistant", "rounds": 0}


def test_later_commands_invalidate_an_earlier_pass(server, model, harness, calc):
    run = {"tool": "run_command", "arguments": {"command": "python3 -m unittest"}}
    later = {"tool": "run_command", "arguments": {"command": "python3 -c 'print(1)'"}}
    model.answer = script(write(FIXED + "\n"), run, later, "Done.")
    session = session_in(server, harness, calc, rules=[RULE, "run:" + later["arguments"]["command"]])
    events = server.events(server.say("tidy add", session)[1])
    assert len([e for e in events if e["type"] == "answer_check" and e["data"]["check"] == "tests"]) == 1
    assert events[-1]["data"]["details"]["checks"]["tests"]["status"] == "passed"


def test_no_check_without_a_change_or_when_it_is_off(server, model, harness, calc):
    model.answer = script({"tool": "read_file", "arguments": {"path": "calc.py"}}, "It adds.")
    session = session_in(server, harness, calc, rules=[RULE])
    end = server.events(server.say("what does add do", session)[1])[-1]["data"]
    assert "checks" not in end["details"]
    server.ok("PATCH", "/settings", json={"check_tests": False})
    model.answer = script(write(BROKEN), "Done.")
    end = server.events(server.say("break it", session)[1])[-1]["data"]
    assert end["answer"] == "Done." and "checks" not in end["details"]
    assert server.ok("GET", "/settings")["check_tests"] is False
    server.ok("PATCH", "/settings", json={"check_seconds": 5}, expect=(400,))


def test_an_answer_without_the_requested_change_is_unverified(server, model, harness, project):
    model.answer = script("You can make that file with a text editor.")
    session = session_in(server, harness, project)
    _, task = server.say("Create result.txt containing ready and verify the file", session)
    end = server.events(task)[-1]["data"]
    core = server.ok("GET", "/info")["core"]
    assert core["version"] == __version__ and len(bytes.fromhex(core["sha256"])) == 32
    assert any(tool["function"]["name"] == "write_file" for tool in model.requests[0]["tools"])
    assert end["status"] == "completed" and not (project / "result.txt").exists()
    assert end["details"]["outcome"] == {"answer": "answered", "verification": "unverified"}
    assert end["details"]["core"] == core
    assert server.ok("GET", f"/tasks/{task}")["details"] == end["details"]


def test_a_project_without_tests_is_said_to_have_none(server, model, harness, project):
    model.answer = script({"tool": "write_file", "arguments": {"path": "main.py", "content": "print('two')\n"}}, "Done.")
    session = session_in(server, harness, project, mode="edit")
    end = server.events(server.say("print two", session)[1])[-1]["data"]
    assert end["answer"] == "Done." and end["details"]["checks"]["tests"]["status"] == "none"


def test_fix_guidance_precedes_edits_and_only_applies_to_the_current_request(server, model, harness, project):
    session = session_in(server, harness, project)
    model.answer = script("I need more detail.")
    end = server.events(server.say("Fix the incorrect discount at the threshold.", session)[1])[-1]["data"]
    first = model.requests[0]["messages"][0]["content"]
    assert "smallest change" in first and "both sides of the boundary" in first
    assert "incorrect discount" not in first
    assert len(model.requests) == 1 and end["details"]["outcome"]["verification"] == "unverified"
    server.events(server.say("Explain the prefix on this field.", session)[1])
    assert "smallest change" not in model.requests[-1]["messages"][0]["content"]


def test_line_counts_work_in_a_read_only_session_without_a_shell(server, model, harness, project):
    (project / "events.txt").write_text("quiet\n" * 500 + "alert north\nalert south\nalert south\n")
    session = session_in(server, harness, project, mode="read")
    model.answer = script({"tool": "count_lines", "arguments": {"path": "events.txt", "contains": "alert",
                                                               "groups": ["north", "south"]}}, "north 1, south 2")
    end = server.events(server.say("How many alerts per area are in events.txt?", session)[1])[-1]["data"]
    assert end["status"] == "completed" and len(model.requests) == 2
    result = json.loads(last_text(model.requests[-1]))
    assert result == {"path": "events.txt", "lines": 503, "matched": 3, "counts": {"north": 1, "south": 2}}


def test_line_counts_are_scoped_to_the_request_and_allowed_tools(server, model, harness, project):
    session = session_in(server, harness, project)
    server.ok("PATCH", f"/sessions/{session}", json={"settings": {"mode": "read"}})
    for question, offer in [("Tell me about the project.", False), ("How many lines are in the log?", True),
                            ("Tell antall linjer med advarsler.", True), ("Explain the output.", False)]:
        server.events(server.say(question, session)[1])
        names = {t["function"]["name"] for t in model.requests[-1]["tools"]}
        assert ("count_lines" in names) is offer
        assert ("count_lines" in model.requests[-1]["messages"][0]["content"]) is offer
        assert ("Read named files directly" in model.requests[-1]["messages"][0]["content"]) is not offer
    server.ok("PATCH", f"/sessions/{session}", json={"settings": {"tools": ["read_file"]}})
    server.events(server.say("Count the lines.", session)[1])
    assert "count_lines" not in {t["function"]["name"] for t in model.requests[-1]["tools"]}


def test_fix_guidance_respects_session_mode_and_tool_limits(server, model, harness, project):
    session = session_in(server, harness, project)
    for settings, suggest in [({"mode": "read"}, False), ({"mode": "edit", "tools": ["read_file"]}, False),
                              ({"tools": ["edit_file"]}, True)]:
        server.ok("PATCH", f"/sessions/{session}", json={"settings": settings})
        server.events(server.say("Fiks feilen i beregningen.", session)[1])
        system = model.requests[-1]["messages"][0]["content"]
        assert ("smallest change" in system) is suggest
        assert "both sides of the boundary" not in system


def test_fix_guidance_is_added_when_the_user_allows_opening_a_folder(server, model, project):
    model.answer = script({"tool": "open_folder", "arguments": {"path": str(project)}}, "Ready.")
    _, task = server.say("Fix the calculation in this project.")
    approval = server.events(task, until="approval")[-1]["data"]["approval"]
    assert "smallest change" not in model.requests[0]["messages"][0]["content"]
    server.ok("POST", f"/approvals/{approval['id']}", json={"decision": "allow"})
    server.events(task)
    assert "smallest change" in json.loads(last_text(model.requests[-1]))["guidance"]


def test_new_code_prompts_for_boundary_assertions_once_without_verifying_the_answer(server, model, harness, tmp_path):
    def create(path):
        return {"tool": "write_file", "arguments": {"path": path, "content": FIXED}}

    model.answer = script(create("notes.txt"), create("calc.py"), create("other.py"), "Done.")
    session = session_in(server, harness, tmp_path)
    end = server.events(server.say("Create the files", session)[1])[-1]["data"]
    docs, first, second = [json.loads(last_text(request)) for request in model.requests[1:]]
    assert "note" not in docs and "note" not in second
    assert "assertions" in first["note"] and "both ends" in first["note"]
    assert "expected and actual" in first["note"]
    assert "Keep failed cases" in first["note"]
    assert end["details"]["outcome"]["verification"] == "unverified"


def test_new_code_skips_the_check_hint_when_commands_are_unavailable(server, model, harness, tmp_path):
    model.answer = script(write(FIXED), "Done.")
    workspace = server.ok("POST", "/workspaces", json={"path": str(tmp_path), "mode": "edit"})
    session = server.ok("POST", "/sessions", json={"workspace_id": workspace["id"], "settings": {"tools": ["write_file"]}})["id"]
    server.events(server.say("Create the file", session)[1])
    assert "note" not in json.loads(last_text(model.requests[-1]))


def test_tests_named_like_calc_test_are_found_and_pass(server, model, harness, tmp_path):
    folder = tmp_path / "trail"
    folder.mkdir()
    (folder / "calc.py").write_text(BROKEN)
    (folder / "calc_test.py").write_text(CALC["tests/test_calc.py"])
    model.answer = script(write(FIXED), "Done.")
    command = "python3 -m unittest discover -p '*_test.py'"
    session = session_in(server, harness, folder, rules=[f"run:{command}"])
    end = server.events(server.say("fix add", session)[1])[-1]["data"]
    assert end["answer"] == "Done." and len(model.requests) == 2
    tests = end["details"]["checks"]["tests"]
    assert tests["status"] == "passed" and tests["command"] == command


def test_a_test_command_that_finds_no_tests_does_not_send_the_model_back(server, model, harness, tmp_path):
    folder = tmp_path / "empty"
    (folder / "tests").mkdir(parents=True)
    (folder / "calc.py").write_text(BROKEN)
    (folder / "tests" / "test_calc.py").write_text("# no tests yet\n")     # not a package: unittest finds nothing
    model.answer = script(write(FIXED), "Done.")
    session = session_in(server, harness, folder, rules=[RULE])
    end = server.events(server.say("fix add", session)[1])[-1]["data"]
    assert end["answer"] == "Done." and len(model.requests) == 2
    tests = end["details"]["checks"]["tests"]
    assert tests["status"] == "none" and "found no tests" in tests["reason"]


def test_the_same_tests_also_after_changing_to_the_folder(tmp_path):
    from xnloom.server.checks import _same
    assert _same(f"cd {tmp_path} && python3 -m unittest", "python3 -m unittest", tmp_path)
    assert _same("cd . && python3  -m unittest", "python3 -m unittest", tmp_path)
    assert not _same("python3 -m unittest tests.test_one", "python3 -m unittest", tmp_path)
    assert not _same("cd /elsewhere && python3 -m unittest", "python3 -m unittest", tmp_path)
    for bad in ("python3 -m\nunittest", "python3 -m unittest 2>&1 | head", "python3 -m unittest; true",
                "python3 -m unittest tests.unit 2>&1", "python3 -m unittest2>&1", "python3 -m unittest || true"):
        assert not _same(bad, "python3 -m unittest", tmp_path)


def test_stopping_while_the_tests_run_stops_the_task(server, model, harness, calc):
    (calc / "tests" / "test_slow.py").write_text("import time\nimport unittest\n\n\nclass Slow(unittest.TestCase):\n    def test_wait(self):\n"
                                                 "        time.sleep(30)\n")
    model.answer = script(write(FIXED + "\n"), "Done.")
    session = session_in(server, harness, calc, rules=[RULE])
    _, task = server.say("tidy add", session)
    server.events(task, until="answer_check")
    server.ok("POST", f"/tasks/{task}/cancel", json={})
    assert server.events(task)[-1]["data"]["status"] == "cancelled"


def test_a_fix_the_model_tested_itself_counts_as_fixed(server, model, harness, calc):
    run = {"tool": "run_command", "arguments": {"command": "python3 -m unittest"}}
    model.answer = script(write(BROKEN), "Done.", write(FIXED), run, "Fixed, and the tests pass.")
    session = session_in(server, harness, calc, rules=[RULE])
    tests = server.events(server.say("change add", session)[1])[-1]["data"]["details"]["checks"]["tests"]
    assert tests == {"status": "passed", "command": "python3 -m unittest", "by": "assistant", "rounds": 1, "fixed": True}
