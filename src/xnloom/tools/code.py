"""Tools that let a small model find its way in a project: an outline, search by meaning and the checkers' findings.

repo_map    the files with their top-level names and lines, most used first, within a budget of tokens
search_code the parts of the code that fit a description: by meaning with an embedding model, else by words
diagnostics what the project's own checkers (ruff, pyright, mypy, tsc, cargo, go vet) say, as file:line: message
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
from bisect import bisect_left
from collections import Counter
from pathlib import Path

from xnloom.permissions import policy, sandbox
from xnloom.permissions.policy import inside
from xnloom.tools import project
from xnloom.tools.files import MAX_FILE, _root, walk
from xnloom.tools.registry import Tool, ToolContext, parameters

MAP_BUDGET = 2000          # tokens of an outline, by default
MAP_FILES = 4000           # files looked at for one outline
CHARS_PER_TOKEN = 4
CODE = {".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".kts", ".scala", ".cs", ".c", ".h",
        ".cc", ".cpp", ".hpp", ".cxx", ".rb", ".php", ".swift", ".sh", ".bash", ".lua", ".ex", ".exs", ".dart", ".vue", ".svelte"}
TEXT = CODE | {".md", ".rst", ".txt", ".toml", ".yaml", ".yml", ".json", ".ini", ".cfg", ".sql", ".html", ".css", ".scss", ".xml", ".gradle"}


def _skipped(relative: str) -> bool:
    """Files that are never shown or searched here: ones that often hold credentials, and lock files."""
    return bool(policy.SENSITIVE.search(relative)) or relative.endswith((".lock", "-lock.json", ".min.js", ".min.css", ".map"))


def _files(root: Path, base: Path, kinds: set[str], most: int) -> list[str]:
    """Paths relative to root, under base, of the kinds asked for; links that lead out of the workspace are left out."""
    out = []
    for name in walk(base):
        path = base / name
        relative = path.relative_to(root).as_posix()
        if Path(name).suffix.lower() not in kinds or _skipped(relative):
            continue
        try:
            real = inside(root, relative)
            if _skipped(real.relative_to(root).as_posix()) or real.stat().st_size > MAX_FILE:
                continue
        except (PermissionError, OSError):
            continue
        out.append(relative)
        if len(out) >= most:
            break
    return out


def _read(root: Path, relative: str) -> str | None:
    try:
        data = (root / relative).read_bytes()
    except OSError:
        return None
    return None if b"\0" in data[:4096] else data.decode("utf-8", "replace")


# -- outlines

def _python_symbols(text: str) -> list[tuple[int, str]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return [(0, "(does not parse as Python)")]
    out = []

    def arguments(node) -> str:
        names = [a.arg for a in (*node.args.posonlyargs, *node.args.args) if a.arg not in ("self", "cls")]
        names += [f"*{node.args.vararg.arg}"] if node.args.vararg else []
        names += [a.arg for a in node.args.kwonlyargs]
        names += [f"**{node.args.kwarg.arg}"] if node.args.kwarg else []
        return ", ".join(names)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append((node.lineno, f"{'async ' if isinstance(node, ast.AsyncFunctionDef) else ''}def {node.name}({arguments(node)})"))
        elif isinstance(node, ast.ClassDef):
            bases = ", ".join(ast.unparse(b) for b in node.bases)[:60]
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and (not n.name.startswith("_") or n.name == "__init__")]
            out.append((node.lineno, f"class {node.name}{f'({bases})' if bases else ''}" + (f": {', '.join(methods[:12])}" if methods else "")
                        + (" …" if len(methods) > 12 else "")))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and (target.id.isupper() or target.id == "__all__") and len(target.id) > 1:
                    out.append((node.lineno, target.id))
    return out


# Definitions in other languages, by their usual first words: a light outline, not a parser.
_PATTERNS = {
    (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".vue", ".svelte"): re.compile(
        r"^(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:async\s+)?(?:function\*?\s+(\w+)|class\s+(\w+)|interface\s+(\w+)|type\s+(\w+)\s*[=<]"
        r"|enum\s+(\w+)|(?:const|let|var)\s+(\w+)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>)"),
    (".go",): re.compile(r"^(?:func\s+(?:\([^)]*\)\s*)?(\w+)|type\s+(\w+))"),
    (".rs",): re.compile(r"^\s{0,4}(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?(?:fn\s+(\w+)|struct\s+(\w+)|enum\s+(\w+)|trait\s+(\w+)"
                         r"|impl(?:<[^>]*>)?\s+([\w:<>, ]+?)\s*(?:\{|where|$)|mod\s+(\w+)|macro_rules!\s*(\w+))"),
    (".java", ".kt", ".kts", ".scala", ".cs", ".swift", ".dart"): re.compile(
        r"^\s{0,4}(?:(?:public|private|protected|internal|static|final|abstract|sealed|open|data|override|async|partial)\s+)*"
        r"(?:class|interface|enum|record|struct|object|trait|fun|func|def)\s+(\w+)"),
    (".c", ".h", ".cc", ".cpp", ".hpp", ".cxx"): re.compile(r"^(?:[\w\*&:<>]+\s+)+\**(\w+)\s*\([^;]*$|^(?:typedef\s+)?(?:struct|class|enum)\s+(\w+)"),
    (".rb",): re.compile(r"^\s{0,2}(?:def\s+(?:self\.)?(\w+[?!]?)|class\s+(\w+)|module\s+(\w+))"),
    (".php",): re.compile(r"^\s{0,4}(?:(?:public|private|protected|static|abstract|final)\s+)*(?:function\s+(\w+)|class\s+(\w+)|interface\s+(\w+)|trait\s+(\w+))"),
    (".sh", ".bash"): re.compile(r"^(?:function\s+(\w+)|(\w+)\s*\(\)\s*\{)"),
    (".lua",): re.compile(r"^(?:local\s+)?function\s+([\w.:]+)"),
    (".ex", ".exs"): re.compile(r"^\s*(?:defmodule\s+([\w.]+)|defp?\s+(\w+[?!]?))"),
}


def _regex_symbols(text: str, suffix: str) -> list[tuple[int, str]]:
    pattern = next((p for kinds, p in _PATTERNS.items() if suffix in kinds), None)
    if pattern is None:
        return []
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        if len(line) > 300 or line.lstrip().startswith(("//", "#", "*", "/*")):
            continue
        if (match := pattern.match(line)) and (name := next((g for g in match.groups() if g), None)):
            if name not in ("if", "for", "while", "switch", "return", "else", "main") or suffix in (".go", ".rs", ".c", ".cc", ".cpp"):
                out.append((number, " ".join(line.strip().rstrip("{").split())[:120]))
    return out


_CTAGS_KINDS = {"class", "function", "method", "struct", "interface", "enum", "type", "trait", "module", "namespace", "typedef", "macro"}


def _ctags(root: Path, names: list[str]) -> dict[str, list[tuple[int, str]]] | None:
    """Universal Ctags, when it is installed: more languages and fewer mistakes than the patterns above."""
    program = shutil.which("ctags")
    if not program or not names:
        return None
    try:
        version = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=10).stdout
        if "Universal Ctags" not in version:
            return None
        # --options=NONE: no option file of the project is read. It runs in the sandbox, like everything that reads a project.
        done = subprocess.run(sandbox.wrap([program, "--options=NONE", "--output-format=json", "--fields=+nK", "--extras=-F", "-f", "-",
                                            "-L", "-"], root), input="\n".join(names), cwd=root, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode:
        return None
    found: dict[str, list[tuple[int, str]]] = {}
    for line in done.stdout.splitlines():
        try:
            tag = json.loads(line)
        except ValueError:
            continue
        if tag.get("_type") != "tag" or tag.get("kind") not in _CTAGS_KINDS or tag.get("scope"):
            continue
        found.setdefault(tag.get("path", ""), []).append((int(tag.get("line") or 0), f"{tag['kind']} {tag['name']}"))
    return found


_cache: dict[tuple, list[tuple[int, str]]] = {}
_cache_lock = threading.Lock()


def symbols(root: Path, relative: str, text: str) -> list[tuple[int, str]]:
    """The top-level definitions of one file, as (line, text)."""
    suffix = Path(relative).suffix.lower()
    key = (str(root), relative, hashlib.sha1(text.encode("utf-8", "replace")).hexdigest())
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    found = _python_symbols(text) if suffix in (".py", ".pyi") else _regex_symbols(text, suffix)
    with _cache_lock:
        if len(_cache) > 20_000:
            _cache.clear()
        _cache[key] = found
    return found


_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


def _name_of(entry: str) -> str:
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", entry.split("(")[0])
    return next((w for w in reversed(words) if w not in ("def", "class", "async", "function", "export", "const", "pub", "fn", "struct",
                                                             "type", "interface", "enum", "trait", "impl", "func", "let", "var", "default")), "")


def repo_map(context: ToolContext, path=".", budget=MAP_BUDGET, focus=""):
    root = _root(context).resolve()
    base = inside(root, path)
    if not base.is_dir():
        return {"error": f"{path} is not a folder"}
    budget = min(max(200, int(budget)), 8000)
    names = _files(root, base, CODE, MAP_FILES)
    if not names:
        return {"map": "", "files": 0, "note": "No source files were found here. list_files shows every file."}
    texts = {n: t for n in names if (t := _read(root, n)) is not None}
    tagged = _ctags(root, [n for n in texts if not n.endswith((".py", ".pyi"))])
    outline = {n: (tagged.get(n, []) if tagged is not None and not n.endswith((".py", ".pyi")) else symbols(root, n, t)) for n, t in texts.items()}
    # How much each file is used: the other files that name one of its definitions. Words that are everywhere count for little.
    defined: dict[str, set[str]] = {}
    for name, rows in outline.items():
        for _, entry in rows:
            if len(word := _name_of(entry)) > 2:
                defined.setdefault(word, set()).add(name)
    used = Counter()
    for name, text in texts.items():
        for word in set(_WORD.findall(text)) & defined.keys():
            owners = defined[word] - {name}
            for owner in owners:
                used[owner] += 1 / len(owners)
    wanted = [w.lower() for w in re.findall(r"\w{3,}", str(focus))]

    def score(name: str) -> float:
        parts = Path(name).parts
        value = used[name] + 0.2 * len(outline[name])
        if outline[name] and Path(name).stem in ("main", "__main__", "app", "index", "lib", "mod", "server", "cli", "__init__"):
            value += 2
        if any(p in ("test", "tests", "spec", "__tests__", "testdata", "fixtures", "examples", "docs") for p in parts[:-1]) or \
                Path(name).stem.startswith("test_") or Path(name).stem.endswith(("_test", ".test", ".spec")):
            value *= 0.3
        if wanted:
            hay = (name + " " + " ".join(e for _, e in outline[name])).lower()
            value += 10 * sum(w in hay for w in wanted)
        return value - 0.1 * len(parts)

    ranked = sorted(texts, key=lambda n: (-score(n), n))
    lines, size, shown = [], 0, 0
    limit = budget * CHARS_PER_TOKEN
    for name in ranked:
        rows = outline[name]
        block = [f"{name} ({texts[name].count(chr(10)) + 1} lines)"] + [f"  {line:>5} {entry}" for line, entry in rows[:40]]
        if len(rows) > 40:
            block.append(f"        … {len(rows) - 40} more")
        cost = sum(len(b) + 1 for b in block)
        if size + cost > limit:
            block = [block[0] + "  (outline left out)"]       # the name at least, while there is room
            cost = len(block[0]) + 1
            if size + cost > limit:
                break
        lines += block
        size += cost
        shown += 1
    out = {"map": "\n".join(lines), "files": len(texts), "shown": shown,
           "note": "Most used first. Line numbers are where each name is defined; read_file with start reads it."}
    if shown < len(texts):
        out["note"] += f" {len(texts) - shown} files did not fit: give a path or focus words, or a larger budget."
    if len(names) >= MAP_FILES:
        out["note"] += f" Only the first {MAP_FILES} source files were looked at."
    out["method"] = "ctags" if tagged is not None else "ast and patterns"
    return out


# -- search by meaning, and by words

CHUNK_LINES, CHUNK_STEP = 40, 30
INDEX_SECONDS = 90          # time one search may spend making embeddings; the rest is made by the next search
INDEX_FILES = 3000
_STOP = set("the a an and or of to in on for with by from is are was be this that it its as at which what where how does do "
            "file files code function functions project find show me any all".split())


def _terms(query: str) -> list[str]:
    """The words of a request, also the parts of snake_case and camelCase names."""
    out = []
    for word in re.findall(r"[A-Za-z0-9_]+", query):
        parts = [word] + re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", word).replace("_", " ").split()
        for part in parts:
            part = part.lower()
            if len(part) > 2 and part not in _STOP and part not in out:
                out.append(part)
    return out[:12]


def _stem(word: str) -> str:
    for end in ("ing", "ed", "es", "s", "er", "ion", "ions"):
        if len(word) > len(end) + 3 and word.endswith(end):
            return word[:-len(end)]
    return word


def _search_path(root: Path, name: str) -> str | None:
    """Check both the name and its current target. Return a workspace-relative path for reading."""
    try:
        file = Path(name)
        relative = file.relative_to(root).as_posix() if file.is_absolute() else file.as_posix()
        real = inside(root, relative)
        target = real.relative_to(root).as_posix()
        if _skipped(relative) or _skipped(target):
            return None
        info = real.stat()
        if stat.S_ISREG(info.st_mode) and info.st_size <= MAX_FILE:
            return target
    except (OSError, ValueError, RuntimeError):
        pass  # missing, denied, outside the workspace, or a symlink loop
    return None


def _keyword_hits(root: Path, base: Path, terms: list[str]) -> dict[str, list[tuple[int, str]]]:
    """Lines with one of the words, per file: by ripgrep when it is installed, else by reading the files."""
    stems = sorted({_stem(t) for t in terms})
    pattern = "|".join(re.escape(s) for s in stems)
    hits: dict[str, list[tuple[int, str]]] = {}
    program = shutil.which("rg")
    if program:
        skip = [a for name in sorted(_SKIP_GLOBS) for a in ("--glob", f"!{name}")]
        try:
            done = subprocess.run([program, "--no-config", "--json", "-i", "--max-filesize", "2M", "--max-count", "200", *skip, "-e", pattern,
                                   "--", str(base)], capture_output=True, text=True, timeout=60, cwd=root)
            # Resolve each file once for this batch of matches, then check again before reading a snippet.
            checked = {}
            for line in done.stdout.splitlines():
                row = json.loads(line)
                if row.get("type") != "match":
                    continue
                data = row["data"]
                name = data["path"].get("text", "")
                if name not in checked:
                    checked[name] = _search_path(root, name)
                if (relative := checked[name]) and Path(relative).suffix.lower() in TEXT:
                    hits.setdefault(relative, []).append((data["line_number"], (data["lines"].get("text") or "").rstrip("\n")))
            return hits
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError):
            hits = {}
    wanted = re.compile(pattern, re.I)
    for relative in _files(root, base, TEXT, INDEX_FILES):
        text = _read(root, relative)
        for number, line in enumerate((text or "").splitlines(), 1):
            if wanted.search(line):
                hits.setdefault(relative, []).append((number, line))
    return hits


_SKIP_GLOBS = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", "dist", "build", ".next", ".cache", ".pytest_cache"}


def _by_words(root: Path, base: Path, query: str, count: int) -> list[dict]:
    terms = _terms(query)
    if not terms:
        return []
    stems = [_stem(t) for t in terms]
    weight = {}
    hits = _keyword_hits(root, base, terms)
    for path, rows in hits.items():
        hits[path] = sorted((n, line.lower()) for n, line in rows)
    # A word found in few files says more than one found in many.
    for stem in stems:
        weight[stem] = math.log(1 + (len(hits) + 1) / (1 + sum(any(stem in line for _, line in rows) for rows in hits.values())))
    windows = []
    for relative, rows in hits.items():
        numbers = [n for n, _ in rows]
        name = relative.lower()
        for start in sorted({max(1, n - 4) for n in numbers}):
            inside_rows = rows[bisect_left(numbers, start):bisect_left(numbers, start + 20)]
            found = {s for s in stems if any(s in line for _, line in inside_rows)} | {s for s in stems if s in name}
            value = sum(weight[s] for s in found) * (1 + 0.5 * (len(found) - 1)) + 0.05 * len(inside_rows)
            if any(re.match(r"\s*(def|class|function|func|fn|pub fn|export|interface|type|struct)\b", line) for _, line in inside_rows):
                value *= 1.3
            windows.append((value, relative, start))
    windows.sort(key=lambda w: (-w[0], w[1], w[2]))
    out, taken = [], set()
    for value, relative, start in windows:
        if any(r == relative and abs(s - start) < 20 for r, s in taken):
            continue
        taken.add((relative, start))
        out.append({"path": relative, "line": start, "score": round(value, 2)})
        if len(out) == count:
            break
    return out


class CodeIndex:
    """The workspace in pieces with their embeddings, in SQLite. Only files whose content changed are embedded again."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30, check_same_thread=False)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS files (root TEXT, model TEXT, path TEXT, mtime REAL, size INTEGER, hash TEXT, PRIMARY KEY (root, model, path));
            CREATE TABLE IF NOT EXISTS chunks (root TEXT, model TEXT, path TEXT, start INTEGER, stop INTEGER, vector BLOB);
            CREATE INDEX IF NOT EXISTS chunks_of ON chunks (root, model, path);
        """)
        self.lock = threading.Lock()

    def close(self) -> None:
        self.db.close()

    def update(self, root: Path, model: str, embed, cancelled=lambda: False, seconds: float = INDEX_SECONDS) -> dict:
        """Embed what changed since the last time; returns how many files were indexed now and how many are still waiting."""
        from array import array
        key = str(root)
        names = _files(root, root, CODE | {".md", ".rst", ".sql"}, INDEX_FILES)
        with self.lock:
            known = {r[0]: r[1:] for r in self.db.execute("SELECT path, mtime, size, hash FROM files WHERE root=? AND model=?", (key, model))}
            gone = set(known) - set(names)
            for name in gone:
                self.db.execute("DELETE FROM files WHERE root=? AND model=? AND path=?", (key, model, name))
                self.db.execute("DELETE FROM chunks WHERE root=? AND model=? AND path=?", (key, model, name))
            self.db.commit()
        began, done, waiting = time.monotonic(), 0, 0
        for name in names:
            try:
                stat = (root / name).stat()
            except OSError:
                continue
            old = known.get(name)
            if old and old[0] == stat.st_mtime and old[1] == stat.st_size:
                continue
            if cancelled() or time.monotonic() - began > seconds:
                waiting += 1
                continue
            text = _read(root, name)
            if text is None:
                continue
            digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
            if old and old[2] == digest:
                with self.lock:
                    self.db.execute("UPDATE files SET mtime=?, size=? WHERE root=? AND model=? AND path=?", (stat.st_mtime, stat.st_size, key, model, name))
                    self.db.commit()
                continue
            lines = text.splitlines()
            pieces = [(start, min(len(lines), start + CHUNK_LINES)) for start in range(0, max(1, len(lines)), CHUNK_STEP)
                      if start == 0 or start + CHUNK_LINES - CHUNK_STEP < len(lines)]
            texts = [f"{name}\n" + "\n".join(lines[a:b])[:6000] for a, b in pieces]
            vectors = []
            for at in range(0, len(texts), 32):
                vectors += embed(texts[at:at + 32])
            with self.lock:
                self.db.execute("DELETE FROM chunks WHERE root=? AND model=? AND path=?", (key, model, name))
                self.db.executemany("INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?)",
                                    [(key, model, name, a + 1, b, array("f", v).tobytes()) for (a, b), v in zip(pieces, vectors)])
                self.db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?)", (key, model, name, stat.st_mtime, stat.st_size, digest))
                self.db.commit()
            done += 1
        return {"indexed": done, "waiting": waiting, "files": len(names)}

    def best(self, root: Path, model: str, vector, under: str, count: int) -> list[dict]:
        from array import array
        with self.lock:      # one connection for every task's thread
            rows = self.db.execute("SELECT path, start, stop, vector FROM chunks WHERE root=? AND model=?", (str(root), model)).fetchall()
        scored = []
        for path, start, stop, blob in rows:
            if under and not (path == under or path.startswith(under.rstrip("/") + "/")):
                continue
            other = array("f")
            other.frombytes(blob)
            if len(other) == len(vector):
                scored.append((sum(x * y for x, y in zip(vector, other)), path, start, stop))
        scored.sort(key=lambda s: -s[0])
        out, taken = [], set()
        for value, path, start, _stop in scored:
            if any(p == path and abs(s - start) < CHUNK_LINES for p, s in taken):
                continue
            taken.add((path, start))
            out.append({"path": path, "line": start, "score": round(value, 3)})
            if len(out) == count:
                break
        return out


_indexes: dict[str, CodeIndex] = {}
_indexes_lock = threading.Lock()


def _index(path: Path) -> CodeIndex:
    with _indexes_lock:
        if str(path) not in _indexes:
            _indexes[str(path)] = CodeIndex(path)
        return _indexes[str(path)]


def _snippet(root: Path, relative: str, line: int, lines: int = 14) -> str:
    target = _search_path(root, relative)
    if target is None:
        return ""
    text = (_read(root, target) or "").splitlines()
    part = text[max(0, line - 1):line - 1 + lines]
    return "\n".join(f"{n}\t{t[:200]}" for n, t in enumerate(part, max(1, line)))


def search_code(context: ToolContext, query, path=".", count=6):
    root = _root(context).resolve()
    base = inside(root, path)
    under = "" if base == root else base.relative_to(root).as_posix()
    count = min(max(1, int(count)), 12)
    method, note, found = "words", "", []
    if context.embed is not None and context.embed_model and context.index is not None:
        try:
            index = _index(context.index)
            state = index.update(root, context.embed_model, context.embed, context.cancelled)
            vector = context.embed([str(query)])[0]
            found = index.best(root, context.embed_model, vector, under, count)
            method = "meaning"
            if state["waiting"]:
                note = f"{state['waiting']} of {state['files']} files are not indexed yet; words were searched too. "
                method = "meaning and words"
        except Exception as exc:  # noqa: BLE001 - search by words still works when the embedding model does not
            note = f"Search by meaning failed ({str(exc)[:200]}); searched by words. "
            found = []
    if method != "meaning":
        words = _by_words(root, base, str(query), count)
        seen = {(f["path"], f["line"]) for f in found}
        found = (found + [w for w in words if (w["path"], w["line"]) not in seen])[:count]
    results = [{"where": f"{f['path']}:{f['line']}", "score": f["score"], "text": _snippet(root, f["path"], f["line"])} for f in found]
    if not results:
        return {"results": [], "method": method, "note": note + "Nothing fitted. Try other words, repo_map for an outline, or search_files for exact text."}
    explain = {"meaning": "by meaning, with the embedding model", "words": "by words (no embedding model is set)",
               "meaning and words": "by meaning, and by words"}[method]
    return {"results": results, "method": method, "note": f"{note}Searched {explain}. Best first; read_file shows more around a line."}


# -- the checkers

DIAGNOSTICS_SECONDS = 180
MOST_FINDINGS = 60


def _syntax(root: Path, base: Path) -> list[str]:
    """Python files that do not parse: found without running anything."""
    out = []
    for relative in _files(root, base, {".py"}, MAP_FILES):
        text = _read(root, relative)
        try:
            compile(text or "", relative, "exec", dont_inherit=True, flags=ast.PyCF_ONLY_AST)
        except SyntaxError as exc:
            out.append(project._line(relative, exc.lineno or 0, f"SyntaxError: {exc.msg}", exc.offset))
        except ValueError:
            continue
    return out


def _checkers(arguments: dict, root: Path | None) -> list[project.Checker]:
    if root is None:
        return []
    found = project.checkers(root)
    if wanted := arguments.get("checker"):
        found = [c for c in found if c.name == wanted]
    return found


def diagnostics(context: ToolContext, path=".", checker=None, commands=None):
    root = _root(context).resolve()
    base = inside(root, path)
    under = "" if base == root else base.relative_to(root).as_posix()
    used = [c for c in project.checkers(root) if commands is None or c.command in commands]
    findings, ran, problems = [], [], []
    if project.has_python(root) and not any(c.parse in ("ruff", "pyright", "mypy") for c in used):
        findings += _syntax(root, base)      # the checkers find these too; without one, this is what can be found without running anything
        ran.append("Python syntax")
    for item in used:
        done = sandbox.run(item.command, root, timeout=DIAGNOSTICS_SECONDS, network=False, cancelled=context.cancelled)
        if done.get("error"):
            problems.append(f"{item.name}: {done['error']}")
            continue
        rows = project.parse(item.parse, done["output"], root)
        if done["exit_code"] and not rows:
            problems.append(f"{item.name} ended with {done['exit_code']}: {done['output'].strip()[-300:]}")
        findings += rows
        ran.append(item.name)
    if under:
        findings = [f for f in findings if f.startswith(under.rstrip("/") + "/") or f.startswith(under + ":")]
    findings = list(dict.fromkeys(findings))
    out = {"checked_with": ran, "findings": findings[:MOST_FINDINGS], "count": len(findings)}
    if len(findings) > MOST_FINDINGS:
        out["note"] = f"{len(findings) - MOST_FINDINGS} more; give a path to see those of one folder or file."
    if problems:
        out["problems"] = problems
    if not used:
        out["note"] = (out.get("note", "") + " No checker of this project is installed here (ruff, pyright, mypy, tsc, cargo, go); "
                       "only what can be found without one was checked.").strip()
    elif not findings and not problems:
        out["note"] = "No problems found."
    return out


def _settle_diagnostics(context: ToolContext, arguments: dict) -> dict:
    """The checkers are chosen before anyone is asked, so that the commands allowed are the commands that run."""
    root = context.workspace.resolve() if context.workspace else None
    return {**arguments, "commands": [c.command for c in _checkers(arguments, root)]}


TOOLS = [
    Tool("repo_map", "An outline of the project: its source files, most used first, with the classes and functions each defines and "
         "their line numbers. Use it first in a project you do not know, to see where things are.",
         parameters(path=("string", "Folder, default the whole workspace"), budget=("integer", f"Size in tokens, default {MAP_BUDGET}"),
                    focus=("string", "Words for what you look for; files that fit come first")),
         repo_map, detail=lambda a: a.get("path") or ""),
    Tool("search_code", "Find the code that does something, described in words (\"where are prices rounded\"), when you do not know its "
         "name. Returns the best places as path:line with the code. For an exact name or text, search_files is faster.",
         parameters(("query",), query=("string", "What the code does"), path=("string", "Folder, default the whole workspace"),
                    count=("integer", "How many places, default 6")),
         search_code, detail=lambda a: a.get("path") or ""),
    Tool("diagnostics", "Run project-wide static checks for type or syntax issues (ruff, pyright, mypy, tsc, cargo, go vet). "
         "For behavior changes, use the project tests.",
         parameters(path=("string", "Filter reported problems only. Omit to see all files in one run."), checker=("string", "Only this checker, by name")),
         diagnostics, policy.RUN, lambda a: list(a.get("commands") or []), settle=_settle_diagnostics),
]
