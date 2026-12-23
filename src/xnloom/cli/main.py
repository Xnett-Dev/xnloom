"""The `xnloom` command."""
from __future__ import annotations

import argparse
import base64
import contextlib
import getpass
import json
import os
import platform
import shutil
import sys
import threading
import time
import uuid
from pathlib import Path

from xnloom import __version__, brand, config
from xnloom.cli.client import Client, HarnessError

IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}


def _paint(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() and not os.environ.get("NO_COLOR") else text


def dim(text):
    return _paint("2", text)


def _clean(text: str) -> str:
    """Model and tool text may hold terminal control codes; only line breaks and tabs are passed on."""
    return "".join(c for c in text if c in "\n\t" or c.isprintable())


def _table(rows: list[tuple], empty: str) -> None:
    if not rows:
        print(empty)
        return
    widths = [min(60, max(len(str(r[i] if r[i] is not None else "")) for r in rows)) for i in range(len(rows[0]))]
    for row in rows:
        print("  ".join(_clean(str(v if v is not None else ""))[:w].ljust(w) for v, w in zip(row, widths)).rstrip())


def _confirm(question: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        raise HarnessError("this needs a confirmation; add --yes")
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes", "j", "ja")


# -- chat

def _follow(client: Client, task: str, as_json: bool = False) -> int:
    """Show a task while it runs. Returns the exit code."""
    wrote = False
    for event in client.events(task):
        kind, data = event["type"], event["data"]
        if as_json:
            print(json.dumps(event, ensure_ascii=False), flush=True)
            if kind != "approval":
                if kind == "finished":
                    return 0 if data["status"] == "completed" else 1
                continue
        if kind == "delta" and data["kind"] == "text":
            print(_clean(data["text"]), end="", flush=True)
            wrote = True
        elif kind == "routed":
            print(dim(f"{data['model']} ({data['reason']})"))
        elif kind == "discard" and wrote:
            print(dim("\n[the answer is being corrected]"))
        elif kind == "tool_started":
            shown = json.dumps(data["arguments"], ensure_ascii=False)
            print(dim(_clean(f"\n> {data.get('helper', '')} {data['tool']} {shown[:160]}".replace(">  ", "> "))))
        elif kind == "tool_finished" and data["status"] != "executed":
            print(dim(f"  {data['status']}: {_clean(str(data['output']))[:300]}"))
        elif kind == "approval":
            _ask(client, data["approval"])
        elif kind == "retry":
            print(dim(f"\n{data['reason']}"))
        elif kind == "queued":
            print(dim(f"waiting: {data['reason']}"))
        elif kind == "finished":
            if not wrote and data.get("answer"):
                print(_clean(data["answer"]))
            if data.get("reason"):
                print(_paint("33", f"\n{data['status']}: {_clean(data['reason'])}"), file=sys.stderr)
            usage = data.get("usage") or {}
            speed = f", {usage['tokens_per_second']} tokens/s" if usage.get("tokens_per_second") else ""
            print(dim(f"\n{usage.get('input_tokens', 0)} in, {usage.get('output_tokens', 0)} out{speed}") if usage else "")
            return 0 if data["status"] == "completed" else 1
    return 1


def _ask(client: Client, row: dict) -> None:
    print(_paint("33;1", f"\n{row['tool']} {row['reason']}."), dim(f"Runs on: {row['where']}"), file=sys.stderr)
    print(_clean((row.get("preview") or {}).get("diff") or json.dumps(row["arguments"], ensure_ascii=False, indent=1))[:4000], file=sys.stderr)
    if not sys.stdin.isatty():
        client.call("POST", f"/approvals/{row['id']}", {"decision": "deny", "note": "nobody is there to answer"})
        return
    always = f", [a]lways ({row['rule']})" if row.get("rule") else ""
    while True:
        print(f"[y]es{always}, [n]o: ", end="", file=sys.stderr, flush=True)
        given = input().strip().lower()
        if given in ("y", "n") or (given == "a" and always):
            break
    client.call("POST", f"/approvals/{row['id']}", {"decision": {"y": "allow", "a": "always", "n": "deny"}[given]})


def _short(session_id: str) -> str:
    """The part of an id that people type. A remote harness may put a prefix before it ("web:helper:2f61...")."""
    return session_id.rsplit(":", 1)[-1][:8]


def _session(client: Client, args) -> str:
    mode = getattr(args, "session_mode", None)
    if mode and (client.remote or not args.folder or args.no_folder or args.session is not None):
        raise HarnessError("--session-mode requires a new local chat with an explicit --folder")
    if getattr(args, "session", None):
        found = [s["id"] for s in client.call("GET", "/sessions")["sessions"] if s["id"].startswith(args.session) or s["id"].rsplit(":", 1)[-1].startswith(args.session)]
        if len(found) != 1:
            raise HarnessError("no such session" if not found else "several sessions start with that; write more of the id")
        return found[0]
    data = {"agent": args.agent, "model": args.model}
    if mode:
        data["settings"] = {"mode": mode}
    folder = args.folder
    if folder is None and not getattr(args, "no_folder", False) and Path.cwd() not in (Path("/"), Path.home()):
        folder = "."                           # as `xnloom` alone: the folder it is started in, never home or the root
    if folder and not client.remote:    # a remote harness never gets a folder of this computer
        data["workspace_id"] = client.call("POST", "/workspaces", {"path": str(Path(folder).resolve())})["id"]
    session = client.call("POST", "/sessions", {k: v for k, v in data.items() if v})
    if mode and (session.get("settings") or {}).get("mode") != mode:
        raise HarnessError("the server did not confirm the session mode; no message was sent")
    return session["id"]


def _images(names) -> list[dict]:
    out = []
    for name in names or []:
        path = Path(name)
        if path.suffix.lower() not in IMAGES:
            raise HarnessError(f"{name} is not an image ({', '.join(IMAGES)})")
        out.append({"media_type": IMAGES[path.suffix.lower()], "data": base64.b64encode(path.read_bytes()).decode()})
    return out


def chat(args) -> int:
    client = Client(args.profile)
    text = " ".join(args.text or [])
    if not sys.stdin.isatty() and not getattr(args, "session_only", False):
        piped = sys.stdin.read()
        text = f"{text}\n\n{piped}".strip() if piped.strip() else text
    session = _session(client, args)
    images = _images(args.image)

    def send(message, images=()):
        data = {"text": message, "images": list(images)} if images else {"text": message}
        task = client.call("POST", f"/sessions/{session}/messages", {**data, **({"model": args.model} if args.model else {})})["id"]
        try:
            return _follow(client, task, args.json)
        except KeyboardInterrupt:
            client.call("POST", f"/tasks/{task}/cancel", {})
            print(dim("\nstopped"))
            return 130
    if text or images:
        return send(text, images)
    if not sys.stdin.isatty():
        raise HarnessError("write a message")
    print(_paint("1", brand.NAME), dim(f"{client.profile}. Session {_short(session)}. Ctrl+C stops an answer, Ctrl+D ends."))
    with _attached(client, session):
        while True:
            try:
                text = input(_paint("36;1", "\n› ")).strip()
            except (EOFError, KeyboardInterrupt):
                print(dim(f"\nContinue later with: xnloom resume {_short(session)}"))
                return 0
            if text:
                send(text)


@contextlib.contextmanager
def _attached(client: Client, session: str):
    """Count this conversation among the clients of the session while it is open; the harness forgets it soon after it ends."""
    if not _can(client, "attach"):
        yield
        return
    me, stop = f"cli-{os.getpid()}-{uuid.uuid4().hex[:6]}", threading.Event()

    def beat():
        while True:
            try:
                client.call("POST", f"/sessions/{session}/attach", {"client_id": me, "kind": "cli", "name": platform.node()[:40]})
            except (HarnessError, OSError):
                pass
            if stop.wait(30):
                return
    threading.Thread(target=beat, daemon=True).start()
    try:
        yield
    finally:
        stop.set()
        try:
            client.call("POST", f"/sessions/{session}/detach", {"client_id": me})
        except (HarnessError, OSError):
            pass


def sessions(args) -> int:
    client = Client(args.profile)
    if args.action == "delete":
        args.session = args.id
        session = _session(client, args)
        if _confirm("Delete this session and everything in it?", args.yes):
            client.call("DELETE", f"/sessions/{session}")
        return 0
    if args.action == "show":
        args.session = args.id
        for turn in client.call("GET", f"/sessions/{_session(client, args)}")["turns"]:
            print(_paint("36;1", "› ") + _clean(turn["request"]) + "\n\n" + _clean(turn["answer"] or f"({turn['status']}: {turn['reason']})") + "\n")
        return 0
    rows = client.call("GET", "/sessions", q=args.id or "")["sessions"]
    _table([(_short(s["id"]), s["title"], s["last_status"] or ("" if s["turns"] else "empty"), f"{s['turns']} messages") for s in rows], "No sessions yet.")
    return 0


# -- several sessions

def _named(client: Client, key: str) -> dict:
    """A session by the start of its id or by its title."""
    rows = client.call("GET", "/sessions")["sessions"]
    found = [r for r in rows if r["id"].startswith(key) or r["id"].rsplit(":", 1)[-1].startswith(key)] or \
        [r for r in rows if r["title"].strip().lower() == key.strip().lower()]
    if len(found) != 1:
        raise HarnessError(f"no session is called {key!r}" if not found else f"several sessions fit {key!r}; write more of the id")
    return found[0]


def _ago(at: float | None) -> str:
    if not at:
        return ""
    gone = time.time() - at
    return "now" if gone < 60 else f"{int(gone // 60)} min ago" if gone < 3600 else f"{int(gone // 3600)} h ago" if gone < 86400 else time.strftime("%d %b", time.localtime(at))


def _doing(row: dict) -> str:
    """What a session does, from its status and why it waits."""
    status = (row.get("status") or row.get("last_status") or "idle").replace("_", " ")
    return f"{status}: {row['queue']}" if row.get("queue") else status


def session_command(args) -> int:
    client = Client(args.profile)
    action = args.action
    if action == "list":
        rows = client.call("GET", "/sessions")["sessions"]
        _table([(_short(r["id"]), r["title"], _doing(r), r.get("model") or "auto", f"{len(r.get('clients') or [])} attached" if r.get("clients") else "",
                 _ago(r.get("updated_at"))) for r in rows], "No sessions yet. Start one with: xnloom session new")
        return 0
    if action == "new":
        data = {"title": " ".join(args.values) or "New session", "model": args.model, "agent": args.agent}
        if args.folder and not client.remote:
            data["workspace_id"] = client.call("POST", "/workspaces", {"path": str(Path(args.folder).resolve())})["id"]
        row = client.call("POST", "/sessions", {k: v for k, v in data.items() if v})
        print(f"{_short(row['id'])}  {row['title']}")
        print(dim(f"Open it with: {brand.BRAND['command']} session attach {_short(row['id'])}"))
        return 0
    if not args.values:
        raise HarnessError(f"name the session: {brand.BRAND['command']} session {action} <id or title>")
    row = _named(client, args.values[0])
    if action == "attach":
        args.session = row["id"]
        return tui(args)
    if action == "detach":
        done = client.call("POST", f"/sessions/{row['id']}/detach", {"client_id": args.client} if args.client else {})
        print(f"{done['detached']} client{'s' * (done['detached'] != 1)} detached from {row['title']}. Its work goes on in the harness.")
        return 0
    if action == "rename":
        title = " ".join(args.values[1:]).strip()
        if not title:
            raise HarnessError("give the new title after the session")
        client.call("PATCH", f"/sessions/{row['id']}", {"title": title})
        print(f"Renamed to {title}.")
        return 0
    if action == "stop":
        live = row.get("task_id") or next((t["id"] for t in client.call("GET", "/tasks")["tasks"] if t["session_id"] == row["id"]), None)
        if not live:
            print(f"{row['title']} is not working.")
            return 0
        client.call("POST", f"/tasks/{live}/cancel", {})
        print(f"Stopped the running task of {row['title']}.")
        return 0
    found = client.call("GET", f"/sessions/{row['id']}")
    usage = row.get("usage") or {}
    lines = [("id", found["id"]), ("title", found["title"]), ("status", _doing(found)), ("model", found.get("model") or "auto"),
             ("assistant", found["agent"]), ("folder", (found.get("workspace") or {}).get("path") or "none"),
             ("turns", str(len(found["turns"]))), ("tokens", f"{usage.get('input_tokens', 0)} in, {usage.get('output_tokens', 0)} out" if usage else ""),
             ("cost", f"${usage['cost']:.4f}" if usage.get("cost") is not None else ""),
             ("settings", ", ".join(f"{k}={v}" for k, v in (found.get("settings") or {}).items() if k != "worktree")),
             ("worktree", ((found.get("settings") or {}).get("worktree") or {}).get("branch", "")),
             ("attached", ", ".join(f"{c['kind']}{' ' + c['name'] if c.get('name') else ''}" for c in found.get("clients") or [])),
             ("same folder", ", ".join(f"{x['title']} ({x['status']})" for x in found.get("shared_with") or []))]
    for key, value in lines:
        if value:
            print(f"{key:<12} {_clean(value)}")
    return 0


def workspace_command(args) -> int:
    client = Client(args.profile)
    if args.action == "list":
        folders = client.call("GET", "/workspaces")["workspaces"]
        layouts = client.call("GET", "/layouts")["layouts"] if _can(client, "layouts") else []
        print(_paint("1", "Folders"))
        _table([(w["name"], w["path"], w["mode"]) for w in folders], "No folders are open yet.")
        print(_paint("1", "\nSaved layouts"))
        _table([(r["name"], f"{len(r['sessions'])} session{'s' * (len(r['sessions']) != 1)}", r["client"], _ago(r["updated_at"])) for r in layouts],
               f"None yet. Save one with: {brand.BRAND['command']} workspace save <name>")
        return 0
    if not args.name:
        raise HarnessError(f"{brand.BRAND['command']} workspace {args.action} needs a name" + (" or a folder" if args.action == "open" else ""))
    if args.action == "open":
        row = client.call("POST", "/workspaces", {"path": str(Path(args.name).resolve()), **({"mode": args.mode} if args.mode else {})})
        print(f"Open: {row['name']} ({row['path']}), {row['mode']}.")
        return 0
    if not _can(client, "layouts"):
        raise HarnessError("this harness keeps no layouts")
    if args.action == "save":
        if args.session:
            ids = [_named(client, key)["id"] for key in args.session]
        else:      # what is open or working now
            ids = [r["id"] for r in client.call("GET", "/sessions")["sessions"] if r.get("clients") or r.get("task_id")]
        old = next((r for r in client.call("GET", "/layouts")["layouts"] if r["name"] == args.name), None)
        data = {"name": args.name, "client": "cli", "sessions": ids, "data": old["data"] if old and old["client"] != "cli" else {}}
        client.call("PUT" if old else "POST", f"/layouts/{old['id']}" if old else "/layouts", data)
        print(f"Saved {args.name}: {len(ids)} session{'s' * (len(ids) != 1)}.")
        return 0
    layout = client.call("GET", f"/layouts/{args.name}")
    rows = {r["id"]: r for r in client.call("GET", "/sessions")["sessions"]}
    present = [rows[i] for i in layout["sessions"] if i in rows]
    print(f"{layout['name']}: {len(present)} session{'s' * (len(present) != 1)}" + (f" ({len(layout['sessions']) - len(present)} no longer there)" if len(present) < len(layout["sessions"]) else "")
          + ". Nothing is started: a session goes on when you send it a message.")
    _table([(_short(r["id"]), r["title"], _doing(r)) for r in present], "")
    if args.print or not present or not sys.stdout.isatty():
        return 0
    args.layout, args.session = layout["id"], present[0]["id"]
    return tui(args)


def _can(client: Client, capability: str) -> bool:
    return capability in client.call("GET", "/info").get("capabilities", [])


def ps(args) -> int:
    """What runs and waits now, with why it waits."""
    client = Client(args.profile)
    if not _can(client, "queue"):
        _table([(_short(t["session_id"]), t["title"], t["status"], t.get("model") or "") for t in client.call("GET", "/tasks")["tasks"]], "Nothing runs now.")
        return 0
    state = client.call("GET", "/queue")
    rows = [(_short(r["session_id"]), r["title"], "running", r["model"], r["priority"], "") for r in state["running"]]
    rows += [(_short(r["session_id"]), r["title"], f"queued #{r['position']}", r["model"], r["priority"], r.get("reason") or "") for r in state["waiting"]]
    _table(rows, "Nothing runs now.")
    limits = state["limits"]
    print(dim(f"\nAt most {limits['running'] or 'any number of'} tasks at once, {limits['local_model'] or 'any number'} per local model. "
              f"{state['terminals']} terminal{'s' * (state['terminals'] != 1)} open, {len(state['files'])} file{'s' * (len(state['files']) != 1)} held."))
    return 0


# -- settings

def models(args) -> int:
    client = Client(args.profile)
    if args.use:
        client.call("PATCH", "/settings", {"default_model": args.use})
        print(f"New sessions use {args.use}.")
        return 0
    data = client.call("GET", "/models", fresh="1")

    def has(m, key, word):
        return word if m[key] else ""
    _table([("*" if m["name"] == data["default"] else "", m["name"], "local" if m["local"] else "remote", f"{m['context']:,} tokens" if m["context"] else "",
             has(m, "tools", "tools"), has(m, "vision", "images"), f"{m['tokens_per_second']} tokens/s" if m["tokens_per_second"] else "")
            for m in data["models"]], "No models. Add a provider: xnloom provider add ollama")
    for name, problem in data["problems"].items():
        print(_paint("33", f"{name}: {problem}"), file=sys.stderr)
    return 0


def _sign_in(client, path: str) -> None:
    """The browser does the work. On a server without one, the user opens the address elsewhere and pastes where it ended."""
    started = client.call("POST", path, {})
    import webbrowser
    here = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) and webbrowser.open(started["url"])
    print("Continue in your browser." if here else f"Open this address in a browser:\n\n{started['url']}\n")
    if not here and sys.stdin.isatty():
        print("If that browser is on another computer, it ends at a page that cannot be shown. Paste that page's address here:")
        client.call("POST", path, {"callback": input("> ")})
    while (now := client.call("GET", path))["state"] == "waiting":
        time.sleep(1)
    if now["state"] == "failed":
        raise HarnessError(f"not signed in: {now['problem']}")


def provider(args) -> int:
    client = Client("Local Harness") if args.profile is None else Client(args.profile)
    settings = client.call("GET", "/settings")
    if args.action == "list":
        _table([(p["name"], p["kind"], p["base_url"] or "default address", "local" if p["is_local"] else "remote", "key stored" if p["has_key"] else "")
                for p in settings["providers"]], "No providers. Add one: xnloom provider add ollama")
        return 0
    if not args.name:
        raise HarnessError("name the provider")
    if args.action == "remove":
        if notice := client.call("DELETE", f"/settings/providers/{args.name}").get("notice"):
            print(notice, file=sys.stderr)
        return 0
    if args.action == "add":
        kinds = client.call("GET", "/info")["provider_kinds"]
        kind = args.kind or args.name
        if kind not in kinds:
            raise HarnessError(f"unknown kind {kind!r}; use --kind with one of: {', '.join(kinds)}")
        data = {"kind": kind, "base_url": args.url, "context": args.context or 0, "local": True if args.local else None}
        if kinds[kind]["needs_key"] or args.key:
            data["secret"] = getpass.getpass("API key (not shown): ") if sys.stdin.isatty() else sys.stdin.readline().strip()
        client.call("PUT", f"/settings/providers/{args.name}", {k: v for k, v in data.items() if v is not None})
        if kinds[kind]["sign_in"]:
            _sign_in(client, f"/settings/providers/{args.name}/sign-in")
    result = client.call("POST", f"/settings/providers/{args.name}/test", {})
    print(f"{args.name} answers with {len(result['models'])} models." if result["ok"] else f"{args.name} is saved, but does not answer: {result['problem']}")
    return 0 if result["ok"] else 1


def profiles(args) -> int:
    client = Client(args.profile)
    if args.action == "update":
        for row in client.call("POST", "/profiles/update")["updated"]:
            print(f"{_clean(row['source'])}: {_clean(str(row['version'] or 'no version'))}, {len(row['profiles'])} profiles")
        return 0
    if args.action == "add":
        if not args.name:
            raise HarnessError("give a folder or a Git address to install profiles from")
        source = str(Path(args.name).resolve()) if Path(args.name).exists() else args.name
        row = client.call("POST", "/profiles", {"source": source})["installed"]
        print(f"Installed {len(row['profiles'])} profiles from {_clean(source)}: {_clean(', '.join(row['profiles']))}")
        return 0
    if args.action == "remove":
        if not args.name:
            raise HarnessError("give the folder or Git address the profiles were installed from")
        if _confirm(f"Remove the profiles installed from {args.name}?", args.yes):
            client.call("POST", "/profiles/remove", {"source": args.name})
        return 0
    found = client.call("GET", "/profiles")
    if args.action == "show":
        row = next((p for p in found["profiles"] if p["name"] == args.name), None)
        if row is None:
            raise HarnessError(f"no profile named {args.name!r}")
        for key in ("title", "version", "match", "context", "think", "sampling", "compact_at", "prompt", "source", "origin"):
            if row.get(key) not in (None, "", [], {}):
                value = row[key]
                print(f"{key}: {_clean(', '.join(value) if isinstance(value, list) else json.dumps(value) if isinstance(value, dict) else str(value))}")
        return 0
    using = {}
    for model, label in found["models"].items():
        using.setdefault(label.split(" ")[0], []).append(model)
    _table([(p["name"], p["version"], "built-in" if p["origin"] == "built-in" else "installed", ", ".join(using.get(p["name"], [])) or "-")
            for p in found["profiles"]], "No profiles.")
    for problem in found["problems"]:
        print(_paint("33", f"not used: {_clean(problem)}"))
    return 0


def skills(args) -> int:
    client = Client(args.profile)
    if args.action == "list":
        _table([(s["name"], "on" if s["enabled"] else "off", s["source"] if len(str(s["source"])) < 40 else "imported", s.get("error") or s.get("description")) for s in
                client.call("GET", "/skills")["skills"]], "No skills.")
        return 0
    if args.action == "update":
        found = client.call("POST", "/skills/update", {"name": args.name})["updated"]
        for skill in found:
            if skill.get("error"):
                print(_paint("31", f"{skill['name']}: not updated: {_clean(skill['error'])}"))
                continue
            change = "unchanged" if skill["before"] == skill["after"] and skill["before"] else f"{skill['before'] or 'new'} -> {skill['after'] or 'no version'}"
            print(f"{skill['name']}: {_clean(change)}")
            for warning in skill["warnings"]:
                print(_paint("33", f"  check this: {_clean(warning)}"))
        if not found:
            print("No skill has a source to be fetched from again.")
        return 0
    if not args.name:
        raise HarnessError("name the skill, or where to get it")
    if args.action == "show":
        skill = client.call("GET", f"/skills/{args.name}")
        facts = [f"{k}: {_clean(', '.join(v) if isinstance(v, list) else str(v))}" for k, v in
                 (("version", skill.get("label")), ("author", skill.get("author")), ("licence", skill.get("license")), ("source", skill.get("source")),
                  ("needs tools", skill.get("tools")), ("needs permissions", skill.get("permissions")), ("works with", skill.get("compatibility")),
                  ("builds on", skill.get("requires")), ("missing", skill.get("missing")), ("uses software", skill.get("dependencies"))) if v]
        print("\n".join(facts + [""]) + _clean(skill.get("body") or ""))
    elif args.action == "add":
        source = str(Path(args.name).resolve()) if Path(args.name).exists() else args.name
        for skill in client.call("POST", "/skills", {"source": source})["installed"]:
            print(f"Installed {skill['name']}: {_clean(skill['description'])}")
            for warning in skill["warnings"]:
                print(_paint("33", f"  check this: {_clean(warning)}"))
    elif args.action == "remove":
        if _confirm(f"Remove the skill {args.name}?", args.yes):
            client.call("DELETE", f"/skills/{args.name}")
    else:
        client.call("PATCH", f"/skills/{args.name}", {"enabled": args.action == "on"})
    return 0


def memory(args) -> int:
    client = Client(args.profile)
    rows = client.call("GET", "/memory")["memory"]
    if args.action == "list":
        _table([(m["id"][:8], m["scope"], m["key"], m["content"].replace("\n", " "), f"from {m['source']}") for m in rows], "Nothing is remembered.")
    elif args.action == "export":
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    elif args.action == "import":
        result = client.call("POST", "/memory/import", {"memory": json.load(sys.stdin)})
        print(f"{result['saved']} saved, {len(result['refused'])} refused")
    elif args.action == "add":
        if len(args.values) < 2:
            raise HarnessError("use: xnloom memory add <key> <fact>")
        client.call("POST", "/memory", {"key": args.values[0], "content": " ".join(args.values[1:])})
    else:
        found = [m for m in rows if args.values and m["id"].startswith(args.values[0])]
        if len(found) != 1:
            raise HarnessError("name one fact by the start of its id")
        client.call("DELETE", f"/memory/{found[0]['id']}")
    return 0


def search_command(args) -> int:
    client = Client("Local Harness")
    services = {s["name"]: s for s in client.call("GET", "/settings")["search_services"]}
    if args.action == "use":
        name = args.values[0] if args.values else None
        if name not in services:
            raise HarnessError(f"use: xnloom search use <service>, one of: {', '.join(services)}")
        client.call("PATCH", "/settings", _search_choice(services[name], args.url, args.key))
    elif args.action == "off":
        client.call("PATCH", "/settings", {"search": ""})
    elif args.action == "test":
        found = client.call("POST", "/search", {"query": " ".join(args.values) or "xnloom AI harness"})
        print(f"{found['service']} gave {len(found['results'])} result{'' if len(found['results']) == 1 else 's'}.")
        _table([(r["title"], r["url"]) for r in found["results"]], "")
        return 0 if found["results"] else 1
    settings = client.call("GET", "/settings")
    chosen = settings["search"] if not settings["search_problem"] else None
    print(f"Web search: {services[chosen]['label']}." if chosen else f"Web search: {settings['search_problem']}.")
    _table([("*" if s["name"] == settings["search"] else "", s["name"], s["label"], s["note"],
             "your own address" if s["needs_address"] else "key stored" if s["has_key"] else "needs a key") for s in services.values()], "")
    print(dim("Choose with: xnloom search use <service>; try it with: xnloom search test <words>"))
    return 0


def _search_choice(service: dict, url: str | None = None, ask_key: bool = False) -> dict:
    """The settings for a search service, asking for what it needs that is not given."""
    data = {"search": service["name"]}
    if service["needs_address"]:
        url = url or (input("Address of your SearXNG server (http://…): ").strip() if sys.stdin.isatty() else None)
        if not url:
            raise HarnessError("give the address of your SearXNG server: --url http://<address>:8888")
        data["search_url"] = url
    elif not service["has_key"] or ask_key:
        print(f"Get a key at {service['keys']}.")
        data["search_key"] = getpass.getpass("API key (not shown): ") if sys.stdin.isatty() else sys.stdin.readline().strip()
    return data


def tools(args) -> int:
    _table([(t["name"], t["source"], t["kind"], t["description"].split(". ")[0]) for t in Client(args.profile).call("GET", "/tools")["tools"]], "No tools.")
    return 0


def performance(args) -> int:
    """What the model calls measured: per model the medians, or the latest calls of one model."""
    client = Client(args.profile)
    if "performance" not in client.call("GET", "/info").get("capabilities", []):
        print(f"{client.profile} keeps no history of its model calls here; the desktop app shows what it measures for each answer.")
        return 1
    found = client.call("GET", "/performance", limit=args.calls, **({"model": args.model} if args.model else {}))
    if args.json:
        print(json.dumps(found, indent=2))
        return 0

    def number(value, unit=""):
        return "" if value is None else f"{value:,.0f}{unit}" if value >= 10 else f"{value:.1f}{unit}"
    if args.model:
        _table([("When", "Tokens/s", "First token", "Prompt tok/s", "In", "Out", "Total", "Status")] + [
            (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(c["at"])), number(c["gen_tps"]) + (" (server)" if c["gen_source"] == "server" else ""),
             number(c["ttft_ms"], " ms"), number(c["prompt_tps"]), c["input_tokens"], c["output_tokens"], number(c["total_ms"], " ms"), c["status"])
            for c in found["calls"]], "")
        if not found["calls"]:
            print(f"No measured calls of {args.model}.")
        return 0
    _table([("Model", "Calls", "Tokens/s", "First token", "Prompt tok/s", "xnloom", "Cost")] + [
        (m["model"], f"{m['calls']}" + (f" ({m['failed']} failed)" if m["failed"] else ""), number(m["gen_tps"]), number(m["ttft_ms"], " ms"),
         number(m["prompt_tps"]), number(m["harness_ms"], " ms"), "local" if m["local"] else ("" if m["cost"] is None else f"${m['cost']:.4f}"))
        for m in found["models"]], "")
    if not found["models"]:
        print("No model calls measured yet.")
    else:
        print("\nMedians of the latest calls. xnloom: the harness's own time before a call. --model <provider/model> lists its calls.")
    return 0


