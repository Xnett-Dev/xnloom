"""What kind of project a folder holds: its checkers and its test command.

Only files are looked at here; nothing of the project runs. A command found here runs later in the sandbox, and only
through the permission policy, like any command of the model's.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

GUIDES = ("AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", "README.md", "README.rst", "README")
# The commands a project's guide may name that are taken as its tests. Nothing else in a README is ever run.
_NAMED_TEST = re.compile(
    r"((?:\.venv/bin/|venv/bin/)?(?:python3?\s+-m\s+(?:pytest|unittest)|pytest)(?:\s+[^\s`'\"&;|<>$()]+)*"
    r"|(?:npm|pnpm|yarn)\s+(?:run\s+)?test\b|cargo\s+test\b(?:\s+[^\s`'\"&;|<>$()]+)*|go\s+test\b(?:\s+[^\s`'\"&;|<>$()]+)*"
    r"|make\s+(?:test|check)\b|tox\b|nox\b)")
_DEFAULT_NPM_TEST = "no test specified"


@dataclass(frozen=True)
class Checker:
    name: str
    command: str          # run in the sandbox, in the workspace
    parse: str            # how its output is read: ruff, pyright, mypy, tsc, cargo, go


def _python(root: Path) -> str:
    """The project's own interpreter when it has one in the folder, else python3."""
    for name in (".venv/bin/python", "venv/bin/python"):
        if (root / name).is_file():
            return name
    return "python3"


def _tool(root: Path, name: str) -> str | None:
    """A program of the project's own environment, or one installed for everyone."""
    for folder in (".venv/bin", "venv/bin", "node_modules/.bin"):
        if (root / folder / name).is_file():
            return f"{folder}/{name}"
    return name if shutil.which(name) else None


def _pyproject(root: Path) -> dict:
    try:
        return tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _text(path: Path, most: int = 200_000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:most] if path.is_file() else ""
    except OSError:
        return ""


