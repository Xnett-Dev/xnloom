---
name: container-images
description: "Write a Dockerfile or Containerfile and a compose file that follow best practice: pinned small base, layer order, non-root user, health checks, volumes, rootless Podman, and checks with hadolint and compose config."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Containers
  permissions: "read, edit, run"
  requires: ["container-management"]
  triggers: ["dockerfile", "containerfile", "compose.yaml", "docker-compose", "docker compose", "podman compose", "compose file", "container image", "build an image", "multi-stage", "hadolint", ".dockerignore", "healthcheck", "rootless", "containerize", "dockerize"]
  references: "Own text, informed by the Dockerfile reference, the Compose specification and the Podman documentation. Nothing copied."
---
# Container images and compose files

Templates (read_skill, file=...): `templates/Dockerfile.txt` (a Python web app, save as `Dockerfile`), `templates/compose.yaml`,
`templates/dockerignore.txt` (save as `.dockerignore`). For running and fixing containers see container-management.

## Dockerfile checklist
1. Base image with a fixed version and a small variant: `python:3.12-slim`, `node:22-alpine`, never `latest`. Multi-stage when there is a build
   step: build tools stay in the first stage, the last stage gets only what runs.
2. Layer order for the cache: copy the dependency list (`requirements.txt`, `package*.json`), install, then copy the code.
3. Install without caches in the same `RUN`: `pip install --no-cache-dir -r requirements.txt`; `apt-get update && apt-get install -y
   --no-install-recommends ... && rm -rf /var/lib/apt/lists/*`; `apk add --no-cache`; `npm ci --omit=dev`.
4. `COPY`, not `ADD` (ADD fetches URLs and unpacks archives). A `.dockerignore` keeps `.git`, `.env`, `node_modules`, caches out.
5. A normal user: `RUN useradd --system --uid 10001 app` (alpine: `adduser -S -u 10001 app`) and `USER 10001` (the number, so the runtime can check it is not root) before `CMD`.
6. `CMD`/`ENTRYPOINT` in exec form (`["gunicorn", "-b", "0.0.0.0:8000", "app:app"]`) so signals reach the program; `EXPOSE` the port.
7. `HEALTHCHECK` with a command that exists in the image, or the healthcheck in compose.
8. Never put secrets in the image (`ENV`, `ARG`, copied files): layers keep them for ever. Use build secrets (`RUN --mount=type=secret`)
   or settings at run time.

## compose.yaml checklist
- No `version:` key (obsolete). Image tags pinned. `restart: unless-stopped`.
- Ports: only what must be reached; `127.0.0.1:8000:8000` when a reverse proxy on the host is the only client.
- Data in named volumes or bind mounts; a database never on the container's own layer. Rootless Podman with SELinux: `:Z` on bind mounts.
- `healthcheck` and `depends_on: {db: {condition: service_healthy}}` instead of sleeps.
- Settings in `environment`/`env_file`; secrets in `secrets:` or a 0600 `.env` that is not in Git.
- Limits for what can run away: `mem_limit`, `pids_limit`; `read_only: true` with `tmpfs` where the program allows it.

## Common mistakes
- `COPY . .` before installing dependencies: every code change reinstalls everything.
- Running as root because a folder was not writable: fix the folder's owner (`chown` only that folder in the build; the code stays owned by root).
- Listening on `127.0.0.1` inside the container: published ports then do not work. Inside, listen on `0.0.0.0`.
- `latest` tags, and `apt-get upgrade` in the image (pin a newer base instead).

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
1. `hadolint Dockerfile` (or `podman run --rm -i docker.io/hadolint/hadolint:latest-alpine hadolint - < Dockerfile`): fix every error and
   warning or say why one is kept.
2. `docker compose config -q` or `podman compose config` parses the compose file; `yamllint compose.yaml`.
3. Build and run when the user agrees: `podman build -t app:test .`, `podman run --rm -p 8000:8000 app:test`, then a request with `curl`,
   `podman inspect --format '{{.State.Health.Status}}'`, and `podman run --rm app:test id` shows a non-root user.
Say which checks ran; a file that was never built is "written", not "working".
