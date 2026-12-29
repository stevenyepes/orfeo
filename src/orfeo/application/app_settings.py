"""The settings as Orfeo's app sees and changes them (D-211): through the daemon, which
checks an edit as a load would, writes it to the app's own fragment and reloads.
config.toml is never written."""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field

from orfeo.application.cheatsheet import example_phrase
from orfeo.application.config import Declared, plugin_lines
from orfeo.application.ports import (
    ConfigDocuments,
    ConfigProblem,
    Failure,
    SettingsFragment,
    SignInNeeded,
    SourceLoad,
)
from orfeo.domain.config import DEFAULT_PROFILE, Config, resolve
from orfeo.domain.errors import ConfigError
from orfeo.domain.intent import Intent
from orfeo.domain.language import Language
from orfeo.domain.plugins import Plugin, plugin_refusals
from orfeo.domain.providers import Privacy, Provider, ProviderKind, Trust
from orfeo.domain.settings_edit import (
    Edit,
    PluginSecrets,
    Table,
    applied,
    edit_problems,
    merged,
    permitted,
    sources,
)

type DeclaredPlugins = Callable[[Sequence[str]], Sequence[tuple[str, Declared]]]
"""Each enabled plugin directory's `plugin.toml`, as `orfeo config check` reads them."""


@dataclass(frozen=True, slots=True)
class SettingsView:
    """The settings as the files give them, before any profile is applied."""

    settings: Table
    """The files merged (D-113), as tables: only references stand for secrets."""
    sources: dict[str, str]
    """Each leaf's dotted path and the file that set it last."""
    files: list[str]
    """The files read, in the order they are merged."""
    profiles: list[str]
    """`default` and each `[profiles.*]`."""
    fragment: str
    """The app's own fragment, where a change goes."""
    app: Table
    """What the app's fragment holds now."""


@dataclass(frozen=True, slots=True)
class Checked:
    """An edit checked: why it may not be written (`problems`), what would still be
    wrong once it were but does not stop a reload (`warnings`), and the fragment it
    would leave."""

    problems: list[str] = field(default_factory=list[str])
    warnings: list[str] = field(default_factory=list[str])
    fragment: Table | None = None
    """Set only when there is no problem: what the app's fragment may become."""


class AppSettings:
    """`config_get`, `config_check` and `config_set`'s work, without the reload: the
    daemon runs that, as for any edit. `in_force` is the config read last, `profile`
    the one chosen, for the warnings an edit would bring."""

    def __init__(
        self,
        documents: ConfigDocuments,
        fragment: SettingsFragment,
        declared: DeclaredPlugins,
        in_force: Callable[[], Config],
        profile: Callable[[], str],
    ) -> None:
        self._documents: ConfigDocuments = documents
        self._fragment: SettingsFragment = fragment
        self._declared: DeclaredPlugins = declared
        self._in_force: Callable[[], Config] = in_force
        self._profile: Callable[[], str] = profile

    def view(self) -> SettingsView | list[str]:
        """The settings, or every file that cannot be read."""
        documents = self._documents.documents()
        if problems := [str(found) for found in documents if isinstance(found, ConfigProblem)]:
            return problems
        tables = [found for found in documents if isinstance(found, tuple)]
        settings = merged([table for _, table in tables])
        written = [table for name, table in tables if name == self._fragment.name]
        profiles = settings.get("profiles")
        named = sorted(profiles) if isinstance(profiles, dict) else []
        return SettingsView(
            settings,
            sources(tables),
            [name for name, _ in tables],
            [DEFAULT_PROFILE, *(name for name in named if name != DEFAULT_PROFILE)],
            self._fragment.name,
            written[0] if written else {},
        )

    def check(self, edit: Edit) -> Checked:
        """Every problem the edit has, by the app's policy and by the config it would
        make; nothing is written."""
        now = self._fragment.read()
        if isinstance(now, Failure):
            return Checked([now.message])
        candidate = applied(now, permitted(edit))
        match self._documents.candidate(candidate):
            case Config() as config:
                pass
            case wrong:
                declared = self._declared(self._in_force().plugins)
                problems = edit_problems(edit, _secrets(declared))
                return Checked([*problems, *(str(problem) for problem in wrong)])
        declared = self._declared(config.plugins)
        problems = edit_problems(edit, _secrets(declared))
        warnings = list(resolve(config, self._profile()).problems)
        warnings.extend(plugin_lines(declared, config.privacy, config.plugin_settings)[1])
        return Checked(problems, warnings, None if problems else candidate)

    def write(self, edit: Edit) -> Checked:
        """Check the edit, then write the app's fragment unless it has a problem."""
        checked = self.check(edit)
        if checked.fragment is None:
            return checked
        failure = self._fragment.write(checked.fragment)
        if failure is not None:
            return Checked([failure.message], checked.warnings)
        return checked


def _secrets(declared: Sequence[tuple[str, Declared]]) -> PluginSecrets:
    return {
        found.name: frozenset(found.secrets) for _, found in declared if isinstance(found, Plugin)
    }


CANDIDATE = "candidate"
"""The name a provider not yet in the config is checked under."""


