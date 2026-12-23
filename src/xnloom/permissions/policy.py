"""What a tool may do on this computer. The model never decides; a call is allowed, asked about or refused here.

A workspace is a folder the user opened. File tools cannot leave it, whatever the model asks for. Commands are asked
about unless the user allowed them, and run in a sandbox when the system has one (sandbox.py).
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

ALLOW, ASK, DENY = "allow", "ask", "deny"
# How much a workspace lets the assistant do by itself.
MODES = {
    "read": "Only read. Changes and commands are refused.",
    "ask": "Read freely, ask before every change and command.",
    "edit": "Read and edit files freely, ask before commands.",
    "auto": "Read, edit and run commands in the sandbox without asking.",
}
READ, EDIT, RUN, NETWORK, MEMORY, EXTERNAL, OPEN = "read", "edit", "run", "network", "memory", "external", "open"

# Files that often hold credentials. Reading one is always asked about, also in the modes that read freely.
SENSITIVE = re.compile(r"(^|/)(\.env(\.(?!example$|template$)[^/]*)?|\.netrc|\.npmrc|\.pypirc|\.git-credentials|id_(rsa|ed25519|ecdsa|dsa)"
                       r"|[^/]*\.(pem|key|p12|pfx|kdbx)|secrets?\.(json|ya?ml|toml)|credentials(\.json)?)$|(^|/)\.(ssh|gnupg|aws|kube)/", re.I)
# Never run, whatever the mode: they destroy more than a workspace or change who controls the machine.
FORBIDDEN = re.compile(r"\brm\s+(-\w+\s+)*(/|~|\$HOME)/?(\s|$|\*)|\bmkfs|\bdd\b.*\bof=/dev/|>\s*/dev/(sd|nvme|vd)|:\(\)\s*\{|\b(shutdown|reboot|poweroff)\b", re.I)
# One command only: anything that chains, substitutes or redirects is not covered by an "always allow" rule.
_COMPOUND = re.compile(r"[;&|`<>\n]|\$\(")


@dataclass
class Decision:
    verdict: str
    reason: str = ""
    rule: str | None = None   # what "always allow" would store


@dataclass
class Policy:
    mode: str = "ask"
    rules: list[str] = field(default_factory=list)    # "run:npm test", "network:example.org"
    network: bool = False                             # commands may use the network
    sandboxed: bool = True                            # commands really run in a sandbox on this system

    def decide(self, kind: str, detail: str = "") -> Decision:
        if kind == MEMORY:
            return Decision(ALLOW)
        if kind == OPEN:    # always the user's choice, every time: it decides what everything else can reach
            return Decision(ASK, f"opens the folder {detail}. The assistant can then read what is in it")
        if kind == READ:
            return Decision(ASK, "this file can hold credentials") if SENSITIVE.search(detail) else Decision(ALLOW)
        if self.mode == "read":
            return Decision(DENY, "this workspace is open for reading only")
        if kind == EDIT:
            if SENSITIVE.search(detail):
                return Decision(ASK, "this file can hold credentials")
            return Decision(ALLOW) if self.mode in ("edit", "auto") else Decision(ASK, "changes a file")
        if kind in (NETWORK, EXTERNAL):    # a web address, or a tool from an MCP server: what it does is not known here
            rule = f"{kind}:{detail}"
            why = f"contacts {detail}" if kind == NETWORK else f"uses {detail}"
            return Decision(ALLOW) if rule in self.rules else Decision(ASK, why, rule)
        if FORBIDDEN.search(detail):
            return Decision(DENY, "this command can destroy the system or your files")
        rule = None if _COMPOUND.search(detail) else f"run:{_prefix(detail)}"
        if rule and any(_covers(allowed, detail) for allowed in self.rules):
            return Decision(ALLOW)
        if self.mode == "auto" and self.sandboxed:
            return Decision(ALLOW)
        return Decision(ASK, "runs a command on this computer", rule)


# Programs whose first word after the name says what they do, so "always allow git status" means that subcommand only.
_SUBCOMMANDS = {"git", "npm", "pnpm", "yarn", "cargo", "go", "make", "uv", "pip", "dotnet", "mvn", "gradle", "docker", "podman"}


def _prefix(command: str) -> str:
    """What "always allow" covers: one subcommand with any arguments ("git status *"), otherwise this exact command.

    `find . -name x` must not also allow `find . -delete`, and no rule may cover whatever an interpreter is given."""
    words = _words(command)
    count = 3 if len(words) > 2 and words[1] == "run" else 2
    if len(words) >= count and words[0] in _SUBCOMMANDS and not any(w.startswith("-") for w in words[1:count]):
        return shlex.join(words[:count]) + " *"
    return command.strip()


def _words(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return []


def _covers(rule: str, command: str) -> bool:
    if not rule.startswith("run:") or _COMPOUND.search(command):
        return False
    open_end = rule.endswith(" *")
    wanted, words = _words(rule[4:].removesuffix(" *")), _words(command)
    return bool(wanted) and (words[:len(wanted)] if open_end else words) == wanted


def too_wide(folder: Path) -> str | None:
    """Why this folder is never opened, or None. Everything in an open folder can be read."""
    # Both names of the home folder: it can itself be a link, and callers give resolved paths.
    if any(folder == home or folder in home.parents for home in (Path.home(), Path.home().resolve())):
        return "open a project folder, not the whole disk or home folder: the assistant can use everything in it"
    if SENSITIVE.search(f"{folder}/"):
        return "this folder holds keys or credentials"
    from xnloom import config      # here: the settings import much that imports this
    # The usual places are below ~/.config and ~/.local, which are checked next; XNLOOM_HOME can put them anywhere.
    worktrees = config.data_dir() / "worktrees"       # a session's own copy of a project (runtime.worktree) is a project
    if any(_within(folder, place) for place in (config.config_dir(), config.data_dir())) and not (
            folder != worktrees and _within(folder, worktrees)):
        return "this folder holds xnloom's own settings or data: what can change them can change what xnloom may do"
    # What runs by itself, or in place of a program, when this person logs in or types a command.
    started = [home / name for home in (Path.home(), Path.home().resolve()) for name in (".config", ".local", "bin")]
    if any(_within(folder, place) for place in started):
        return "programs in this folder start by themselves or in place of others: open a project folder"
    return None


def _within(path: Path, place: Path) -> bool:
    """Whether `path` is `place` or below it, by either name of each."""
    paths, places = {path, path.resolve()}, {place, place.resolve()}
    return any(p == q or q in p.parents for p in paths for q in places)


def find_folder(name: str) -> Path:
    """The folder the user means: a path, or a bare name that is found in exactly one of the usual places."""
    home, given = Path.home(), Path(name.strip()).expanduser()
    if given.is_absolute():
        found = [given] if given.is_dir() else []
    elif given.name and ".." not in given.parts:
        places = [home, Path("/"), *(p for top in (home, Path("/")) for p in top.glob("[!.]*") if p.is_dir())]
        found = [p / given for p in places if _is_folder(p / given)]
    else:
        found = []
    found = sorted({p.resolve() for p in found})
    if not found:
        raise ValueError(f"there is no folder {name!r} here. Ask the user for the whole path")
    if len(found) > 1:
        raise ValueError(f"more than one folder fits: {', '.join(map(str, found[:8]))}. Ask the user which one")
    if why := too_wide(found[0]):
        raise ValueError(why)
    return found[0]


# A path, or a name nobody writes by chance: "ai_notes", "~/work", "site/docs". A plain word ("data", "home") is only a word.
_NAMED = re.compile(r"(?<![\w/:.])(?:~?/)?[\w.-]*[\w](?:[/_-][\w.-]+)*/?")


def named_folders(text: str) -> list[Path]:
    """The folders of this computer that a message names."""
    found = []
    for word in dict.fromkeys(_NAMED.findall(text)):
        if not re.search(r"[/_-]", word):
            continue
        try:
            folder = find_folder(word.rstrip("./"))
        except ValueError:
            continue
        if folder not in found:
            found.append(folder)
    return found[:3]


def _is_folder(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def inside(root: Path, name: str) -> Path:
    """The path of `name` in the workspace, with links resolved. Raises PermissionError for anything outside."""
    root = root.resolve()
    path = (root / (name or ".")).resolve()
    if path != root and root not in path.parents:
        raise PermissionError(f"{name} is outside the workspace")
    if ".git" in path.relative_to(root).parts:
        raise PermissionError("the .git folder is changed with the git tools only")
    return path
