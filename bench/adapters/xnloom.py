"""xnloom, through its command line: `xnloom chat --json`, which starts xnloom's own local server in the box."""
from __future__ import annotations

import json

from bench.adapters.base import Adapter, Context, Turn

SESSION = "from xnloom.cli.client import Client; print(Client().call('GET', '/sessions')['sessions'][0]['id'])"


class XnHarness(Adapter):
    name = "xnloom"
    features = {"memory", "read-only"}
    deviations = ["The folder is opened in the mode auto (changes and sandboxed commands without asking), the mode the "
                  "evaluations of xnloom use; the standard is ask. A question it still asks is answered no."]

    def executable(self):
        return self.tools / self.name / "bin" / "xnloom"

    def version(self) -> str:
        text = super().version()
        commit = self.tools / self.name / "COMMIT"
        return f"{text} ({commit.read_text().strip()})" if commit.exists() else text

    def env(self, ctx: Context) -> dict[str, str]:
        # XNLOOM_BENCH_KEY: the key of the provider named "bench", from the environment, as xnloom reads it
        return {"HOME": str(ctx.home), "XNLOOM_HOME": str(ctx.home / "xnloom"), "XNLOOM_BENCH_KEY": ctx.token}

    def prepare(self, ctx: Context) -> None:
        # The configuration as `xnloom provider add` writes it: one OpenAI-compatible provider, the model under test as the standard.
        # Whether the model is local is left to xnloom to decide from the address, as it does for anyone.
        home = ctx.home / "xnloom"
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.yaml").write_text(
            "providers:\n- name: bench\n  kind: openai-compatible\n"
            f"  base_url: {json.dumps(ctx.base_url)}\n  local: null\n  context: 0\n  enabled: true\n"
            f"default_model: {json.dumps('bench/' + ctx.model)}\n")

    def command(self, ctx, prompt, *, new_session):
        xnloom, python = str(self.executable()), str(self.tools / self.name / "bin" / "python")
        if not new_session:
            script = f'id=$("{python}" -c "{SESSION}") && exec "{xnloom}" chat --json --session "$id" "$1"'
        elif ctx.has_folder:
            mode = "read" if ctx.read_only else "auto"
            script = (f'"{xnloom}" workspace open "$2" --mode {mode} >/dev/null && '
                      f'exec "{xnloom}" chat --json --folder "$2" "$1"')
        else:
            script = f'exec "{xnloom}" chat --json --no-folder "$1"'
        return ["/bin/sh", "-c", script, "sh", prompt, str(ctx.folder)]

    def parse(self, ctx, stdout, stderr):
        turn, tools = Turn(), 0
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            data = event.get("data") or {}
            if event.get("type") == "tool_finished" and not data.get("helper"):
                tools += 1
            elif event.get("type") == "finished":
                turn.answer = data.get("answer") or ""
                usage = data.get("usage") or {}
                turn.tokens_in, turn.tokens_out = usage.get("input_tokens"), usage.get("output_tokens")
                if data.get("status") not in ("completed", "partial"):
                    turn.error = f"{data.get('status')}: {data.get('reason')}"
        turn.tool_calls = tools
        if not turn.answer and not turn.error:
            turn.error = (stderr.strip().splitlines() or ["no answer"])[-1][:300]
        return turn


class XnHarnessB(XnHarness):
    """A second build of xnloom, installed beside the first as `xnloom-b` in the tools folder (bench/setup.sh with
    BENCH_XNLOOM_AS=xnloom-b). Run with --harness xnloom,xnloom-b, the two take turns case by case and run by run, so a change
    is measured against the build before it under the same load on the model server."""
    name = "xnloom-b"


class XnSession(XnHarness):
    """A build supporting session-scoped project access in a single CLI invocation."""
    name = "xnloom-session"
    deviations = XnHarness.deviations + ["Set permissions on the session with chat --session-mode instead of workspace open."]

    def command(self, ctx, prompt, *, new_session):
        if ctx.has_folder and new_session:
            mode = "read" if ctx.read_only else "auto"
            return [str(self.executable()), "chat", "--json", "--folder", str(ctx.folder), "--session-mode", mode, "--", prompt]
        return super().command(ctx, prompt, new_session=new_session)


class XnSessionB(XnSession):
    name = "xnloom-session-b"
