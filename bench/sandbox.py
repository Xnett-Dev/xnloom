"""Every harness runs in the same box: bubblewrap, with a root built from an allowlist. The box sees the system's programs and
libraries (/usr, read-only), the few files of /etc that programs need to resolve names, check certificates and know the time,
the case's folder and the harness's own home and cache (writable), and the harness's installation (read-only). Nothing else:
not the user's home, not the repository, not /data, /opt, /var, /srv or /run. The network is shared, so the harness reaches
the measuring proxy on 127.0.0.1. When the run ends, everything the harness started ends with it (its own process namespace).
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Files and folders of /etc that programs need: names, users, certificates, time zone, libraries, crypto policy.
ETC = ["resolv.conf", "hosts", "nsswitch.conf", "host.conf", "gai.conf", "passwd", "group", "localtime", "ld.so.cache", "ld.so.conf",
       "ld.so.conf.d", "pki", "ssl", "ca-certificates", "crypto-policies", "alternatives", "mime.types", "os-release", "protocols",
       "services", "inputrc", "terminfo"]


def available() -> bool:
    return shutil.which("bwrap") is not None


def _system() -> list[str]:
    box = ["--ro-bind", "/usr", "/usr"]
    for name in ("bin", "sbin", "lib", "lib64", "lib32"):
        path = Path("/") / name
        if path.is_symlink():
            box += ["--symlink", os.readlink(path), str(path)]
        elif path.is_dir():
            box += ["--ro-bind", str(path), str(path)]
    for name in ETC:
        path = Path("/etc") / name
        if path.exists():
            box += ["--ro-bind", str(path), str(path)]
    return box


def wrap(command: list[str], *, workdir: Path, writable: list[Path], readable: list[Path], env: dict[str, str]) -> list[str]:
    """bwrap around a command. The environment is replaced by `env` (plus PATH, LANG and TERM)."""
    box = ["bwrap", "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--dev", "/dev", "--proc", "/proc",
           "--tmpfs", "/tmp", "--tmpfs", "/run", *_system()]
    if os.path.isdir("/sys"):
        box += ["--ro-bind", "/sys", "/sys"]
    # Nothing of the user's home or of this repository is in the box, except what is bound below on purpose; these are
    # masked as well, so that a bind of a path inside them shows that path alone.
    for path in dict.fromkeys([Path.home().resolve(), ROOT]):
        box += ["--tmpfs", str(path)]
    for path in readable:
        box += ["--ro-bind-try", str(path), str(path)]
    for path in writable:
        box += ["--bind", str(path), str(path)]
    box += ["--clearenv"]
    base = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": os.environ.get("LANG", "C.UTF-8"), "TERM": "dumb"}
    for key, value in {**base, **env}.items():
        box += ["--setenv", key, value]
    return [*box, "--chdir", str(workdir), *command]
