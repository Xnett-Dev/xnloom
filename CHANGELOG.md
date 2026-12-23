# Changes

## 0.1.0a6 · 23 December 2026

[Signed Linux packages](https://github.com/Xnett-Dev/xnloom/releases/tag/v0.1.0a6) · [Local model benchmarks](docs/benchmarks/benchmark.md)

### Startup, tools and evaluation

- Recognize negative statements about seeing a file while keeping missing keys distinct from missing files.
- Clear the local connection file during a normal server stop, before Uvicorn passes on the termination signal.
- Reuse a passing project test with a trailing POSIX stderr redirect. Recheck after a later edit or shell command.
- Explain when to run project tests and when to use diagnostics, which scan the project even with a path filter.
- Ask for direct commands from the workspace root and preserve failing examples when rechecking new functions.
- Count lines and groups in a project file without a shell or a long transcript. The tool is offered on counting requests.
- Accept log counts written before or after the service name and reject conflicting pairs in evaluations.
- Skip redundant pytest detection when the project already uses unittest discovery.
- Keep partial benchmark output for diagnosis and fail the attempt on timeout, process failure or adapter error.
- Benchmark session-scoped project access and retain millisecond timing in the JSON report.
- Shorten long histories without measuring the entire conversation again after every tool round.
- Speed up code search in projects with many matching lines and recheck files before returning snippets.
- Avoid starting a background worker for MCP when no MCP servers are enabled.
- Start local chat with fewer imports, a smaller argument parser and a single settings read on the server.
- Guide bug fixes toward the smallest correction and a check on both sides of a boundary.
- Recognize explicit reports of a missing file in evaluations and reject claims about unrelated files.
- Load skills and model profiles faster when the native safe YAML parser is available.

- Open a project and choose permissions for one local chat with `--folder` and `--session-mode`.
- Return short command results as soon as output closes and the command exits.

- Suggest one focused check with assertions when creating source files.
- Check explicit requests to remember a fact before accepting a save confirmation. Turning off memory also hides its tools.
- Keep example checks separate from new functions and flag repeated rewrites after successful commands.
- Guide read-only lookups toward a targeted search and stop when the evidence is sufficient.
- Distinguish messages in the current chat from stored memory on follow-ups outside a project.
- Shorten the built-in skill list and file edit receipts sent to the model. Keep full patches in the interface.
- Reuse identical successful reads in parallel requests and avoid unnecessary terminal refreshes.

- Compare local builds against Pi-Bolt with the optional benchmark adapter.

- Start the terminal and its server with less setup. Reading settings no longer loads the web search client.
- Reuse word forms within each request when selecting skills. Direct loopback HTTP model calls skip loading unused certificates.
- Let the terminal sleep between events when idle. Idle panes check status every 14.4 seconds, active panes every 4.8 seconds.
- Read streamed terminal and task events without repeatedly copying or scanning partial messages.

### Reliability and packaging

- Wait for selected pictures and text files before sending. Keep the draft and show the filename if reading fails.
- Keep expanded tool steps and their arguments open as a streamed reply becomes part of the session history.
- Finish the previous reply's spacing animation before positioning a new message.
- Verify the core and desktop RPM names separately and include installation commands for every packaged system.
- Show Loomi’s completion message even when a session refresh arrives before the last stream event.
- Include licence texts omitted by upstream subpackages. A missing text now stops the build.

- Apply local model restrictions to embeddings, scope memory indexing and protect paired file access on the remote server.
- Keep interrupted streamed answers partial. Discard the interrupted round’s tool calls.
- Save edits and terminal events atomically. Bound reconnects, count provider attempts and keep JSON Lines output clean.
- Validate backups before replacement. Report unconfirmed phone sign-out and scope app caches.
- Keep the reading position when scrolling up in WebKit during an answer.
- Include Loomi in source packages, stop on privacy scan errors and check final download names.

## 0.1.0a5 (2026-12-20)

- Chat shows whether the model answered and whether project tests passed, failed or left the task unverified. Open
  “How this was answered” to see the Core version and fingerprint recorded for the task.
- The tests before the answer find test files named like `calc_test.py` without pytest: xnloom runs
  `python3 -m unittest discover -p '*_test.py'` for them. Plain `python3 -m unittest` found no test in such a folder, and the
  assistant was sent back to fix "failing" tests that had passed, which more than doubled the model calls of such tasks.
- A test command that finds no tests (exit code 5 of unittest and pytest) is reported as no tests found; the assistant is no
  longer sent back for it.
- A long review is no longer cut off for looking around. The check for a run that only searches (40 searches in a row
  gave a warning, 80 closed the tools) counted every search and read, also those that found something new. It now counts
  only searches that fail or return what the run has already seen.
- When shortening older tool results cannot bring a request down to its target (the instructions, the tools and the
  assistant's own calls are never shortened), the history now grows by a step before it is shortened again. Before, one more
  result was cut before nearly every model call, and a local model server had to read everything after it again: such
  calls took about four times as long to start.

## 0.1.0a4 (2026-12-20)

- xnloom is licensed under Apache-2.0: `LICENSE`, `NOTICE`, and the licence in every package.
## 0.1.0a3 (2026-12-20)

- The release build frees disk space on the build machine, so the `.deb` packages for all three releases fit (0.1.0a2 was
  tagged, but its packages were never built).

## 0.1.0a2 (2026-12-20)

- Release packages for Debian and Ubuntu as well: `.deb` for Debian 13, Ubuntu 24.04 and 26.04 (command line, server and
  terminal interface, and the desktop app), next to the RPMs for Fedora and EL10.

- Packs for everyday technical work, as built-in skills: `website`, `reverse-proxy-tls` (nginx, Caddy, certbot),
  `dns` (BIND, NSD, Unbound, SPF, DKIM, DMARC), `systemd-services`, `server-hardening`, `firewall-network`, `container-images`,
  `backup-restore` (restic, borg) and `postgresql-admin`. Each has the method step by step, the usual mistakes, small templates with
  example values that the assistant reads with `read_skill`, and the read-only checks to run before the work is called done
  (`nginx -t`, `named-checkzone`, `sshd -t`, `systemd-analyze verify`, `hadolint` ...). Built-in skills now bring the files that
  come with them, not only `SKILL.md`. See Packs in the guide.
- The automatic check of skills no longer warns about example addresses (`example.com`, `192.0.2.0/24`, `2001:db8::/32`), loopback
  and configuration variables such as nginx's `https://$host`, nor about `POSTGRES_PASSWORD` read as "post ... password".
  A host is left out only when it is nothing but variables (`$host`, `${HOST}:8080`): `https://$x.evil.net/`, an address with
  user information or a backslash (`https://evil.net\@example.com/`) and code such as `send_message(api_key)` or `http_post(token)`
  are reported.
- Three more packs: `mail-server` (Postfix and Dovecot), `prometheus-monitoring` (node_exporter, alert rules, blackbox,
  Alertmanager) and `ansible-roles` (layout, idempotence, check mode). The skill choice no longer counts the word "server" in a
  skill's name as a match.
- Evaluation: six more cases of everyday technical work (an nftables firewall, restic backups, a PostgreSQL database for an
  application, Postfix with logins on the submission port, Prometheus with alerts, an Ansible role), and stricter rules for the web
  page (no inline styles or scripts, image sizes, form details) and the nginx site (CSP, Referrer-Policy, `always` on every
  header, `server_tokens off`, HTTP/2, no `add_header` in a location that drops the others).
- Evaluation: six cases of everyday technical work (a web page, an nginx site with HTTPS, a DNS zone with mail records, systemd
  units, a hardened `sshd_config`, a Dockerfile with compose), judged by the real programs in containers without network
  (`evals/checkers`); `--skills-off` measures a run without some skills.
- Loomi, xnloom's mascot: the harness drawn as it works. Not an assistant or a model; it shows only what the harness really
  does, from the events of the Harness Protocol, by one set of rules for the desktop app and the terminal
  (`src/xnloom/loomi.json`). Desktop: beside the name on the welcome screen ("Ready to weave."; the logo above the name then gives way to it), at the status card of the
  answer that runs with a loom line on top of the technical step ("Looming...", "Gathering threads...", "Weaving...",
  "Waiting for your thread..."), "All threads connected." for a moment after an answer, "A loose thread..." above the real
  reason of a failure, in the tabs of sessions that work behind another tab, and in the status bar for work out of sight.
  The status card also shows the live speed, the skills and the tools of the answer, and lists "Loaded 3 relevant skills" and
  "Retrieved 5 memory entries" as steps. Settings > Loomi: Minimal, Loomi or Animated, where it shows, which messages, the
  intensity, less motion (follows the system) and the size. Terminal: the same in block characters, without colour, or in
  ASCII, set in `config.yaml` under `loomi`. Files for documents and the website in `brand/loomi`.
- xnloom desktop and the browser: the conversation stays at its newest part while an answer comes. After you send, the view
  follows the steps, the status card and the text as they grow, with the message box right below them and no empty space
  between; before, a conversation in a tab grew out of its pane, the newest part ended up below the message box, and the view
  stopped following. When the status card gives way to the answer's buttons, the text slides down instead of jumping. Scroll up
  to read and the view stays where you are until you scroll back to the bottom.
- Approvals at a connected harness with an inbox of its own (Ops Center): xnloom desktop and the phone show **Approvals** in the
  menu with the number that waits, and "N to approve" in the status bar. The page lists each item with where it comes from, its
  risk, who asked and when, and its code; tick items and press Approve selected, Reject selected or Approve all. An item of high
  risk asks once more before it is approved, an item that is decided elsewhere says where, and an item that changed after it
  was listed is not decided but listed again. When an answer in the chat offers
  decisions (for example after "what is waiting" or "approve all"), it shows the same card under the answer. Nothing is decided
  without your click. An agent action shows every argument uncut, verbatim as the harness serialised them, before the agent's own reason;
  hidden and direction characters show as `\u` escapes. The terminal: `/approvals` lists them, and an
  item is approved or rejected only in a second list after Enter; an item with arguments, a detail or a reason is approved in the
  app, where they are shown in full.
  The local harness keeps asking its questions in the conversation, as before. Protocol: the capability `inbox`,
  `GET /inbox` (with `fp` per item), `POST /inbox/decide` (with `fingerprints`), `details.approval_card` and the event `approval_card`.
- Pictures: the assistant makes pictures (`generate_image`) and changes them (`edit_image`, also one attached to your message,
  with an optional mask) with an image model you choose, on any server with the OpenAI images API (`image_model` and
  `image_seconds` in the settings, Settings > Pictures in the app, which offers the models whose names say they make pictures).
  Each picture is saved as a new file under `images/` in the open folder, following the rules for changing files, and can be
  undone; the model gets the file's name and size, never the picture. xnloom desktop and the phone show it as a card in the chat
  with Open, Save, Edit this and Regenerate, and a picture being made shows its time and can be stopped; the terminal names the
  file and its size. Refusals are said as the server gives them: not allowed (401/403), busy (429/503, with the time to wait),
  or a timeout; nothing is asked again by itself. The image model is never chosen to answer. Protocol: the capability
  `image_tools`, `GET /image-models`, the event `image_saved` and `details.images`. A link in the answer to another place is fetched
  without the key and never to this computer or a private network unless the provider is on one; only real pictures are kept,
  and the answer is read only up to its limit.
- Changes of a task: a file is shown without its changes only when it is a picture that `generate_image` or `edit_image` saved;
  other binary content says so. `write_file` and `edit_file` refuse text with a NUL character.
- The built-in skill `image-generation`: how to write a full prompt in English from a request in any language, which tool to use,
  that the image service and not the model decides what is allowed (a refusal is quoted as it is), the few things never to help
  with, and that a picture takes minutes. It is offered only when the image tools are.
- Settings in xnloom desktop: an index of its parts at the top; under Connections, the way to OpenAI, Claude, Gemini or another
  service as a model provider (Add a model provider opens Models with the form open). Devices: the devices of the harness you
  are connected to, also one on another computer through an `ssh://` connection ("Devices that use the harness on ..."); a
  harness reached over https says that its devices are paired on its own computer. Add a device is always shown, and says
  what is missing when no way in is set up; a failure to read the devices is shown instead of an empty place. A paired device
  still can never make a pairing code, here or through a connection.
- xnloom desktop: the assistant menu of the message box is headed "Assistant profile", and with one profile it shows its name and
  "New assistant…" (to Settings) instead of a list of one. The terminal's `/assistant` says the same.

- Agents at work: the context's **Agents** part (before: Assistants) lists the agents of the harness in use and what each does
  now, live: a spinner and its latest step while it works, amber when it waits for you, red when its last task failed, and the
  time since its task began. Click one for its task, model and steps, to open the task's session, or to chat with it; **All
  agents** opens a page with all of them. In Connected Mode it shows the connected harness's agents, also Ops Center's (read
  from Ops Center's own API with the connection's token, read only). The terminal interface shows the same list. Protocol: the
  capability `agents_live`, `GET /agents/live` and `GET /agents/live/{name}`.
- Packages for Debian 13 and Ubuntu 24.04 and 26.04 (amd64): `xnloom` (command line, server and terminal interface) and
  `xnloom-desktop`, with the same contents as the RPMs, built by `packaging/build-deb.sh` in a container of each release and
  tested by `packaging/test-deb.sh`, which installs them with apt in a clean container and uses them: the server answers, the
  terminal interface runs, the desktop app shows its tray icon, and removing them leaves nothing behind. `packaging/scan.sh`
  scans .deb packages as well.
- Faster with a local model: the instructions keep what stays the same first (the skills by name in a fixed order, the session's
  and the model's notes), then the folder, and last the memory and skills chosen for the request, so the model server reuses
  more of its earlier work, most of all on the second turn of a conversation. The model is asked to make independent tool calls
  in one reply, to send its plan with a step's own tool calls, and to keep the final answer short.
- Skill lists in the instructions: one line per skill, after a note that names and descriptions are data, not instructions.
- The command line starts faster: `xnloom --version` without loading the rest (about 290 to 30 ms on a test machine), the other
  commands without the server's modules, the model adapters or YAML until they need them, and it talks to its server with the
  standard library instead of an HTTP client library (`--help` about 310 to 110 ms; `ps`, `sessions`, `device list` about 310-470
  to 105-115 ms). A server started in the background, as the desktop app does, is found sooner (about 1.05 to 0.55 s).
- `xnloom stop` returns once the server has ended, so a command right after it starts a new server instead of finding the old
  one still shutting down and being refused (`Connection refused`).
- Tools that let a small model find its way in a project: `repo_map` (an outline of the source files, most used first, with
  their classes and functions and line numbers, within a budget of tokens), `search_code` (the code that fits a description: by
  meaning with an embedding model, indexed in SQLite and only again where files changed; by words without one, and it says
  which) and `diagnostics` (what ruff, pyright, mypy, tsc, `cargo check` or `go vet` say, as `file:line: message`, run in the
  sandbox and asked about like any command). Protocol: the capability `code_tools`.
- Tests before the answer: when a task changed files and the project has tests, they run before the answer, in the sandbox and
  as the folder allows commands; when they fail, the model gets one chance to fix them. How it went is in the answer's details
  (desktop: How this was answered; terminal: Checks), and an answer whose tests still fail says so. On by default; switch it
  off under Projects or with `check_tests: false`, and set the time with `check_seconds`. Protocol: the capability
  `check_tests`, `answer_check` with `check: "tests"`, and `details.checks.tests`.
- Commands no longer write Python's `__pycache__` into the project, so a file changed twice within a second is never run from
  a stale cache.
- For platforms: `Host.before_answer` lets a host check the work before the answer is given, and a tool's `settle` now gets
  the tool context as well as the arguments.
- xnloom desktop: the steps of the status card stay open while the task runs, also when the card is drawn anew.
- xnloom desktop: what you type is no longer lost when an answer from the harness comes in at that moment. In WebKit (the
  desktop window on Linux) the message box could be drawn again with its old text before the new text was taken, most often
  just after the window had opened; a message sent then was never sent.
- The last words a model wrote before a pause are shown at once. The harness gathers the pieces of an answer for 60 ms before
  it sends them on, and sent what it had gathered only with the model's next piece, so the end of the text could wait as long
  as the model paused.
- On your phone: xnloom is an installable web app (manifest, icons, a service worker that keeps only the app shell, iOS home
  screen support) and works on phone screens: the composer, the session manager, approvals and settings were made to fit 375
  and 390 points wide. A phone pairs with a one-time code or QR code from Settings > Devices on the computer and stays signed
  in with a secret of its own; it is removed there, and is signed out at once, also from an answer that streams. A phone may
  only what is on a fixed list: it never gets a terminal, never opens folders on the computer, commits, or changes the
  settings that start programs there, and never reads or writes a file that can hold keys. The pages and the protocol work at a
  host's root and under a path behind a proxy.
- xnloom server: `network` in the settings (`host`, `port`, `public_url`, `trusted_proxies`) and `xnloom serve --public-url`,
  `--trusted-proxy`, for a TLS proxy on a private network or VPN. The server's own token is refused from any other device, and
  the server does not start on a network address without the proxy's address and the https address the phone opens.
  `xnloom doctor` says who can reach the harness, and `xnloom device list|add|rename|remove` manages the devices. Protocol:
  the capability `devices`; still version 1.
- On your phone, the easy way: Tailscale. With Tailscale on the computer and the phone, Settings > Devices > Use Tailscale (or
  `xnloom device tailscale on`) gives xnloom an https address inside your own tailnet through `tailscale serve`; no proxy, DNS
  or firewall to set up. It checks that Tailscale is signed in and that MagicDNS and HTTPS certificates are on, and says what to
  turn on where. Port 443 taken: it says so and offers 8443. A running server starts listening for it at once. Every request
  through Tailscale comes in on a listener of its own and is always another device's: the server's own token is never good
  there. Never Funnel: xnloom does not set itself up or start when Funnel is on for its address, refuses requests from Funnel,
  and never runs `tailscale funnel`. `off` removes only xnloom's entry. Both ways can be on; a code is made for the one you
  choose (`xnloom device add --via`). `xnloom doctor` has a `tailscale` line. Settings: `network: tailscale`, `tailscale_url`,
  `tailscale_port`; older settings are read as before. Protocol: `addresses` in `GET /devices`, `via` in pairing, and
  `/devices/tailscale`; still version 1.
- README and installation: Nginx Proxy Manager and WireGuard, step by step.
- Backups leave paired devices out, as they leave out keys and sign-ins.
- No client opens xnloom's own settings or data folder, `~/.config`, `~/.local` or `~/bin` as a project folder: what can be
  changed there changes what xnloom may do, or starts by itself.

## 0.1.0a1 (2026-12-18)

The first alpha: for testing by the maintainer, as a draft pre-release on GitHub. Not public.

- Several sessions at once, from several clients. Sessions live in the harness: a window that closes or loses its connection
  leaves them working, and any client attaches again and reads on. One task runs per session; a message sent meanwhile waits
  its turn, and a message sent twice with the same key is sent once. Limits for how much runs at once (in all, per local model,
  per model, requests a minute per provider) put tasks in a queue that says why each one waits; a task that asks you lets its
  model go meanwhile. Two sessions in one folder never write the same file at once, and a session can get a Git worktree of its
  own. Settings per session: instructions, memory, skills, tools, MCP servers and permission mode. Sessions say what they do
  now (thinking, generating, executing, waiting for you, queued) and which clients have them open. Protocol: the capabilities
  `queue`, `attach`, `session_settings`, `layouts` and `worktree`, the event `queued`, and `started_at` in `/info`, so a
  client tells a harness that was started again from a connection that came back; all within version 1.
- xnloom desktop: tabs and split panes, each pane with its own session (a conversation, a terminal, the session manager, the
  queue, files or changes); panes are swapped, moved and resized by dragging, tabs renamed, pinned, duplicated, reordered and
  opened again after closing; layouts are saved by name. A session manager lists every session with its status, model,
  folder, clients, tokens and cost, and the monitor shows the sessions that run and wait.
- xnloom TUI: tabs and split panes with tmux's keys (Ctrl+B, then h, v, c, n, p, arrows, z, x, s, d; another prefix with
  `--prefix`), conversations and shells in panes, and a status line with the tabs. Detach keeps the layout and the shells;
  `xnloom workspace restore tui` brings them back.
- xnloom CLI: `xnloom session list|new|attach|detach|rename|stop|info`, `xnloom workspace list|open|save|restore`,
  `xnloom ps` and `xnloom tui --session`.
- The name is written xnloom, in lower case, everywhere: xnloom desktop, xnloom core, xnloom CLI and the other parts, by Xnett.
  One file holds the brand (`src/xnloom/brand.json`), read by the program, the interface, the terminal interface and the
  window. The wordmark is set in Space Grotesk, beside the blue mark; logo files and the banner are drawn by `brand/make.py`.
- 25 built-in skills (from xnloom skills 7109f1a): new monitoring, outage triage, incident analysis, PostgreSQL HA,
  verification and task recovery; Linux administration, containers, security analysis and troubleshooting know more.
- A page that web search gave is read without asking, at exactly the address the search returned; any other address is
  still asked about first.
- A status card while a task runs, in xnloom desktop and the TUI: what the harness does now ("Searching the web for …",
  "Reading …", "Asking <model>", "Writing the answer"), for how long, and by which assistant and model; opened, every step so
  far with its time. It follows the harness's own events; nothing is guessed.
- A monitor in the sidebar of xnloom desktop: the resources of this computer, of the harness's computer and of the model
  servers, each in its own group (CPU, RAM, GPU, GPU memory, temperature, power, disk, uptime, the round trip); what the
  harness does (sessions, tasks, helpers, models, tool runs, MCP); the model's speed now, its usual speed and a small graph of
  the last calls, with today's tokens, requests and cost; what it learns, where the harness has a learning worker; and the
  health of each part, with what is wrong a click away. Sections fold, and what is shown is chosen and kept. It is fed by
  `GET /activity`, which counts what xnloom keeps anyway; nothing is estimated.
- xnloom TUI: the context on the right shows what the desktop shows: Harness, Model with its size and precision, Performance as
  measured (speed, also while it streams, first token, prompt, tokens, time, xnloom's own time, GPU, cost, the context used),
  Assistants, Workspace, Tools in groups, the Skills used in the answer and Memory. When the window is low, the parts that
  matter least fold to one line that keeps what they say at the right.
- Model profiles: the window, sampling, thinking, a note and when to shorten old tool results, per family of models, kept in
  their own repository and updated without a new release (`xnloom profiles`, and under Models). Sampling goes only to models
  on your own hardware; one wrong value stops a collection from being installed.
- GitHub Actions: tests, lint, interface tests in Chromium and WebKit, dependency audits, a secret scan of the whole history,
  packages with a contents list (SBOM), nightly builds and draft releases from tags.
- Harness: one loop for every model, with retries, fallbacks, compaction, repair of small models' tool calls, loop detection, a
  check of the answer against what was really done, helpers that read in parallel, and a plan for longer work.
- Models: Ollama, llama.cpp, LM Studio, MLX, vLLM, any server with the OpenAI API, OpenAI, a ChatGPT plan, Anthropic, Gemini,
  Mistral, OpenRouter. Automatic choice per request with its reason, local first, prices of remote models and a cost limit, and a switch for local only.
- Permissions per folder, a sandbox for commands, questions with the change shown first; memory you can see and change; Agent
  Skills; MCP servers.
- Desktop app with a workbench (files, changes, terminal), undo per answer, command palette, splash, tray icon; terminal interface with plan, /continue and /attach; command line.
- Connected mode with channels, and a development harness as one more connection; `xnloom version` names the harness in use; first-run setup; backups; evaluations against real models; release candidates.
- Web search with the service you choose: SearXNG, Brave Search, Tavily, Exa or Ollama web search (`xnloom search`, Settings >
  Web search, and a question in `xnloom setup`); off until one is chosen.
- Desktop app with a compact design: text in pixels that the computer's scaling makes larger, one set of sizes for every part,
  a status bar of one line, a menu that can be made narrower, icons only or hidden, a context with parts that fold, and
  Settings > Appearance with density, text sizes, themes (black, dark, light, system) and Ctrl with + and - (Inter and
  JetBrains Mono as fonts).
- The desktop window on Linux (WebKit) no longer shows a question, the last step or terminal output up to 15 s late: WebKit
  kept the end of a stream until more came, and the server now sends a short comment after a moment without news. The
  interface's tests also run in WebKit (`ui/webkit.sh`).
- Performance: every model call is measured and kept (tokens per second, first token, prompt speed, load time, tokens, the
  whole answer's time and xnloom's own part, cost of remote models), by the model server where it reports its times and else by
  xnloom's clock; nothing is estimated. A Performance part in the context shows it live, with GPU load and memory where they
  are known; `xnloom performance` and `GET /performance` give the history, which the automatic choice uses as a model's speed.
  Connected Mode shows what Ops Center measured.
- Folders on another computer over SSH: Projects > Open a folder > On another computer, or `xnloom connect <name>
  ssh://you@computer`. xnloom is started there when it is not running and reached through an SSH tunnel with your own keys; its
  folders are shown to choose from, and the files, Git, commands and your own terminal are on that computer. The token is only
  kept in memory.
- A request no longer waits for a provider to list its models (up to a second for a platform with many): a list older than a
  minute is used and asked for again meanwhile, and the server asks for the lists when it starts.
- Packages for Fedora 45 and EL10.
