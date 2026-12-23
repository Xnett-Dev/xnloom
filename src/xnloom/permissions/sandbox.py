"""Run one command inside a workspace: limited in time and output, and isolated where the system can do it.

On Linux with bubblewrap the command sees the installed programs, an empty home folder and the workspace: no other files
of the user, and no network unless the workspace allows it. The repository's own Git settings are read-only, because Git
runs programs they name. Elsewhere a command runs as the user, and the interface says so (`describe`).
"""
from __future__ import annotations

import functools
import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

MAX_OUTPUT = 200_000
SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/opt", "/nix", "/home/linuxbrew", "/var/usrlocal")
# Compilers and tools installed in the home folder. Their configuration and credentials stay hidden.
TOOLCHAINS = (".local/bin", ".local/share/uv", ".cargo/bin", ".cargo/registry", ".rustup", ".nvm", ".bun/bin", ".pyenv", ".sdkman", "go")
# The command gets a clean environment: API keys and tokens of the user's session are not passed on.
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "TERM", "TZ", "SHELL", "USER", "LOGNAME")


@functools.lru_cache(maxsize=1)
def available() -> bool:
    """bubblewrap is installed and may create namespaces here (containers often forbid it)."""
    program = shutil.which("bwrap")
    if os.name != "posix" or not program:
        return False
    try:
        return subprocess.run([program, "--ro-bind", "/", "/", "--proc", "/proc", "--unshare-all", "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def describe() -> str:
    return "sandbox (bubblewrap)" if available() else "no sandbox: commands run with your own rights"


def git_folders(workspace: Path) -> list[Path]:
    """The Git folders this workspace uses: its own, and for a worktree the ones its .git file points to."""
    own = workspace / ".git"
    if not own.exists():
        return []
    done = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"], cwd=workspace,
                          capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    return [own, *(Path(line) for line in done.stdout.splitlines())] if done.returncode == 0 else [own]


def wrap(command: list[str], workspace: Path, network: bool = False, *, git: bool = False) -> list[str]:
    """`command` as it is started. git: this is one of xnloom's own Git tools, which may write to the Git folder."""
    if not available():
        return command
    home = Path.home()
    out = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for path in SYSTEM:
        out += ["--ro-bind-try", path, path]
    if home != Path("/"):
        out += ["--tmpfs", str(home)]
        for name in (*TOOLCHAINS, *((".gitconfig", ".config/git") if git else ())):
            out += ["--ro-bind-try", str(home / name), str(home / name)]
    out += ["--bind", str(workspace), str(workspace)]
    for folder in dict.fromkeys(git_folders(workspace)):
        out += ["--bind" if git else "--ro-bind", str(folder), str(folder)]
        if git and folder.is_dir():
            for name in ("config", "hooks"):
                out += ["--ro-bind-try", str(folder / name), str(folder / name)]
    if network:
        out += ["--share-net", "--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve"]
    return [*out, "--chdir", str(workspace), "--", *command]


def run(command: str, workspace: Path, *, timeout: int = 120, network: bool = False, cancelled=lambda: False, on_output=None) -> dict:
    workspace = workspace.resolve()
    env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
    env["HOME"] = str(Path.home())
    # No __pycache__ left in the project, and none that is stale: a file changed twice in one second, to the same size, would
    # otherwise be run from the cache of the first change.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    began = time.monotonic()
    shell = ["/bin/sh", "-c", command] if os.name == "posix" else ["cmd", "/c", command]
    process = subprocess.Popen(wrap(shell, workspace, network), cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    chunks, size = [], 0

    def read():
        nonlocal size
        while data := os.read(process.stdout.fileno(), 65536):
            size += len(data)
            if size <= MAX_OUTPUT:
                chunks.append(data)
                if on_output:
                    on_output(data.decode("utf-8", "replace"))

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    stopped = None
    while process.poll() is None:
        if cancelled():
            stopped = "cancelled by the user"
        elif time.monotonic() - began > timeout:
            stopped = f"stopped after {timeout} s"
        if stopped:
            _kill(process)
            break
        # Normally the output closes with the process. Wake on EOF rather than
        # billing every short command for a full cancellation polling interval.
        if reader.is_alive():
            reader.join(timeout=0.05)
        else:  # The command can close its output long before it exits.
            try:
                process.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                pass
    process.wait()
    reader.join(timeout=2)   # a background child can hold the pipe open; what was read so far is the result
    if reader.is_alive():
        _kill(process)
    text = b"".join(chunks).decode("utf-8", "replace")
    if size > MAX_OUTPUT:
        text += f"\n[{size - MAX_OUTPUT} more bytes were not kept]"
    result = {"exit_code": process.returncode, "output": text, "seconds": round(time.monotonic() - began, 2), "sandboxed": available()}
    if stopped:
        result["error"] = stopped
    return result


def _kill(process) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except ProcessLookupError:
        pass
