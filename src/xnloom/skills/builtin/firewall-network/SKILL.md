---
name: firewall-network
description: "Open or close ports with firewalld, nftables or ufw, and find why a host or port cannot be reached: addresses, routes, listening sockets, packet captures and path tests with ip, ss, tcpdump and mtr."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Networking
  permissions: "read, run"
  triggers: ["firewall", "firewalld", "firewall-cmd", "nftables", "nft", "iptables", "ufw", "open port", "open a port", "port forward", "routing", "route", "default gateway", "tcpdump", "mtr", "traceroute", "ss -", "connection refused", "connection timed out", "no route to host", "brannmur"]
  references: "Own text, informed by the firewalld, nftables, ufw and iproute2 manual pages. Nothing copied."
---
# Firewall and network troubleshooting

Template (read_skill, file=...): `templates/nftables.conf` (default deny inbound).
Use the tool the system already uses: Fedora/RHEL `firewalld`, Ubuntu `ufw`, plain Debian or a router `nftables`. Two at once fight.
Changing the firewall on a remote machine can cut you off: keep the session open, allow SSH first, and use a timed rollback
(`firewall-cmd` without `--permanent` first, or `nft` with a scheduled `nft flush ruleset; nft -f backup.nft`).

## Open a port
- firewalld: `firewall-cmd --get-active-zones`, then `firewall-cmd --zone=public --add-service=https` (test), then again with `--permanent`
  and `firewall-cmd --reload`. Limit a source: a rich rule or `--add-source=192.0.2.0/24` in its own zone.
- ufw: `ufw allow OpenSSH` **before** `ufw enable`; `ufw allow from 192.0.2.0/24 to any port 5432 proto tcp`.
- nftables: rules in `/etc/nftables.conf`, `nft -c -f /etc/nftables.conf` to check, `nft -f` to load, `systemctl enable nftables`.
- Docker publishes ports past ufw/firewalld rules: bind to `127.0.0.1:PORT:PORT` when only the proxy needs it.

## Cannot reach it: go layer by layer, stop at the first one that fails
1. **Name:** `getent hosts NAME` (what programs see), then `dig NAME`. Wrong address → DNS (see dns).
2. **Own address and route:** `ip -br addr`, `ip route get ADDRESS` (which interface and gateway), `ping -c3 GATEWAY`.
3. **Listening:** on the target `ss -ltnp` (TCP) / `ss -lunp` (UDP). `127.0.0.1:PORT` means only local clients: change the program's bind address.
4. **Firewall on the target:** `firewall-cmd --list-all`, `nft list ruleset`, `ufw status verbose`. Also cloud security groups.
5. **The path:** `mtr -rwc 20 ADDRESS` or `tracepath`; `nc -vz ADDRESS PORT` or `curl -v`.
   "Connection refused" = the host answered, nothing listens (or a REJECT rule). "Timed out" = dropped on the way or by a firewall.
   "No route to host" = routing or a REJECT with icmp-host-prohibited.
6. **Packets:** `tcpdump -ni any host ADDRESS and port PORT -c 20` on both ends: SYN without SYN-ACK points at the target or the way back.
   Asymmetric routes and a missing return route on the other side are common with VPNs and several interfaces.
7. MTU: big transfers hang while small ones work → `ping -M do -s 1472 ADDRESS` and lower the MTU or clamp MSS on the tunnel.

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
- After a change: the listing again (`firewall-cmd --list-all --zone=...`, `nft list ruleset`, `ufw status numbered`), and a real test from the
  client side (`nc -vz`, `curl -v`) of both what must work and what must stay closed.
- `--permanent` rules and the running rules agree (`firewall-cmd --runtime-to-permanent` only when the running set is right).
Quote the test output. Never widen a rule to "any" to make an error go away.
