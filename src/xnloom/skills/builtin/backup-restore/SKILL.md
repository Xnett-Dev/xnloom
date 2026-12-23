---
name: backup-restore
description: "Plan and set up backups with restic or borg, schedule them, keep the right number, and prove that a restore works. For servers, databases and home folders."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Operations
  permissions: "read, edit, run"
  triggers: ["backup", "backups", "back up", "restore", "restic", "borg", "borgbackup", "retention", "3-2-1", "sikkerhetskopi", "gjenoppretting"]
  references: "Own text, informed by the restic and BorgBackup manuals. Nothing copied."
---
# Backups that can be restored

Templates (read_skill, file=...): `templates/restic-backup.sh.txt` (save as `/usr/local/bin/restic-backup`, mode 0755), `templates/restic-backup.service.txt`, `templates/restic-backup.timer.txt`.
A backup counts only when a restore from it has worked. Say so to the user, and test one.

## Plan first (write it down for the user)
1. **What:** data and configuration (`/etc`, application data, home folders), not what can be reinstalled. Databases through their own dump
   tool (`pg_dump -Fc`, `mysqldump --single-transaction`, `sqlite3 db ".backup file"`), never by copying the live files.
2. **Where:** 3-2-1: three copies, two kinds of storage, one off site. A copy the backed-up server can delete is no protection against
   ransomware or a mistake: use an append-only target (`borg serve --append-only`, restic `rest-server --append-only`) or object lock.
3. **How long:** for example 7 daily, 4 weekly, 12 monthly. **How fast back:** test how long a full restore takes.

## restic
- `restic init` once; the repository and its password in the environment (`RESTIC_REPOSITORY`, `RESTIC_PASSWORD_FILE`, mode 0600).
  Keep a copy of the password outside the server: without it the backup is lost.
- `restic backup /etc /srv --exclude-caches --one-file-system --tag nightly`
- `restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune`
- `restic check` (and now and then `--read-data-subset=5%`).

## borg
- `borg init --encryption=repokey-blake2 REPO`, then `borg key export REPO` to a safe place.
- `borg create --stats --compression zstd REPO::{hostname}-{now} /etc /srv`, `borg prune --keep-daily 7 --keep-weekly 4 --keep-monthly 12 REPO`,
  `borg compact REPO`, `borg check REPO`.

## Schedule
A systemd timer (see systemd-services) with `Persistent=true`, and an alert when it fails or has not run (a dead man's switch, or
`OnFailure=` to a notify unit). A backup nobody hears about when it stops is no backup.

## Common mistakes
- Backing up only to a disk in the same machine, or a mounted share the server can erase.
- Never restoring; finding out on the bad day that the password or key is gone.
- Copying a running database's files; excluding the folder that matters through a broad pattern.

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
1. Run the backup once by hand; read the summary (files, size, errors). `restic snapshots` / `borg list REPO` shows it.
2. **Restore test** to a scratch folder, never over the live data: `restic restore latest --target /tmp/restore-test --include /etc/hostname`
   or `borg extract --dry-run --list REPO::ARCHIVE` then a real extract in an empty folder; compare with `diff -r` or checksums.
   For a database, load the dump into a scratch database and count rows.
3. `restic check` / `borg check` without errors; `systemctl list-timers` shows the next run.
Report the snapshot id, what was restored and how it was compared.
