"""Commands and Git in the open workspace."""
from __future__ import annotations

import os
import re
import subprocess

from xnloom.permissions import policy, sandbox
from xnloom.permissions.policy import inside
from xnloom.tools.files import _root
from xnloom.tools.registry import Tool, parameters


def run_command(context, command, timeout=120):
    return sandbox.run(command, _root(context), timeout=min(max(1, timeout), 1800), network=context.policy.network,
                       cancelled=context.cancelled, on_output=lambda text: context.emit("output", text=text))


# Settings of a repository that make Git start a program. The ones Git would use for the commands here are the filters; the rest are switched off.
_PROGRAMS = re.compile(r"^filter\..*\.(clean|smudge|process)$", re.I)
_SAFE = ("core.hooksPath=/dev/null", "core.fsmonitor=false", "commit.gpgSign=false", "log.showSignature=false", "protocol.allow=never", "submodule.recurse=false")


def git(context, *arguments) -> dict:
    """One Git command, in the sandbox like any other: a repository's settings can name programs that Git starts."""
    root = _root(context).resolve()
    env = {k: v for k, v in os.environ.items() if k in (*sandbox.KEEP_ENV, "HOME")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")

    def start(*command) -> subprocess.CompletedProcess:
        return subprocess.run(sandbox.wrap(["git", *(a for s in _SAFE for a in ("-c", s)), "--no-pager", "--literal-pathspecs", *command], root, git=True), cwd=root,
                              capture_output=True, text=True, errors="replace", timeout=60, stdin=subprocess.DEVNULL, env=env)
    if not sandbox.available():
        rows = start("config", "--list", "--show-scope", "--name-only", "-z").stdout.split("\0")
        if found := [name for scope, name in zip(rows[::2], rows[1::2]) if scope in ("local", "worktree") and _PROGRAMS.match(name)]:
            return {"error": f"this repository's own settings make Git start programs ({', '.join(found[:3])}), and there is no sandbox here to keep them in. "
                             "Use Git in your own terminal if you trust it."}
    done = start(*arguments)
    if done.returncode:
        return {"error": (done.stderr or done.stdout).strip()[:2000] or f"git ended with {done.returncode}"}
    return {"output": done.stdout}


def git_status(context):
    return git(context, "status", "--short", "--branch", "--ignore-submodules=dirty")


def git_diff(context, path=None, staged=False):
    if path:
        inside(_root(context), path)
    return git(context, "diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty", *(["--staged"] if staged else []), "--", *([path] if path else []))


def git_log(context, count=20):
    return git(context, "log", "--oneline", "--decorate", f"-n{min(max(1, count), 200)}")


def git_commit(context, message, paths):
    if not paths:
        return {"error": "name the files to commit"}
    for path in paths:
        inside(_root(context), str(path))
    added = git(context, "add", "--", *map(str, paths))
    if added.get("error"):
        return added
    done = git(context, "commit", "-m", message, "--", *map(str, paths))
    return done if done.get("error") else {"committed": git(context, "log", "-1", "--format=%h %s").get("output", "").strip()}


TOOLS = [
    Tool("run_command", "Run from the workspace root. Omit cd to that root. Returns stdout, stderr and exit code. "
         "Test directly without pipes that hide failures. Use file tools for reads and edits.",
         parameters(("command",), command=("string", "The command"), timeout=("integer", "Seconds, default 120")),
         run_command, policy.RUN, lambda a: a.get("command", "")),
    Tool("git_status", "The branch and the changed files.", parameters(), git_status),
    Tool("git_diff", "The changes that are not committed.",
         parameters(path=("string", "Only this file"), staged=("boolean", "The staged changes")), git_diff),
    Tool("git_log", "The latest commits.", parameters(count=("integer", "How many, default 20")), git_log),
    Tool("git_commit", "Commit the named files. Never pushes.",
         parameters(("message", "paths"), message=("string", "What the change does"), paths=("array", "Files to commit")),
         git_commit, policy.EDIT, lambda a: [str(p) for p in a.get("paths") or []]),
]
