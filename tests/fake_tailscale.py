"""Stands for the tailscale command in the tests, with its state in a JSON file (FAKE_TAILSCALE):

    {"status": what `tailscale status --json` gives, "serve": what `tailscale serve status --json` gives,
     "deny": true to answer as tailscale does to a user who is not its operator, "log": a file that gets one line per call,
     "listening": a file that gets, for each `serve --bg`, whether its target answered at that moment}

It knows `status --json`, `serve status --json`, `serve --bg --https=<port> <target>` and `serve --https=<port> off`, and
changes "serve" as tailscale would. Anything else (also `funnel`) fails, so a test sees it if xnloom ever runs it."""
import json
import os
import socket
import sys
from urllib.parse import urlsplit

path = os.environ["FAKE_TAILSCALE"]
with open(path) as f:
    state = json.load(f)
args = sys.argv[1:]
if state.get("log"):
    with open(state["log"], "a") as log:
        log.write(" ".join(args) + "\n")


def save():
    with open(path, "w") as f:
        json.dump(state, f)


def host():
    return state["status"]["Self"]["DNSName"].rstrip(".")


if args == ["status", "--json"]:
    print(json.dumps(state["status"]))
elif args == ["serve", "status", "--json"]:
    print(json.dumps(state.get("serve") or {}) if state.get("serve") else "")
elif args[:1] == ["serve"] and any(a.startswith("--https=") for a in args):
    if state.get("deny"):
        print("Access denied: serve config denied", file=sys.stderr)
        sys.exit(1)
    port = next(a.split("=", 1)[1] for a in args if a.startswith("--https="))
    serve = state.setdefault("serve", {})
    key = f"{host()}:{port}"
    if args[-1] == "off":
        if key not in serve.get("Web", {}):
            print("error: handler does not exist", file=sys.stderr)
            sys.exit(1)
        serve["Web"].pop(key)
        serve.get("TCP", {}).pop(port, None)
        serve.get("AllowFunnel", {}).pop(key, None)
    else:
        if state.get("listening"):
            target = urlsplit(args[-1])
            try:
                socket.create_connection((target.hostname, target.port), timeout=2).close()
                answered = "yes"
            except OSError:
                answered = "no"
            with open(state["listening"], "a") as out:
                out.write(answered + "\n")
        serve.setdefault("TCP", {})[port] = {"HTTPS": True}
        serve.setdefault("Web", {})[key] = {"Handlers": {"/": {"Proxy": args[-1]}}}
        if state.get("funnel_comes_on"):
            serve.setdefault("AllowFunnel", {})[key] = True
    save()
else:
    print(f"fake tailscale: not scripted: {' '.join(args)}", file=sys.stderr)
    sys.exit(2)