def mcp(args) -> int:
    client = Client(args.profile)
    if args.action == "add":
        if not args.name or not args.command:
            raise HarnessError("use: xnloom mcp add <name> <https://address | command ...>")
        first = args.command[0]
        row = {"url": first} if first.startswith(("https://", "http://")) else {"command": args.command}
        if args.token:
            row["secret"] = getpass.getpass("Token (not shown): ") if sys.stdin.isatty() else sys.stdin.readline().strip()
        client.call("PUT", f"/settings/mcp/{args.name}", row)
    elif args.action == "remove":
        client.call("DELETE", f"/settings/mcp/{args.name}")
        return 0
    _table([(s["name"], s["where"], s["status"], s["error"] or ", ".join(s["tools"])) for s in client.call("GET", "/mcp")["servers"]], "No MCP servers.")
    return 0


def agents(args) -> int:
    rows = Client(args.profile).call("GET", "/settings")["agents"]
    _table([(a["name"], a["title"], a["model"], "local only" if a["local_only"] else "") for a in rows], "No assistants.")
    return 0


def devices(args) -> int:
    """Your phone and other devices (docs/guide.md, "On your phone"): list, pair, rename and remove them."""
    client = Client("Local Harness")
    if args.action == "tailscale":
        return _tailscale(client, args)
    rows = client.call("GET", "/devices")
    if args.action == "list":
        if not rows["enabled"]:
            print("Other devices are not set up: xnloom device tailscale on, or see “On your phone” in the guide.")
        for way in rows.get("addresses") or []:
            print(f"Through {'Tailscale' if way['via'] == 'tailscale' else 'your proxy'}: {way['url']}")
        when = lambda at: time.strftime("%Y-%m-%d %H:%M", time.localtime(at)) if at else "never"      # noqa: E731
        _table([(d["id"][:8], d["name"], f"last used {when(d['last_used_at'])}", d["last_address"] or "") for d in rows["devices"]], "No device is paired.")
        return 0
    if args.action == "add":
        made = client.call("POST", "/devices/pairing", {"name": args.name or "Phone", **({"via": args.via} if args.via else {})})
        print(f"On the device, open {made['url'].split('#')[0]} and type the code {made['code']}, or open:\n  {made['url']}\n"
              "The code works once, for ten minutes.")
        return 0
    if not args.name:
        raise HarnessError(f"use: xnloom device {args.action} <name or id>")
    found = [d for d in rows["devices"] if args.name in (d["name"], d["id"]) or d["id"].startswith(args.name)]
    if len(found) != 1:
        raise HarnessError(f"{'no' if not found else 'more than one'} device named {args.name!r}; see xnloom device list")
    if args.action == "rename":
        if not args.new_name:
            raise HarnessError("use: xnloom device rename <name or id> <new name>")
        client.call("PATCH", f"/devices/{found[0]['id']}", {"name": args.new_name})
    else:
        client.call("DELETE", f"/devices/{found[0]['id']}")
        print(f"{found[0]['name']} is removed and signed out.")
    return 0


