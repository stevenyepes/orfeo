"""Handlers that a plugin runs in a process of its own (D-119)."""

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from orfeo.application.ports import Failure, Fill, IntentHandler, Press, Reply, Steps
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Handler
from orfeo.domain.mcp import McpBinding
from orfeo.domain.plugins import (
    Plugin,
    PluginSettings,
    Setting,
    bearer_problems,
    plugin_refusals,
    secret_problems,
)
from orfeo.domain.providers import Privacy, Trust

PROTOCOL = 1
"""The version of the JSON a plugin's handler reads on stdin; it changes only when a
field changes meaning or goes away."""

type Spawn = Callable[[Plugin, str, Mapping[str, Setting]], IntentHandler]
"""The handler that runs `target` in the plugin's own process, given its settings."""
type Resolve = Callable[[str, str], str | Failure]
"""The secret a reference names (`env:VAR`, `secret:attribute=value`), or why not,
said of the setting given second."""


def _unresolved(reference: str, what: str) -> Failure:
    del reference
    return Failure(f"{what}: no way to resolve a secret")


def request(match: Match, target: str, settings: Mapping[str, Setting]) -> bytes:
    """What a plugin's handler reads on stdin: the match, which of its handlers is
    asked, and its own `[plugins.config.<name>]` (D-153). Only what the user said, what
    the manifest declared and what the user wrote for this plugin; nothing else of
    Orfeo's state, config or history."""
    return json.dumps(
        {
            "protocol": PROTOCOL,
            "handler": target,
            "intent": match.intent.id,
            "lang": match.language,
            "layer": match.layer.value,
            "slots": dict(match.slots),
            "settings": dict(settings),
        },
        ensure_ascii=False,
    ).encode()


@dataclass(frozen=True, slots=True)
class NotEnabled:
    """The handler of a plugin whose code may not run: its intents load, and fail."""

    plugin: Plugin
    target: str

    def resolve(self, match: Match) -> tuple[str, ...] | Steps | Reply | Failure:
        del match
        return Failure(
            f"handler not enabled: plugin {self.plugin.name!r} is not in [plugins] enabled"
        )


@dataclass(frozen=True, slots=True)
class NoHandler:
    """A handler of a plugin with no `[handler]` command, only an `[mcp]` server
    (D-181): its intents load, and fail saying why."""

    plugin: Plugin
    target: str

    def resolve(self, match: Match) -> tuple[str, ...] | Steps | Reply | Failure:
        del match
        return Failure(f"handler not run: plugin {self.plugin.name!r} has no [handler] command")


@dataclass(frozen=True, slots=True)
class NotAllowed:
    """The handler of an enabled plugin that sends data farther than the privacy
    policy allows (D-134): its intents load, and fail saying why. Never run."""

    plugin: Plugin
    target: str
    reason: str

    def resolve(self, match: Match) -> tuple[str, ...] | Steps | Reply | Failure:
        del match
        return Failure(f"handler not allowed: {self.reason}")


class PluginSecrets:
    """An enabled plugin's settings with the references under the keys it declares
    resolved (D-161): the first time one of its handlers is asked, not at every
    `orfeo help`, and held in memory only, for this assembly; a reload builds a new one.
    A reference that does not resolve (an unset variable, a locked keyring) is tried
    again at the next ask, so unlocking the keyring is enough; until then the plugin's
    handlers fail without running. Why is for `resolve` to log: it names the
    reference, never a secret."""

    def __init__(
        self,
        plugin: Plugin,
        settings: Mapping[str, Setting],
        resolve: Resolve,
    ) -> None:
        self._plugin: Plugin = plugin
        self._settings: Mapping[str, Setting] = settings
        self._resolve: Resolve = resolve
        self._resolved: Mapping[str, Setting] | None = None

    def settings(self) -> Mapping[str, Setting] | Failure:
        if self._resolved is not None:
            return self._resolved
        resolved = dict(self._settings)
        unavailable = False
        for key in self._plugin.secrets:
            reference = resolved.get(key)
            if not isinstance(reference, str):
                continue
            match self._resolve(reference, f"plugins.config.{self._plugin.name}.{key}"):
                case Failure():
                    unavailable = True
                case secret:
                    resolved[key] = secret
        if unavailable:
            return Failure(f"plugin {self._plugin.name}: secret unavailable")
        self._resolved = resolved
        return resolved


@dataclass(frozen=True, slots=True)
class Keyed:
    """The handler of an enabled plugin given a secret (D-161): its process, with the
    secret resolved, or a failure without running it when the secret is unavailable."""

    plugin: Plugin
    target: str
    secrets: PluginSecrets
    spawn: Spawn

    def resolve(self, match: Match) -> tuple[str, ...] | Steps | Reply | Press | Fill | Failure:
        settings = self.secrets.settings()
        if isinstance(settings, Failure):
            return settings
        return self.spawn(self.plugin, self.target, settings).resolve(match)


@dataclass(frozen=True, slots=True)
class Skipped:
    """A plugin handler that will not run, and why, for `orfeo catalog check` to name.
    For an intent that calls an MCP tool (D-181), `intent` is its id and `target` says
    the tool, `mcp <plugin>:<tool>`."""

    target: str
    plugin: Plugin
    reason: str
    intent: str | None = None

    @property
    def shown(self) -> str:
        return self.target if self.intent is None else f"{self.intent} ({self.target})"


