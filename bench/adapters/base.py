"""What every harness adapter does: write the harness's configuration for the model under test, build the command of one turn,
and read the answer (and what the harness itself reports) from its output."""
from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Context:
    """One run of one case by one harness."""
    folder: Path            # the case's files; the harness works here
    home: Path              # the harness's own home, configuration and data: new for every run of a case
    cache: Path             # the harness's cache, kept across runs (downloads it makes on its first start)
    base_url: str           # the measuring proxy, OpenAI-compatible, ending in /v1
    model: str
    has_folder: bool = True  # False: the case is a chat without a project (the harness still starts in an empty folder)
    read_only: bool = False  # the case's folder is open for reading only: the harness's own read-only mode
    token: str = ""          # the harness's API key: the proxy's token of this run, not the server's key
    state: dict = field(default_factory=dict)   # what one turn leaves for the next (a session id)


@dataclass
class Turn:
    answer: str = ""
    tokens_in: int | None = None     # as the harness reports them; None when it does not
    tokens_out: int | None = None
    tool_calls: int | None = None
    error: str = ""                  # the harness said that the turn failed


class Adapter:
    name = ""
    features: set[str] = set()       # "memory": remembers across sessions; "read-only": a mode that cannot change files
    deviations: list[str] = []       # what differs from the harness's defaults, and why

    def __init__(self, tools: Path):
        self.tools = tools

    def readable(self) -> list[Path]:
        """Paths the harness needs to read inside the box (its installation)."""
        return [self.tools / self.name]

    def available(self) -> str | None:
        """None when it is installed; else what is missing."""
        return None if self.executable().exists() else f"{self.executable()} is missing; run bench/setup.sh"

    def executable(self) -> Path:
        raise NotImplementedError

    def version(self) -> str:
        """`<harness> --version`, in the box like every run, with a home and folder of its own that are thrown away."""
        from bench import sandbox
        with tempfile.TemporaryDirectory(prefix="bench-version-") as place:
            home = Path(place)
            command = sandbox.wrap([str(self.executable()), "--version"], workdir=home, writable=[home], readable=self.readable(),
                                   env={"HOME": str(home)})
            try:
                done = subprocess.run(command, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
                return (done.stdout or done.stderr).strip().splitlines()[-1]
            except (OSError, subprocess.SubprocessError, IndexError) as exc:
                return f"unknown ({exc})"

    def prepare(self, ctx: Context) -> None:
        """Write the configuration into ctx.home, before the first turn."""

    def env(self, ctx: Context) -> dict[str, str]:
        return {"HOME": str(ctx.home)}

    def command(self, ctx: Context, prompt: str, *, new_session: bool) -> list[str]:
        """The command of one turn. new_session: start a new session (the first turn of a run always does)."""
        raise NotImplementedError

    def parse(self, ctx: Context, stdout: str, stderr: str) -> Turn:
        raise NotImplementedError
