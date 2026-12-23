---
name: postgresql-admin
description: "Run a single PostgreSQL server well: install, roles and pg_hba.conf, backups with pg_dump and restore tests, basic tuning, slow queries, upgrades, and when SQLite is enough."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Databases
  permissions: "read, edit, run"
  triggers: ["postgresql", "postgres", "psql", "pg_dump", "pg_restore", "pg_hba", "pg_hba.conf", "postgresql.conf", "pg_isready", "create database", "create role", "vacuum", "slow query", "explain analyze", "sqlite", "database backup"]
  references: "Own text, informed by the PostgreSQL 16 documentation and the SQLite documentation. Nothing copied."
---
# PostgreSQL (one server)

Template (read_skill, file=...): `templates/pg_hba.conf`. For Patroni, replicas and failover see postgresql-ha.

## Set up
1. Install the distribution's or PGDG's package; one major version per data folder. Fedora/RHEL: `postgresql-setup --initdb`.
2. One role and one database per application, the role owns its database, no superuser:
   `CREATE ROLE app LOGIN PASSWORD '...'; CREATE DATABASE app OWNER app; REVOKE CREATE ON SCHEMA public FROM PUBLIC;`
   Give the password through a prompt (`\password app`), not on a command line that shell history keeps.
3. `pg_hba.conf`: `scram-sha-256` for passwords (set `password_encryption = scram-sha-256` first), `peer` for local admin login, only the
   networks that need it, never `trust` beyond the local socket, never `0.0.0.0/0`. Then `SELECT pg_reload_conf();`.
4. `listen_addresses` = `localhost` unless other hosts connect; then the firewall limits the port (5432) too.

## Basic tuning (start here, then measure)
`shared_buffers` about 25 % of RAM, `effective_cache_size` about 60-75 %, `work_mem` 16-64 MB (it is per sort, per connection),
`maintenance_work_mem` 256 MB-1 GB, `max_connections` low (100) with a pooler (PgBouncer) for many clients. SSD: `random_page_cost = 1.1`.
`log_min_duration_statement = 500ms` to find slow queries; `pg_stat_statements` for the totals; `EXPLAIN (ANALYZE, BUFFERS)` for one query.
A sequential scan on a large table in a frequent query usually wants an index; create it with `CREATE INDEX CONCURRENTLY`.

## Backups
- Logical: `pg_dump -Fc -d app -f app.dump` per database, plus `pg_dumpall --globals-only` for roles. Restore:
  `createdb app_restore && pg_restore -d app_restore --no-owner app.dump`.
- Physical, for point-in-time recovery: `pg_basebackup` plus WAL archiving, or a tool such as pgBackRest.
- Schedule them (see backup-restore) and **test a restore** into a scratch database regularly.

## Upgrades
Minor versions: package update and restart. Major versions: `pg_upgrade` (with `--check` first) or dump and restore; read the release
notes; keep the old data folder until the new one is proven.

## SQLite is enough when
one process (or a few on one machine) writes, the data fits on one disk, and nobody needs network access. Use `PRAGMA journal_mode=WAL;`,
`PRAGMA foreign_keys=ON;`, back up with `sqlite3 db ".backup copy.db"` (not `cp` while it is written), and check with `PRAGMA integrity_check;`.

## Common mistakes
- Editing `pg_hba.conf` and forgetting to reload; the first matching line wins, so order matters.
- Applications connecting as `postgres`. Huge `work_mem` with many connections (out of memory).
- Long transactions left open (`idle in transaction`): they block vacuum and bloat tables. `pg_stat_activity` shows them.

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
`pg_isready -h HOST -p 5432` (accepting connections); `psql -h HOST -U app -d app -c 'select 1'` with the app's own role;
`SHOW hba_file;` and `SELECT * FROM pg_hba_file_rules WHERE error IS NOT NULL;` (must be empty); `SHOW shared_buffers;` after a restart;
a dump restored into a scratch database with matching row counts. Quote what they printed.
