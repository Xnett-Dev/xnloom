---
name: container-management
description: "Build, run and troubleshoot containers with Podman or Docker, Compose and Quadlet: crashes, restart loops, health checks, memory limits, mounts and networks."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.1.0"
  author: Xnett
  category: Container Management
  permissions: "read, edit, run"
  triggers: ["container", "docker", "podman", "dockerfile", "containerfile", "compose", "quadlet", "oomkilled", "healthcheck", "restart loop"]
---
# Containers

**Troubleshooting, read only first:**
1. **State:** `ps -a` shows status and exit code. Restarting? `inspect NAME` gives the restart count, `OOMKilled`, the health check's own
   output (`.State.Health`), mounts, environment and networks.
2. **Exit codes:** 137 means killed, often by the memory limit or the host's OOM killer: read the container's limit and the host's free
   memory together (`stats --no-stream`, `free -h`). 143 is a normal stop. 1, 2 and other small codes are the program's own error.
3. **Logs around the first failure,** not only the tail: `logs --since TIME NAME` or `logs --tail 300`. Compare with the image tag and the
   time of the last change; a new image or setting is the usual suspect.
4. **From inside:** does the program listen on 0.0.0.0 or only on 127.0.0.1? On one user-defined network containers reach each other by name
   and by the container's port, not the published one.
5. **The host:** disk on the filesystem that holds the images and volumes (`system df`, `df -h`). A container whose start failed because the
   disk was full may stay stopped after the disk has room again; check its real state instead of trusting an earlier "Up".

- **Permission denied on a mount:** the user in the container needs the rights. Rootless Podman: `--userns=keep-id` or `:U`. SELinux: `:Z` for one
  container, `:z` for shared folders; never on system folders or a home folder.
- **Changes are not seen:** a file mounted by itself keeps the old version when the editor replaces the file: recreate the container, or mount the folder.
- **Compose:** after a change use `compose up -d` (it recreates what changed); `restart` keeps the old image and settings.

**Images:** small base with a fixed version, several stages, dependencies copied and installed before the code, one process as a normal user in exec
form (`CMD ["prog"]`), a `.dockerignore`. Secrets come at run time or as build secrets; an image layer never forgets one.

A restart or recreate is a change: say what it affects and ask first. Removing volumes or images is never the fix for a crash. Say what will be lost
before you remove anything: data in a container's own layer goes with the container, and `prune --volumes` deletes data.
