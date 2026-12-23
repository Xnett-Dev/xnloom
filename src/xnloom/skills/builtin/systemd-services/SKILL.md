---
name: systemd-services
description: "Write systemd units: a service for a program, a timer instead of cron, a user service, with restart rules and sandboxing, checked with systemd-analyze."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Linux Administration
  permissions: "read, edit, run"
  requires: ["linux-administration"]
  triggers: ["systemd unit", "systemd service", "unit file", ".service", ".timer", "systemd timer", "timers", "oncalendar", "execstart", "service file", "run at boot", "start on boot", "on boot", "cron job", "scheduled job", "user service", "systemd-analyze"]
  references: "Own text, informed by the systemd.service, systemd.timer, systemd.exec and systemd.time manual pages. Nothing copied."
---
# systemd services and timers

Templates (read_skill, file=...): `templates/app.service.txt`, `templates/job.service.txt` + `templates/job.timer.txt` (save them without `.txt`).
System units: `/etc/systemd/system/`. User units: `~/.config/systemd/user/` with `systemctl --user` and `loginctl enable-linger USER`.
Never edit `/usr/lib/systemd/`; use `systemctl edit UNIT` for a drop-in.

## A service
1. `[Unit]` `Description=`; `After=` + `Wants=network-online.target` only if it needs the network at start.
2. `[Service]` `Type=exec` for a program that stays in the foreground (do not daemonise it). `ExecStart=` with an absolute path.
3. `User=`/`Group=` of a system user made for it (`useradd --system --shell /usr/sbin/nologin app`) or `DynamicUser=yes`;
   `StateDirectory=app` gives it `/var/lib/app`.
4. `Restart=on-failure`, `RestartSec=5`. Settings in `EnvironmentFile=` (mode 0600 for secrets).
5. Sandboxing: `NoNewPrivileges=yes`, `ProtectSystem=strict` + `ReadWritePaths=` for what it writes, `ProtectHome=yes`, `PrivateTmp=yes`,
   `PrivateDevices=yes`, `CapabilityBoundingSet=` empty unless needed (port 80: `AmbientCapabilities=CAP_NET_BIND_SERVICE`).
6. `[Install]` `WantedBy=multi-user.target` (user units: `default.target`).

## A timer instead of cron
`job.service`: `Type=oneshot`, no `[Install]`. `job.timer`: `OnCalendar=*-*-* 02:30:00`, `Persistent=true` (catch up after downtime),
`[Install] WantedBy=timers.target`. Enable the timer, not the service: `systemctl enable --now job.timer`.

## Common mistakes
- Relative paths or `~` in `ExecStart`; `Restart=always` on a oneshot; forgetting `systemctl daemon-reload`.
- `ProtectSystem=strict` without `ReadWritePaths=`: "Read-only file system".

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
1. `systemd-analyze verify ./app.service` (and the timer): no output is good. "Unknown key" is a typo systemd would silently ignore.
2. `systemd-analyze calendar "*-*-* 02:30:00"` shows the next run; `systemd-analyze security app.service` shows missing sandboxing.
3. Installed: `systemctl status UNIT --no-pager`, `journalctl -u UNIT -n 50 --no-pager`, `systemctl list-timers`.
Say which ran and what they printed.
