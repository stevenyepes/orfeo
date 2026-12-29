"""Third-party plugins that bring handlers of their own (D-119), or tools of an MCP
server (D-181)."""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass

from orfeo.domain.errors import PluginError
from orfeo.domain.mcp import McpAuth, McpServer
from orfeo.domain.providers import DataKind, Privacy, Trust, is_reference

RESERVED = "orfeo"
"""The built-in handlers' prefix: no plugin may take the name."""
DEFAULT_TIMEOUT = 5.0
MAX_TIMEOUT = 30.0
"""A handler resolves while the user waits for something to happen."""

_NAME = re.compile(r"[a-z][a-z0-9_]*")
_SETTING_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")

type Setting = str | int | float | bool | list[Setting] | dict[str, Setting]
"""A value of `[plugins.config.<name>]`: plain TOML data, sent to the plugin as JSON."""
type PluginSettings = Mapping[str, Mapping[str, Setting]]
"""`[plugins.config]`: each plugin's settings, by the name its `plugin.toml` gives."""

SECRET_PREFIXES = ("secret:", "env:")
"""What names a secret elsewhere in config.toml (D-067): resolved for a plugin only under
a key its `plugin.toml` declares (D-161)."""


@dataclass(frozen=True, slots=True)
class Plugin:
    """A plugin directory with a `plugin.toml`: its name, and the command that runs its
    handlers, each in a process of its own (D-119). `enabled` is the user's word that its
    code may run: its directory is in `[plugins] enabled`. Anything less loads its
    manifests only.

    `reaches` and `sends` are its `[network]` (D-134): the farthest its handlers send
    data, and any kind they read on their own beyond the match. A declaration, not a
    sandbox: nothing confines the process to it.

    `secrets` is its `[settings] secrets` (D-161): the top-level keys of its settings
    that hold a secret, written in config.toml only as a reference and resolved for its
    process alone.

    `command` is empty for a plugin without `[handler]`, whose intents call the tools of
    its `mcp` server instead (D-181); a plugin has one or the other, or both. Its server
    is held to `reaches` as a handler is: the slot values it is sent are kind `plugin`."""

    name: str
    root: str
    command: tuple[str, ...]
    timeout_seconds: float = DEFAULT_TIMEOUT
    enabled: bool = False
    reaches: Trust = Trust.LOCAL
    sends: tuple[DataKind, ...] = ()
    secrets: tuple[str, ...] = ()
    mcp: McpServer | None = None

    def __post_init__(self) -> None:
        problems: list[str] = []
        if not _NAME.fullmatch(self.name):
            problems.append(f"name {self.name!r} must be lowercase letters, digits and '_'")
        elif self.name == RESERVED:
            problems.append(f"name {RESERVED!r} is the built-in handlers'")
        if not self.command and self.mcp is None:
            problems.append("handler.command must name a program, or [mcp] a server")
        elif any(not part or "\0" in part for part in self.command):
            problems.append("handler.command: every part must be non-empty, without NUL")
        if not 0 < self.timeout_seconds <= MAX_TIMEOUT:
            problems.append(f"handler.timeout_seconds must be over 0 and at most {MAX_TIMEOUT:g}")
        problems.extend(
            f"network.sends: {kind.value!r} is listed twice"
            for kind in sorted(set(self.sends))
            if self.sends.count(kind) > 1
        )
        problems.extend(
            f"settings.secrets: {key!r} is not a setting's key: letters, digits, '_' and '-'"
            for key in self.secrets
            if not _SETTING_KEY.fullmatch(key)
        )
        problems.extend(
            f"settings.secrets: {key!r} is listed twice"
            for key in sorted(set(self.secrets))
            if self.secrets.count(key) > 1
        )
        if self.mcp is not None:
            problems.extend(self.mcp.problems(self.reaches))
            token = self.mcp.token
            if token is not None and _SETTING_KEY.fullmatch(token) and token not in self.secrets:
                # Not echoed: a token pasted in by mistake may look like a key.
                problems.append("mcp.token: names no key [settings] secrets declares")
        if problems:
            raise PluginError(problems)

    @property
    def kinds(self) -> tuple[DataKind, ...]:
        """What its handlers send: the match's slot values always, then what it
        declares it reads on its own."""
        return (DataKind.PLUGIN, *(kind for kind in self.sends if kind is not DataKind.PLUGIN))

    def owns(self, target: str) -> bool:
        """Whether a `handler:` target is this plugin's: its module is the plugin's name
        or under it (`demo:greet`, `demo.tools:greet`)."""
        module = target.partition(":")[0]
        return module == self.name or module.startswith(f"{self.name}.")


