"""Read, search and change files in the open workspace."""
from __future__ import annotations

import difflib
import fnmatch
import hashlib
import os
import re
import tempfile
from pathlib import Path

from xnloom.permissions import policy
from xnloom.permissions.policy import inside
from xnloom.tools.registry import Tool, ToolContext, parameters

SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", "dist", "build", ".next", ".cache", ".pytest_cache"}
MAX_FILE = 2_000_000
MAX_READ_LINES = 400


def _root(context: ToolContext) -> Path:
    if context.workspace is None:
        raise PermissionError("no folder is open; ask the user to open one")
    return context.workspace


def _text(path: Path, exact: bool = False) -> str:
    if path.stat().st_size > MAX_FILE:
        raise ValueError(f"{path.name} is larger than {MAX_FILE // 1_000_000} MB")
    data = path.read_bytes()
    if b"\0" in data[:4096]:
        raise ValueError(f"{path.name} is not a text file")
    return decode(data, path.name) if exact else data.decode("utf-8", "replace")


def decode(data: bytes, name: str) -> str:
    """The text of a file that will be written back: every byte must survive, so only UTF-8 will do."""
    if b"\0" in data:
        raise ValueError(f"{name} is not a text file")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{name} is not in UTF-8; changing it here would damage it") from exc


def walk(root: Path, pattern: str = "*"):
    """Files under root as relative paths, without generated folders and links that lead out."""
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for name in sorted(names):
            relative = (Path(folder) / name).relative_to(root).as_posix()
            if fnmatch.fnmatch(relative, pattern) or fnmatch.fnmatch(name, pattern):
                yield relative


def list_files(context, path=".", pattern="*"):
    root = _root(context)
    base = inside(root, path)
    if not base.is_dir():
        return {"error": f"{path} is not a folder"}
    found = []
    for name in walk(base, pattern):
        if len(found) == 500:
            return {"files": found, "note": "More files exist; narrow the path or pattern."}
        found.append(name)
    return {"files": found}


def read_file(context, path, start=1, lines=MAX_READ_LINES):
    text = _text(inside(_root(context), path)).splitlines()
    start, lines = max(1, start), min(max(1, lines), MAX_READ_LINES)
    part = text[start - 1:start - 1 + lines]
    return {"path": path, "lines": f"{start}-{start - 1 + len(part)} of {len(text)}",
            "text": "\n".join(f"{n}\t{line}" for n, line in enumerate(part, start))}


def count_lines(context, path, contains="", groups=None):
    """Count each matching line once per literal group, without sending file content to the model."""
    groups = groups or []
    if len(groups) > 32 or any(not isinstance(g, str) or not g or len(g) > 128 for g in groups):
        return {"error": "Give up to 32 non-empty group strings of at most 128 characters each."}
    if len(contains) > 512 or any("\n" in s or "\r" in s for s in [contains, *groups]):
        return {"error": "Use single-line text and a filter of at most 512 characters."}
    file = inside(_root(context), path)
    if not file.is_file():
        return {"error": "Choose one text file in the workspace."}
    text = _text(file)
    counts = dict.fromkeys(groups, 0)
    total = matched = 0
    for total, line in enumerate(text.splitlines(), 1):
        if total % 1024 == 0 and context.cancelled():
            return {"error": "Counting stopped before the end of the file."}
        if contains in line:
            matched += 1
            for group in counts:
                if group in line:
                    counts[group] += 1
    return {"path": path, "lines": total, "matched": matched, "counts": counts}


