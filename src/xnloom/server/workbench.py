"""What a person does in an open folder: look through the files, edit them, see what Git says, and put back what a task changed.

The assistant's tools are in xnloom.tools. These are the same files behind the same fence (`policy.inside`), without
questions, because it is the person who acts.
"""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

from xnloom.permissions.policy import inside
from xnloom.providers.images import picture_type
from xnloom.tools import commands, files

PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml"}
MAX_PICTURE = 12_000_000
MAX_ENTRIES = 3000


class Conflict(ValueError):
    """The file is not what the caller thinks it is, so nothing was written."""


class GitProblem(RuntimeError):
    """What Git said."""


def folder(root: Path, path: str) -> list[dict]:
    """One folder's content, folders first. `generated` marks what the assistant's own search leaves out."""
    base, out = inside(root, path), []
    if not base.is_dir():
        raise FileNotFoundError(f"{path} is not a folder")
    for entry in os.scandir(base):
        if entry.name == ".git":
            continue
        relative = f"{path.strip('/')}/{entry.name}".lstrip("/")
        try:
            real = inside(root, relative)
            kind, size = ("folder", None) if real.is_dir() else ("file", real.stat().st_size)
        except (PermissionError, OSError):      # a link that leads out of the folder, or to nothing
            kind, size = "closed", None
        out.append({"name": entry.name, "path": relative, "kind": kind, "size": size, "generated": entry.name in files.SKIP})
    return sorted(out, key=lambda e: (e["kind"] != "folder", e["name"].lower()))[:MAX_ENTRIES]


def find(root: Path, query: str, limit: int = 60) -> list[str]:
    """Files whose path holds every word of the query; the best match is the one whose own name holds it."""
    words, found = query.lower().split(), []
    for name in files.walk(root):
        if all(w in name.lower() for w in words):
            found.append(name)
            if len(found) == 5000:
                break
    return sorted(found, key=lambda n: (words[-1] not in n.rsplit("/", 1)[-1].lower() if words else False, len(n)))[:limit]