def has_python(root: Path) -> bool:
    return any((root / n).exists() for n in ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt")) or any(_some(root, "*.py"))


def _some(root: Path, pattern: str, most: int = 400):
    """A few files that fit the pattern, without generated folders."""
    from xnloom.tools.files import walk
    for count, name in enumerate(walk(root, pattern)):
        if count >= most:
            return
        yield name


def checkers(root: Path) -> list[Checker]:
    """The checkers this project can be checked with on this computer."""
    found = []
    if has_python(root):
        project = _pyproject(root).get("tool", {})
        if ruff := _tool(root, "ruff"):
            found.append(Checker("ruff", f"{ruff} check --output-format=concise --no-fix --quiet .", "ruff"))
        mypy_set = "mypy" in project or (root / "mypy.ini").is_file() or "[mypy" in _text(root / "setup.cfg")
        if (mypy := _tool(root, "mypy")) and mypy_set:
            found.append(Checker("mypy", f"{mypy} --no-error-summary --show-column-numbers --no-color-output .", "mypy"))
        elif pyright := _tool(root, "pyright"):
            found.append(Checker("pyright", f"{pyright} --outputjson .", "pyright"))
    if (root / "tsconfig.json").is_file() and (tsc := _tool(root, "tsc")):
        found.append(Checker("tsc", f"{tsc} --noEmit --pretty false", "tsc"))
    if (root / "Cargo.toml").is_file() and shutil.which("cargo"):
        found.append(Checker("cargo check", "cargo check --quiet --message-format=short", "cargo"))
    if (root / "go.mod").is_file() and shutil.which("go"):
        found.append(Checker("go vet", "go vet ./...", "go"))
    return found


def _named(root: Path) -> str | None:
    """A test command the project's own guide names, in a code span or block."""
    for name in GUIDES:
        text = _text(root / name)
        code = re.findall(r"```[^\n]*\n(.*?)```|`([^`\n]+)`", text, re.S)
        for block in (a or b for a, b in code):
            for line in block.splitlines():
                # A command of its own on the line, or one part of a line of commands joined with && or ;.
                for part in re.split(r"&&|;", line.split(" #", 1)[0]):
                    part = part.strip().removeprefix("$ ").strip()
                    if _NAMED_TEST.fullmatch(part):
                        return part
    return None


def _pytest_configured(root: Path) -> bool:
    if (root / "pytest.ini").is_file() or (root / "conftest.py").is_file() or (root / "tests" / "conftest.py").is_file():
        return True
    if "pytest" in _pyproject(root).get("tool", {}) or "[tool:pytest]" in _text(root / "setup.cfg"):
        return True
    return "pytest" in _text(root / "requirements-dev.txt") + _text(root / "requirements.txt") + _text(root / "pyproject.toml")


def _pytest_present(root: Path, python: str) -> bool:
    if python != "python3":
        return any((root / python).parent.parent.glob("lib/python*/site-packages/pytest"))
    try:
        # -I: the folder is not on the path, so no file of the project is imported to answer this.
        return subprocess.run(["python3", "-I", "-c", "import pytest"], capture_output=True, timeout=20, cwd="/").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def test_command(root: Path) -> str | None:
    """The command that runs this project's tests, or None when none can be told from its files."""
    if named := _named(root):
        return named
    if (root / "package.json").is_file():
        try:
            script = (json.loads(_text(root / "package.json")).get("scripts") or {}).get("test") or ""
        except ValueError:
            script = ""
        if script and _DEFAULT_NPM_TEST not in script and (root / "node_modules").is_dir():
            return "npm test"
    if (root / "Cargo.toml").is_file() and shutil.which("cargo"):
        return "cargo test --quiet"
    if (root / "go.mod").is_file() and shutil.which("go"):
        return "go test ./..."
    if has_python(root):
        leading, trailing = list(_some(root, "test_*.py")), list(_some(root, "*_test.py"))
        tests = leading + trailing
        if not tests:
            return None
        python = _python(root)
        # A system pytest probe starts Python. Skip it when the result cannot affect the command.
        prefer_pytest = _pytest_configured(root) or not any((root / Path(t).parent / "__init__.py").is_file() for t in tests)
        if prefer_pytest and _pytest_present(root, python):
            return f"{python} -m pytest -q"
        if not trailing:
            return f"{python} -m unittest"
        # unittest finds only test*.py by itself: files named like calc_test.py need their pattern, or no test runs at all.
        return f"{python} -m unittest discover -p '{'*test*.py' if leading else '*_test.py'}'"
    return None


# -- reading what the checkers say

def _line(path: str, number, message: str, column=None) -> str:
    where = f"{path}:{number}" + (f":{column}" if column else "")
    return f"{where}: {' '.join(str(message).split())[:300]}"


def parse(kind: str, output: str, root: Path) -> list[str]:
    """file:line: message, from a checker's output."""
    if kind == "pyright":
        try:
            rows = json.loads(output[output.find("{"):]).get("generalDiagnostics") or []
        except ValueError:
            return _plain(output)
        out = []
        for row in rows:
            if row.get("severity") != "error":
                continue
            path = _relative(row.get("file", ""), root)
            start = (row.get("range") or {}).get("start") or {}
            out.append(_line(path, start.get("line", 0) + 1, f"{row.get('message', '')} ({row.get('rule', 'error')})", start.get("character", 0) + 1))
        return out
    if kind == "cargo":
        return [line for line in _plain(output) if re.match(r"^[^:\s]+:\d+:\d+: (error|warning)", line)]
    return _plain(output, root)


_WHERE = re.compile(r"^(?P<path>[^\s:][^:]*?)[:(](?P<line>\d+)(?:[:,](?P<col>\d+))?\)?:?\s*(?P<message>.+)$")


def _plain(output: str, root: Path | None = None) -> list[str]:
    out = []
    for line in output.splitlines():
        match = _WHERE.match(line.strip())
        if match and not match["path"].startswith(("http", "Found ", "Success")):
            path = _relative(match["path"], root) if root else match["path"]
            out.append(_line(path, match["line"], match["message"].lstrip(": -"), match["col"]))
    return out


def _relative(path: str, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix() if Path(path).is_absolute() else path.removeprefix("./")
    except ValueError:
        return path
