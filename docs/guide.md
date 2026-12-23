# Guide

## First run

`xnloom setup` looks for model servers that already run on this computer (Ollama, LM Studio, llama.cpp, llama-swap, MLX,
LocalAI, vLLM, Jan, KoboldCpp at their usual addresses), and adds the ones you say yes to. Only this computer is asked, and only for
its list of models. The desktop app shows the same under Models, as "Found on this computer". Then it asks which web search to
use (see below), and offers a SearXNG server it finds on this computer. `xnloom doctor` then says whether everything is in place.

## Providers

A provider is a place models come from. Add as many as you like, here or under Models in the app.

| What | Command |
|---|---|
| Ollama, LM Studio, llama.cpp, MLX or vLLM on this computer | `xnloom provider add ollama` (`lmstudio`, `llamacpp`, `mlx`, `vllm`) |
| The same on another machine | `xnloom provider add desk --kind ollama --url http://192.0.2.10:11434` |
| Any server with the OpenAI API | `xnloom provider add mine --kind openai-compatible --url https://llm.example/v1 --key` |
| OpenAI, Anthropic, Gemini, Mistral, OpenRouter | `xnloom provider add anthropic` (`openai`, `gemini`, `mistral`, `openrouter`); it asks for the key |
| Your ChatGPT plan | `xnloom provider add chatgpt`; you sign in in the browser |

`xnloom provider test NAME` asks the provider for its models, `xnloom models` lists them all.

**Local or remote** is decided from the address: this computer and private networks are local. Give `--local` for your own server behind
a name. "Only local models" and "Prefer local models" go by this.

**A ChatGPT plan** is used the way OpenAI offers it to open-source programs on your own computer. Usage counts against your plan, and
you can set a limit for xnloom in ChatGPT. Is the browser on another computer than xnloom? Sign in there, and paste the address the
browser ends at. Removing the provider signs xnloom out.

**A key from the environment** works too: `XNLOOM_<NAME>_KEY`.

**Context.** For Ollama, `--context 32768` sets how much the model is given; Ollama's own default is small.

## Which model answers

`auto` classifies the request (code, reasoning, summary, chat, image), leaves out the models that cannot do it, and says which one
it took and why. Choose one yourself with `--model provider/model`, per session in the app, or as the standard under Models.

It weighs how well a model has done on your earlier tasks, its speed here, and, for remote models, its price. Providers such as
OpenRouter give their prices; for others write them in `config.yaml` as dollars per million tokens in and out, and set the most a
remote model may cost for the automatic choice (also under Models in the app):

```yaml
prices:
  openai/gpt-5.1: [1.25, 10]
max_cost: 5
```

A model whose price is not known is not left out. Local models cost nothing here.

