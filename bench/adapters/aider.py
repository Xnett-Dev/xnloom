"""aider, one message per run: `aider --message`. It answers in its chat history file, which is read for the answer."""
from __future__ import annotations

import re

from bench.adapters.base import Adapter, Context, Turn

TOKENS = re.compile(r"^Tokens: ([\d.]+)(k?) sent, ([\d.]+)(k?) received", re.M)


def _number(value: str, k: str) -> int:
    return round(float(value) * (1000 if k else 1))


def last_answer(history: str) -> str:
    """The assistant's text after the last message of the person (`#### ` lines) in .aider.chat.history.md. Lines that start
    with `> ` are aider's own notes (tokens, commits, questions it answered itself) and not part of the answer."""
    lines = history.splitlines()
    last = max((n for n, line in enumerate(lines) if line.startswith("#### ")), default=None)
    if last is None:
        return ""
    body = lines[last + 1:]
    kept = [line for line in body if not line.startswith("> ") and line != ">" and not line.startswith("#### ")]
    return "\n".join(kept).strip()


class Aider(Adapter):
    name = "aider"
    features = {"read-only"}
    deviations = ["`--yes-always`, its own flag for running without a person: it adds the files it asks for and runs the commands it proposes.",
                  "`--no-check-update` and `--analytics-disable`, so that it contacts nothing but the model.",
                  "A second turn of the same conversation is a second run with `--restore-chat-history`.",
                  "A folder open for reading only: `--chat-mode ask`, its mode that answers without changing files."]

    def executable(self):
        return self.tools / "aider" / "bin" / "aider"

    def env(self, ctx: Context) -> dict[str, str]:
        return {"HOME": str(ctx.home), "OPENAI_API_BASE": ctx.base_url, "OPENAI_API_KEY": ctx.token, "BROWSER": "/bin/true"}

    def command(self, ctx, prompt, *, new_session):
        command = [str(self.executable()), "--model", f"openai/{ctx.model}", "--yes-always", "--no-check-update", "--analytics-disable"]
        if ctx.read_only:
            command += ["--chat-mode", "ask"]
        if not new_session:
            command += ["--restore-chat-history"]
        return [*command, "--message", prompt]

    def parse(self, ctx, stdout, stderr):
        history = ctx.folder / ".aider.chat.history.md"
        turn = Turn(answer=last_answer(history.read_text(errors="replace")) if history.exists() else "")
        found = TOKENS.findall(stdout)
        if found:
            turn.tokens_in = sum(_number(a, b) for a, b, _, _ in found)
            turn.tokens_out = sum(_number(c, d) for _, _, c, d in found)
        if not turn.answer:
            problem = [line for line in stdout.splitlines() + stderr.splitlines() if re.search(r"error|exception|traceback", line, re.I)]
            turn.error = (problem or ["no answer"])[-1][:300]
        return turn
