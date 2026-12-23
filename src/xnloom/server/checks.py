"""Check before done: when a run changed files, the project's tests run before its answer is given.

The tests run like any command: in the sandbox, through the folder's permission policy, and asked about where the folder
asks about commands. When they fail, the model gets one chance to fix what it broke. What happened is kept in the task's
details (`checks.tests`) and, when the tests still fail or could not finish, said at the end of the answer.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import replace

from xnloom.tools import commands, project, registry

OUTPUT_TO_MODEL = 4000
NOTE = ("[xnloom: before your answer was given, xnloom ran this project's tests with `{command}`, and they fail:\n{output}\n"
        "Find the cause and fix it, then give your answer again. Change the tests only if the request asked for that. If the failure "
        "has nothing to do with your change, or you cannot fix it, say so plainly in your answer.]")


def _same(ran: str, command: str, root) -> bool:
    """The model's command is the test command, also when it first changed to the workspace (`cd <folder> && ...`)."""
    # Collapse horizontal spacing only. A newline may start a second command with a different exit status.
    words = re.sub(r"[ \t]+", " ", ran.strip(" \t"))
    folders = [".", "./"]
    if re.fullmatch(r"[\w./-]+", str(root)):
        folders.append(str(root))
    prefixes = (p for folder in folders for p in (f"cd {folder} && ", f'cd "{folder}" && '))
    words = words.removeprefix(next((p for p in prefixes if words.startswith(p)), ""))
    # The sandbox already merges stderr into stdout. Only the separate, final POSIX redirect is redundant.
    expected = re.sub(r"[ \t]+", " ", command.strip(" \t"))
    return words == expected or (os.name == "posix" and words == expected + " 2>&1")


# unittest (Python 3.12 and later) and pytest end with exit code 5 when they found no test at all.
_NONE_RAN = ("NO TESTS RAN", "no tests ran", "collected 0 items")


def _none_ran(code, output: str) -> bool:
    return code == 5 and any(words in output[-600:] for words in _NONE_RAN)


class TestCheck:
    """One run's record of its changes and commands, and the check of its answer."""

    def __init__(self, edit_tools: frozenset, seconds: int):
        self.edit_tools, self.seconds = edit_tools, seconds
        self.changes = 0                    # changes to files so far
        self.checked = None                 # the number of changes when the tests last ran
        self.rounds = 0                     # how often the tests ran here
        self.sent_back = False
        self.told = False
        self.last_passed: str | None = None
        self.result: dict | None = None

    def saw(self, tool: str, arguments: dict, output) -> None:
        """A tool call of the run has ended."""
        failed = isinstance(output, dict) and bool(output.get("error"))
        if tool in self.edit_tools and not failed:
            self.changes += 1
            self.last_passed = None
        elif tool == "run_command":
            # A later shell command can have changed the project, even if that command failed.
            self.last_passed = None
            if not failed and isinstance(output, dict) and output.get("exit_code") == 0 and isinstance(arguments.get("command"), str):
                self.last_passed = arguments["command"]

    def before_answer(self, context: registry.ToolContext, ask, emit) -> tuple[str | None, str]:
        if not self.changes or context.workspace is None:
            return None, ""
        if self.checked == self.changes:
            # Sent back, the model changed nothing more: the failure stands, and the answer says so once.
            if self.result and self.result["status"] == "failed" and not self.told:
                self.told = True
                return None, self._still()
            return None, ""
        root = context.workspace.resolve()
        command = project.test_command(root)
        if command is None:
            self.checked = self.changes
            self.result = {"status": "none", "reason": "no test command was found in this project"}
            return None, ""
        # The model ran the same tests after its last change, and they passed: running them again tells nothing new.
        if self.last_passed and _same(self.last_passed, command, context.workspace):
            self.checked = self.changes
            self.result = {"status": "passed", "command": command, "by": "assistant", "rounds": self.rounds, **({"fixed": True} if self.sent_back else {})}
            return None, ""
        self.checked = self.changes
        self.rounds += 1
        emit("answer_check", check="tests", round=self.rounds, what=f"Running the project's tests: {command}")
        tool = next(t for t in commands.TOOLS if t.name == "run_command")
        step = f"check-{self.rounds}"
        emit("tool_started", id=step, tool="run_command", arguments={"command": command}, check="tests")
        began = time.monotonic()

        def asked(tool, arguments, decision, preview):
            return ask(tool, arguments, replace(decision, reason=f"xnloom checks the change with the project's tests before the answer; {decision.reason}"), preview)
        try:
            output = registry.call(tool, context, {"command": command, "timeout": self.seconds}, asked)
        except Exception as exc:  # noqa: BLE001 - a check that breaks is reported, never the end of the answer
            output = {"error": f"{type(exc).__name__}: {exc}"}
        seconds = round(time.monotonic() - began, 1)
        status = (output.get("status") if output.get("error") else None) or ("failed" if output.get("error") else "executed")
        emit("tool_finished", id=step, tool="run_command", status=status, output=output, ms=int(seconds * 1000), check="tests")
        base = {"command": command, "by": "xnloom", "rounds": self.rounds, "seconds": seconds}
        if output.get("status") == "denied":
            self.result = {**base, "status": "not_run", "reason": output["error"].removesuffix(" Do not try it another way.")}
            return None, f"\n\n[xnloom: the project's tests (`{command}`) were not run: {self.result['reason']}]"
        if output.get("error"):
            self.result = {**base, "status": "unfinished", "reason": output["error"]}
            return None, f"\n\n[xnloom: the project's tests (`{command}`) did not finish: {output['error']}]"
        if output.get("exit_code") == 0:
            self.result = {**base, "status": "passed", **({"fixed": True} if self.sent_back else {})}
            return None, ""
        tail = (output.get("output") or "").strip()[-OUTPUT_TO_MODEL:]
        if _none_ran(output.get("exit_code"), tail):
            # Nothing was tested, so nothing failed: sending the model back would only have it hunt for tests it cannot make run.
            self.result = {**base, "status": "none", "reason": f"`{command}` found no tests to run"}
            return None, ""
        self.result = {**base, "status": "failed", "exit_code": output.get("exit_code"), "output": tail[-1500:]}
        if not self.sent_back:
            self.sent_back = True
            emit("answer_check", check="tests", round=self.rounds, what=f"The tests fail ({command}); the model gets one chance to fix it")
            return NOTE.format(command=command, output=tail), ""
        self.told = True
        return None, self._still()

    def _still(self) -> str:
        last = next((line for line in reversed(self.result["output"].splitlines()) if line.strip()), "")
        return f"\n\n[xnloom: the project's tests still fail (`{self.result['command']}`, exit code {self.result['exit_code']}): {last[:300]}]"

