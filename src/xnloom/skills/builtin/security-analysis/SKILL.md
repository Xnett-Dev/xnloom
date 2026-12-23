---
name: security-analysis
description: "Check code, a change, configuration, a design or an exposed service the user is responsible for, for weaknesses an attacker could use, and propose fixes."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.1.0"
  author: Xnett
  category: Security Analysis
  permissions: "read"
  triggers: ["security", "vulnerability", "cve", "hardening", "threat model", "secure", "security review", "failed logins", "brute force", "exposed"]
---
# Security analysis

For systems and code the user owns or may test. Reading and reasoning come first; anything that sends traffic to a system needs a clear yes.

1. **Scope.** A change: the branch diff (`git diff main...HEAD`) and the project's own security notes. A component or a service: name what is in
   and what is out.
2. **Draw the picture** in a few lines: what is worth protecting, the entry points (routes, CLI, webhooks, scheduled jobs, tools an agent can
   call), who can reach each one (roles, keys, networks), and what they touch (rows, files, shell, other machines, containers).
3. **Follow input from outside to where it acts:** shell, database query, template, file path (traversal, links), URL that the server fetches,
   HTML, deserialisation, a regular expression that can run for ever, a body or upload without a size limit.
4. **Check access on every path to the same data,** not only the main one: list, detail, export, search, background job, old API. Roles are
   checked on the server, and ownership per object.
5. **Secrets:** in the repository and its history, logs, error messages, images, backups; stored in clear where they should be hashed or
   encrypted; no expiry or rotation. Report where, never the value itself.
6. **Exposure and deployment:** new ports and public routes, CORS, cookie flags (Secure, HttpOnly, SameSite), reverse proxy rules; containers
   with a mounted engine socket, privileged mode, extra capabilities or host mounts, images not pinned; automation that runs as root without
   need, files with loose modes, secrets printed in task output.
7. **Dependencies:** known holes in versions that are really used, and whether the weak part can be reached. Where the project has them,
   run the scanners that only read: `pip-audit`, `npm audit --omit=dev`, `cargo audit`, `bandit -r PACKAGE -q`, `hadolint`, `shellcheck`.

**An exposed service with a login** (a media server, an admin page): find what is reachable from where (LAN, VPN, internet), then read its
authentication log. Many users or many addresses with a few tries each is password spraying; one user mistyping is not. Compare the version
with published advisories before you call it vulnerable. Propose reversible steps: updates, rate limits, two-factor login, an allow list or
putting it behind a VPN.

For each finding: place (file and line), how it is used against the user step by step, what it costs them, how sure you are, and the fix. Rank by
what an attacker gains and how easy it is. Separate blocking problems from notes, and what you confirmed from what you suspect. A missing best
practice without a way to use it is a suggestion; style is not security. Say which security behaviour has no test and what you did not check.
