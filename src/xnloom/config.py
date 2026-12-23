"""Configuration, data folders and secrets.

  config   $XDG_CONFIG_HOME/xnloom/config.yaml   readable and editable by hand; never holds a secret
  data     $XDG_DATA_HOME/xnloom/                the database, skills and logs
  secrets  the system keyring; without one, secrets.json in the config folder, readable by the user only

XNLOOM_HOME puts all of it in one folder (tests, portable installs).
"""
from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from xnloom.providers.factory import KINDS, build, is_local

NAME = re.compile(r"^[a-z0-9](?:[a-z0-9._-]{0,62}[a-z0-9])?$")


class ConfigError(ValueError):
    """The configuration cannot be used; the message says what to change."""


def _home(variable: str, default: str) -> Path:
    if base := os.environ.get("XNLOOM_HOME"):
        return Path(base).expanduser()
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home())) / "xnloom"
    return Path(os.environ.get(variable) or Path.home() / default) / "xnloom"


def config_dir() -> Path:
    return _home("XDG_CONFIG_HOME", ".config")


def data_dir() -> Path:
    return _home("XDG_DATA_HOME", ".local/share")


def write_private(path: Path, text: str) -> None:
    """Write a file only the user can read; the old file stays until the new one is complete."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(temporary, path)


@dataclass
class ProviderConfig:
    name: str
    kind: str
    base_url: str | None = None
    local: bool | None = None       # None: decided from the address
    context: int = 0                # the context window to ask for (Ollama) and to plan with
    enabled: bool = True

    @property
    def is_local(self) -> bool:
        return is_local(self.kind, self.base_url) if self.local is None else self.local

    def account(self) -> dict | None:
        """What a sign-in stored. Kept apart from API keys, so that no other kind of provider can ever send it."""
        try:
            return json.loads(get_secret(f"account:{self.name}") or "null")
        except ValueError:
            return None

    def set_account(self, saved: dict) -> None:
        set_secret(f"account:{self.name}", json.dumps(saved))

    def connect(self):
        if self.kind == "chatgpt":
            from xnloom.providers.chatgpt import ChatGPTProvider
            return ChatGPTProvider(self.account, self.set_account)
        return build(self.kind, base_url=self.base_url, api_key=get_secret(f"provider:{self.name}"), context=self.context)


@dataclass
class AgentConfig:
    """An assistant the user made: its name, personality and limits."""
    name: str = "assistant"
    title: str = "Assistant"
    instructions: str = ""
    model: str = "auto"             # "auto", or "<provider>/<model>"
    tools: list[str] | None = None  # None: every tool
    local_only: bool = False        # never send this assistant's conversations to a remote provider


@dataclass
class McpConfig:
    name: str
    command: list[str] = field(default_factory=list)   # a local server started by xnloom
    url: str | None = None                             # or a remote one (streamable HTTP)
    enabled: bool = True


@dataclass
class Profile:
    """A connection: the harness on this machine, or one on another."""
    name: str
    url: str = "local"              # "local", or the address of a remote harness
    channel: str = "stable"         # which harness of a remote that has several: "stable", or for example "development"
    user: str | None = None         # set by signing in; the stored secret is then that user's refresh token


@dataclass
class Config:
    providers: list[ProviderConfig] = field(default_factory=list)
    agents: list[AgentConfig] = field(default_factory=lambda: [AgentConfig()])
    mcp: list[McpConfig] = field(default_factory=list)
    profiles: list[Profile] = field(default_factory=lambda: [Profile("Local Harness")])
    profile: str = "Local Harness"
    # Other devices of yours (a phone) through a TLS proxy on a private network or VPN: host, port, public_url (the https
    # address they open) and trusted_proxies (addresses whose X-Forwarded-For is believed). Empty: only this computer.
    network: dict = field(default_factory=dict)
    default_model: str = "auto"
    local_only: bool = False        # applies to every assistant
    prefer_local: bool = True       # automatic choice: a local model before a remote one
    routes: dict[str, str] = field(default_factory=dict)   # request class (code, reasoning, summary, chat, vision) -> "<provider>/<model>"
    embedding_model: str | None = None                     # "<provider>/<model>" for search by meaning in memory and routing
    image_model: str | None = None  # "<provider>/<model>" that makes and changes pictures (OpenAI images API); None: no pictures
    image_seconds: int = 900        # the most one picture may take, waiting in the server's queue included
    search: str | None = None       # the web search service: searxng, brave, tavily, exa or ollama; None: the tool is not offered
    search_url: str | None = None   # the address of your SearXNG server
    skill_sources: list[str] = field(default_factory=list)   # when set, skills are installed only from these addresses or folders
    prices: dict[str, list[float]] = field(default_factory=dict)   # "<provider>/<model>" -> dollars per million tokens [in, out]
    max_cost: float | None = None   # the automatic choice leaves out remote models that cost more per million tokens
    # How much runs at once: running (tasks in all, default 4), local_model (tasks per model on your own hardware, default 1),
    # models ("<provider>/<model>" -> tasks), per_minute (provider -> requests a minute). A task over a limit waits in the queue.
    limits: dict = field(default_factory=dict)
    check_tests: bool = True        # when a run changed files, the project's tests run before its answer (in the sandbox, as the folder allows)
    check_seconds: int = 300        # the most those tests may take
    # Loomi in the terminal interface: the keys of the app's Settings > Appearance > Loomi (src/xnloom/loomi.json, "settings"),
    # and charset (auto, unicode, ascii). Empty: the standard. The app keeps its own on each computer.
    loomi: dict = field(default_factory=dict)

    def provider(self, name: str) -> ProviderConfig:
        for row in self.providers:
            if row.name == name:
                return row
        raise ConfigError(f"no provider named {name!r}")

    def agent(self, name: str | None) -> AgentConfig:
        for row in self.agents:
            if name in (None, row.name):
                return row
        raise ConfigError(f"no assistant named {name!r}")


_LISTS = {"providers": ProviderConfig, "agents": AgentConfig, "mcp": McpConfig, "profiles": Profile}


def _row(cls, raw, where: str):
    if not isinstance(raw, dict) or not raw.get("name"):
        raise ConfigError(f"{where}: every entry needs a name")
    known = {f.name for f in fields(cls)}
    if unknown := set(raw) - known:
        raise ConfigError(f"{where} {raw['name']!r}: unknown setting {', '.join(sorted(unknown))}; known: {', '.join(sorted(known))}")
    if cls is not Profile and not NAME.match(str(raw["name"])):
        raise ConfigError(f"{where}: the name {raw['name']!r} may hold lower-case letters, digits, '.', '_' and '-'")
    if cls is Profile and not NAME.match(str(raw.get("channel", "stable"))):
        raise ConfigError(f"connection {raw['name']!r}: the channel {raw.get('channel')!r} may hold lower-case letters, digits, '.', '_' and '-'")
    if cls is ProviderConfig and raw.get("kind") not in KINDS:
        raise ConfigError(f"provider {raw['name']!r}: unknown kind {raw.get('kind')!r}; known: {', '.join(KINDS)}")
    if cls is ProviderConfig and KINDS[raw["kind"]].sign_in and (raw.get("base_url") or raw.get("local")):
        raise ConfigError(f"provider {raw['name']!r}: your account is only ever used with {KINDS[raw['kind']].base_url}")
    return cls(**raw)


def load(path: Path | None = None) -> Config:
    path = path or config_dir() / "config.yaml"
    if not path.exists():
        return Config()
    import yaml     # here, not at the top: a command that never reads the settings starts without it
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must hold settings")
    if unknown := set(raw) - {f.name for f in fields(Config)}:
        raise ConfigError(f"{path}: unknown setting {', '.join(sorted(unknown))}")
    if why := network_problem(raw.get("network")):
        raise ConfigError(f"{path}: network: {why}")
    if raw.get("search_url") and "search" not in raw:     # settings from before there was a choice
        raw["search"] = "searxng"
    from xnloom.tools.search import SERVICES
    if raw.get("search") and raw["search"] not in SERVICES:
        raise ConfigError(f"{path}: unknown search service {raw['search']!r}; known: {', '.join(SERVICES)}")
    for key, cls in _LISTS.items():
        if key in raw:
            raw[key] = [_row(cls, item, key) for item in raw[key] or []]
    seconds = raw.get("check_seconds", 300)
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 10 <= seconds <= 3600:
        raise ConfigError(f"{path}: check_seconds is the time the tests may take before an answer, 10 to 3600 seconds")
    if why := image_problem(raw.get("image_model"), raw.get("image_seconds", 900)):
        raise ConfigError(f"{path}: {why}")
    if why := limits_problem(raw.get("limits")):
        raise ConfigError(f"{path}: limits: {why}")
    if why := loomi_problem(raw.get("loomi")):
        raise ConfigError(f"{path}: loomi: {why}")
    config = Config(**raw)
    config.agents = config.agents or [AgentConfig()]
    config.profiles = config.profiles or [Profile("Local Harness")]
    return config


# tailscale: the easy way, through your tailnet (server/tailscale.py); xnloom device tailscale on writes the other two.
NETWORK = {"host": str, "port": int, "public_url": str, "trusted_proxies": list, "tailscale": bool, "tailscale_url": str, "tailscale_port": int}
LOOPBACK = ("127.0.0.1", "::1", "localhost")


def network_problem(network) -> str | None:
    """Why these network settings cannot be used, or None. docs/installation.md, "Your phone and other devices"."""
    import ipaddress
    from urllib.parse import urlsplit
    if network is None:
        return None
    if not isinstance(network, dict):
        return "give host, port, public_url and trusted_proxies"
    if unknown := set(network) - set(NETWORK):
        return f"unknown {', '.join(sorted(unknown))}; known: {', '.join(NETWORK)}"
    for key, kind in NETWORK.items():
        value = network.get(key)
        if value is not None and (not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool)):
            return f"{key} has the wrong type"
    if network.get("port") is not None and not 0 <= network["port"] <= 65535:
        return "port is a number from 1 to 65535 (0: any free one)"
    if (port := network.get("tailscale_port")) is not None and (not 1 <= port <= 65535 or port == network.get("port")):
        return "tailscale_port is a port of this computer for xnloom's listener for Tailscale, not the port of the server"
    if network.get("tailscale"):
        address = urlsplit(network.get("tailscale_url") or "")
        if address.scheme != "https" or not address.hostname or address.path not in ("", "/") or address.query or address.fragment:
            return "tailscale_url is the https address in your tailnet; set it up with: xnloom device tailscale on"
        if not network.get("tailscale_port"):
            return "tailscale_port is missing; set it up with: xnloom device tailscale on"
    if url := network.get("public_url"):
        address = urlsplit(url)
        if address.scheme not in ("https", "http") or not address.hostname or address.query or address.fragment:
            return "public_url is the address your devices open, for example https://harness.example.org/xnloom/"
        if address.scheme == "http" and address.hostname not in LOOPBACK:
            return "public_url must use https: put a TLS proxy in front of xnloom"
    for proxy in network.get("trusted_proxies") or []:
        try:
            ipaddress.ip_network(proxy, strict=False)
        except (TypeError, ValueError):
            return f"trusted_proxies lists addresses or networks of your proxies; {proxy!r} is neither"
    return None


def image_problem(model, seconds=900) -> str | None:
    """Why the image settings cannot be used, or None. Whether the provider exists is checked when a picture is made."""
    if model is not None and (not isinstance(model, str) or "/" not in model.strip("/")):
        return "image_model is <provider>/<model>, for example images/gpt-image-1"
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 30 <= seconds <= 3600:
        return "image_seconds is the most one picture may take, 30 to 3600 seconds"
    return None


LIMITS = {"running": int, "local_model": int, "models": dict, "per_minute": dict}


def limits_problem(limits) -> str | None:
    """Why these limits cannot be used, or None."""
    if limits is None:
        return None
    if not isinstance(limits, dict):
        return "give running, local_model, models and per_minute"
    if unknown := set(limits) - set(LIMITS):
        return f"unknown {', '.join(sorted(unknown))}; known: {', '.join(LIMITS)}"
    for key, kind in LIMITS.items():
        value = limits.get(key)
        if value is None:
            continue
        numbers = list(value.values()) if kind is dict and isinstance(value, dict) else [value] if kind is int else None
        if numbers is None or not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in numbers):
            return f"{key} must be {'names with ' if kind is dict else ''}a whole number, 0 or more (0: no limit)"
    return None


def loomi_problem(loomi) -> str | None:
    """Why these Loomi settings cannot be used, or None."""
    if loomi is None:
        return None
    if not isinstance(loomi, dict):
        return "give the settings by name, for example mode: minimal"
    spec = json.loads(Path(__file__).with_name("loomi.json").read_text(encoding="utf-8"))
    choices = {**spec["choices"], "charset": ["auto", "unicode", "ascii"]}
    known = [*spec["settings"], "charset"]
    if unknown := set(loomi) - set(known):
        return f"unknown {', '.join(sorted(unknown))}; known: {', '.join(known)}"
    for key, value in loomi.items():
        if key in choices and value not in choices[key]:
            return f"{key} is one of {', '.join(choices[key])}"
        if key not in choices and not isinstance(value, bool):
            return f"{key} is true or false"
    return None


def save(config: Config) -> None:
    import yaml
    write_private(config_dir() / "config.yaml", yaml.safe_dump(asdict(config), sort_keys=False, allow_unicode=True))


def host_id() -> str:
    """A random name for this installation, for services that tell one computer of an account from another."""
    path = config_dir() / "host-id"
    if not path.exists():
        write_private(path, f"urn:uuid:{uuid.uuid4()}\n")
    return path.read_text(encoding="utf-8").strip()


# -- secrets

def _keyring():
    if os.environ.get("XNLOOM_HOME"):
        return None     # a portable install keeps everything in its own folder
    try:
        import keyring
        from keyring.backends import fail
    except ImportError:
        return None
    return None if isinstance(keyring.get_keyring(), fail.Keyring) else keyring


def _secret_file() -> dict:
    path = config_dir() / "secrets.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def get_secret(name: str) -> str | None:
    """A stored secret, or XNLOOM_<NAME>_KEY from the environment for a provider."""
    if name.startswith("provider:"):
        variable = "XNLOOM_" + re.sub(r"\W", "_", name[9:]).upper() + "_KEY"
        if value := os.environ.get(variable):
            return value
    ring = _keyring()
    if ring is not None:
        try:
            if value := ring.get_password("xnloom", name):
                return value
        except Exception:  # noqa: BLE001 - a locked keyring: the file may still have it
            pass
    return _secret_file().get(name)


def set_secret(name: str, value: str | None) -> None:
    """Store a secret; None or an empty value deletes it."""
    ring = _keyring()
    if ring is not None:
        try:
            if value:
                ring.set_password("xnloom", name, value)
            elif ring.get_password("xnloom", name):
                ring.delete_password("xnloom", name)
            stored = True
        except Exception:  # noqa: BLE001 - a locked or broken keyring: use the file
            stored = False
    else:
        stored = False
    rows = _secret_file()
    rows.pop(name, None)
    if value and not stored:
        rows[name] = value
    if rows or (config_dir() / "secrets.json").exists():
        write_private(config_dir() / "secrets.json", json.dumps(rows, indent=1))
