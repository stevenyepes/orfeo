"""The plugins page's logic, without a widget (D-213): the `plugins` answer read, a
plugin enabled or disabled as an edit of `[plugins] enabled`, and its settings as the
fields of a form."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.answers import Answer, flag, items, table, text, texts
from orfeo.entrypoints.app.settings_model import Draft, Snapshot

ENABLED = "plugins.enabled"


@dataclass(frozen=True, slots=True)
class IntentInfo:
    id: str
    risk: str
    phrases: dict[str, str]
    idle: str | None


@dataclass(frozen=True, slots=True)
class PluginInfo:
    name: str
    root: str
    enabled: bool
    entry: str | None
    declared: bool
    handler: bool
    reaches: str | None
    sends: tuple[str, ...]
    refused: tuple[str, ...]
    secrets: tuple[str, ...]
    mcp_url: str | None
    mcp_auth: str | None
    sign_in: str | None
    intents: tuple[IntentInfo, ...]
    problems: tuple[str, ...]

    def phrases(self, lang: str) -> list[str]:
        """Its intents' first phrases in `lang`, one per intent that has one."""
        return [said for intent in self.intents if (said := intent.phrases.get(lang))]


def plugins_of(answer: Answer) -> list[PluginInfo] | Failure:
    if answer.get("ok") is not True:
        return Failure(text(answer.get("error")) or "no plugins")
    return [_plugin(table(raw)) for raw in items(answer.get("plugins"))]


def _plugin(raw: dict[str, object]) -> PluginInfo:
    mcp = table(raw.get("mcp"))
    intents = tuple(
        IntentInfo(
            text(intent.get("id")) or "",
            text(intent.get("risk")) or "",
            {k: v for k, v in table(intent.get("phrases")).items() if isinstance(v, str)},
            text(intent.get("idle")),
        )
        for intent in map(table, items(raw.get("intents")))
    )
    return PluginInfo(
        name=text(raw.get("name")) or "",
        root=text(raw.get("root")) or "",
        enabled=flag(raw.get("enabled")),
        entry=text(raw.get("entry")),
        declared=flag(raw.get("declared")),
        handler=flag(raw.get("handler")),
        reaches=text(raw.get("reaches")),
        sends=tuple(texts(raw.get("sends"))),
        refused=tuple(texts(raw.get("refused"))),
        secrets=tuple(texts(raw.get("secrets"))),
        mcp_url=text(mcp.get("url")),
        mcp_auth=text(mcp.get("auth")),
        sign_in=text(mcp.get("sign_in")),
        intents=intents,
        problems=tuple(texts(raw.get("problems"))),
    )


def status_key(plugin: PluginInfo, *, on: bool) -> str:
    """What the plugin's line in the list says, as a key of the app's strings: what
    keeps it from running first."""
    if plugin.problems:
        return "plugins.problems"
    if on and plugin.refused:
        return "plugins.refused"
    if not plugin.declared:
        return "plugins.manifests_only"
    return "plugins.on" if on else "plugins.off"


def enabled_entries(snapshot: Snapshot, draft: Draft) -> list[str]:
    return texts(draft.value(snapshot, ENABLED))


def toggled(snapshot: Snapshot, draft: Draft, plugin: PluginInfo, *, on: bool) -> list[Json]:
    """`[plugins] enabled` with the plugin in it or out of it: added by its directory,
    taken out by the entry that names it, every other entry kept as written."""
    entries = enabled_entries(snapshot, draft)
    if on:
        named = plugin.entry if plugin.entry is not None else plugin.root
        return [*entries, *([] if named in entries or plugin.root in entries else [named])]
    return [entry for entry in entries if entry not in {plugin.entry, plugin.root}]


def is_on(snapshot: Snapshot, draft: Draft, plugin: PluginInfo) -> bool:
    """Whether the plugin is enabled once the pending changes are applied."""
    if ENABLED not in draft.changes:
        return plugin.enabled
    entries = enabled_entries(snapshot, draft)
    return plugin.root in entries or (plugin.entry is not None and plugin.entry in entries)


def config_path(plugin: str, key: str | None = None) -> str:
    base = f"plugins.config.{plugin}"
    return base if key is None else f"{base}.{key}"


class Kind(StrEnum):
    BOOL = "bool"
    INT = "int"
    FLOAT = "float"
    TEXT = "text"
    OTHER = "other"
    """An array or a table: shown, edited in config.toml."""


@dataclass(frozen=True, slots=True)
class Setting:
    key: str
    value: object | None
    kind: Kind
    secret: bool


def settings_of(snapshot: Snapshot, draft: Draft, plugin: PluginInfo) -> list[Setting]:
    """Its `[plugins.config.<name>]` keys as they will be once applied, then each secret
    it declares that is not set yet: a secret only as its reference."""
    current = table(snapshot.value(config_path(plugin.name)))
    keys = list(current)
    keys.extend(
        path.removeprefix(config_path(plugin.name) + ".")
        for path in draft.changes
        if path.startswith(config_path(plugin.name) + ".")
        and path.removeprefix(config_path(plugin.name) + ".") not in current
    )
    keys.extend(secret for secret in plugin.secrets if secret not in keys)
    found: list[Setting] = []
    for key in keys:
        value = draft.value(snapshot, config_path(plugin.name, key))
        found.append(Setting(key, value, kind_of(value), key in plugin.secrets))
    return found


def kind_of(value: object) -> Kind:
    match value:
        case bool():
            return Kind.BOOL
        case int():
            return Kind.INT
        case float():
            return Kind.FLOAT
        case str() | None:
            return Kind.TEXT
        case _:
            return Kind.OTHER


def parsed(kind: Kind, typed: str) -> Json | None:
    """A typed value as the setting's kind holds it; None for one it cannot hold, which
    the field shows as wrong and the draft does not take."""
    typed = typed.strip()
    match kind:
        case Kind.INT | Kind.FLOAT:
            return _number(int if kind is Kind.INT else float, typed)
        case Kind.BOOL:
            lowered = typed.casefold()
            return True if lowered == "true" else False if lowered == "false" else None
        case Kind.TEXT:
            return typed
        case Kind.OTHER:
            return None


def _number(read: type[int] | type[float], typed: str) -> int | float | None:
    try:
        return read(typed)
    except ValueError:
        return None


def shown_value(value: object) -> str:
    match value:
        case None:
            return ""
        case bool():
            return "true" if value else "false"
        case str():
            return value
        case _:
            return str(value)


def new_key_problem(key: str, taken: Sequence[str]) -> str | None:
    """Why a new setting's key cannot be added from the form, the daemon checking the
    rest: empty, a dot (the form adds top-level keys only), or one already shown."""
    key = key.strip()
    if not key:
        return "empty"
    if "." in key:
        return "dotted"
    if key in taken:
        return "taken"
    return None
