# Extending xnloom

Four ways to give the assistant more to work with, from the one that needs no code to the one that needs most.

| | Code? | Where |
|---|---|---|
| a skill: a procedure for one kind of work | no | a folder with `SKILL.md` |
| an MCP server: tools of another program | no, or a server in any language | `xnloom mcp add` |
| a provider: another kind of model server | Python, when it does not speak the OpenAI API | `src/xnloom/providers/` |
| a built-in tool | Python | `src/xnloom/tools/` |

## Skills

A skill is a folder with a `SKILL.md` in the open [Agent Skills](https://agentskills.io) format, and optionally text files it
refers to. The header names the skill and says when it applies; the body is the procedure.

```markdown
---
name: release-notes
description: Write release notes from the commits since the last tag. Use when asked for release notes or a changelog.
license: Apache-2.0
metadata:
  version: "1.0"
  author: you
  category: documentation
  permissions: [read, run]
  requires: [git-workflow]
  triggers: [release notes, changelog]
compatibility: Any agent that reads Agent Skills; needs git
---
1. Find the last tag with `git describe --tags --abbrev=0`.
2. ...
```

- `description` decides when the skill is read: say what it does and when to use it, in words a request would use.
- `metadata.tools` (or the standard `allowed-tools`) lists the tools the procedure relies on. A skill whose tools an assistant
  does not have is not offered to it. A skill never grants a tool or a permission; it is advice.
- Raise `metadata.version` on every change. xnloom shows the version, author, licence and where it came from.
- `metadata.permissions` says what the procedure normally needs; `metadata.requires` names other skills it builds on, and xnloom
  says which of them are missing; `dependencies` lists software it uses (`python>=3.8, pandas`). All are shown before and after
  installing; none grants anything, and a form xnloom cannot read is left out rather than making the skill unusable.
- Files that come with a skill are read, never run. The assistant reads one with `read_skill` and its `file`; templates are
  a good use (`templates/nginx-site.conf`). Only text files are kept: give a file without a known ending `.txt` (`app.service.txt`).
- The automatic check warns about addresses in a skill, except names and networks reserved for examples (`example.com`,
  `192.0.2.0/24`, `2001:db8::/32`), loopback, and variables of a configuration file (`https://$host`). Use those in examples.

`xnloom skills add <folder, .zip or Git address>` installs one and shows what to check; `xnloom skills show <name>` shows it with its
manifest; `xnloom skills update [name]` fetches skills again from where they came from (Update on the Skills page). With
`skill_sources` in `config.yaml` (addresses or folders), skills are installed only from those: an address on the same host under
the same path, without `.` or `..`, and a folder after following `..` and links. An update goes on when one source cannot be
reached, and says which skills were not updated and why.
How skills are chosen: those set to always apply are read for every request of their assistant; the others when a request
matches their name, description or triggers. A few are added in full and the rest by name, so the assistant can read one with
`read_skill` when it needs it.

The [xnloom skills](https://github.com/Xnett-Dev/xnloom-skills) library has general skills and a check (`check.py`) that every
skill must pass: a valid header, no risky instructions, and an `evals.yaml` whose requests lead to the right skill.

## Model profiles

A profile says what is known to work best with a family of models, apart from xnloom's code, so that it can be improved without
a new release of the program. It is one YAML file:

```yaml
name: qwen3-coder                   # a-z, 0-9, . and -
title: Qwen3-Coder
version: 1.0.0                      # raised on every change
match: ["qwen3-coder*"]             # the model's id without the provider; * and ?; case does not matter
context: 262144                     # the window it was trained for; used for a service that does not say its own
think: false                        # thinking on or off where the server can be told; left out: the model's default
sampling: {temperature: 0.7, top_p: 0.8, top_k: 20, repeat_penalty: 1.05}
prompt: Call tools by their exact names.      # up to 1000 characters, added to the instructions for this model
compact_at: 0.6                     # share of the window older tool results may fill before they are shortened
source: https://...                 # where the values come from
```

Sampling takes `temperature`, `top_p`, `top_k`, `min_p`, `presence_penalty`, `frequency_penalty`, `repeat_penalty` and `seed`,
and is sent only to models on your own hardware: services tune their own and refuse some values. The window is used only for
services: a server on your own hardware often serves less than the model was trained for, so set its window on the provider. Of the profiles whose pattern
fits a model, the one whose pattern says most wins; an id with a path, as gateways give them (`node/qwen3:8b`), is also matched
on its last part. A profile with a wrong value is not used, and the reason is shown; a field xnloom does not know is left out with
a warning, so an older xnloom can read a newer collection.

xnloom comes with the profiles of the xnloom model profiles repository (`packaging/sync-profiles.sh` copies them in when the
package is built). `xnloom profiles add <folder or Git address>` installs a collection; it replaces built-in profiles of the
same name. One broken profile stops the installation, so a half-broken collection is never used. `xnloom profiles update`
fetches the installed collections again, `xnloom profiles remove <source>` removes one, and `xnloom profiles` lists them with
the models each is used for (also under Models in the app). `skill_sources`, when set, limits where profiles come from too.
The profile in use is shown with each answer's context.

## MCP servers

Any [MCP](https://modelcontextprotocol.io) server adds its tools, over standard input and output or HTTP:

```
xnloom mcp add files npx -y @modelcontextprotocol/server-filesystem /srv/docs
xnloom mcp add --token tracker https://mcp.example/mcp
```

Its tools pass the same permission check as the built-in ones, and each is asked about until you allow it. The token is kept
in the keyring.

## Providers

Most model servers speak the OpenAI chat API; for them, add a provider of kind `openai-compatible` with the address. A new
kind is only needed for another protocol, or to give a known server its usual address and a name.

A provider is a class in `src/xnloom/providers/` that implements `AIProvider` (`base.py`):

| Method | Does |
|---|---|
| `chat(system=, messages=, tools=, model=, max_tokens=, on_delta=)` | one call; returns a `ProviderResult` with the text, tool calls, stop reason and token counts. `on_delta` receives text while it is written |
| `models()` | the models served now: `id`, and `context`, `vision`, `tools`, `price` when the server says |
| `tool_result_messages(calls, results)` | the history entries that carry the tools' results back |

The history is one generic shape for every provider (see the top of `base.py`); a provider translates it to its own format
and back. Errors are raised as `ProviderError` and never turned into an answer. Register the kind in `factory.KINDS` with its
label, usual address, whether it needs a key and whether it normally runs on your own machine, and build it in
`factory.build`. Whether a provider counts as local is decided by its address, not its kind.

Test it against a stand-in server that speaks the real protocol, as `tests/conftest.py` does for the OpenAI API. No test may
need a key or a real model.

## Built-in tools

A tool is a `Tool` (`src/xnloom/tools/registry.py`):

```python
Tool("word_count", "Count the words of a file in the workspace.",
     parameters(("path",), path=("string", "the file, relative to the workspace")),
     run=lambda context, path: {"words": len(policy.inside(context.workspace, path).read_text().split())},
     kind=policy.READ, detail=lambda a: a.get("path", ""))
```

- `kind` (`read`, `edit`, `run`, `network`) and `detail` (the path, command or host) are what the permission policy decides
  on. Every call goes through `registry.call`: the arguments are checked against `parameters`, the policy allows, refuses or
  asks, and only then does `run` run. A tool never checks permissions itself and never runs outside `call`.
- `preview` shows what will happen before the user is asked, such as the diff of a change.
- `settle(context, arguments)` makes the arguments exact before anyone is asked, so what is allowed is exactly what runs
  (`diagnostics` names the checkers' commands this way, and the policy decides on those).
- `run(context, **arguments)` returns data that can be written as JSON. The `ToolContext` gives the workspace, memory, skills
  and a way to report progress (`emit`); a tool touches nothing else.
- Paths are resolved with `policy.inside`, which refuses anything outside the workspace, also through links.

Add the tool to the `TOOLS` list of its module; the runtime offers it (`runtime._tools`). Tools for files and commands are
offered only with a folder open. Test the tool through `registry.call`, with the policy that applies.

## Memory

Memory is a table of short facts in the local database (`src/xnloom/memory/engine.py`). Each fact has a key, the text, where
it came from and a scope: `user` (every session), `agent` (one assistant), `workspace` (one project) or `session`. A run sees
only its own four scopes, so one project's facts never turn up in another.

The assistant saves a fact with `remember` and finds one with `search_memory`; the facts that match a request are also put in
its context. Search is by words, and by meaning as well when an embedding model is set; facts saved under another embedding
model are found by words until they are indexed again. Text that looks like a password or key is refused.

People see and change memory with `xnloom memory` and on the Memory page of the app; `export` and `import` move it as JSON.
A connected harness keeps its own memory, and shows it only to a user it has signed in.
