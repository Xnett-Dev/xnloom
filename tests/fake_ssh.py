"""Stands for ssh in the tests: "the other computer" is this one, with its own xnloom home (FAKE_SSH_HOME).

    fake_ssh.py [-o option]... [-p port] [-N -L socket:127.0.0.1:there] [--] destination [command]

A command runs here, after a greeting like a login shell's, with `xnloom` meaning this Python's xnloom. -N -L forwards the
socket to the port until it is stopped. FAKE_SSH_FAIL=1 answers as ssh does when the computer cannot be reached; FAKE_SSH_LOG gets one
line per call with the destination."""
import os
import socket
import subprocess
import sys
import threading

args, at, forward, tunnel = sys.argv[1:], 0, None, False
while at < len(args):
    if args[at] == "--":
        at += 1
        break
    if args[at] in ("-o", "-p", "-L"):
        forward = args[at + 1] if args[at] == "-L" else forward
        at += 2
    elif args[at] == "-N":
        tunnel, at = True, at + 1
    else:
        break
destination, command = args[at], args[at + 1:]
with open(os.environ["FAKE_SSH_LOG"], "a") as log:
    log.write(f"{destination} {'tunnel' if tunnel else ' '.join(command)}\n")
if os.environ.get("FAKE_SSH_FAIL"):
    print(f"ssh: connect to host {destination.split('@')[-1]} port 22: Connection refused", file=sys.stderr)
    sys.exit(255)

if not tunnel:
    print("Welcome to the other computer.")
    shim = os.path.join(os.environ["FAKE_SSH_HOME"], "xnloom")
    with open(shim, "w") as f:
        f.write(f'#!/bin/sh\nexec "{sys.executable}" -m xnloom "$@"\n')
    os.chmod(shim, 0o755)
    # As ssh does: the words are joined and the other computer's shell runs them. xnloom sends only its fixed start line.
    line = " ".join(command).replace("exec xnloom ", f"exec {shim} ")
    there = os.environ["FAKE_SSH_HOME"]      # the other computer's home, and xnloom's there
    sys.exit(subprocess.run(line, shell=True, env={**os.environ, "HOME": there, "XNLOOM_HOME": os.environ.get("FAKE_XNLOOM_HOME", there)}).returncode)

here, _, there = forward.rsplit(":", 2)       # -L <socket>:127.0.0.1:<port>, as xnloom asks for it
listener = socket.socket(socket.AF_UNIX)
listener.bind(here)
listener.listen()


def pipe(source, target):
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    finally:
        for s in (source, target):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def serve(client):
    try:
        upstream = socket.create_connection(("127.0.0.1", int(there)), timeout=5)
    except OSError:
        client.close()      # as ssh does: "channel open failed", and the connection closes
        return
    upstream.settimeout(None)
    threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()
    pipe(client, upstream)


while True:
    client, _ = listener.accept()
    threading.Thread(target=serve, args=(client,), daemon=True).start()