def version(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read(root: Path, path: str) -> dict:
    """A text file with its version, a picture, or only its size."""
    file = inside(root, path)
    if not file.is_file():
        raise FileNotFoundError(f"{path} is not a file")
    size, kind = file.stat().st_size, PICTURES.get(file.suffix.lower())
    if kind and size <= MAX_PICTURE:
        data = file.read_bytes()
        shown = {"path": path, "size": size, "media_type": kind, "data": base64.b64encode(data).decode()}
        return shown if kind != "image/svg+xml" else {**shown, "text": data.decode("utf-8", "replace"), "version": version(data)}
    if size > files.MAX_FILE:
        return {"path": path, "size": size, "why": f"larger than {files.MAX_FILE // 1_000_000} MB"}
    data = file.read_bytes()
    try:
        return {"path": path, "size": size, "text": files.decode(data, path), "version": version(data)}
    except ValueError as exc:
        return {"path": path, "size": size, "why": str(exc)}


def write(root: Path, path: str, text: str, known: str | None) -> dict:
    """`known` is the version the editor read; None makes a new file. Anyone else's change since then is not overwritten."""
    file = inside(root, path)
    now = version(file.read_bytes()) if file.is_file() else None
    if file.is_dir() or (known is None and now):
        raise Conflict(f"{path} already exists")
    if known != now:
        raise Conflict(f"{path} was changed by someone else since you opened it" if now else f"{path} no longer exists")
    files.write(file, text)
    return {"path": path, "version": version(text.encode()), "size": len(text.encode())}


# -- Git

_GROUPS = {"M": "changed", "A": "added", "D": "deleted", "R": "renamed", "C": "copied", "T": "changed", "U": "conflict", "?": "new"}


def git(context) -> dict:
    """{"repository": False}, or the branch, how far it is from its remote, the changed files and the latest commits."""
    done = commands.git(context, "status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all", "--ignore-submodules=dirty")
    if done.get("error"):
        if "not a git repository" in done["error"]:
            return {"repository": False}
        raise GitProblem(done["error"])
    out = {"repository": True, "branch": None, "upstream": None, "ahead": 0, "behind": 0, "files": []}
    rows = iter(done["output"].split("\0"))
    for row in rows:
        if row.startswith("# branch.head "):
            out["branch"] = row[14:]
        elif row.startswith("# branch.upstream "):
            out["upstream"] = row[18:]
        elif row.startswith("# branch.ab "):
            out["ahead"], out["behind"] = (abs(int(n)) for n in row[12:].split())
        elif row[:1] in "12u" and row:
            kind, states = row[0], row[2:4]
            path = row.split(" ", {"1": 8, "2": 9, "u": 10}[kind])[-1]
            if kind == "2":
                next(rows)      # where it was renamed from
            state = "U" if kind == "u" else states[1] if states[1] != "." else states[0]
            out["files"].append({"path": path, "state": _GROUPS.get(state, "changed"), "staged": states[0] != "."})
        elif row.startswith("? "):
            out["files"].append({"path": row[2:], "state": "new", "staged": False})
    out["more"], out["files"] = max(0, len(out["files"]) - MAX_ENTRIES), out["files"][:MAX_ENTRIES]
    log = commands.git(context, "log", "-n20", "--format=%h%x1f%s%x1f%an%x1f%ct")      # fails where there are no commits yet
    out["log"] = [dict(zip(("id", "title", "author", "at"), line.split("\x1f"))) for line in log.get("output", "").splitlines()]
    return out


def git_diff(context, path: str) -> str:
    """Everything in one file that is not committed, also when Git does not know the file yet."""
    inside(context.workspace, path)
    known = commands.git(context, "ls-files", "--error-unmatch", "--", path)
    if known.get("error"):
        return files.diff("", files.decode(inside(context.workspace, path).read_bytes(), path), path)
    against = [] if commands.git(context, "rev-parse", "--verify", "-q", "HEAD").get("error") else ["HEAD"]
    done = commands.git(context, "diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty", *against, "--", path)
    if done.get("error"):
        raise GitProblem(done["error"])
    return done["output"][:400_000]


# -- what a task changed

BINARY = "(binary content changed; it is not shown as text)"


def changes(events: list[dict], undone: list[str]) -> list[dict]:
    """The files a task changed with the file tools, each with what it was before. What a command changed is not known here."""
    found: dict[tuple, dict] = {}
    for event in events:
        data = event["data"]
        if event["type"] != "file_changed" or not data.get("after"):
            continue
        row = found.setdefault((data["root"], data["path"]), {"root": data["root"], "path": data["path"], "created": data["created"],
                                                              "before": data["before"], "diffs": [], "picture": True})
        row["after"] = data["after"]
        row["diffs"].append(data["diff"])
        # Only a saved picture has no diff, and only it is shown without one: what was recorded decides, not what is there now.
        row["picture"] = row["picture"] and bool(data.get("picture")) and not data["diff"]
    out = []
    for row in found.values():
        now = _now(row)
        same = now is not None and version(now) == row["after"]
        if row.pop("picture") and (now is None or picture_type(now)):
            diff = ""
        elif same and b"\0" in now:
            diff = BINARY
        elif same:
            diff = files.diff(row["before"] or "", now.decode("utf-8", "replace"), row["path"])
        else:
            diff = "\n".join(row["diffs"])
        row.pop("diffs")
        state = "undone" if row["path"] in undone else "here" if same else "changed since"
        out.append({**{k: row[k] for k in ("root", "path", "created", "before", "after")}, "diff": diff, "state": state,
                    "added": _count(diff, "+"), "removed": _count(diff, "-")})
    return out


def _now(row: dict) -> bytes | None:
    try:
        return inside(Path(row["root"]), row["path"]).read_bytes()
    except (OSError, PermissionError):
        return None


def _count(diff: str, sign: str) -> int:
    return sum(line.startswith(sign) and not line.startswith(sign * 3) for line in diff.splitlines())


def undo(rows: list[dict]) -> None:
    """Put the files back as they were before the task. All of them, or none when one has been changed since."""
    if moved := [r["path"] for r in rows if r["state"] != "here"]:
        raise Conflict(f"{', '.join(moved)}: not as the task left it, so it was not put back")
    for row in rows:
        file = inside(Path(row["root"]), row["path"])
        if row["created"]:
            file.unlink()
        else:
            files.write(file, row["before"])
