"""Model profiles: what is known to work best with a family of models, kept apart from xnloom's code so that it can be
improved without a new release of the program (the xnloom model profiles repository). A profile is one YAML file:

    name: qwen3                         # a-z, 0-9, . and -; one profile per name
    title: Qwen3
    version: 1.0.0                      # raised on every change
    match: ["qwen3*"]                   # the model's id without the provider; * and ? as in a shell; case does not matter
    context: 32768                      # the window it was trained for, in tokens; used for a service that does not say
    think: false                        # thinking on or off, where the server can be told; left out: the model's default
    sampling: {temperature: 0.7, top_p: 0.8, top_k: 20}    # sent with each call to a model on your own hardware
    prompt: Call tools by their exact names.               # added to the instructions when this model answers
    compact_at: 0.6                     # share of the window older tool results may fill before they are shortened
    source: https://...                 # where the values come from

The profiles xnloom comes with are in the folder `profiles` beside this file, copied from that repository when the package is
built. Installed ones (`xnloom profiles install <source>`) are kept in the data folder and come before them. Of the profiles
whose pattern fits a model, the one whose pattern says most (the most characters that are not * or ?) is used.

Sampling is sent only to models on your own hardware: services tune their own defaults and refuse some of these values.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import yaml

BUILT_IN = Path(__file__).with_name("profiles")
NAME = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}")
# What a profile may send to a model server, and the values that make sense.
SAMPLING = {"temperature": (0.0, 2.0), "top_p": (0.0, 1.0), "top_k": (0, 1000), "min_p": (0.0, 1.0), "presence_penalty": (-2.0, 2.0),
            "frequency_penalty": (-2.0, 2.0), "repeat_penalty": (0.5, 2.0), "seed": (0, 2**31 - 1)}
PROMPT_MAX = 1000
KNOWN = {"name", "title", "version", "match", "context", "think", "sampling", "prompt", "compact_at", "source", "notes", "benchmarks"}


class ProfileError(ValueError):
    """A profile or a collection of them cannot be used; the message says why."""


@dataclass(frozen=True)
class Profile:
    name: str
    match: tuple[str, ...]
    title: str = ""
    version: str = "0"
    context: int | None = None
    think: bool | None = None
    sampling: dict = field(default_factory=dict)
    prompt: str = ""
    compact_at: float | None = None
    source: str = ""            # where its values come from
    origin: str = "built-in"    # where xnloom got it: built-in, or the address it was installed from
    warnings: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return f"{self.name} {self.version}"

    def fits(self, model: str) -> int:
        """How much the best pattern says about this model, or -1 when none fits."""
        model = model.lower()
        best = -1
        for pattern in self.match:
            if fnmatch.fnmatchcase(model, pattern.lower()):
                best = max(best, sum(c not in "*?" for c in pattern))
        return best

    def row(self) -> dict:
        return {"name": self.name, "title": self.title, "version": self.version, "match": list(self.match), "context": self.context,
                "think": self.think, "sampling": dict(self.sampling), "prompt": self.prompt, "compact_at": self.compact_at,
                "source": self.source, "origin": self.origin, "warnings": list(self.warnings)}


def parse(text: str, origin: str = "built-in") -> Profile:
    """One profile from its YAML, checked. Unknown fields are kept out with a warning, so that an older xnloom can read a
    newer collection."""
    try:
        data = yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    except yaml.YAMLError as exc:
        raise ProfileError(f"not valid YAML: {exc}") from None
    if not isinstance(data, dict):
        raise ProfileError("a profile is a mapping of fields")
    name = data.get("name")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ProfileError("name must be a-z, 0-9, . and - (up to 64)")
    match = data.get("match")
    if isinstance(match, str):
        match = [match]
    if not isinstance(match, list) or not match or not all(isinstance(m, str) and m.strip() and len(m) <= 100 for m in match):
        raise ProfileError(f"{name}: match must be one or more patterns of a model's id")
    context = data.get("context")
    if context is not None and (not isinstance(context, int) or isinstance(context, bool) or not 512 <= context <= 10_000_000):
        raise ProfileError(f"{name}: context must be a number of tokens from 512")
    think = data.get("think")
    if think is not None and not isinstance(think, bool):
        raise ProfileError(f"{name}: think must be true or false")
    sampling = data.get("sampling") or {}
    if not isinstance(sampling, dict):
        raise ProfileError(f"{name}: sampling must be a mapping")
    for key, value in sampling.items():
        if key not in SAMPLING:
            raise ProfileError(f"{name}: sampling has no {key!r}; it takes {', '.join(SAMPLING)}")
        low, high = SAMPLING[key]
        integer = isinstance(low, int)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (integer and not isinstance(value, int)) or not low <= value <= high:
            raise ProfileError(f"{name}: sampling {key} must be {'a whole number' if integer else 'a number'} from {low} to {high}")
    prompt = data.get("prompt") or ""
    if not isinstance(prompt, str) or len(prompt) > PROMPT_MAX:
        raise ProfileError(f"{name}: prompt must be text of up to {PROMPT_MAX} characters")
    compact_at = data.get("compact_at")
    if compact_at is not None and (isinstance(compact_at, bool) or not isinstance(compact_at, (int, float)) or not 0.2 <= compact_at <= 0.95):
        raise ProfileError(f"{name}: compact_at must be a share of the window from 0.2 to 0.95")
    for key in ("title", "version", "source"):
        if data.get(key) is not None and not isinstance(data[key], (str, int, float)):
            raise ProfileError(f"{name}: {key} must be text")
    unknown = sorted(set(data) - KNOWN)
    return Profile(name, tuple(m.strip() for m in match), str(data.get("title") or name), str(data.get("version") or "0"), context, think,
                   dict(sampling), prompt.strip(), float(compact_at) if compact_at is not None else None, str(data.get("source") or ""),
                   origin, tuple(f"{name}: unknown field {k!r} left out" for k in unknown))


def read(folder: Path, origin: str = "built-in") -> tuple[list[Profile], list[str]]:
    """The profiles in a folder (its `profiles` folder when it has one), and why some could not be read."""
    folder = folder / "profiles" if (folder / "profiles").is_dir() else folder
    found, problems, names = [], [], set()
    for path in sorted(folder.glob("*.y*ml")) if folder.is_dir() else []:
        if path.is_symlink() or not path.is_file():     # a collection's link could point at any file of yours
            problems.append(f"{path.name}: not a plain file")
            continue
        try:
            profile = parse(path.read_text(encoding="utf-8"), origin)
        except (ProfileError, OSError, UnicodeDecodeError) as exc:
            problems.append(f"{path.name}: {exc}")
            continue
        if profile.name in names:
            problems.append(f"{path.name}: a second profile named {profile.name}")
            continue
        names.add(profile.name)
        found.append(profile)
    return found, problems


class Profiles:
    """The built-in profiles and the installed collections, in the data folder's `profiles`: one folder per source, with
    `source.json` saying where it came from."""

    def __init__(self, data: Path, built_in: Path = BUILT_IN):
        self.installed, self.built_in = data / "profiles", built_in
        self.load()

    def load(self) -> None:
        mine, problems = [], []
        for folder in self._folders():
            origin = self._source(folder).get("source", folder.name)
            found, trouble = read(folder / "files", origin)
            mine += found
            problems += [f"{origin}: {t}" for t in trouble]
        ours, trouble = read(self.built_in)
        names = {p.name for p in mine}
        self.all = sorted([*mine, *(p for p in ours if p.name not in names)], key=lambda p: p.name)     # an installed one replaces the built-in one
        self.problems = problems + trouble

    def find(self, model: str) -> Profile | None:
        """The profile for a model's id, or None. An id with a path, as a gateway gives them ("node/model"), is matched on
        its last part too."""
        names = {model, model.rsplit("/", 1)[-1]}
        best, score = None, -1
        for profile in self.all:
            fit = max(profile.fits(name) for name in names)
            if fit > score:
                best, score = profile, fit
        return best

    def sources(self) -> list[dict]:
        out = []
        for folder in self._folders():
            row = self._source(folder)
            out.append({"source": row.get("source", folder.name), "version": row.get("version"), "at": row.get("at"),
                        "profiles": len(read(folder / "files")[0])})
        return out

    def install(self, source: str) -> dict:
        """Fetch a collection from a folder or a Git repository (https, or a local path), check every profile in it, and keep
        it; one that does not pass stops the installation, so a half-broken collection is never used."""
        url = urlparse(source)
        path = Path(source).expanduser()
        if url.scheme and url.scheme != "https":
            raise ProfileError("give a folder or an https address of a Git repository")
        if url.scheme and (url.username or url.password or url.query or url.fragment):
            raise ProfileError("the address may not hold a user name, a password, a query or a fragment")
        if not url.scheme and not path.is_dir():
            raise ProfileError(f"{source} is not a folder")
        with tempfile.TemporaryDirectory() as work:
            fetched, version = Path(work) / "repo", None
            if url.scheme or (path / ".git").exists():
                done = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "clone", "--quiet", "--depth=1", "--no-tags", "--",
                                       source if url.scheme else str(path), str(fetched)],
                                      capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
                if done.returncode:
                    raise ProfileError(f"the repository could not be fetched: {done.stderr.strip()[:300]}")
                version = subprocess.run(["git", "-C", str(fetched), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or None
            else:
                shutil.copytree(path, fetched, symlinks=True, ignore=shutil.ignore_patterns(".git"))
            found, problems = read(fetched, source)
            if problems:
                raise ProfileError("; ".join(problems[:5]))
            if not found:
                raise ProfileError("no profiles were found there (YAML files in a folder named profiles)")
            pack = (fetched / "pack.yaml")
            if pack.is_file():
                try:
                    version = str((yaml.safe_load(pack.read_text()) or {}).get("version") or version)
                except yaml.YAMLError:
                    pass
            target = self.installed / hashlib.sha256(source.encode()).hexdigest()[:16]
            fresh = target.with_name(target.name + ".new")
            shutil.rmtree(fresh, ignore_errors=True)
            (fresh / "files").mkdir(parents=True)
            folder = fetched / "profiles" if (fetched / "profiles").is_dir() else fetched
            for file in folder.glob("*.y*ml"):
                shutil.copy2(file, fresh / "files" / file.name)
            (fresh / "source.json").write_text(json.dumps({"source": source, "version": version, "at": int(time.time())}))
            shutil.rmtree(target, ignore_errors=True)
            fresh.rename(target)
        self.load()
        return {"source": source, "version": version, "profiles": [p.name for p in found]}

    def update(self) -> list[dict]:
        """Fetch every installed collection again from where it came from."""
        return [self.install(row["source"]) for row in self.sources()]

    def remove(self, source: str) -> None:
        for folder in self._folders():
            if self._source(folder).get("source") == source:
                shutil.rmtree(folder)
                self.load()
                return
        raise ProfileError(f"no collection was installed from {source}")

    def _folders(self) -> list[Path]:
        """The installed collections; one being written (.new) is not one yet."""
        return sorted(p for p in self.installed.iterdir() if p.is_dir() and not p.name.endswith(".new")) if self.installed.is_dir() else []

    @staticmethod
    def _source(folder: Path) -> dict:
        try:
            return json.loads((folder / "source.json").read_text())
        except (OSError, ValueError):
            return {}
