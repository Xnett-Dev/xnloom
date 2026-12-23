---
name: linux-administration
description: "Find out why a Linux service, login, disk or network does not work, and change it safely. For systemd, journald, storage and LVM capacity, users and networking on Fedora, RHEL and Debian families."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.1.0"
  author: Xnett
  category: Linux Administration
  permissions: "read, run"
  triggers: ["systemd", "systemctl", "journalctl", "service", "disk full", "disk is full", "disk space", "selinux", "firewalld", "dnf", "apt", "mount", "fstab", "lvm", "lvextend", "volume group", "inode", "filesystem full"]
---
# Linux administration

1. **Look before you change.** Find the distribution and version (`/etc/os-release`), the unit's state (`systemctl status UNIT --no-pager`) and
   its own log since the problem began (`journalctl -u UNIT --since "-1h" --no-pager`). Read the first error, not the last line; later
   errors usually follow from it. Check the machine itself too: load (`uptime`), memory and swap (`free -h`), disk and inodes.
2. **Name one likely cause** and the command that would prove it wrong. Run that command. Diagnosis stays read only.
3. **Change one thing,** after telling the user what it changes and how to undo it. Keep a copy of a configuration file before you edit it,
   use the program's own check (`nginx -t`, `sshd -t`, `visudo -c`, `systemd-analyze verify`, `findmnt --verify`), then reload or restart
   only that service.
4. **Prove it works** with the same check that showed the problem, and from the user's side (a request, a login), not only from
   `systemctl is-active`. The same symptom after a fix means the cause was wrong: go back to step 2 instead of repeating the fix.

## Common cases
- **Disk full:** `df -hT` and `df -i` (no free inodes looks the same), then `du -xhd1 /path | sort -h`. Space held by a deleted open file is
  freed when the process that holds it restarts: `lsof +L1`.
- **Permission denied although the mode is right:** every folder above needs `x`; then SELinux: `ausearch -m avc -ts recent`. Fix the label
  (`semanage fcontext`, `restorecon`) or the boolean. Do not turn SELinux off, and do not open modes wide to make an error go away.
- **Network:** name resolution, route and port are separate questions: `dig NAME`, `ip route get ADDRESS`, `ss -ltnp` on the target, then
  `curl -v` to the exact address. Is the program bound to 127.0.0.1 only? Then the firewall.
- **Network storage:** check that the path is really mounted (`findmnt PATH`) before you read its usage; an empty folder under a failed
  mount looks like lost data. Network file systems in fstab need `_netdev,nofail` and a timeout, or they can hang the boot.
- **It worked until the restart:** compare the file's date with the service's start time. A change nobody loaded shows up only then.

## A filesystem filling up
1. How full and how fast: `df -hT MOUNT`, `df -i MOUNT`, and the growth over the last day or two from monitoring if there is any
   (see monitoring); a rate that speeds up fills it sooner than a straight line says.
2. What grows: `du -xh --max-depth=1 PATH | sort -rh | head -20`, logs, dumps, container images (`docker system df` or `podman system df`).
   Check which filesystem that space is on before you count it as reclaimable.
3. Room in LVM: `lsblk`, `vgs`, `lvs`. Free extents in the volume group mean the volume can grow online: `lvextend -r -l +100%FREE VG/LV`
   (`-r` grows the filesystem too). No free extents: a new disk, `pvcreate`, `vgextend`, then `lvextend -r`.
4. Offer the options with their cost: grow the volume, move data, or change retention in the program that writes it. Deleting files,
   growing volumes and changing retention all wait for the user's yes. Afterwards run `df -hT` again and report the new free space.

Say before you run it when a command stops a service, removes data or can lock the user out of a remote machine. Keep the current SSH
session open while SSH, the firewall or the network is changed, and test with a second one.
