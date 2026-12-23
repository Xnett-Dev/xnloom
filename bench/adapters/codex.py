"""The OpenAI Codex CLI: `codex exec --json`, every event a line of JSON. Codex speaks only the Responses API; the proxy
translates it to Chat Completions (bench/responses.py)."""
from __future__ import annotations

import json

from bench.adapters.base import Adapter, Context, Turn

TOOLS = {"command_execution", "file_change", "mcp_tool_call", "web_search"}


class Codex(Adapter):
    name = "codex"
    features = {"read-only"}
    deviations = ["`approval_policy = \"never\"` and `sandbox_mode = \"workspace-write\"` (its own sandbox), so that it works without a "
                  "person; a folder open for reading only: `sandbox_mode = \"read-only\"`.",
                  "The provider is a custom one with `wire_api = \"responses\"`; the proxy translates the Responses API to Chat "
                  "Completions, because the model server has only the latter. The translation is part of what is measured.",
                  "Its memories feature is off by default and stays off, so remembering across sessions is not applicable.",
                  "A second turn of the same conversation: `codex exec resume <id>`."]

    def executable(self):
        return self.tools / "codex" / "node_modules" / ".bin" / "codex"

    def env(self, ctx: Context) -> dict[str, str]:
        return {"HOME": str(ctx.home), "CODEX_HOME": str(ctx.home / ".codex"), "BENCH_API_KEY": ctx.token, "BROWSER": "/bin/true"}

    def prepare(self, ctx: Context) -> None:
        folder = ctx.home / ".codex"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.toml").write_text(
            f"model = {json.dumps(ctx.model)}\nmodel_provider = \"bench\"\napproval_policy = \"never\"\n"
            f"sandbox_mode = \"{'read-only' if ctx.read_only else 'workspace-write'}\"\n\n"
            f"[model_providers.bench]\nname = \"bench\"\nbase_url = {json.dumps(ctx.base_url)}\nenv_key = \"BENCH_API_KEY\"\n"
            "wire_api = \"responses\"\n")

    def command(self, ctx, prompt, *, new_session):
        codex = str(self.executable())
        if not new_session and ctx.state.get("session"):
            return [codex, "exec", "resume", "--json", "--skip-git-repo-check", ctx.state["session"], prompt]
        return [codex, "exec", "--json", "--skip-git-repo-check", prompt]

    def parse(self, ctx, stdout, stderr):
        turn, answers, tools, errors = Turn(tokens_in=0, tokens_out=0), [], 0, []
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            kind, item = event.get("type"), event.get("item") or {}
            if kind == "thread.started":
                ctx.state["session"] = event.get("thread_id")
            elif kind == "item.completed" and item.get("type") == "agent_message":
                answers.append(item.get("text") or "")
            elif kind == "item.completed" and item.get("type") in TOOLS:
                tools += 1
            elif kind == "turn.completed":
                usage = event.get("usage") or {}
                turn.tokens_in += usage.get("input_tokens") or 0
                turn.tokens_out += usage.get("output_tokens") or 0
            elif kind in ("turn.failed", "error"):
                errors.append(str((event.get("error") or {}).get("message") or event.get("message") or event)[:300])
        turn.answer = answers[-1].strip() if answers else ""
        turn.tool_calls = tools
        if errors:
            turn.error = errors[-1]
        elif not turn.answer:
            turn.error = (stderr.strip().splitlines() or ["no answer"])[-1][:300]
        return turn
