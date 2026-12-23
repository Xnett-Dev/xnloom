# Architecture

```
  desktop app (Tauri + ui/)     terminal (tui/, Rust)     xnloom chat / scripts
              \                        |                        /
               '------- Harness Protocol: HTTP + JSON, events as SSE -------'
                                       |
                        local server (src/xnloom/server)  ---- /connect/<name> ---->  a remote harness
                                       |                                              (same protocol, HTTPS)
                     Harness (server/runtime.py): sessions, tasks, approvals
                       |            |             |             |
                 routing/       harness/loop    tools/        memory/, skills/, mcp/
                 router.py      the agent loop  files,        facts per scope; Agent Skills;
                 which model    (below)         commands,     tools of MCP servers
                                  |             knowledge
                              providers/  ---- Ollama, llama.cpp, LM Studio, vLLM, MLX, any OpenAI API,
                                               OpenAI, ChatGPT plan, Anthropic, Gemini, Mistral, OpenRouter
                 permissions/policy.py + sandbox.py: every tool call is allowed, asked about or refused here
                 sessions/store.py: SQLite, migrations with a copy before each
```

## The loop

`harness/loop.py` runs one request until the model has answered: the model call with retries and fallbacks, keeping the request
inside the model's context (`context/compaction.py`), repairing small models' tool calls (`tool_repair.py`), spotting a run that
repeats itself (`stuck.py`), and checking the answer against what the run really did (`claims.py`, `verification.py`).
A host may check the work as well before the answer is given (`Host.before_answer`): xnloom's server runs the project's
tests there when files were changed (`server/checks.py`), and sends the model back once when they fail.

It knows nothing about storage, approvals, users or money. Those belong to the **host** that starts the run: the local server
(`_Host` in `server/runtime.py`), or a platform that embeds the core and brings its own tools, limits, deadline and endings by
overriding `Host` and passing `ToolRoles` (`harness/roles.py`). Local models get no limits of time or tool calls; one model or tool
call is still bounded, and a run that only repeats itself is stopped.

## A request, step by step

1. A client posts a message; the harness makes a task and answers at once. The task runs in a thread of the server, so a closed
   window does not stop it, and a client that comes back reads the events it missed.
2. The router picks the model, or takes the one chosen, and records why (`routed`).
3. Memory and skills that fit the request are added to the system prompt, within a share of the model's context (`context`).
   The system prompt is ordered for the model server's prompt cache, which reuses its work on the longest beginning a request
   shares with an earlier one: first what is the same for every request (the instructions, every assigned skill by name in a
   fixed order, the session's and the model's notes), then the open folder and its AGENTS.md, and last the memory and the skills
   chosen for this request. Within a run the history only grows, and older tool results are shortened only above a bound, then
   well below it, so the beginning changes rarely.
4. The loop runs. Every tool call goes through the policy of the open folder; a question waits for the person (`approval`).
   Commands run in bubblewrap. File changes are recorded with what was there before, for Undo (`file_changed`).
5. The answer, its usage and the tools used are stored with the task (`finished`).

## Several sessions at once

Sessions, their tasks and their terminals live in the server process; clients only show them. `server/scheduler.py` decides
when a task may run: one task per session, and the limits of `limits` in the configuration (tasks in all, per local model, per
model, requests a minute per provider, and a hook for a GPU budget). A task over a limit waits in a queue ordered by priority
(resuming after a question, interactive, background) and then by age, and its `queued` event says why in words. A task that
asks the person gives its slot back while it waits. `server/presence.py` keeps which clients have a session open (each says so
again within 90 seconds) and which file a task is changing, so a second session in the same folder is told to wait instead of
writing over it; a session may also get a Git worktree of its own. Settings per session (instructions, memory, skills, tools,
MCP servers, mode) are stored with the session and applied when its task starts.

The clients arrange sessions themselves: the desktop app in tabs of split panes (`ui/src/layout.ts`, `Desk.tsx`), the terminal
interface in tabs of split panes with tmux's keys (`tui/src/layout.rs`, `keys.rs`, `mux.rs`, and `vt.rs`, which reads a shell's
output into a screen). Both can keep their arrangement in the harness as a named layout, which `xnloom workspace restore` opens
again.

## Clients

All three clients use only the protocol and what `/info` says the harness can do. The desktop app is the browser interface in a
Tauri window; it starts the local server or finds the running one. The terminal interface is a separate Rust program. A client
never talks to a remote harness itself: the local server passes requests on, with the token it keeps.

A phone or another device of yours uses the same interface in its browser, as an installed web app, through Tailscale or a TLS
proxy on your own network (`server/devices.py`). It is paired once and has a token of its own; the local server's token never
leaves this computer's own clients, and a device gets no terminal. Who a request is from is decided by where it comes in: with
Tailscale, `tailscale serve` passes requests to a listener of their own on 127.0.0.1 (`server/tailscale.py`), and every
request on that listener is a device's, whatever its headers say; on the server's own listener, a request from loopback
without any header a proxy adds is this computer's.

**Agents at work** (`server/agents_live.py`): what each agent does now, for the context's Agents part and page. For xnloom
it is read from its sessions' tasks and their events; for a connected harness that has its agents only in its own API (Ops
Center) the local server reads that API with the connection's token, only by `GET`, and answers in the protocol's form, so the
clients know one shape. Clients ask again every two seconds while an agent works and every eight when all are idle.

## Where it is tested

`tests/` (Python, against real HTTP stand-ins for the model servers), `ui/tests` (Playwright, against the real server with a
scripted model), `tui` (Rust unit tests), `packaging/test.sh` (all of it in a clean container), and `evals/` against a real model.

## Choices and why

| Choice | Why |
|---|---|
| One local server behind every client | The terminal, the window and scripts behave the same, work goes on when a window closes, and a remote harness looks to a client exactly like the local one. |
| A protocol of its own, versioned and only added to | Clients and harnesses are released apart; an older client keeps working with a newer harness. |
| Python for the harness | It began as working code in a Python platform and stays embeddable there; the model servers and MCP have mature Python libraries. |
| Plain HTTP to providers, no vendor SDKs | One generic history for every model, few dependencies, and the same retries, limits and errors for all. |
| SQLite in WAL mode | One file, no service to run; consistent backups while the server runs; migrations in transactions. |
| Tauri for the window | It uses the system's web view, so the package is a few megabytes, and the window runs the same interface as the browser. |
| Rust and ratatui for the terminal interface | It starts at once and is one small program; it needs nothing of the Python side but the protocol. |
| bubblewrap for commands | Present on Linux distributions, needs no root and no daemon; a command can write only in the open folder, and reaches the network only when that is allowed. |
| A listener of its own for Tailscale | `tailscale serve` connects from 127.0.0.1 like a program of this computer; the socket a request came in on cannot be faked, its headers can. |
| Agent Skills and MCP | Open formats: skills and tools written for other agents work here, and the other way round. |
| No limits of time or tool calls for local models | They cost nothing to run longer; a run is stopped when it repeats itself, not when a budget is spent. |