def _tailscale(client, args) -> int:
    """xnloom device tailscale [status|on|off]: your phone through your own tailnet (docs/guide.md, "On your phone")."""
    what = args.name or "status"
    if what not in ("status", "on", "off"):
        raise HarnessError("use: xnloom device tailscale [status|on|off] [--https-port 8443]")
    if what == "status":
        state = client.call("GET", "/devices/tailscale")
    else:
        state = client.call("POST", "/devices/tailscale", {"on": what == "on", **({"https_port": args.https_port} if args.https_port else {})})
    if state["on"]:
        print(f"Tailscale: on. Your devices open {state['url']} (inside your tailnet only; never Funnel).")
        if what == "on":
            print("Then pair one: xnloom device add <name>")
    else:
        print("Tailscale: off." + (f" This computer is {state['name']} in your tailnet; turn it on with: xnloom device tailscale on"
                                   if state["name"] else ""))
    if state.get("note"):
        print(state["note"])
    if state["problem"] and (state["on"] or what == "status"):
        print(_paint("33", state["problem"]), file=sys.stderr)
        return 1 if state["on"] else 0
    return 0


def connect(args) -> int:
    client = Client("Local Harness")
    settings = client.call("GET", "/settings")
    if not args.name:
        _table([("*" if p["name"] == settings["profile"] else "", p["name"], p["url"]) for p in settings["profiles"]], "")
        return 0
    known = next((p for p in settings["profiles"] if p["name"] == args.name), None)
    if args.remove:
        client.call("DELETE", f"/settings/profiles/{args.name}")
        return 0
    if args.url and args.url.startswith("ssh://"):
        if args.user:
            raise HarnessError("SSH signs in with your own keys: give the user in the address, ssh://you@computer")
        client.call("PUT", f"/settings/profiles/{args.name}", {"url": args.url})
    elif args.url and args.user:
        password = getpass.getpass("Password (not shown): ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
        client.call("POST", f"/settings/profiles/{args.name}/login", {"url": args.url, "user": args.user, "password": password})
    elif args.url:
        token = getpass.getpass("Access token (not shown): ") if sys.stdin.isatty() else sys.stdin.readline().strip()
        client.call("PUT", f"/settings/profiles/{args.name}", {"url": args.url, "secret": token})
    elif not known:
        raise HarnessError("give the address too: xnloom connect <name> <https://address>, or ssh://you@computer")
    if args.channel:
        row = next(p for p in client.call("GET", "/settings")["profiles"] if p["name"] == args.name)
        if row["url"] == "local":
            raise HarnessError("the harness on this computer has one channel; connect to another harness to choose one")
        client.call("PUT", f"/settings/profiles/{args.name}", {"url": row["url"], "user": row["user"], "channel": args.channel})
    info = Client(args.name).call("GET", "/info")
    channel = next(p["channel"] for p in client.call("GET", "/settings")["profiles"] if p["name"] == args.name)
    if channel != "stable" and channel not in info.get("channels", []):
        print(_paint("33", f"{args.name} has no {channel} channel; its own harness answers."), file=sys.stderr)
    client.call("PATCH", "/settings", {"profile": args.name})
    # The connection's own name first: a harness names itself, and another xnloom calls itself "Local Harness" too.
    own = _clean(str(info["name"]))
    print(f"Connected to {args.name}" + (f", which calls itself {own}," if own != args.name else "") + f" ({info['server']} {info['version']})"
          + (f" as {_clean(str(info['user']))}" if info.get("user") else "")
          + (f", channel {channel}" if channel != "stable" else "") + ".")
    return 0


def settings(args) -> int:
    from xnloom import care
    if args.action == "path":
        print(config.config_dir() / "config.yaml")
        return 0
    if args.action == "export":
        print(care.export_settings(), end="")
        print(dim("API keys and sign-ins are not in it; give them again on the other computer."), file=sys.stderr)
        return 0
    if args.action == "import":
        if not args.key:
            raise HarnessError("use: xnloom config import <file>, or - to read them from the input")
        _stopped("taking in settings")
        kept = care.import_settings(sys.stdin.read() if args.key == "-" else Path(args.key).read_text(encoding="utf-8"))
        print("The settings are in use." + (f" The earlier ones are kept in {kept}." if kept else ""))
        return 0
    client = Client("Local Harness")
    if args.action == "set":
        if not args.key or args.value is None:
            raise HarnessError("use: xnloom config set <setting> <value>")
        value = {"true": True, "false": False}.get(args.value, args.value)
        client.call("PATCH", "/settings", {args.key: value})
    print(json.dumps(client.call("GET", "/settings"), ensure_ascii=False, indent=1))
    return 0


def _stopped(what: str) -> None:
    from xnloom.server import local
    if local.running():
        raise HarnessError(f"stop xnloom before {what}: close the desktop app and the terminal interface, then run xnloom stop")


def setup(args) -> int:
    """First run: find the model servers on this computer and add the ones the person wants."""
    from xnloom.server import local
    local.ensure()
    client = Client("Local Harness")
    found = client.call("GET", "/settings/providers/found")["found"]
    names = {p["name"] for p in client.call("GET", "/settings")["providers"]}
    if not found:
        print("No model server answers on this computer at the usual addresses.")
        print("Start one (for example Ollama, LM Studio or llama.cpp), or add one elsewhere or a service:")
        print("  xnloom provider add ollama --url http://<address>:11434\n  xnloom provider add openai")
        _setup_search(client, args.yes)
        return 0
    added = 0
    for row in found:
        examples = f": {', '.join(row['examples'][:3])}" if row["examples"] else ""
        if not _confirm(f"Add {row['label']} at {row['base_url']} ({row['models']} models{examples})?", args.yes):
            continue
        name = base = row["kind"] if row["kind"] != "openai-compatible" else row["label"].split()[0].lower()
        number = 2
        while name in names:
            name, number = f"{base}-{number}", number + 1
        client.call("PUT", f"/settings/providers/{name}", {"kind": row["kind"], "base_url": row["base_url"]})
        names.add(name)
        result = client.call("POST", f"/settings/providers/{name}/test", {})
        print(f"Added {name}: {len(result['models'])} models." if result["ok"] else f"Added {name}, but it does not answer now: {result['problem']}")
        added += 1
    if added:
        print("Choose the standard model with: xnloom models --use <provider>/<model>, or leave it to the automatic choice.")
    _setup_search(client, args.yes)
    return 0


def _setup_search(client: Client, yes: bool) -> None:
    """Web search is a choice: a SearXNG server found here is offered, or the person picks a service, or none."""
    from xnloom.tools import search
    settings = client.call("GET", "/settings")
    if not settings["search_problem"]:
        return
    services = {s["name"]: s for s in settings["search_services"]}
    if (address := search.found()) and _confirm(f"Use the SearXNG server at {address} for web search?", yes):
        client.call("PATCH", "/settings", {"search": "searxng", "search_url": address})
        print(f"Web search: SearXNG at {address}.")
        return
    if yes or not sys.stdin.isatty():
        print("Web search is off. Choose a service later with: xnloom search")
        return
    print("Web search lets the assistant look things up. Where should it search?")
    _table([(s["name"], s["label"], s["note"]) for s in services.values()], "")
    name = input(f"Service ({', '.join(services)}), or Enter for none: ").strip().lower()
    if name not in services:
        print("Web search is off. Choose a service later with: xnloom search")
        return
    client.call("PATCH", "/settings", _search_choice(services[name]))
    problem = client.call("GET", "/settings")["search_problem"]
    print(f"Web search: {services[name]['label']}." if not problem else f"Web search is not ready: {problem}")


def backup_command(args) -> int:
    from xnloom import care
    target = Path(args.file or f"xnloom-backup-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz").resolve()
    manifest = care.backup(target)
    print(f"Saved in {target}: the database (sessions, memory, workspaces), {'the settings, ' if manifest['settings'] else ''}"
          f"{len(manifest['skills'])} installed skills.")
    print(dim("API keys and sign-ins are not in it."))
    return 0


def restore_command(args) -> int:
    from xnloom import care
    manifest = care.read(Path(args.file))
    made = time.strftime("%d %B %Y %H:%M", time.localtime(manifest["made_at"]))
    _stopped("restoring a backup")
    if not _confirm(f"Replace everything xnloom has now with the backup from {made} (xnloom {manifest['xnloom']})?", args.yes):
        return 1
    before = care.restore(Path(args.file))
    print(f"Restored. What was there before is saved in {before}.")
    return 0


def doctor(args) -> int:
    from xnloom.permissions import sandbox
    from xnloom.server import local
    good = True

    def line(ok, name, text):
        nonlocal good
        good = good and ok is not False
        print({True: _paint("32", "ok     "), False: _paint("31", "problem"), None: _paint("33", "note   ")}[ok], f"{name}: {text}")

    line(None, "version", f"{__version__}, Python {platform.python_version()}, {platform.system()} {platform.machine()}")
    try:
        config.load()
        line(True, "settings", str(config.config_dir() / "config.yaml"))
    except config.ConfigError as exc:
        line(False, "settings", str(exc))
        return 1
    advice = "" if sandbox.available() else ". bubblewrap is installed, but this system does not let it start" if shutil.which("bwrap") \
        else ". On Linux, install bubblewrap"
    line(True if sandbox.available() else None, "commands", sandbox.describe() + advice)
    line(True if shutil.which("git") else None, "git", shutil.which("git") or "not installed; the Git tools will not work")
    line(True if config._keyring() else None, "secrets", "in the system keyring" if config._keyring() else "in a file only you can read (no keyring here)")
    network = config.load().network
    if (host := network.get("host") or "127.0.0.1") not in config.LOOPBACK and not (
            str(network.get("public_url") or "").startswith("https://") and network.get("trusted_proxies")):
        line(False, "network", f"host is {host}, but an https public_url and trusted_proxies are not both set, so the server does not "
                               "start; see “On your phone” in the guide")
        return 1
    try:
        local.ensure()
        data = Client("Local Harness").call("GET", "/models", fresh="1")
    except (HarnessError, RuntimeError) as exc:
        line(False, "server", str(exc))
        return 1
    line(True, "server", local.running()["url"])
    line(bool(data["models"]), "models", f"{len(data['models'])} available" if data["models"] else "none; add a provider: xnloom provider add ollama")
    for name, problem in data["problems"].items():
        line(False, f"provider {name}", problem)
    from xnloom.tools import search
    settings = config.load()
    for row in _network_lines(settings.network, Client("Local Harness")):
        line(*row)
    line(None if search.problem(settings) else True, "web search", search.describe(settings) + ("; choose one with: xnloom search" if search.problem(settings) else ""))
    return 0 if good else 1


def _network_lines(network: dict, client) -> list[tuple]:
    """Who can reach the harness: this computer only, or also your other devices through a proxy or Tailscale."""
    if not network.get("public_url") and not network.get("tailscale"):
        return [(True, "network", "this computer only")]
    try:
        paired = len(client.call("GET", "/devices")["devices"])
    except HarnessError:
        paired = None
    devices = "" if paired is None else f"{paired} device{'' if paired == 1 else 's'} paired"
    rows = []
    if network.get("public_url"):
        where = network.get("host") or "127.0.0.1"
        proxies = ", ".join(network.get("trusted_proxies") or ["127.0.0.1", "::1"])
        rows.append((None, "network", f"other devices through your TLS proxy at {network['public_url']} (listening on {where}, trusted proxies "
                                      f"{proxies}{'; ' + devices if devices else ''}). Keep it on a private network or a VPN"))
    if network.get("tailscale"):
        try:
            state = client.call("GET", "/devices/tailscale")
        except HarnessError as exc:
            state = {"problem": str(exc), "listening": False}
        if state["problem"]:
            rows.append((False, "tailscale", state["problem"]))
        elif not state["listening"]:
            rows.append((False, "tailscale", f"{network['tailscale_url']} is set up, but the server does not listen for it yet; "
                                             "run xnloom stop, then start xnloom again"))
        else:
            rows.append((True, "tailscale", f"other devices in your tailnet open {network['tailscale_url']}"
                                            f"{' (' + devices + ')' if devices and not network.get('public_url') else ''}"))
    return rows


def serve(args) -> int:
    from xnloom.server import local
    if args.background:     # for the desktop app, which reads this through a pipe
        row = local.ensure()
        print(json.dumps({"url": row["url"], "token": row["token"]}) if not sys.stdout.isatty() else f"xnloom runs at {row['url']}/#token={row['token']}")
        return 0
    try:
        local.serve(args.host, args.port, public_url=args.public_url, trusted_proxies=args.trusted_proxy)
    except (RuntimeError, OSError) as exc:
        raise HarnessError(str(exc)) from exc
    return 0


def stop(args) -> int:
    import signal

    from xnloom.server import local
    if found := local.running():
        os.kill(found["pid"], signal.SIGTERM)
        print("Stopped." if local.ended(found["pid"]) else "Asked the server to stop; it has not ended yet.")
    else:
        print("The server does not run.")
    return 0


def tui(args) -> int:
    program = shutil.which("xnloom-tui") or next((str(p) for p in [Path(sys.executable).with_name("xnloom-tui")] if p.exists()), None)
    if not program:
        if getattr(args, "session", None):
            raise HarnessError(f"the terminal interface (xnloom-tui) is not installed; use: xnloom resume {_short(args.session)}")
        raise HarnessError("the terminal interface (xnloom-tui) is not installed; use: xnloom chat")
    client = Client(args.profile)
    os.environ.update(XNLOOM_URL=str(client.http.base_url).rstrip("/"), XNLOOM_PREFIX=client.prefix, XNLOOM_PROFILE=client.profile,
                      XNLOOM_TOKEN=client.http.headers["Authorization"].removeprefix("Bearer "),
                      XNLOOM_FOLDER=str(Path(args.folder).resolve()) if getattr(args, "folder", None) else "",
                      XNLOOM_SESSION=getattr(args, "session", None) or "", XNLOOM_LAYOUT=getattr(args, "layout", None) or "")
    if getattr(args, "prefix", None):
        os.environ["XNLOOM_TUI_PREFIX"] = args.prefix
    loomi = client.loomi    # Loomi's settings from config.yaml; XNLOOM_LOOMI given by hand wins
    if loomi and "XNLOOM_LOOMI" not in os.environ:
        os.environ["XNLOOM_LOOMI"] = json.dumps(loomi)
    os.execv(program, [program])


def version(args) -> int:
    """This program's version, and that of the harness it talks to when the local server runs (it is not started for this)."""
    from xnloom.server import local
    print(f"{brand.NAME} {__version__}")
    if not local.running():
        return 0
    settings = config.load()
    name = args.profile or settings.profile
    row = next((p for p in settings.profiles if p.name == name), None)
    try:
        info = Client(name).call("GET", "/info")
    except HarnessError as exc:
        print(f"harness: {name}: {exc}")
        return 0
    remote = row is not None and row.url != "local"
    print(f"harness: {name} ({row.url if remote else 'this computer'}): {info.get('server')} {info.get('version')}"
          + (f", channel {row.channel}" if remote else ""))
    return 0


def parser(*, chat_only: bool = False) -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog=brand.BRAND["command"], description=f"{brand.BYLINE}. {brand.DESCRIPTION} {brand.TAGLINE}")
    top.add_argument("--version", action="version", version=f"{brand.NAME} {__version__}")
    top.add_argument("--profile", help="the connection to use, default the chosen one")
    sub = top.add_subparsers(dest="name_of_command")

    def add(name, work, text, *, talk=False):
        p = sub.add_parser(name, help=text, description=text)
        p.set_defaults(work=work)
        if talk:
            p.add_argument("--model", help="<provider>/<model>; default the automatic choice")
            p.add_argument("--agent", help="the assistant to talk to")
            p.add_argument("--folder", help="open this folder, so files can be read and changed")
        return p

    p = add("chat", chat, "Talk to the assistant, or give one message and get the answer.", talk=True)
    p.add_argument("text", nargs="*")
    p.add_argument("--session-mode", choices=("read", "ask", "edit", "auto"),
                   help="use this mode only for a new local chat with --folder, without changing the folder default")
    p.add_argument("--no-folder", action="store_true", help="do not open the folder it is started in")
    p.add_argument("--image", action="append", metavar="FILE")
    p.add_argument("--session", metavar="ID")
    p.add_argument("--json", action="store_true", help="print every event as one line of JSON")
    if chat_only:
        return top
    p = add("resume", chat, "Go on with an earlier session.", talk=True)
    p.add_argument("session", metavar="ID")
    p.add_argument("text", nargs="*")
    p.set_defaults(image=None, json=False)
    p = add("tui", tui, "Open the full-screen terminal interface.")
    p.add_argument("--folder")
    p.add_argument("--session", metavar="ID", help="open this session")
    p.add_argument("--prefix", metavar="KEY", help="the key before the keys for panes and tabs, such as C-a (default C-b, or XNLOOM_TUI_PREFIX)")
    p = add("session", session_command, "Sessions that live in the harness: list, start, attach to, detach from, rename, stop, show.", talk=True)
    p.add_argument("action", nargs="?", default="list", choices=["list", "new", "attach", "detach", "rename", "stop", "info"])
    p.add_argument("values", nargs="*", help="the session (the start of its id, or its title); for new the title, for rename the new title")
    p.add_argument("--client", help="detach only this client")
    p = add("workspace", workspace_command, "Folders and saved layouts: list, open a folder, save or restore a layout.")
    p.add_argument("action", nargs="?", default="list", choices=["list", "open", "save", "restore"])
    p.add_argument("name", nargs="?", help="for open the folder, else the layout's name")
    p.add_argument("--mode", help="for open: read, ask, edit or auto")
    p.add_argument("--session", action="append", help="for save: a session to take along (default: those open or working now)")
    p.add_argument("--print", action="store_true", help="for restore: only list the sessions, do not open the terminal interface")
    add("ps", ps, "What runs and what waits now, and why.")
    p = add("sessions", sessions, "List, search, show or delete sessions.")
    p.add_argument("action", nargs="?", default="list", choices=["list", "show", "delete"])
    p.add_argument("id", nargs="?")
    p.add_argument("--yes", action="store_true")
    add("models", models, "List the models, or choose the standard one.").add_argument("--use", metavar="MODEL", help='"auto" or <provider>/<model>')
    p = add("provider", provider, "Add, test or remove a model provider.")
    p.add_argument("action", nargs="?", default="list", choices=["list", "add", "test", "remove"])
    p.add_argument("name", nargs="?")
    p.add_argument("--kind")
    p.add_argument("--url")
    p.add_argument("--context", type=int, help="the context window to ask for and plan with")
    p.add_argument("--local", action="store_true", help="this address is your own: count its models as local")
    p.add_argument("--key", action="store_true", help="ask for an API key, also where it is optional")
    p = add("skills", skills, "List, install, show or remove skills.")
    p.add_argument("action", nargs="?", default="list", choices=["list", "show", "add", "update", "remove", "on", "off"])
    p.add_argument("name", nargs="?", help="the skill; for add a folder, a .zip file or a Git address")
    p.add_argument("--yes", action="store_true")
    p = add("profiles", profiles, "List, install, update or remove model profiles.")
    p.add_argument("action", nargs="?", default="list", choices=["list", "show", "add", "update", "remove"])
    p.add_argument("name", nargs="?", help="the profile; for add and remove a folder or a Git address")
    p.add_argument("--yes", action="store_true")
    p = add("memory", memory, "See and change what is remembered.")
    p.add_argument("action", nargs="?", default="list", choices=["list", "add", "delete", "export", "import"])
    p.add_argument("values", nargs="*")
    add("tools", tools, "List the tools the assistant can use.")
    p = add("performance", performance, "How fast the models were: speed, first token, prompt, cost.")
    p.add_argument("--model", help="the calls of one model, <provider>/<model>")
    p.add_argument("--calls", type=int, default=100, help="how many of the latest calls to read (1 to 1000)")
    p.add_argument("--json", action="store_true", help="everything, as JSON")
    p = add("search", search_command, "Choose and try the web search service.")
    p.add_argument("action", nargs="?", default="show", choices=["show", "use", "off", "test"])
    p.add_argument("values", nargs="*", help="for use the service; for test the words to search for")
    p.add_argument("--url", help="the address of your SearXNG server")
    p.add_argument("--key", action="store_true", help="give a new API key, also when one is stored")
    p = add("mcp", mcp, "Connect MCP servers.")
    p.add_argument("action", nargs="?", default="list", choices=["list", "add", "remove"])
    p.add_argument("name", nargs="?")
    p.add_argument("command", nargs=argparse.REMAINDER, help="an address, or the program and its arguments")
    p.add_argument("--token", action="store_true", help="ask for a token (write this before the name)")
    add("agents", agents, "List the assistants.")
    p = add("connect", connect, "Choose a harness, here or on another machine.")
    p.add_argument("name", nargs="?")
    p.add_argument("url", nargs="?")
    p.add_argument("--user", help="sign in with this user name instead of an access token")
    p.add_argument("--remove", action="store_true")
    p.add_argument("--channel", help="which harness of the remote answers: stable, or one it offers such as development")
    p = add("device", devices, "Your phone and other devices: list, add (pair), rename, remove, and tailscale on|off|status.")
    p.add_argument("action", nargs="?", default="list", choices=["list", "add", "rename", "remove", "tailscale"])
    p.add_argument("name", nargs="?", help="the device's name (or the start of its id); for tailscale: status, on or off")
    p.add_argument("new_name", nargs="?")
    p.add_argument("--https-port", type=int, help="tailscale on: the https port in your tailnet (443; 8443 when 443 is taken)")
    p.add_argument("--via", choices=["tailscale", "proxy"], help="add: the way the device comes in, when there are two")
    p = add("config", settings, "Show or change settings.")
    p.add_argument("action", nargs="?", default="show", choices=["show", "set", "path", "export", "import"])
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    add("doctor", doctor, "Check the installation.")
    add("setup", setup, "Find the model servers on this computer and add them, and choose web search.").add_argument("--yes", action="store_true", help="add all that are found")
    add("backup", backup_command, "Save sessions, memory, settings and skills in one file (no secrets).").add_argument("file", nargs="?")
    p = add("restore", restore_command, "Put a backup back, after saving what is there now.")
    p.add_argument("file")
    p.add_argument("--yes", action="store_true")
    p = add("serve", serve, "Run the local server in this terminal.")
    p.add_argument("--host", help="the address to listen on (127.0.0.1); another one only behind a TLS proxy, for your other devices")
    p.add_argument("--port", type=int)
    p.add_argument("--public-url", help="the https address your other devices open, through your proxy")
    p.add_argument("--trusted-proxy", action="append", help="the address of your proxy; X-Forwarded-For is believed from it only")
    p.add_argument("--background", action="store_true", help="start it in the background, or find the running one, and give its address")
    add("stop", stop, "Stop the local server.")
    add("version", version, "Show the version.")
    return top


def main(argv: list[str] | None = None) -> int:
    # The common entry points need only their own options. Keep the full parser for help and errors.
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["tui"]:
        args = argparse.Namespace(name_of_command="tui", work=tui, profile=None, folder=None, session=None, prefix=None)
    elif argv == ["serve"]:
        args = argparse.Namespace(name_of_command="serve", work=serve, profile=None, background=False, host=None, port=None, public_url=None, trusted_proxy=None)
    else:
        found = parser(chat_only=argv[:1] == ["chat"])
        args = found.parse_args(argv)
    if not args.name_of_command:
        profile = ["--profile", args.profile] if args.profile else []
        start = "tui" if shutil.which("xnloom-tui") and sys.stdin.isatty() else "chat"
        args = found.parse_args([*profile, start, "--folder", "."] if Path.cwd() not in (Path("/"), Path.home()) else [*profile, start])
    try:
        return args.work(args)
    except (HarnessError, config.ConfigError, RuntimeError, OSError) as exc:
        print(_paint("31", f"xnloom: {exc}"), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
