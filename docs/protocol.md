# Harness Protocol, version 1

HTTP and JSON between a client (desktop app, terminal interface, command line) and a harness: the one on this computer, or
another server that implements the protocol. All paths below start with `/harness/v1`.

## Rules

- A server advertising `device_file_policy` enforces paired restrictions on file access and Git diffs when the
  authenticated proxy adds `x-xnloom-device-policy: 1`. This header only narrows access. A proxy must refuse
  these operations from paired clients if that capability is absent. Apply the same settings whitelist at the proxy.
- A lost response to a mutation leaves the result unknown. Check server state before asking again.
  Task streams resume after the last sequence number. A closed connection alone never means success.

- **Authentication.** Every request carries `Authorization: Bearer <token>`. Nothing is answered without it.
- **Other devices.** A harness that lists `devices` also serves your other devices (a phone) through Tailscale or a TLS proxy. The
  local server's own token is taken only from its own computer (a loopback address, no proxy headers, not on the listener for
  Tailscale); another device pairs once and
  uses an access token of its own, from `POST /devices/token`. Such a token is good only for a fixed list of requests (the
  same through `/connect/{name}`): reading, sessions and their messages, tasks, approvals, memory, and in workspaces already
  open their files and Git state, `PATCH /workspaces/{id}`, and of `PATCH /settings` only `profile` and `default_model`.
  Anything else answers 403 `not_allowed`: terminals, folders, opening or removing workspaces, Git commits, worktrees, layouts,
  skills, profiles, providers, the other settings and devices (but `POST /devices/sign-out`); so does a file that can hold keys.
  `/info` then leaves out `terminal`, `folders`, `layouts` and `worktree`, and adds `device`. A body larger than 40 MB, or
  4 KB for `/devices/pair` and `/devices/token`, answers 413 `too_large`, also when it is sent without a length.
- **Compatibility.** A client reads `protocol` and `capabilities` from `/info` and uses only what is listed. A server may
  add fields, event types and capabilities within version 1; a client ignores what it does not know. Removing or changing
  the meaning of a field needs version 2, under a new path.
- **Errors.** Status 4xx or 5xx with `{"error": {"code": "busy", "message": "text for the user"}}`.
- **Times** are seconds since 1970, as numbers. Ids are opaque strings.
- **Signing in.** A harness that keeps users lists `login` and takes `POST /login` without a token: `{"username", "password"}`, or
  `{"refresh"}` from the last answer. It answers with `token`, `expires_in` (seconds), `refresh` and `user`. A refresh token works
  once. A harness without `login` gives out access tokens itself.
- **Channels.** A harness that runs more than one version of itself, such as `stable` and `development`, lists them in `channels`
  in `/info`. A request with the header `xnloom-channel: <name>` is answered by that one; without it, by `stable`. A channel it does
  not have is answered with 409 `no_channel`. Each task records its channel in `details.channel`.
- **Remote harnesses.** A client never talks to a remote harness itself. The local server keeps the address and token of each
  connection and passes on `/connect/<connection>/harness/v1/...`. A remote address must use HTTPS, or be `ssh://[user@]host[:port]`:
  the local server then starts xnloom there with `ssh <host> xnloom serve --background` (which prints `url` and `token` as JSON),
  keeps the token in memory only, and passes requests through `ssh -N -L` from a socket in a folder that only the user may
  enter (never a TCP port, which another user could take first) to that computer's 127.0.0.1. A request that changes something
  is not sent again after it may have arrived; one that only asks is, once, through a new tunnel.

## Required of every harness