@dataclass(frozen=True, slots=True)
class PluginHandlers:
    handlers: dict[str, IntentHandler]
    skipped: list[Skipped]
    reaches: dict[str, Trust]
    """How far each handler that runs sends data, when farther than this machine: the
    trust an answer it replies carries (D-134)."""


def idling(catalog: Catalog, skipped: Iterable[Skipped]) -> Catalog:
    """`catalog` with each intent whose handler or MCP tool was skipped idle (D-151): it
    loads and its templates match, but no model is offered it, nor the cheat sheet. Each
    keeps the reason it was skipped, for the planner to say why it cannot (D-190)."""
    skipped = list(skipped)
    targets = {skip.target: skip.reason for skip in skipped if skip.intent is None}
    idle = dict(catalog.why_idle)
    idle.update({skip.intent: skip.reason for skip in skipped if skip.intent is not None})
    idle.update(
        (intent.id, targets[intent.action.target])
        for intent in catalog
        if isinstance(intent.action, Handler) and intent.action.target in targets
    )
    return Catalog(catalog, idle=idle)


def _refusals(plugin: Plugin, privacy: Privacy, table: Mapping[str, Setting]) -> list[str]:
    """Why an enabled plugin may not run: past the privacy policy (D-134), or given a
    secret it should not be (D-161)."""
    return [*plugin_refusals(plugin, privacy), *secret_problems(plugin, table)]


def _not_enabled(plugin: Plugin) -> str:
    return f"{plugin.root} is not in [plugins] enabled"


UNCHECKED = "not checked against its server yet"


@dataclass(frozen=True, slots=True)
class McpIntents:
    """The intents that call an MCP tool, split (D-181): `callable`, by id, those whose
    plugin is enabled, allowed and has a server; `skipped`, the rest, each with why.
    `unchecked` holds the callable ones too, idle until their tools are checked against
    the server and its pins: unchecked, a tool may have changed since it was pinned."""

    callable: dict[str, Plugin]
    skipped: list[Skipped]
    unchecked: list[Skipped]


def mcp_intents(
    catalog: Catalog,
    served: Mapping[str, Plugin],
    privacy: Privacy,
    settings: PluginSettings | None = None,
) -> McpIntents:
    """Each intent of `served`, by id, with its plugin: callable when the plugin is
    enabled, has an `[mcp]` server and the policy allows where it sends data, as a
    handler would be (D-119, D-134, D-161), and config.toml gives the reference of a
    bearer token it needs; else skipped, saying why, so it is idle."""
    settings = {} if settings is None else settings
    found = McpIntents({}, [], [])
    for intent_id, plugin in sorted(served.items()):
        action = catalog.get(intent_id).action
        if not isinstance(action, McpBinding):
            continue
        target = f"mcp {plugin.name}:{action.tool}"
        table = settings.get(plugin.name, {})
        refusals = [*_refusals(plugin, privacy, table), *bearer_problems(plugin, table)]
        if not plugin.enabled:
            reason = _not_enabled(plugin)
        elif plugin.mcp is None:
            reason = f"plugin {plugin.name!r} has no [mcp] server"
        elif refusals:
            reason = "; ".join(refusals)
        else:
            found.callable[intent_id] = plugin
            found.unchecked.append(Skipped(target, plugin, UNCHECKED, intent_id))
            continue
        found.skipped.append(Skipped(target, plugin, reason, intent_id))
    return found


def plugin_handlers(
    served: Mapping[str, Plugin],
    spawn: Spawn,
    privacy: Privacy,
    settings: PluginSettings | None = None,
    resolve: Resolve = _unresolved,
) -> PluginHandlers:
    """A handler for each target a plugin serves: its process when the plugin is
    enabled and the policy allows where it sends data, given the settings under its
    name and no other's (D-153), with its secrets resolved through `resolve` (D-161),
    else one that says why not; and the targets skipped. A plugin whose settings hold a
    secret where it should not is refused as one past the policy is."""
    settings = {} if settings is None else settings
    found = PluginHandlers({}, [], {})
    keyed: dict[str, PluginSecrets] = {}
    for target, plugin in sorted(served.items()):
        table = settings.get(plugin.name, {})
        refusals = _refusals(plugin, privacy, table)
        if not plugin.enabled:
            found.handlers[target] = NotEnabled(plugin, target)
            found.skipped.append(Skipped(target, plugin, _not_enabled(plugin)))
        elif not plugin.command:
            found.handlers[target] = NoHandler(plugin, target)
            found.skipped.append(
                Skipped(target, plugin, f"plugin {plugin.name!r} has no [handler]")
            )
        elif refusals:
            reason = "; ".join(refusals)
            found.handlers[target] = NotAllowed(plugin, target, reason)
            found.skipped.append(Skipped(target, plugin, reason))
        elif any(key in table for key in plugin.secrets):
            if plugin.name not in keyed:
                keyed[plugin.name] = PluginSecrets(plugin, table, resolve)
            found.handlers[target] = Keyed(plugin, target, keyed[plugin.name], spawn)
        else:
            found.handlers[target] = spawn(plugin, target, table)
        if plugin.enabled and plugin.command and not refusals and plugin.reaches is not Trust.LOCAL:
            found.reaches[target] = plugin.reaches
    return found
