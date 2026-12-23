"""Installed skills: folders with a SKILL.md in the data folder, beside the built-in ones.

A skill is text the model reads. It is untrusted: it grants no tool and no permission, and its scripts are never run by
xnloom itself. Installing shows what it asks for; `state.json` records what the user turned off.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlparse

from xnloom.config import data_dir, write_private
from xnloom.skills import engine


class Library:
    def __init__(self, root: Path | None = None):
        self.root = root or data_dir() / "skills"

    def _state(self) -> dict:
        path = self.root / "state.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def _remember(self, name: str, **values) -> None:
        state = self._state()
        state[name] = {**state.get(name, {}), **values}
        write_private(self.root / "state.json", json.dumps(state, indent=1))

    def all(self) -> list[dict]:
        state, found = self._state(), {s["name"]: {**s, "source": "built-in"} for s in engine.builtin()}
        for path in sorted(self.root.glob("*/SKILL.md")):
            try:
                fields, files, warnings = engine.package(_files(path.parent))
                found[fields["name"]] = {**fields, "files": files, "warnings": warnings, "source": state.get(path.parent.name, {}).get("source", "imported")}
            except engine.SkillError as exc:
                found[path.parent.name] = {"name": path.parent.name, "error": str(exc), "source": "imported"}
        for name, skill in found.items():
            skill["enabled"] = state.get(name, {}).get("enabled", True) and not skill.get("error")
            skill.setdefault("mode", "auto")
            skill["missing"] = [r for r in skill.get("requires") or () if r not in found]
        return sorted(found.values(), key=lambda s: s["name"])

    def usable(self) -> list[dict]:
        return [s for s in self.all() if s["enabled"]]

    def get(self, name: str) -> dict | None:
        return next((s for s in self.all() if s["name"] == name), None)

    def enable(self, name: str, on: bool) -> None:
        if self.get(name) is None:
            raise engine.SkillError(f"no skill named {name!r}")
        self._remember(name, enabled=on)

    def install(self, files: dict[str, bytes], source: str, only: set[str] | None = None) -> dict | None:
        """Installs one skill; a new one is on, one that was there keeps whether the user had turned it off. With `only`,
        a skill of another name is left out (None)."""
        fields, kept, warnings = engine.package(files)
        if only is not None and fields["name"] not in only:
            return None
        target = self.root / fields["name"]
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(dir=self.root, prefix=".new-") as folder:
            new = Path(folder) / "skill"
            new.mkdir()
            top = min((p for p in files if p.rsplit("/", 1)[-1] == "SKILL.md"), key=lambda p: p.count("/"))
            (new / "SKILL.md").write_bytes(files[top])
            for name, entry in kept.items():    # package() has checked that every name stays inside the folder
                path = new / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(entry["text"], encoding="utf-8")
            if target.exists():
                shutil.rmtree(target)
            new.rename(target)
        self._remember(fields["name"], source=source, enabled=self._state().get(fields["name"], {}).get("enabled", True))
        return {**fields, "warnings": warnings}

    def install_from(self, source: str, allowed: list[str] | None = None, only: set[str] | None = None) -> list[dict]:
        """A folder, a ZIP file or a Git repository (https or a local path), which may hold many skills. `allowed`, when
        given, lists the sources the user trusts (addresses or folders, matched from the start); anything else is refused."""
        if isinstance(allowed, str):
            allowed = [allowed]
        if allowed and not trusted(source, allowed):
            raise engine.SkillError(f"{source} is not one of your skill sources ({', '.join(allowed)}); add it to skill_sources in the settings first")
        path = Path(source).expanduser()
        if not urlparse(source).scheme and not path.exists():
            raise engine.SkillError(f"{source} is not there any more")
        if path.suffix == ".zip" and path.is_file():
            return [s for s in [self.install(engine.unzip(path.read_bytes()), source, only)] if s]
        if path.is_dir() and not (path / ".git").exists():
            return self._folder(path, source, only)
        if not path.is_dir() and urlparse(source).scheme != "https":
            raise engine.SkillError("give a folder, a .zip file or an https address of a Git repository")
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "clone", "--quiet", "--depth=1", "--no-tags", "--", str(path) if path.is_dir() else source,
                                   folder + "/repo"], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
            if done.returncode:
                raise engine.SkillError(f"the repository could not be fetched: {done.stderr.strip()[:300]}")
            return self._folder(Path(folder) / "repo", source, only)

    def _folder(self, folder: Path, source: str, only: set[str] | None = None) -> list[dict]:
        found = sorted(p.parent for p in folder.rglob("SKILL.md") if ".git" not in p.parts)
        if not found:
            raise engine.SkillError("no SKILL.md was found there")
        out = []
        for path in found:
            try:
                skill = self.install(_files(path), source, only)
            except engine.SkillError:
                if only is not None and path.name not in only:   # a broken skill beside the ones asked for
                    continue
                raise
            if skill:
                out.append(skill)
        return out

    def update(self, name: str | None = None, allowed: list[str] | None = None) -> list[dict]:
        """Fetches the skills again from where they were installed from: one, or all that have a source. Only skills that are
        installed are replaced, and each keeps whether it is on: a skill that has since appeared in the same source is not
        installed by this. A skill that was imported by hand or is built in has nothing to be fetched from."""
        skills = [s for s in self.all() if s["source"] not in ("built-in", "imported") and (name is None or s["name"] == name)]
        if name and not skills:
            raise engine.SkillError(f"{name} has no source to be fetched from again" if self.get(name) else f"no skill named {name!r}")
        before = {s["name"]: s.get("label") for s in skills}
        out = []
        for source in dict.fromkeys(s["source"] for s in skills):
            names = {s["name"] for s in skills if s["source"] == source}
            try:
                for skill in self.install_from(source, allowed, only=names):
                    out.append({"name": skill["name"], "before": before.get(skill["name"]), "after": skill.get("label"), "warnings": skill["warnings"]})
            except (engine.SkillError, OSError, subprocess.SubprocessError) as e:   # one source failing leaves the others
                out += [{"name": n, "before": before[n], "after": before[n], "warnings": [], "error": str(e)[:300]} for n in sorted(names)]
        return out

    def remove(self, name: str) -> None:
        skill = self.get(name)
        if skill is None:
            raise engine.SkillError(f"no skill named {name!r}")
        if skill["source"] == "built-in":
            raise engine.SkillError("a built-in skill can be turned off, not removed")
        shutil.rmtree(self.root / name)


def trusted(source: str, allowed: list[str]) -> bool:
    """Whether a skill source lies inside one of the allowed ones. An address must have the same host and start with the
    allowed path, with no `.` or `..` in it; a folder is compared after following `..` and links."""
    url = urlparse(source)
    if url.scheme:
        segments = unquote(url.path).replace("\\", "/").split("/")
        if url.scheme != "https" or url.username or url.password or url.query or url.params or url.fragment or "." in segments or ".." in segments:
            return False
        for entry in allowed:
            base = urlparse(entry)
            if base.scheme == "https" and base.netloc.lower() == url.netloc.lower():
                root = base.path.rstrip("/")
                if url.path.rstrip("/") == root or url.path.startswith(root + "/"):
                    return True
        return False
    path = Path(source).expanduser().resolve()
    return any(not urlparse(entry).scheme and path.is_relative_to(Path(entry).expanduser().resolve()) for entry in allowed)


def _files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and not p.is_symlink() and ".git" not in p.relative_to(folder).parts}
