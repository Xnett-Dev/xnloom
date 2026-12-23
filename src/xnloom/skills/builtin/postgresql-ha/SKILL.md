---
name: postgresql-ha
description: "Diagnose a PostgreSQL high-availability cluster run by Patroni with etcd: leader, replicas, replication lag, slots, WAL and quorum. Read only first; failover, rebuilds and member changes only after explicit confirmation."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Databases
  permissions: "read, run"
  triggers: ["patroni", "patronictl", "etcd", "etcdctl", "replica", "replication", "failover", "switchover", "replication slot", "standby", "pg_wal"]
---
# PostgreSQL HA with Patroni and etcd

Diagnosis is read only. Anything that moves the leader, rebuilds a member or changes the cluster can lose data or cause downtime:
explain what it does and wait for an explicit yes, for each step.

1. **Disk first, on every node.** `df -h` for the data and WAL directories. A full disk stops PostgreSQL and etcd and blocks every repair.
   Freeing space is the user's call; never delete files in `pg_wal`, dumps or data by hand.
2. **Cluster view:** `patronictl -c CONFIG list`. One Leader and replicas that are `streaming` with lag near 0 is healthy. `starting`,
   `stopped`, `start failed` or a growing lag needs a closer look. `patronictl -c CONFIG history` shows earlier failovers.
3. **etcd quorum:** `etcdctl endpoint health --cluster` and `etcdctl member list`. Patroni needs a majority of members (two of three);
   without it the leader steps down on purpose. A member that will not start often hit a full disk. A container restart policy can give
   up after one failed start, so read the real state (`inspect`), not an old "Up".
4. **Replication, on the leader:**
   `SELECT client_addr, state, replay_lag FROM pg_stat_replication;` and
   `SELECT slot_name, active, pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) FROM pg_replication_slots;`
   An inactive slot keeps WAL until the disk is full: report its size and which member it belongs to.
5. **Logs** of Patroni and PostgreSQL on the broken member, from the moment it stopped. The first error names the cause.
6. **Propose the smallest repair** and what it touches: start a stopped etcd member or Patroni; `patronictl reinit` rebuilds one replica
   from the leader (that replica's data is replaced, the leader is untouched); `switchover` for a planned move; `failover` only when the
   leader is gone. Removing an etcd member, editing the cluster configuration or restarting the leader needs the user's explicit agreement.
7. **After each approved step,** run steps 2 to 4 again and report only what they show. A rebuild takes time in proportion to the size of
   the database; `streaming` with low lag means it is done.

Say plainly what you could not check, such as a node you cannot reach or a query you have no rights for.
