"""opencode: `opencode run --format json`, every event a line of JSON."""
from __future__ import annotations

import json

from bench.adapters.base import Adapter, Context, Turn


class Opencode(Adapter):
    name = "opencode"
    features = {"read-only"}
    deviations = ["`--auto`, its own flag that allows what is not explicitly denied.",
                  "Its small model (titles) is the model under test, so that no second model is asked for.",
                  "`autoupdate` off and sharing disabled, so that it contacts nothing but the model; its cache (the tools it downloads on its "
                  "first start) is kept across runs.",
                  "`--print-logs`: its log on stderr, kept with the run, to find out where time goes.",
                  "A second turn of the same conversation: `--session` with the id of the first.",
                  "A folder open for reading only: `--agent plan`, its agent that does not change files."]

    def executable(self):
        return self.tools / "opencode" / "node_modules" / ".bin" / "opencode"

    def env(self, ctx: Context) -> dict[str, str]:
        return {"HOME": str(ctx.home), "XDG_CONFIG_HOME": str(ctx.home / ".config"), "XDG_DATA_HOME": str(ctx.home / ".local" / "share"),
                "XDG_STATE_HOME": str(ctx.home / ".local" / "state"), "XDG_CACHE_HOME": str(ctx.cache), "BROWSER": "/bin/true"}

    def prepare(self, ctx: Context) -> None:
        folder = ctx.home / ".config" / "opencode"
        folder.mkdir(parents=True, exist_ok=True)
        config = {"$schema": "https://opencode.ai/config.json",
                  "provider": {"bench": {"npm": "@ai-sdk/openai-compatible", "name": "bench",
                                         "options": {"baseURL": ctx.base_url, "apiKey": ctx.token},
                                         "models": {ctx.model: {"name": ctx.model}}}},
                  "model": f"bench/{ctx.model}", "small_model": f"bench/{ctx.model}", "autoupdate": False, "share": "disabled"}
        (folder / "opencode.json").write_text(json.dumps(config, indent=1))

    def command(self, ctx, prompt, *, new_session):
        command = [str(self.executable()), "run", "--print-logs", "--format", "json", "--auto"]
        if ctx.read_only:
            command += ["--agent", "plan"]
        if not new_session and ctx.state.get("session"):
            command += ["--session", ctx.state["session"]]
        return [*command, prompt]

    def parse(self, ctx, stdout, stderr):
        turn, texts, tools = Turn(tokens_in=0, tokens_out=0), {}, 0
        errors = []
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            part = event.get("part") or {}
            kind = event.get("type")
            if event.get("sessionID"):
                ctx.state["session"] = event["sessionID"]
            if kind == "text" and part.get("text"):
                texts.setdefault(part.get("messageID"), []).append(part["text"])
            elif kind == "tool_use":
                tools += 1
            elif kind == "step_finish":
                tokens = part.get("tokens") or {}
                turn.tokens_in += tokens.get("input") or 0
                turn.tokens_out += (tokens.get("output") or 0) + (tokens.get("reasoning") or 0)
            elif kind == "error":
                error = event.get("error") or {}
                errors.append(str((error.get("data") or {}).get("message") or error.get("name") or error)[:300])
        turn.answer = "\n".join(list(texts.values())[-1]).strip() if texts else ""
        turn.tool_calls = tools
        if errors:
            turn.error = errors[-1]
        elif not turn.answer:
            turn.error = (stderr.strip().splitlines() or ["no answer"])[-1][:300]
        return turn