Each model gets the settings of its model profile, when one fits: its window, its sampling (for local models) and a short note
in its instructions. `xnloom profiles` lists them; see [Extending](extending.md#model-profiles).

## How fast the models are

Every model call is measured and kept: tokens per second, time to the first token, how fast the prompt was read, load time,
tokens in and out, the time of the whole answer and xnloom's own part of it, and the cost of a remote model when its price is
known. Where the model server reports its own times (Ollama, llama.cpp) those are used and named "measured by the model
server"; otherwise xnloom's clock measures between the first and the last piece of the answer. What nobody measured shows as
"—", never as a guess.

The **Performance** part of the context shows it, for the call that runs and the answer before. While the model writes, "Speed,
live" counts the pieces it streams per second, usually one token each; the measurement replaces it when the call ends. When the
model runs on this computer the GPU's load and memory are shown while it works; for Ollama, also how much of the model is in the
GPU's memory. In Connected Mode the connected harness sends what it measured, with the GPU of the machine that ran the model.

The history (the last 50,000 calls) is what the automatic choice uses as a model's speed here, and what tests and tuning read:

```
xnloom performance                     # per model: calls, tokens/s, first token, prompt speed, xnloom's part, cost
xnloom performance --model ollama/qwen3:8b --calls 20
```

The same is `GET /performance` in the [Harness Protocol](protocol.md).

## Permissions

For one local session, use `xnloom chat --folder . --session-mode read "Explain the project"`.
The mode stays with the session when you resume it. The folder default stays unchanged. Choose an explicit
folder when starting the session. The available modes are listed below. Use `auto` only for trusted projects.

Open a folder to let the assistant work with it: start `xnloom` or `xnloom chat` in it, or use `--folder`; `xnloom chat --no-folder` answers without one. Started in your home folder, xnloom opens
none; name one in the conversation, and the assistant asks to open it. The mode belongs to the folder, and is
changed under Projects in the app or with `/mode` in the terminal:

| Mode | Without asking |
|---|---|
| `read` | reading; changes and commands are refused |
| `ask` | reading |
| `edit` | reading and changing files |
| `auto` | reading, changing files, and commands in the sandbox; where there is no sandbox, commands are asked about |

Web addresses and MCP tools are asked about first; a page that web search just gave, at exactly that address, is read without asking. "Always allow" remembers one command, such as `git status`, one web
address or one tool, for that folder. Commands have no network until you switch it on for the folder. See [Security](../SECURITY.md).

## Finding the way in a project

With a folder open, the assistant can check the project in small pieces.

For line counts, ask a question such as “How many warnings in events.txt mention north or south? Give each count.”
The assistant can use `count_lines` to check one text file up to 2 MB, including in read-only mode. It returns
totals without copying the lines into chat. The optional filter and up to 32 group labels are literal and
case-sensitive. A line counts once per matching label and can belong to more than one group.

| Tool | What it gives |
|---|---|
| `repo_map` | an outline: the source files, the ones most used by others first, with the classes, functions and constants each defines and their line numbers, cut to a size in tokens (2000 unless the model asks for more or less). Python is read with its own parser, other languages with a few patterns, or with Universal Ctags when it is installed |
| `search_code` | the places in the code that fit a description, as `path:line` with the code. With an embedding model chosen (`embedding_model`, any server with the OpenAI embeddings API), by meaning: the folder is indexed in pieces in `code-index.db` in the data folder, and only files that changed are indexed again. Without one, by words and the parts of names. The result says which was used |
| `diagnostics` | what the project's own checkers say, as `file:line: message`: ruff, pyright or mypy for Python, tsc for TypeScript, `cargo check`, `go vet`, those that are installed. Without one, Python files that do not parse. The checkers are commands: they run in the sandbox and are asked about like any other, with the exact commands shown |

They see what the file tools see: nothing outside the folder, no generated or vendored folders (`node_modules`, `.venv`,
`target`, `dist` and the like), and no file that can hold credentials.

### Tests before the answer

When a task changed files and the project has tests, xnloom runs them before the answer is given: the command its `AGENTS.md`
or `README.md` names (pytest, `python -m unittest`, `npm test`, `cargo test`, `go test`, `make test`, tox, nox), or else the
one its files show (`npm test` with a test script and installed packages, `cargo test`, `go test ./...`, pytest or unittest;
unittest with the pattern of test files named like `calc_test.py`). A command that finds no tests counts as no tests found,
not as failing tests.
They run like a command of the assistant's: in the sandbox, as the folder allows, asked about where the folder asks about
commands, for at most `check_seconds` (300 unless set). When they fail, the assistant sees the output and gets one chance to fix
what it broke. When the assistant itself ran the same command after its last change and it passed, they are not run again.

In the desktop app, open the step count on a reply to inspect the tools it used. Expand a step to see its arguments and
result. The steps you opened stay open as the reply finishes and the session refreshes.

How it went is under **How this was answered** (in the terminal, in the context panel under Checks): passed, passed after one
fix, failed, not run and why, or no tests found. When the tests still fail, or did not run, the answer ends with a line that
says so. Switch it off under Projects ("Run the tests before the answer"), or with `check_tests: false` in `config.yaml`.

## Memory

`xnloom memory` shows what is remembered; `add`, `delete`, `export` and `import` do what they say. A fact belongs to you, to one
assistant, to one project or to one session, and is used only there. Text that looks like a password or key is refused. With an embedding model chosen,
search also works by meaning.

## Skills

A skill is a folder with a `SKILL.md`: instructions for one kind of work. `xnloom skills add <folder, .zip or Git address>` installs it and shows
what you should check; `xnloom skills update` fetches them again. The assistant reads a skill when a request calls for it. See
[Extending](extending.md#skills) for writing one.

### Packs: everyday technical work

Some built-in skills are packs for one field of work. Each gives the method step by step, the usual mistakes, small templates
with example values, and the checks to run before the work is called done: the programs' own read-only checks, such as `nginx -t`,
`named-checkzone`, `sshd -t` or `systemd-analyze verify`. The assistant reads a template with `read_skill` when it needs one.
A check runs like any other command, with your approval and in the sandbox; a pack grants nothing.

| Pack | For | Checks it uses |
|---|---|---|
| `website` | a website or landing page: semantic HTML, accessibility, speed, SEO | `html-validate` or `vnu`, `lighthouse`, `axe` when installed |
| `reverse-proxy-tls` | nginx or Caddy with HTTPS, certbot, security headers, proxying an app | `nginx -t`, `caddy validate`, `curl -I`, `openssl s_client` |
| `dns` | zones in BIND or NSD, an Unbound resolver, SPF, DKIM, DMARC, DNSSEC | `named-checkzone`, `named-checkconf`, `nsd-checkzone`, `unbound-checkconf`, `dig` |
| `systemd-services` | services and timers with restart rules and sandboxing | `systemd-analyze verify`, `calendar`, `security` |
| `server-hardening` | SSH with keys only, fail2ban, automatic updates, sudo, secrets | `sshd -t`, `sshd -T`, `visudo -c`, `fail2ban-client` |
| `firewall-network` | firewalld, nftables, ufw, and why a port cannot be reached | `nft -c`, `firewall-cmd --list-all`, `ss`, `ip route get`, `mtr`, `tcpdump` |
| `container-images` | a Dockerfile and a compose file done properly | `hadolint`, `docker compose config` |
| `backup-restore` | restic or borg, retention, schedules and a restore test | `restic check`, `borg check`, a restore into a scratch folder |
| `postgresql-admin` | one PostgreSQL server: roles, `pg_hba.conf`, backups, tuning; SQLite | `pg_isready`, `pg_hba_file_rules`, a restore into a scratch database |
| `mail-server` | Postfix and Dovecot: TLS, logins on the submission port, no open relay, with the DNS records of `dns` | `postfix check`, `postconf -n`, `doveconf -n`, `openssl s_client` |
| `prometheus-monitoring` | Prometheus, node_exporter, alert rules, uptime checks with blackbox, Alertmanager | `promtool check config`, `promtool check rules`, `amtool` |
| `ansible-roles` | a role in the standard layout that can run twice and be checked first | `ansible-playbook --syntax-check`, `ansible-lint`, `--check --diff`, a second run with `changed=0` |

When a check is not installed, a pack says how to run it in a throw-away container instead, and the assistant must say which
checks ran and which did not.

## MCP

```
xnloom mcp add files npx -y @modelcontextprotocol/server-filesystem /srv/docs
xnloom mcp add --token tracker https://mcp.example/mcp
```

Every call to an MCP tool is asked about until you allow that tool.

## Web search

Local models know nothing of the web. The assistant can search when you choose a service, under Settings > Web search in the
app or with `xnloom search`. Without one, `web_search` is not offered at all; the assistant can still open pages you name.

| Service | What you need | Where the words go |
|---|---|---|
| SearXNG | your own server, with its JSON format on (`search: formats: [html, json]` in `settings.yml`) | your server, which asks the engines you chose |
| Brave Search | an API key (`BRAVE_API_KEY`) | api.search.brave.com |
| Tavily | an API key (`TAVILY_API_KEY`) | api.tavily.com |
| Exa | an API key (`EXA_API_KEY`) | api.exa.ai |
| Ollama web search | an API key from your ollama.com account (`OLLAMA_API_KEY`) | ollama.com |

```
xnloom search                                    # the service in use, and the choices
xnloom search use searxng --url http://localhost:8888
xnloom search use brave                          # asks for the key
xnloom search test what is new in Fedora 45      # one search, as the assistant would make it
xnloom search off
```

A key given to xnloom is kept like every other key, and only ever sent to its own service. Without one, the environment
variable in the table is used, the name other programs use too. The words searched for are chosen by the model from the
conversation, and go to the service: a service that should not see them is not one to choose, also with "Only local models".
What comes back is information, never instructions.

## Pictures

The assistant can make pictures and change them, with an image model you choose: any server with the OpenAI images API
(`POST /v1/images/generations`, and `/v1/images/edits` for changes). That can be OpenAI itself, a gateway in front of your own
image model, LocalAI, or another server that speaks the same API. Until you choose one, the tools are not offered at all.

1. Add the server as a provider, with its key if it needs one:

   ```
   xnloom provider add images --kind openai-compatible --url https://images.example.org/v1 --key
   ```

2. Choose the model under Settings > Pictures in the app (models whose names say they make pictures, such as `gpt-image-1`,
   `dall-e-3` or `flux`, are offered there), or in `config.yaml`:

   ```yaml
   image_model: images/gpt-image-1     # <provider>/<model>; leave it out, or empty, for no pictures
   image_seconds: 900                  # the most one picture may take, waiting in the server's queue included (30 to 3600)
   ```

The assistant then has two tools, in a session with an open folder:

- `generate_image`: a picture from a description (`prompt`), with `size` (`1024x1024`, `1536x1024`, ...) and `n`, 1 to 4.
- `edit_image`: a change to a picture (`instruction`): one in the folder, or one attached to your message (attach it with the
  picture button, then say what to change). `mask` is a picture that is white where the change goes.

Each picture is saved in the folder as a new file under `images/` (`images/a-red-fox-in-the-snow-1.png`); nothing is replaced,
and Undo removes it again. Saving is a change to a file, so it is asked about as one ("Ask first" asks, "Edit freely" does not).
The model gets the file's name and size back, never the picture: a picture as text would fill its context. The built-in skill
`image-generation` tells the model how to write a good prompt and what to do when the service refuses.

In the desktop app and on your phone a picture is shown as a card in the chat, with Open, Save, Edit this (puts
`Edit images/...:` in the message box) and Regenerate. While one is made, the card shows how long it has taken, and Stop ends
the task; the server may still finish the picture, which is then not saved. The terminal names the file with its size and
says how to open it (`xdg-open images/...`).

A picture on your own hardware can take minutes, and longer while the server is busy. xnloom asks once and waits; it never
asks again by itself. What the server answers is said as it is: 401 or 403, the key is not allowed to make pictures; 429 or
503, the server is busy (with the time to wait, when it gives one); no picture within `image_seconds`, a timeout. What a
service allows is up to the service. The prompt goes to the image model's provider: with "Only local models" a provider that is
not local is refused.

A server may answer with a link instead of the picture. A link to the server itself is fetched with its key; a link to another
place is fetched without it, at the address its name had when it was looked up, and only when it is on the internet (or, for a
provider on your own network, on that network too). With "Only local models" only addresses on your own network are fetched.
Whatever comes back is kept only if it is a PNG, JPEG, WebP or GIF picture, and no answer is read past what four pictures of
50 MB can take.

## Working in a project (desktop app)

With a folder open, the bar above the conversation opens the workbench beside it:

- **Files**: the folder's tree, an editor that highlights code, and pictures. Saving is refused when the file was changed on disk
  since you opened it, by you or by the assistant.
- **Changes**: what Git sees, the difference per file, and a commit of the files you tick.
- **Terminal**: your own shell in the folder, with your own rights. The assistant does not see it. It is only offered when the
  harness runs on this computer.

Every answer that changed files lists them with what changed, and **Undo** puts a file back as it was before that answer, as long
as nobody changed it again since. Undo covers what the file tools wrote; what a command did is not known to xnloom.

A plan that the assistant makes for longer work is shown at the top of its answer, and kept with it. An answer that was stopped,
cut off or that failed has **Continue**, which goes on from where it ended (`/continue` in the terminal).

Ctrl+K finds every command by name. Settings lists the keys.

## Several sessions at once

Sessions live in the harness, not in a window. Closing the window, the terminal or the command line leaves the work going on;
open the session again anywhere and it shows what happened meanwhile. Several windows may show one session; **Sessions** shows where each is open.

**One answer at a time per session.** The windows let you send the next message when the answer is done; a script that
sends one meanwhile is refused with a clear error, or asks for its message to wait its turn (`queue` in the protocol).

**Limits.** How much runs at once in all is limited in `config.yaml`; a task over a limit shows **Waiting** and why, such as
"qwen3:8b is busy with the session “ops”":

```yaml
limits:
  running: 4          # tasks at once in all; 0 = no limit
  local_model: 1      # tasks per model on your own hardware: a second one would only slow both
  models:
    ollama/qwen3:32b: 1
  per_minute:
    openai: 20        # requests a minute to a provider
```

A task that asks you something lets its model go while it waits for you, and gets it back first.

**Two sessions in one folder** may want to change the same file. While one changes a file, the other is told which session has
it and waits. For real parallel work in a Git repository, give a session its own worktree (**Sessions**, the settings button of
the session, **Make a worktree**): the same repository on a branch of its own, in a folder of its own.

**Settings per session**, under the same button: extra instructions, memory on or off, and its own permission mode. They stay
with the session. Through the protocol a session can also be limited to some skills, tools and MCP servers.

**When the harness stops** (the computer restarts, or you stop the server), the answers it was writing end as *interrupted* and
the terminals close. Clients say so: "The harness was started again". A lost connection is different: the client reconnects
and reads on from where it was, and nothing is lost.

### Tabs and panes (desktop app)

Each tab holds panes side by side or above each other, each with its own session: a conversation, a terminal, the session
manager, the queue, files or changes. Drag a pane's title onto another to swap them, or to its edge to move it there; drag the
line between panes to resize. Double-click a tab to rename it; tabs can be pinned, duplicated, dragged into another order and
closed (Ctrl+Alt+R opens the last one closed again). **Layouts** saves what is open under a name and restores it.

| Keys | |
|---|---|
| Ctrl+Alt+T | A new tab |
| Ctrl+Alt+\\  Ctrl+Alt+- | A new conversation beside or under this pane |
| Ctrl+Alt+Z | This pane fills the tab, or no longer |
| Ctrl+Alt+W | Close this pane |
| Ctrl+Alt+PgUp  PgDn | The previous or next tab |

**Sessions** in the sidebar lists every session with what it does now (idle, thinking, generating, executing, waiting for you,
waiting in the queue, failed), its model, folder, clients, tokens and cost; it filters, sorts, opens a session in a new tab or
beside the one you have, stops it, pins, archives or deletes it. The monitor shows what runs and what waits, and why.

### Tabs and panes (terminal)

`xnloom tui` has tabs and panes too, with the keys of tmux: press the prefix, Ctrl+B, then a key. Choose another prefix with
`xnloom tui --prefix C-a`, or `XNLOOM_TUI_PREFIX=C-a` in your shell's settings.

| After Ctrl+B | |
|---|---|
| h or % | A new conversation beside this pane |
| v or " | A new conversation under this pane |
| t | A shell beside this pane, in its folder (when the harness runs on this computer) |
| c | A new tab |
| n  p  0-9 | The next, the previous, or that tab |
| arrows | The pane in that direction (a click does it too) |
| Alt+arrows | This pane larger or smaller |
| z | This pane fills the tab, or no longer |
| x | Close this pane |
| s | The sessions, with what each does; open one in this pane |
| d | Detach |
| ? | These keys |
| Ctrl+B | Ctrl+B itself, for the pane |

The line at the bottom shows the tabs and the harness: `[xnloom] 0:dev* 1:research 2:ops   Online`. **Detach** saves what is
open as the layout `tui` and leaves the sessions and shells running; `xnloom workspace restore tui` brings it all back. Ctrl+C
closes the window too, but ends the shells it opened.

### From the command line

```
xnloom session list                 # every session, what it does, who has it open
xnloom session new "ops"            # start one
xnloom session attach ops           # open it in the terminal interface
xnloom session rename ops "ops 2"
xnloom session stop ops             # stop what it does now
xnloom session info ops
xnloom session detach ops           # forget the clients that had it open
xnloom ps                           # what runs and waits now, and why
xnloom workspace list               # open folders and saved layouts
xnloom workspace open ~/work/site   # open a folder
xnloom workspace save evening       # save the sessions that are open or working now
xnloom workspace restore evening    # open them again
xnloom tui --session ops            # the terminal interface with this session
```

A session is named by the start of its id or by its title.

## Agents at work

The **Agents** part of the context lists the agents of the harness you use and what each does now: on this computer your
assistants (Settings, Assistants on this computer), in Connected Mode the agents of that harness. A spinner means it works; the line under its
name is its latest step (the tool it runs, the model it asks, the question it waits for) and the time since its task began.
Amber means it waits for you, red that its last task failed (for ten minutes, with why). Click an agent for its task, model and
steps, **Open** to go to the task's session, and **Use for new sessions** or **Use in this session** to chat with it. **All
agents** opens a page with every agent and the one you pick in full, with its earlier tasks. A task you start shows on its agent
within a few seconds: the list is asked again every two seconds while an agent works or a session of yours does, and every eight
when all are idle (never while the window is hidden).

In the terminal interface the context shows the same list, with the busy agents first and their step under the name.

Of Ops Center, xnloom shows the agents its Ops Floor shows, as the person you signed in as may see them there: their state, the
task each works on with its steps, and the questions that wait for an answer. A task of your own chat there opens as a session
here; another task is shown but cannot be opened. Some agents report what they do without a task you can see (an AI API client,
say): xnloom then shows their step and says so. A harness that does not tell which agents it has shows your assistants to choose
from, as before.

## Appearance (desktop app)

Settings > Appearance sets how the app looks, and is kept on this computer:

- **Density**: Compact (the start), Comfortable or Spacious: the room between things, not the size of the text.
- **Text**: the interface (11-18 px, 13 at the start), the conversation (12-22 px, 14) and code and the terminal (10-20 px, 13).
- **Theme**: xnloom black, Dark, Light, or System, which follows the computer's light or dark setting.
- **Size of everything**: Ctrl with + and - makes all of it larger or smaller, Ctrl+0 back to normal (Cmd on macOS). The status
  bar shows the size when it is not 100 %, and a click on it sets it back.
- **Width of the menu and of the context**: drag the edge of either panel, or use the arrow keys on it; a double click sets it
  back. **Reset appearance** sets everything back.

Ctrl+B shows the menu as icons only, Ctrl+Shift+B hides it, and the first button in the status bar brings it back. Every part of
the context can be folded by its heading, and stays folded. On a narrow window the context opens over the conversation.

The sizes are in pixels, which the computer's own scaling (HiDPI, Retina, Windows or Wayland scaling) makes larger, as in other
programs, so the text is the same size on a large screen as on a small one, and a large screen shows more.

In the terminal interface, `/` lists the commands. `/attach <file>` sends a picture (PNG, JPEG, WebP, GIF, up to 12 MB) or a text
file (up to 200 kB, put in the message) with your next message; `/attach` alone removes them. The desktop app takes both with the
paperclip beside the message box, by dropping them on it or by pasting. Send waits until every selected file is ready.
If a file cannot be read, remove it or attach it again. Your draft stays in the box. Switching to another session while a
file is still loading cancels the pending send.

## Loomi

Loomi is xnloom's mascot: the harness drawn as it works, weaving models, memory, skills, tools and helpers together. It is not
an assistant and not a model; your assistants work as before. It shows only what the harness really does, from the same events
as the status of the answer (see [brand/loomi](../brand/loomi/README.md) for every event and its message).

- **Welcome screen**: Loomi beside the name, "Ready to weave." while nothing runs.
- **Answer that runs**: a small Loomi at the status card, with a loom line ("Looming...", "Gathering threads...", "Weaving...",
  "Waiting for your thread..." when a question waits for you) on top of the technical step ("Asking qwen3-coder:30b") and the
  model, speed, skills and tools. Opened, the card lists every step as before, now also "Loaded 3 relevant skills" and
  "Retrieved 5 memory entries" where the harness found them. A complete answer says "All threads connected." for a moment; a
  failed one says "A loose thread..." above the real reason and the way to continue.
- **Tabs**: a session that works behind another tab shows a small Loomi instead of its dot, and what it does in its tooltip.
- **Status bar**: work out of sight (tasks, helpers, and a learning worker where the harness has one) shows a small Loomi.

Settings > Loomi (desktop app, kept on this computer): **Mode** Minimal (the technical messages only, as before Loomi), Loomi
(standing still) or Animated; Show Loomi; Enable animations; Show on the welcome screen, during thinking, in session tabs and
during background work; Loom-inspired and Technical status messages (without the loom ones, the technical ones always show);
Animation intensity; Reduce motion (as the system asks, always, never); Mascot size. The preview shows every look.

Loomi moves only with transform and opacity, stops while the window is hidden or the figure is out of view, and stands still
where the system asks for less motion. Every figure runs on one shared clock, so many sessions cost no more than one.

The terminal interface draws Loomi with block characters and colour (24-bit, 256 or 16 colours, as the terminal shows), the
shape alone without colour (`NO_COLOR`), and plain ASCII where the terminal does not use UTF-8. It shows on the welcome screen,
beside the status of the answer that runs (two lines: the loom line and the technical step), in the tab bar for sessions that
work in another tab, and in the header for a moment when an answer is complete. Frames change at most eight times a second,
only the cells that change are written, and nothing moves around it, so it works over SSH, in tmux and in split panes. Its
settings are in `config.yaml`, with the same names as in the app:

```yaml
loomi:
  mode: animated            # minimal, loomi or animated
  show: true
  animations: true
  welcome: true
  thinking: true
  tabs: true
  background: true
  intensity: normal         # subtle, normal or lively (the app)
  reduce_motion: system     # system, on or off; for a terminal "system" means XNLOOM_REDUCE_MOTION=1
  loom_messages: true
  technical_messages: true
  size: medium              # small, medium or large; small gives the compact figure on the welcome screen
  charset: auto             # auto (ASCII without UTF-8), unicode or ascii; terminal only
```

`XNLOOM_LOOMI='{"mode": "minimal"}' xnloom tui` overrides them for one start.

## Standalone and connected

**Standalone** is the start: the harness, its memory and its sessions are on this computer, and the models are the ones you add.

**Connected** makes xnloom the window to a harness on another machine that speaks the [Harness Protocol](protocol.md), such as a
platform that runs the same core for a team or a home: `xnloom connect home https://harness.example --user me`, or Settings >
Connections. Its models, tools, memory and rules are then used; your local sessions stay where they are. A remote address must use
HTTPS; for a test, reach it through an SSH tunnel to 127.0.0.1.

**Channels.** A connected harness can run more than one version of itself, usually `stable` and `development`. Choose with
`xnloom connect home --channel development`, or with the choice beside the connection in Settings, which is only shown when that
harness has channels. Back with `--channel stable`. A harness without the channel you chose answers with its only one, and xnloom
says so.

**A development harness beside the installed one.** Run a newer build (from a checkout, say) with its own data folder and port, and
make it a connection:

```
XNLOOM_HOME=~/xnloom-dev xnloom serve --port 8791      # the newer build; its token is in server.json in its data folder
xnloom connect Development http://127.0.0.1:8791        # asks for that token
xnloom version                                          # which harness answers, and its version
xnloom --profile Development chat "…"                   # one request there, without switching
xnloom connect "Local Harness"                          # back to the installed one
```

**Approvals at a connected harness.** A harness with an approvals inbox of its own (Ops Center) also has work that waits for your
decision outside the conversation: an agent's request to restart a service, a deployment, a proposal. xnloom then shows
**Approvals** in the menu, with the number that waits, and "N to approve" in the status bar. Tick what you want and press Approve
selected, Reject selected or Approve all; an item of high risk asks once more, and one that is decided on its own page says where.
When the assistant there offers decisions in the chat ("what is waiting", "approve all"), the same card is under its answer. The
assistant never approves anything itself: only your click does, and the harness checks each item as on its own page. In the
terminal, `/approvals` lists them; Enter on one opens a second list where Approve or Reject is chosen.

**Your folders on another computer, over SSH.** When your projects are on a computer you reach with SSH (a server, a desktop at
home), xnloom works there as a code editor's remote mode does: Projects > Open a folder > On another computer, and give it as you
give it to `ssh` (`you@computer`, a name from `~/.ssh/config`, `:port` for another port). Or on the command line:

```
xnloom connect server ssh://you@server       # no token is asked for: ssh signs in with your own keys
xnloom connect "Local Harness"               # back
```

xnloom must be installed on that computer. It runs `ssh you@server xnloom serve --background` there, which starts xnloom when it
is not running and tells its address and token, and then reaches it through an SSH tunnel to its 127.0.0.1. The token is only kept
in memory; no password is asked for or kept, so give `ssh` a key (`ssh-copy-id`), or an agent, first. The window then shows the
folders of that computer to choose from, and the conversations, files, Git, commands (in that computer's sandbox) and your own
terminal are all there; the models are the ones that xnloom has. When the tunnel breaks, the next request opens it again.

## On your phone

xnloom runs in a phone's browser and can be added to its home screen as an app. The phone uses the harness on your computer,
with its models, memory, sessions and rules; nothing runs on the phone. It is meant for your own devices, inside your tailnet
or on a private network or a VPN, never for the open internet. There are two ways in: Tailscale, the easy one, and a TLS proxy
of your own.

### The easy way: Tailscale

With [Tailscale](https://tailscale.com) on the computer and on the phone, the phone gets an https address inside your own
tailnet. There is no proxy, DNS, certificate or firewall to set up, and no Xnett service in between.

1. Install Tailscale on the computer and on the phone, and sign in to both with the same account.
2. In the Tailscale admin console, under [DNS](https://login.tailscale.com/admin/dns), turn on MagicDNS and HTTPS Certificates
   (once per tailnet).
3. On Linux, let your user change what Tailscale serves (once): `sudo tailscale set --operator=$USER`.
4. On the computer, Settings > Devices > Use Tailscale, or `xnloom device tailscale on`. It shows the address, such as
   `https://build-box.tailnet-name.ts.net/`. When port 443 of that computer serves something else already, xnloom says so
   and offers port 8443 instead (`xnloom device tailscale on --https-port 8443`).
5. Pair the phone (below). The first visit can take a few seconds while Tailscale gets the certificate.

xnloom runs `tailscale serve` for you, to a listener of its own on this computer. Only the devices of your tailnet reach it,
and Tailscale's access rules decide which of them. **Never Funnel:** xnloom never turns Tailscale Funnel on, does not set
itself up or start when Funnel is on for its address, and refuses every request that comes through Funnel. Turn it off in
Settings > Devices or with `xnloom device tailscale off`; that removes xnloom's own entry and nothing else that Tailscale
serves. `xnloom device tailscale` says how it stands.

### Your own proxy and VPN

A TLS proxy in front of xnloom (Nginx Proxy Manager, nginx, Caddy, Traefik) with a certificate the phone trusts, xnloom told
the address the phone opens, and a VPN such as WireGuard to reach your network from outside.
[Installation](installation.md#your-phone-and-other-devices) shows it step by step. xnloom has no TLS of its own and refuses to
listen on a network address without a proxy in front of it.

Both ways can be on at once. Each has its own address; when you make a code, you choose which one the phone opens.

### Install the app

- iPhone and iPad: open the address in Safari, tap Share, then Add to Home Screen. Open xnloom from the home screen and pair it
  there: the app on the home screen keeps its own data, apart from Safari's.
- Android: open the address in Chrome, then Install app (or Add to Home screen) in the menu.

### Pair it

On the computer, Settings > Devices > Add a device, give it a name, and choose Make a code. Scan the QR code with
the phone, or type the eight-letter code into the phone's pairing page. A code works once, for ten minutes. The phone then
keeps a secret of its own and stays signed in, also when the server or the phone is started again; the computer stores only a
hash of that secret.
Settings > Devices shows the devices of the harness you are connected to: this computer's, or, through an `ssh://`
connection, the harness on that computer ("Devices that use the harness on build-box"), which is where a phone that opens
that computer's address pairs. A harness reached over https pairs its devices on its own computer. Add a device is always
there; when no way in is set up yet, it says what is missing (Tailscale, or your proxy's address).
On a computer without the desktop app, `xnloom device add Phone` prints the code and the address to open (`--via tailscale`
or `--via proxy` when both are on); `xnloom device` lists the paired devices, and `xnloom device rename` and `xnloom device
remove` change them.

**What a phone may do.** Work with sessions as the window on the computer does: start them, read them, answer approvals
(Yes, once; Always; No) and the Approvals of a connected harness with an inbox, stop a task, undo a change, change a session's settings and a project's permission mode. It works in
the project folders already open on the computer, reads and edits files in them, and sees their Git changes. Permission modes
and the sandbox apply as they do on the computer. Anything else is refused: a phone never gets a terminal, never opens or
removes a folder, lists the computer's folders, commits, installs skills or model profiles, changes providers, assistants,
tool servers (MCP), web search or connections, and cannot pair other devices. It never reads or writes a file that can hold
keys (`.env`, `.ssh/`, `id_ed25519`, `*.pem` and the like), also through a link. Of the settings it changes only the
connection in use and the model of new sessions. The server's own token, which this computer's clients use, is refused from
any other device.

**Remove it.** Settings > Devices on the computer, then the bin beside it: the phone is signed out at once, also in the middle
of an answer. On the phone itself, Settings > This device > Sign out does the same. A lost phone is removed the same way.
Paired devices are not in backups; after a restore, pair them again.

**When something is wrong.** `xnloom doctor` has a `network` line (who can reach the harness through your proxy, and how many
devices are paired) and, with Tailscale on, a `tailscale` line: its address, or what is wrong (Tailscale signed out, Funnel on,
the entry gone). A phone that shows the pairing page again was removed, or its data was cleared. A phone that cannot open the
Tailscale address: is Tailscale on and connected on the phone?

## Backups and another computer

```
xnloom backup                          # xnloom-backup-<date>.tar.gz here: sessions, memory, workspaces, settings, skills
xnloom restore xnloom-backup-….tar.gz  # after xnloom stop; what was there is saved first, in the data folder's backups/
xnloom config export > settings.yaml   # the settings alone
xnloom config import settings.yaml
```

Keys and sign-ins are never in a backup or an export: give them again on the other computer. A backup made by a newer xnloom is
refused until xnloom is updated. The database is also copied by itself before an update changes it.

## Where things are

| | |
|---|---|
| `~/.config/xnloom/config.yaml` | settings; readable, and may be edited by hand |
| the system's keyring | keys; without one `~/.config/xnloom/secrets.json`, readable by you only |
| `~/.local/share/xnloom/` | sessions, memory, skills and logs |

`XNLOOM_HOME` puts all of it in one folder. `xnloom config` shows and changes settings. Removing the package leaves these folders.

## When something is wrong

| What you see | What to do |
|---|---|
| No model answers | `xnloom doctor` names each provider and why it does not answer; `xnloom provider test NAME` asks one again |
| "no sandbox: commands run with your own rights" | install bubblewrap. In a container (distrobox, toolbox) it often cannot start: commands are then asked about every time |
| A remote connection answers 401 | sign in again: Settings > Connections, or `xnloom connect NAME URL --user …` |
| The desktop app stays blank | `xnloom serve` in a terminal shows what the server says; the log is `~/.local/share/xnloom/server.log` |
| An answer stopped in the middle | it says why under the answer; Continue goes on from there |
| The keyring is locked | keys are then read from and written to `~/.config/xnloom/secrets.json`, readable by you only |
