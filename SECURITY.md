# Security

## What protects you

- Only local models also covers automatic routing, scoped memory and code embeddings. Check each provider’s
  local designation before use. A remote embedding provider falls back to word search under this policy.
- Paired devices need server-side checks on file reads, writes and Git diffs over connections.
  If sign-out cannot be confirmed, revoke the device on the computer.

- **The model decides nothing.** Every tool call passes one check on your computer: allowed, asked about or refused.
- **A project is a fence.** File tools cannot leave the folder you opened, also not through links.
- **Commands run in a sandbox** (bubblewrap): the project, the installed programs and an empty home folder; no network unless you
  allow it for the project. `xnloom doctor` says if the sandbox cannot be used. A command then runs as you, so read it before you allow it.
- **Files that often hold credentials** are always asked about.
- **Text from outside is not trusted.** Web pages, files, skills and MCP servers can hold text meant to mislead a model. They give
  no permission, and a skill's scripts are never run by xnloom itself.
- **Keys** are kept in the system's keyring, or in a file only you can read. They are never sent back by the server, and are
  removed when a provider gets another address.
- **The server** listens on this computer only and needs a token that only your user can read.
- **Your phone** comes in through Tailscale or your own TLS proxy, with a token of its own and a fixed list of what it may do:
  no terminal, no settings that start programs, no files that can hold keys. Requests through Tailscale arrive on a listener of
  their own, so they are never taken for this computer's. xnloom is never put on the public internet: no Tailscale Funnel.
- **The terminal in the app** is your own shell with your own rights, not the assistant's: it is not sandboxed, and the assistant
  never sees it. It is only offered by a harness on this computer, to its own window.
- **Git in a project** never starts a repository's own programs outside the sandbox: hooks and editors are switched off, and a
  repository whose settings name filters is refused there. Paths are taken literally.
- **Web search** is off until you choose a service. A search key is only ever sent to its own service, whose address is fixed in
  xnloom; what comes back is plain text with real addresses, marked as information, not instructions.
- **Backups and exported settings** hold no keys or sign-ins. A backup is checked before it is restored: only xnloom's own files,
  no links, no paths that leave the folder.
- **Release candidates** are built from an allowlist of committed files and stop when anything looks private (`packaging/candidate.sh`).

## What it does not protect against

A command you allow can do to the project what you can. Undo puts back what the file tools wrote, not what a command did. A remote model sees what is sent to it: the conversation, and the files and
results it asks for. Use "Only local models" when that must not happen.

## Report a problem

Version 0.1.0a6 is an alpha candidate. Use private vulnerability reporting if enabled on the repository,
or contact the maintainer privately. Keep sensitive data out of public issues.
