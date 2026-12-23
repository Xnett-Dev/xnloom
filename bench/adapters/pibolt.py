"""Pi-Bolt with its standard tools and a private, offline provider catalog."""
import json

from bench.adapters.base import Adapter, Turn


class PiBolt(Adapter):
    name = "pi-bolt"
    features = {"read-only"}
    deviations = ["Automatic updates disabled. Read-only cases expose only read, grep, find and ls."]

    def executable(self):
        return self.tools / self.name / "pi-start"

    def env(self, ctx):
        return {"HOME": str(ctx.home), "PI_CODING_AGENT_DIR": str(ctx.home / "agent"), "PI_OFFLINE": "1",
                "BENCH_TOKEN": ctx.token}

    def prepare(self, ctx):
        agent = ctx.home / "agent"
        agent.mkdir(exist_ok=True)
        provider = {"baseUrl": ctx.base_url, "apiKey": "$BENCH_TOKEN", "api": "openai-completions",
                    "models": [{"id": ctx.model, "name": ctx.model, "contextWindow": 65536, "maxTokens": 8192}]}
        (agent / "models.json").write_text(json.dumps({"providers": {"bench": provider}}))

    def command(self, ctx, prompt, *, new_session):
        args = [str(self.executable()), "--offline", "--provider", "bench", "--model", ctx.model, "-p"]
        if ctx.read_only:
            args.extend(["--tools", "read,grep,find,ls"])
        if not new_session:
            args.append("--continue")
        return [*args, "--", prompt]

    def parse(self, ctx, stdout, stderr):
        return Turn(answer=stdout.strip(), error="" if stdout.strip() else (stderr.strip() or "no answer")[-300:])
