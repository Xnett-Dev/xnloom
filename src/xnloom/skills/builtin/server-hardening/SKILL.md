---
name: server-hardening
description: "Harden a Linux server: SSH with keys only, fail2ban, automatic security updates, least privilege with sudo, open ports, and secrets handling, with checks such as sshd -t. Without locking yourself out."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Security
  permissions: "read, edit, run"
  requires: ["linux-administration"]
  triggers: ["harden", "hardening", "sshd", "sshd_config", "ssh config", "ssh key", "fail2ban", "root login", "password login", "unattended-upgrades", "dnf-automatic", "automatic updates", "sudoers", "visudo", "least privilege", "lock down", "secure the server", "sikre serveren"]
  references: "Own text, informed by the OpenSSH sshd_config manual, the fail2ban documentation and the CIS benchmarks' published recommendations (not their text). Nothing copied."
---
# Hardening a server

Templates (read_skill, file=...): `templates/sshd-hardening.conf`, `templates/jail.local.txt` (save as `/etc/fail2ban/jail.local`).
**Never lock yourself out.** Before changing SSH, the firewall or PAM: keep the current session open, prove a key login works in a
second session, and know the console route. Say this to the user first.

1. **Inventory (read only):** `/etc/os-release`, `ss -tulpn`, running services, users with a login shell, members of `wheel`/`sudo`.
2. **SSH** in a drop-in `/etc/ssh/sshd_config.d/10-hardening.conf` (the first value read wins): `PermitRootLogin no`,
   `PasswordAuthentication no`, `KbdInteractiveAuthentication no`, `PubkeyAuthentication yes`, `MaxAuthTries 3`, `X11Forwarding no`,
   `AllowTcpForwarding no` unless needed, `AllowGroups sshusers` (add the admins to it first). Ed25519 keys.
3. **Brute force:** fail2ban with an `sshd` jail (`backend = systemd`), or rate limits in the firewall.
4. **Updates:** `dnf-automatic` with `upgrade_type = security` and its timer, or `unattended-upgrades`. Say when a reboot is needed
   (`needs-restarting -r`, `/var/run/reboot-required`).
5. **Firewall:** default deny inbound, open only what must be reachable (see firewall-network).
6. **Least privilege:** one account per person, sudo through a group, rules in `/etc/sudoers.d/` via `visudo -f`; services as their own
   user (see systemd-services). No `NOPASSWD: ALL` for people.
7. **Secrets:** files with mode 0600 owned by the service user; never in Git, unit files, command lines (`ps` shows them) or logs.
   Rotate what was exposed. Keep SELinux/AppArmor enforcing.

## Common mistakes
- A file in `sshd_config.d/` that says `PasswordAuthentication yes` and is read first. Check the effective value.
- `AllowGroups` that leaves out the admin you are logged in as. Reloading sshd before `sshd -t` passed.

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
1. `sshd -t` prints nothing. Effective values: `sshd -T | grep -Ei 'permitrootlogin|passwordauthentication|allowgroups|maxauthtries'`.
   In a container: `podman run --rm -v "$PWD":/w:ro,Z docker.io/library/alpine:3 sh -c "apk add -q openssh-server && ssh-keygen -A && sshd -t -f /w/sshd_config"`.
2. After a reload, in a **new** session: a key login works and `ssh -o PubkeyAuthentication=no USER@HOST` is refused.
3. `fail2ban-client status sshd`, `visudo -c`, and `ss -tulpn` again.
Report each check and its output, and what you left as it was and why.