| Request | Answer |
|---|---|
| `GET /info` | `protocol`, `server`, `version`, `name`, `user` (or null), `capabilities`, `modes`, `sandbox` |
| `GET /models?agent=` | `models`: `name` (`provider/id`), `provider`, `id`, `local`, `context`, `vision`, `tools`, `embeddings`, `success`, `tokens_per_second`, `price` (dollars per million tokens `[in, out]`), `cost` (one figure for a typical request, null for local models), `cached` (share of input your runs read from the provider's prompt cache) (null when unknown); `problems`: provider name to reason; `default`: the model a session without one uses, or `auto` for the choice made per request |
| `GET /agents` | `agents`: `name`, `title` |
| `GET /tools?agent=` | `tools`, those of that agent when it is given: `name`, `description`, `kind` (`read`, `edit`, `run`, `network`, `memory`, `external`, `open`), `source` |
| `GET /sessions?q=&archived=1` | `sessions`: `id`, `title`, `agent`, `model`, `pinned`, `archived`, `updated_at`, `turns`, `last_status`, `workspace_id` |
| `POST /sessions` | body `agent`, `title`, `model`, `workspace_id` (all optional); answers with the session |
| `GET /sessions/{id}` | the session with `turns` (tasks, oldest first) and `workspace` |
| `PATCH /sessions/{id}` | any of `title`, `pinned`, `archived`, `model`, `agent`, `workspace_id` |
| `POST /sessions/{id}/messages` | body `text`, `images` (`media_type`, base64 `data`), `model`; `replace` is the id of an earlier task that this message, and the answer to it, take the place of. Answers with the task |
| `GET /tasks/{id}` | the task, with its open `approvals` |
| `POST /tasks/{id}/cancel` | 204; the task ends with status `cancelled` |
| `GET /tasks/{id}/events?after=N` | server-sent events, see below |
| `GET /approvals` | open questions of all tasks |
| `POST /approvals/{id}` | body `decision` (`allow`, `always`, `deny`) and `note` |

A **task** has `id`, `session_id`, `status`, `request`, `images`, `answer`, `reason` (why it did not complete), `model`, `usage`
and `details`. Status is `queued`, `running`, `waiting` (for an approval), or one of the final ones: `completed`, `partial`,
`failed`, `cancelled`, `interrupted` (the server stopped).

`GET /info` can include `core` with `version` and `sha256`, a fingerprint of the installed loop modules and shared
compaction code. `details.core` records that identity for the task itself. If it is absent, the harness did not report it for
that task. A connection does not substitute the local server's identity for the remote harness's.

A finished task can include `details.outcome`. Its `answer` is `answered`, `partial` or `none`. Its `verification` is
`unverified`, `tests_passed` or `tests_failed`. `completed` remains the execution status. Project tests describe the
checks that ran, and may cover only part of the requested work. See `details.checks.tests` for their scope and result.

A harness that runs approved work after the answer gives a task two more lists: `approvals`, questions that are still open when
the task has ended, and `actions`, the decided ones: `id`, `tool`, `status` (`approved`, `executing`, `executed`, `failed`,
`rejected`, `expired`) and `result`.

An **approval** has `id`, `task_id`, `tool`, `source`, `arguments`, `reason`, `preview` (may hold a `diff`), `where` (the machine
the tool runs on) and `rule`: what `always` would allow from then on, or null when that is not offered.

## Events

Each message is `id: <seq>` and `data: {"seq", "at", "type", "data"}`; `at` is when the harness noted it, in seconds since 1970 by its own clock. `seq` grows by one or more. A client that loses the connection
asks again with `after=<last seq>`. Comment lines keep the connection open. The stream ends after `finished`.

| Type | Data |
|---|---|
| `started` | `agent` |
| `routed` | `model`, `reason` |
| `context` | `skills`, `memory`, `context` (`limit`), `where` (`model`, `tools`, `workspace`), `prepare_ms`: the harness's own work before the first model call |
| `delta` | `kind` (`text` or `thinking`), `text`, `pieces`: how many pieces the model server streamed for it |
| `model_call` | `model`, `provider`, `local`: a call to the model starts |
| `discard` | the text so far is withdrawn; the answer starts again |
| `status` | `text`: what is going on, for a harness that does not stream its answer |
| `tool_started` | `id`, `tool`, `arguments`, `helper` when a helper does it |
| `output` | `text`: live output of the running command |
| `tool_finished` | `id`, `tool`, `status` (`executed`, `failed` or `denied`), `output`, `ms`, `helper` |
| `approval`, `approval_done` | `approval`; `id` and `decision` |
| `approval_card` | `keys`: the answer offers these inbox items to decide (capability `inbox`) |
| `usage` | token counts, `tokens_per_second`, `first_token_ms` |
| `retry`, `fallback`, `compacted`, `sent_back`, `loop_detected`, `answer_check` | what the harness did to keep the task going |
| `plan` | `steps`: `text` and `status` (`pending`, `active`, `done`); each event replaces the plan before it |
| `file_changed` | `root`, `path`, `created`, `diff`: a file tool changed a file. What it was before stays on the harness. A picture has an empty `diff` |
| `image_saved` | `op` (`generate` or `edit`), `prompt`, `model`, `seconds`, `source` (edit: the path or `attached:N`), `images`: `path`, `bytes`, `width`, `height`. The pictures are files in the folder (`GET /workspaces/{id}/file`). A finished task keeps them in `details.images` |
| `helper_started`, `helper_finished` | `helper`, `task`, `request`; `status` when it ends |
| `measured` | a model call as it was measured, when it ends (capability `measured`), see below |
| `finished` | `status`, `answer`, `reason`, `model`, `usage`, `details`; `details.calls` holds the last 30 `measured` calls and `details.total_ms` the whole answer's time |

`delta` events are dropped from storage when the task ends: a client that comes later gets the whole answer in `finished`.

A `measured` call has `model`, `provider`, `local`, `status` (`ok` or `error`), `where` (where the model runs), `total_ms`,
`ttft_ms`, `load_ms`, `prompt_ms`, `gen_ms`, `input_tokens`, `output_tokens`, `cached_tokens`, `gen_tps` with `gen_source`
(`server` when the model server timed the generation, `client` when the harness's clock did, between the first and the
last piece), `prompt_tps`, `e2e_tps`, and where known `cost` (US dollars, from the tokens and the model's price), `vram` and
`size` (bytes of the model in the GPU's memory and in all), `gpu` (`host`, `name`, `percent`, `memory_used`,
`memory_total`: the GPU while the call ran), `average_tps` and `average_of` (the median speed of the model's last calls),
`harness_ms` (the harness's own work since the call before, tools and questions left out), `helper`, and `id` when the
harness may send it again after a lost connection. A value nobody measured is null or left out, never an estimate.

## Optional, by capability

| Capability | Requests |
|---|---|
| `memory` | `GET`/`POST /memory`, `PATCH`/`DELETE /memory/{id}`, `POST /memory/import` |
| `skills` | `GET /skills`, `GET /skills/{name}`: `name`, `description`, `label` (version), `author`, `license`, `compatibility`, `tools`, `permissions`, `requires`, `missing`, `dependencies`, `source`, `enabled`. On the local harness also `POST /skills` (`source`), `POST /skills/update` (`name` or none: `updated`: `name`, `before`, `after`, `warnings`, and `error` for a skill whose source failed), `PATCH` (`enabled`) and `DELETE` |
| `workspaces` | `GET`/`POST /workspaces`, `PATCH`/`DELETE /workspaces/{id}` |
| `login` | `POST /login`, see Rules |
| `delete_session` | `DELETE /sessions/{id}`: 204, or 409 while a task runs |
| `images` | `images` in a message. A task gives each one back with its `data`, or with an `id` for `GET /images/{id}` (`media_type`, `data`) |
| `edit_message` | `replace` in a message |
| `routing` | `POST /route`: which model would be chosen, and why |
| `search` | `PATCH /settings` with `search` (`searxng`, `brave`, `tavily`, `exa`, `ollama`, or `""` for none), `search_url` (SearXNG) and `search_key` (kept apart, never sent back; `""` deletes it). `GET /settings` gives `search`, `search_url`, `search_problem` (why it cannot be used now, or null) and `search_services`: `name`, `label`, `note`, `keys`, `needs_key`, `needs_address`, `sends_to`, `has_key`. `POST /search` (`query`): `service` and `results` (`title`, `url`, `text`), as the assistant gets them; 409 when no service can be used, 502 when the service fails |
| `metrics` | `GET /metrics`: load of the machine |
| `measured` | `measured` events, see Events |
| `performance` | `GET /performance?model=&limit=`: the kept measurements. `models`: per model, over its last 200 calls, `calls`, `failed`, the medians of `gen_tps`, `ttft_ms`, `prompt_tps`, `total_ms`, `harness_ms` of the calls that succeeded, the sums of their `input_tokens`, `output_tokens` and `cost`, and `last`; `calls`: the latest calls (of `model` when given), newest first |
| `tasks` | `GET /tasks`: every task that runs or waits now, with `session_id`, `title`, `status`, `request`, `model`, `started_at` |
| `undo` | `GET /tasks/{id}/changes`: `changes`, the files the task changed: `root`, `path`, `created`, `added`, `removed`, `diff`, `state` (`here`, `undone`, or `changed since` when it was changed again after the task). `POST /tasks/{id}/undo` with `paths` (all when left out) puts them back as before the task, and answers like `GET`; 409 while the session works, or when a file was changed since |
| `files` | `GET /workspaces/{id}/files?path=` lists a folder: `entries` with `name`, `path`, `kind` (`file`, `folder`, `link`), `size`, `generated`; `?q=` finds files by name: `files`. `GET /workspaces/{id}/file?path=` gives `text` and `version`, or `media_type` and base64 `data` for a picture, or `why` it is not shown. `PUT` with `path`, `text` and the `version` it was read at saves it; 409 when the file changed on disk since. The folder's fence applies, also to links |
| `git` | `GET /workspaces/{id}/git`: `repository`, `branch`, `upstream`, `ahead`, `behind`, `files` (`path`, `state`, `staged`), `more` (files not listed), `log` (`id`, `title`, `author`, `at`); `GET /workspaces/{id}/git/diff?path=`: `diff`; `POST /workspaces/{id}/git/commit` with `message` and `paths` |
| `terminal` | Only a harness on the person's own computer offers it, and only to its own clients. `POST /workspaces/{id}/terminals` with `columns`, `rows` opens the person's shell in the folder: `id`, `workspace_id`, `folder`, `exit_code`. `GET /terminals` lists the open ones, each also with `host` (the computer it runs on) and `started_at`. `GET /terminals/{id}/output?after=N` is a stream of `{data: base64, at}` and finally `{exit_code}`; `POST /terminals/{id}` with `text` (keys typed) and/or `columns`, `rows`; `DELETE` closes it. The assistant never sees a terminal |
| `queue`, `attach`, `session_settings`, `layouts`, `worktree` | Several sessions at once, from several clients: see below |
| `code_tools` | The assistant has `repo_map`, `search_code` and `diagnostics` in a folder (see the guide). Their steps are `tool_started` and `tool_finished` like any other |
| `image_tools` | The assistant has `generate_image` and `edit_image` when `image_model` is set (see the guide). `GET /settings` gives `image_model`, `image_seconds` and `image_problem` (why it cannot be used now, or null); `PATCH /settings` changes them (`image_model` `<provider>/<model>`, `""` for none; `image_seconds` 30 to 3600). `GET /image-models`: `model`, `problem`, `seconds` and `found`, the models the providers list whose names say they make pictures. Events `image_saved` |
| `check_tests` | When a task changed files, the harness runs the project's tests before the answer (see Checks before the answer, below). `GET /settings` gives `check_tests` and `check_seconds`; `PATCH /settings` changes them (`check_seconds` 10 to 3600) |
| `folders` | Offered with `terminal`. `GET /folders?path=` lists a folder of that computer, the home folder without `path`: `path`, `parent` (none at the top), `home`, `folders` (names; hidden ones are left out), `more` (folders not listed past 1000). To choose a project on a computer the window reaches over SSH |
| `devices` | Your other devices. Without a token: `POST /devices/pair` with `code` (made on the computer) and `name` answers 201 with `device` and `secret` (shown once; 401 `bad_code` for a code that is wrong, used or older than ten minutes; 429 after too many wrong ones); `POST /devices/token` with `secret` answers `token` and `expires_in` (seconds; 401 `signed_out` when the device was removed). With the computer's own token: `GET /devices` (`devices`: `id`, `name`, `created_at`, `last_used_at`, `last_address`; `public_url`; `enabled`, false when other devices have no way in; `addresses`: `via` (`tailscale` or `proxy`) and `url`, the easy way first), `POST /devices/pairing` with `name` and optionally `via`: `code`, `expires_at`, `url` (for a QR code), `via` (409 `not_configured` without a way in), `GET /devices/tailscale`: `on`, `url`, `port`, `listening`, `name` (this computer in the tailnet), `served`, `funnel`, `problem`, `code`; `POST /devices/tailscale` with `on` and optionally `https_port`: the same and `note` (409 with the `code` `not_installed`, `not_running`, `no_magicdns`, `no_https`, `not_allowed`, `port_busy`, `funnel` or `tailscale`), `PATCH /devices/{id}` with `name`, `DELETE /devices/{id}`: 204, and the device's tokens and open streams end at once. With a device's token: `POST /devices/sign-out` |
| `inbox` | A harness with an approvals inbox of its own (Ops Center): everything that waits for the signed-in person's decision, not only the questions of tasks. `GET /inbox?keys=&session=` lists `items`: `key`, `source`, `source_label`, `title`, `detail`, `risk`, `level`, `code`, `requested_by`, `at`, `expires_at`, `open` (where it is decided when not here), `note`, `can_approve`, `can_reject`, `confirm` (high risk: ask once more before approving), `here` (asked in that session), `fp` (what a decision is bound to), `arguments`, `arguments_text` and `reason` (agent actions: every argument, and `arguments_text`, the canonical ASCII-only JSON the harness binds the decision to, which a client shows verbatim and uncut before the agent's own reason and apart from it; a client approves an item with `arguments` only when `arguments_text` is non-empty printable ASCII, and shows format, control and separator characters of other text as `\u` escapes); and `total`. `keys` keeps only those items (comma-separated), `session` marks what was asked in it. `POST /inbox/decide` with `keys`, `decision` (`approve` or `reject`) `confirm` (true only after the person confirmed a high-risk item) and `fingerprints` (`key` to the `fp` the person saw) answers `results`: `key`, `ok`, `status` (200; 403 not allowed; 404 no longer waiting; 409 changed since it was listed, list it again; 428 needs `confirm`), `title`, `message`. Only the person's own action decides: a client never sends it for a model. A task whose answer offers decisions has `details.approval_card` (`keys`), and its events end with `approval_card` before `finished` |
| `agents_live` | What the harness's agents do now; see Agents at work, below |
| `providers`, `mcp`, `agents`, `connections` | `/settings`, `/settings/{providers,mcp,agents,profiles}/{name}`, `/mcp`. A secret is written with `secret` and never sent back; `has_key` and `has_token` say that one is stored. A provider whose kind has `sign_in` takes no secret: `POST /settings/providers/{name}/sign-in` answers with the `url` to open in a browser, `GET` with `state` (`waiting`, `done`, `failed`) and `problem`, and `POST` with `callback` takes the address the browser ended at when it runs on another computer. `GET /settings/providers/found`: `found`, model servers that answer on the harness's own computer at their usual addresses and are not added yet: `kind`, `base_url`, `label`, `models`, `examples` |

## Checks before the answer

A harness with `check_tests` runs the project's tests when a task changed files, before it gives the answer. They are a command
like any other: the folder's permissions decide, and an `approval` is asked where the folder asks about commands. The events:

- `answer_check` with `check: "tests"`, `round` and `what`: the tests are run, or failed and the model was sent back once.
- `tool_started` and `tool_finished` with `tool: "run_command"`, `arguments.command`, and `check: "tests"`: the run itself,
  with its output. A client that knows nothing of checks shows it as a step.

`details.checks.tests` of the finished task says how it went: `status` (`passed`, `failed`, `not_run`, `unfinished` when it
was stopped or broke, `none` when no test command was found or the command found no tests), `command`, `by` (`xnloom`, or `assistant` when the assistant ran
the same command after its last change and it passed, so it was not run again), `rounds`, `seconds`, `fixed` (passed after the
model was sent back), `reason`, and for a failure `exit_code` and the end of the `output`. An answer whose tests still fail or
did not run ends with a line that says so.

## Several sessions at once

Sessions live in the harness, not in a client. A client that closes, crashes or loses its connection leaves the work going on;
another client, or the same one later, attaches again and reads the events from where it was (`after=<last seq>`). When the
harness itself stops, its running tasks end as `interrupted` and its terminals close: it says so honestly, and `/info` gives
`started_at`, so a client can tell a harness that was started again from a connection that came back.

**`queue`.** One task runs in a session at a time. The harness also limits how much runs at once (setting `limits`: `running`,
tasks in all, default 4; `local_model`, tasks per model on the harness's own hardware, default 1; `models`, `"<provider>/<model>"`
to tasks; `per_minute`, provider to requests a minute; 0 is no limit). A task over a limit has status `queued` and waits; it
runs when its turn comes. A task that asks a question lets its model go while it waits for the answer, and gets it back first.

- `POST /sessions/{id}/messages` also takes `queue` (true: when the session works, the message waits for its turn instead of
  being refused with 409 `busy`), `background` (it waits behind interactive work) and `idempotency_key` (or the header
  `Idempotency-Key`): a message sent again with a key the session has seen is not sent twice; the answer is the first task, with
  `repeated: true`.
- Session rows (`GET /sessions`) and `GET /sessions/{id}` add `status`: `idle`, `queued`, `thinking`, `generating`, `executing`,
  `waiting_approval`, or how the last task ended (`completed`, `partial`, `failed`, `cancelled`, `interrupted`); `task_id`, the
  task that runs or waits; `queue`, why it waits, as a sentence for the user (null when it does not); `clients`; and `usage`
  (`input_tokens`, `output_tokens`, `cost`, `tokens_per_second` of the last answer). Other harnesses may add `disconnected` and
  `learning`.
- `GET /tasks` and `GET /tasks/{id}` add `queue`.
- The event `queued` (`reason`, `position`) says that a task waits and why; it may come more than once while the reason changes.
  A `status` event with the same words follows, for clients that know only that.
- `GET /queue`: `running` and `waiting` (`task_id`, `session_id`, `title`, `model`, `local`, `priority` (`interactive` or
  `background`); waiting ones also `reason` and `position`), `limits`, `files` (files held by a task: `path`, `task_id`,
  `session_id`, `title`) and `terminals` (how many are open).

Two sessions in one folder may change the same file. While a task changes a file, the file is held: another session's tool
that wants to change it gets an error naming the session that has it, and its assistant waits or does something else.

**`attach`.** `POST /sessions/{id}/attach` with `client_id` (the client's own id), `kind` (`desktop`, `tui`, `cli`, `web`,
`other`) and `name`: the session is open in that client. The answer has `clients` and the session's `status`. A client sends it
again at least every 90 seconds while it shows the session; one that does not is dropped. `POST /sessions/{id}/detach` with
`client_id`, or without to drop every client: `detached`, `clients`. `GET /clients`: session id to its clients (`id`, `kind`,
`name`, `since`, `seen`). `GET /sessions/{id}` adds `shared_with`: other sessions in the same folder that work now or are open.

**`session_settings`.** `settings` in `POST /sessions` and `PATCH /sessions/{id}`, kept with the session and given back with it:
`instructions` (text added for this session only), `memory` (false: the session neither reads nor writes memory), `skills`
(names; only these are offered), `tools` and `mcp` (names; only these), `mode` (instead of the folder's mode, for this
session only; the folder's rules and network setting stay). A setting that is left out is the harness's own. `worktree` is set by the harness.

**`worktree`.** `POST /sessions/{id}/worktree` with `branch` (optional, `xnloom/<id>` without it): the session gets a Git
worktree of its folder's repository on that branch, in a folder of its own that is opened as a workspace with the same mode and
rules, and the session works there from then on. It answers with that workspace. 409 when the session works, has no folder, or
the folder is not in a Git repository.

**`layouts`.** What a client shows, kept in the harness so another client, or the same one on another day, can show it again.
`GET /layouts`: `layouts`; `POST /layouts` with `name`, `client` (who saved it: `desktop`, `tui`, `cli`), `data` (the client's
own arrangement, an object only that client reads) and `sessions` (ids): saves it, over one with the same name. `GET`, `PUT`,
`DELETE /layouts/{id}`, where `{id}` may also be the name; `PUT` with a name another layout has is 409 `name_taken`. A client
that cannot read another client's `data` shows the `sessions`.

`GET /activity` adds `sessions`: `rows` (`id`, `title`, `status`, `queue`, `model`, `clients`, `helpers`), `running`, `queued`,
`background`, `terminals`, `clients` and `limits`.

## Agents at work

A harness with `agents_live` tells which agents it has and what each does now, for a list that follows their work.

`GET /agents/live`: `agents`, `at` (now on the harness's clock) and `source` (who answers: `xnloom`, or the kind of harness the
local server read them from, such as `ops-center`). Each agent, busiest first (`waiting`, `working`, `queued`, `failed`, `idle`,
`off`), then by title:

| Field | |
|---|---|
| `name`, `title`, `description` | as in `GET /agents`; `description` is one line of what it is for, or null |
| `model` | the model of its task, else the one it is set to use (`auto`), or null |
| `state` | `idle`, `queued`, `working`, `waiting` (for a person's answer), `failed` (its last task, for ten minutes or as long as the harness says), `off` |
| `task` | the task it works on or waits with, or null: `id`, `title` (the request, cut), `status`, `session_id` (the session that holds it, when this client may open it; else null), `session` (its title), `model`, `started_at`, `ended_at`, `reason` |
| `running`, `queued` | how many of its tasks run and wait |
| `step` | its latest step, or null: `at`, `text`, `tool` (or null), `kind` (`step`, `tool`, `question`, `problem`, `done`) |
| `active_at` | when it last did something, or null |
| `problem` | why its last task failed, when `state` is `failed` |

`GET /agents/live/{name}`: the agent as above with `steps` (the last 30 of its task, or of its last task when it has none now)
and `recent` (up to five of its last tasks, as `task`). 404 for an agent it does not have. Neither request changes anything.
A client asks again every few seconds while an agent works, and less often when all are idle; the answers say nothing that
`/sessions` and the tasks do not say to the same user. Both are allowed to another device.

**Through a connection.** The local server passes `/connect/{name}/harness/v1/agents/live` on to a harness that lists
`agents_live` itself. A harness whose `/info` says `server: "ops-center"` and that does not list it has its agents in its own
API, beside the protocol at the same address: the local server then reads them there, with the connection's token and only by
`GET` (`/ai/agents`, `/ai/tasks?view=summary`, `/ai/actions?status=pending` and `/ai/tasks/{id}/activity?after=N`, only the
new steps each time), keeps the answer two seconds, and adds `agents_live` to that harness's `/info` as it passes it on. A task
there opens as a session (`session_id`) when it is the signed-in person's own web conversation. Any other harness shows no
`agents_live`, and a client shows its assistants from `GET /agents` as before.