def builtin_target(target: str) -> bool:
    """Whether a `handler:` target is built in: its module is `orfeo` or under it."""
    module = target.partition(":")[0]
    return module == RESERVED or module.startswith(f"{RESERVED}.")


def plugin_refusals(plugin: Plugin, privacy: Privacy) -> list[str]:
    """Why `plugin`'s handlers may not run (D-134): each kind it sends past its cap.
    Every kind's cap defaults to `local`, so a plugin that reaches the LAN or the cloud
    runs only once the config raises them."""
    return [
        f"plugin {plugin.name!r} reaches {plugin.reaches}, but privacy.max_trust.{kind}"
        + f" is {privacy.max_trust.get(kind, Trust.LOCAL)}"
        for kind in plugin.kinds
        if not privacy.allows(kind, plugin.reaches)
    ]


def settings_problems(settings: PluginSettings) -> list[str]:
    """What is wrong with `[plugins.config]` (D-153), every problem: a table under a name
    no plugin can take, a number JSON cannot carry, and a secret's reference anywhere
    but as a top-level key's whole value (D-161). Which keys a plugin declares is its
    `plugin.toml`'s to say, checked against it by `secret_problems`."""
    problems: list[str] = []
    for name, table in settings.items():
        where = f"plugins.config.{name}"
        if not _NAME.fullmatch(name) or name == RESERVED:
            problems.append(f"{where}: {name!r} is not a plugin's name")
        for key, value in table.items():
            if isinstance(value, str) and _names_secret(value):
                if not is_reference(value):
                    problems.append(f"{where}.{key}: {_NOT_A_REFERENCE}")
                continue
            problems.extend(_setting_problems(f"{where}.{key}", value))
    return problems


def secret_problems(plugin: Plugin, table: Mapping[str, Setting]) -> list[str]:
    """Why `plugin` may not be given `table`, its settings (D-161): a key its
    `plugin.toml` declares a secret holding anything but a reference, which would leave
    the secret written in config.toml, and a reference under a key it does not declare,
    which it never asked to be given. Neither problem says the value."""
    where = f"plugins.config.{plugin.name}"
    problems: list[str] = []
    for key, value in table.items():
        if key in plugin.secrets:
            if not (isinstance(value, str) and is_reference(value)):
                problems.append(f"{where}.{key}: holds a secret, so {_NOT_A_REFERENCE}")
        elif isinstance(value, str) and _names_secret(value):
            problems.append(
                f"{where}.{key}: a plugin is given a secret only under a key its"
                + " plugin.toml declares in [settings] secrets"
            )
    return problems


def bearer_problems(plugin: Plugin, table: Mapping[str, Setting]) -> list[str]:
    """Why `plugin`'s server has no bearer token to be sent (D-181): `[mcp] token` names
    the key of its settings that holds the reference (D-161), and `table`, its settings
    in config.toml, gives none there."""
    server = plugin.mcp
    if server is None or server.auth is not McpAuth.BEARER or server.token is None:
        return []
    if isinstance(table.get(server.token), str):
        return []
    return [
        f"plugins.config.{plugin.name}.{server.token}: auth 'bearer' needs the token's"
        + " reference here, 'env:VAR' or 'secret:attribute=value'"
    ]


_NOT_A_REFERENCE = (
    "must be a reference, 'env:VAR' or 'secret:attribute=value', never the secret itself"
)


def _names_secret(value: str) -> bool:
    return value.strip().casefold().startswith(SECRET_PREFIXES)


def _setting_problems(where: str, value: Setting) -> list[str]:
    match value:
        case bool() | int():
            return []
        case float():
            return [] if math.isfinite(value) else [f"{where}: must be a finite number"]
        case str():
            if _names_secret(value):
                return [f"{where}: a plugin is given a secret only as a top-level key's value"]
            return []
        case list():
            return [
                p for n, item in enumerate(value) for p in _setting_problems(f"{where}.{n}", item)
            ]
        case dict():
            return [p for k, item in value.items() for p in _setting_problems(f"{where}.{k}", item)]