def search_files(context, query, path=".", pattern="*", regex=False):
    root = _root(context).resolve()
    base = inside(root, path)
    try:
        wanted = re.compile(query if regex else re.escape(query), re.I)
    except re.error as exc:
        return {"error": f"the expression is not valid: {exc}"}
    hits = []
    for name in (walk(base, pattern) if base.is_dir() else [""]):
        file = base / name if name else base
        relative = file.relative_to(root).as_posix()
        try:
            real = inside(root, relative)
            if policy.SENSITIVE.search(relative) or policy.SENSITIVE.search(real.relative_to(root).as_posix()):
                continue    # also when a link with another name leads there
            text = _text(real)
        except (ValueError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if wanted.search(line):
                hits.append(f"{relative}:{number}: {line.strip()[:200]}")
                if len(hits) == 100:
                    return {"matches": hits, "note": "More matches exist; narrow the search."}
    return {"matches": hits}


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else None
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.chmod(temporary, mode if mode is not None else 0o644)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def diff(old: str, new: str, path: str) -> str:
    return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/{path}", f"b/{path}"))[:60_000]


def _text_only(*texts: str) -> None:
    """The file tools write text; a NUL character would make a file that is shown as binary, without its changes."""
    if any("\0" in text for text in texts):
        raise ValueError("the text contains a NUL character; the file tools write text only")


def _planned_write(context, path, content):
    _text_only(content)
    file = inside(_root(context), path)
    old = _text(file, exact=True) if file.exists() else ""
    return file, old, content


def _planned_edit(context, path, old, new, all=False):  # noqa: A002 - the model's argument name
    _text_only(new)
    file = inside(_root(context), path)
    text = _text(file, exact=True)
    count = text.count(old) if old else 0
    if count == 0:
        raise ValueError(f"the text to replace was not found in {path}; read the file again and copy it exactly")
    if count > 1 and not all:
        raise ValueError(f"the text occurs {count} times in {path}; include more lines around it, or set all")
    return file, text, text.replace(old, new) if all else text.replace(old, new, 1)


def _apply(plan):
    def run(context, path, **arguments):
        file, before, after = plan(context, path, **arguments)
        created = not file.exists()
        if before == after and not created:
            return {"path": path, "note": "the file already has this content"}
        write(file, after)
        change = diff(before, after, path)
        # `before` is never sent back to the model. With it the user can put the file back, as long as it still is what `after` says.
        context.emit("file_changed", root=str(context.workspace), path=path, created=created, diff=change, before=None if created else before,
                     after=hashlib.sha256(after.encode()).hexdigest())
        return {"path": path, "created": created, "diff": change}
    return run


def _preview(plan):
    def preview(context, path, **arguments):
        _file, before, after = plan(context, path, **arguments)
        return {"path": path, "diff": diff(before, after, path)}
    return preview


def _path(arguments):
    return arguments.get("path") or ""


_COUNT = parameters(("path",), path=("string", "One text file"), contains=("string", "Keep lines containing this text, default all"),
                    groups=("array", "Count each substring separately within the kept lines. Groups can overlap."))
_COUNT["properties"]["groups"].update(items={"type": "string"}, maxItems=32)


TOOLS = [
    Tool("list_files", "List the files in the open workspace. Generated folders are left out.",
         parameters(path=("string", "Folder, default the workspace"), pattern=("string", "For example *.py")), list_files, detail=_path),
    Tool("count_lines", "Get exact line counts from the entire file in one call. All matches are literal and case-sensitive.",
         _COUNT, count_lines, detail=_path),
    Tool("read_file", f"Read a text file with line numbers, at most {MAX_READ_LINES} lines per call.",
         parameters(("path",), path=("string", "File in the workspace"), start=("integer", "First line, default 1"),
                    lines=("integer", "Number of lines")), read_file, detail=_path),
    Tool("search_files", "Find text in the workspace's files. Returns file:line: text.",
         parameters(("query",), query=("string", "Text to find"), path=("string", "Folder or file"),
                    pattern=("string", "File name pattern"), regex=("boolean", "The query is a regular expression")), search_files),
    Tool("write_file", "Create a file, or replace all of its content. To change part of a file, use edit_file.",
         parameters(("path", "content"), path=("string", "File in the workspace"), content=("string", "The whole new content")),
         _apply(_planned_write), policy.EDIT, _path, _preview(_planned_write)),
    Tool("edit_file", "Replace one exact piece of text in a file. Read the file first and copy the old text exactly, without line numbers.",
         parameters(("path", "old", "new"), path=("string", "File in the workspace"), old=("string", "The exact text to replace"),
                    new=("string", "The new text"), all=("boolean", "Replace every occurrence")),
         _apply(_planned_edit), policy.EDIT, _path, _preview(_planned_edit)),
]

# Offered while no folder is open, in place of the tools above and the commands.
OPEN_FOLDER = Tool("open_folder", "Open a folder on this computer so you can read its files, and change them and run commands there as the user "
                   "allows. The user is asked first. Use it as soon as the request is about files, code or a project.",
                   parameters(("path",), path=("string", "The whole path, or only the folder's name")),
                   lambda context, path: context.open_folder(path), policy.OPEN, lambda a: a["path"],
                   settle=lambda context, a: {"path": str(policy.find_folder(a["path"]))})