def candidate_provider(
    kind: str, base_url: str, trust: str, api_key: str | None
) -> Provider | list[str]:
    """A provider described by the app before it is written, or every problem it has:
    a `local` one off this machine is refused here, before anything connects to it."""
    try:
        return Provider(
            name=CANDIDATE,
            kind=ProviderKind(kind),
            base_url=base_url,
            trust=Trust(trust),
            api_key=api_key,
        )
    except ConfigError as error:
        return list(error.problems)
    except ValueError:
        return [f"kind {kind!r} or trust {trust!r} is not one Orfeo knows"]


# --- the plugins page (D-213) ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ShelvedPlugin:
    """A plugin directory the daemon knows: one `[plugins] enabled` names, or one given
    with `--plugin`; its manifests and its `plugin.toml` as they read now."""

    root: str
    """Its directory, resolved."""
    loaded: SourceLoad
    enabled_as: str | None = None
    """The entry of the config in force's `[plugins] enabled` that names it, as the
    config resolves it; None when none does, and its code may not run (D-119)."""


type PluginShelf = Callable[[Sequence[str]], Sequence[ShelvedPlugin]]
"""The plugin directories: the enabled ones, as the config in force resolves them, and
the daemon's `--plugin` ones."""


def no_plugins(_enabled: Sequence[str]) -> Sequence[ShelvedPlugin]:
    """A shelf for a daemon run without plugins."""
    return ()


@dataclass(frozen=True, slots=True)
class IntentView:
    id: str
    risk: str
    phrases: Mapping[Language, str]
    """Its first phrase in each language it has one in."""
    idle: str | None
    """Why it cannot run now (D-151, D-190), "" for no reason given; None when it can."""


@dataclass(frozen=True, slots=True)
class PluginView:
    """What the app's plugins page shows of one plugin: where its data goes, whether the
    privacy policy lets it, what it says, and what it is missing."""

    name: str
    root: str
    enabled: bool
    entry: str | None
    """How `[plugins] enabled` writes it, when it does: what the app takes out of the
    list to disable it."""
    declared: bool
    """It has a `plugin.toml`; without one it brings manifests only."""
    handler: bool
    reaches: Trust | None
    sends: tuple[str, ...]
    refusals: tuple[str, ...]
    """Each kind it sends past `[privacy]`, as `orfeo config check` words it."""
    secrets: tuple[str, ...]
    mcp_url: str | None
    mcp_auth: str | None
    sign_in: str | None
    """The command that signs its MCP server in, while it needs one (D-204)."""
    intents: tuple[IntentView, ...]
    problems: tuple[str, ...]


def plugin_views(
    shelved: Sequence[ShelvedPlugin],
    privacy: Privacy,
    idle: Mapping[str, str],
    signed_out: Collection[str],
    written: Mapping[str, str] | None = None,
) -> list[PluginView]:
    """Each plugin as the page shows it: `idle` is the catalog's reasons by intent id,
    `signed_out` the plugins whose MCP server needs a sign-in, `written` each entry of
    `[plugins] enabled` as the files write it, by the entry the config resolves."""
    written = {} if written is None else written
    return [_view(found, privacy, idle, signed_out, written) for found in shelved]


def _view(
    found: ShelvedPlugin,
    privacy: Privacy,
    idle: Mapping[str, str],
    signed_out: Collection[str],
    written: Mapping[str, str],
) -> PluginView:
    plugin = found.loaded.plugin
    enabled = found.enabled_as is not None
    entry = None if found.enabled_as is None else written.get(found.enabled_as)
    intents = tuple(
        IntentView(intent.id, intent.risk.value, _phrases(intent), idle.get(intent.id))
        for intent in sorted(found.loaded.intents, key=lambda intent: intent.id)
    )
    problems = tuple(str(problem) for problem in found.loaded.problems)
    if plugin is None:
        return PluginView(
            found.root.rstrip("/").rpartition("/")[2],
            found.root,
            enabled,
            entry,
            declared=False,
            handler=False,
            reaches=None,
            sends=(),
            refusals=(),
            secrets=(),
            mcp_url=None,
            mcp_auth=None,
            sign_in=None,
            intents=intents,
            problems=problems,
        )
    mcp = plugin.mcp
    return PluginView(
        plugin.name,
        found.root,
        enabled,
        entry,
        declared=True,
        handler=bool(plugin.command),
        reaches=plugin.reaches,
        sends=tuple(kind.value for kind in plugin.kinds),
        refusals=tuple(plugin_refusals(plugin, privacy)),
        secrets=plugin.secrets,
        mcp_url=None if mcp is None else mcp.url,
        mcp_auth=None if mcp is None else mcp.auth.value,
        sign_in=SignInNeeded(plugin.name).command if plugin.name in signed_out else None,
        intents=intents,
        problems=problems,
    )


def _phrases(intent: Intent) -> dict[Language, str]:
    phrases: dict[Language, str] = {}
    for language in Language:
        templates = intent.templates.get(language, ())
        said = [example_phrase(template, intent.slots, language) for template in templates]
        said.extend(intent.examples.get(language, ()))
        if first := next((phrase for phrase in said if phrase), None):
            phrases[language] = first
    return phrases
