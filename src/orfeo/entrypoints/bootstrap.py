"""Composition root: the only place that chooses concrete adapters."""

import asyncio
import logging
import os
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from importlib.resources import files
from importlib.util import find_spec
from pathlib import Path

from orfeo.adapters.agents.herdr import HerdrHost
from orfeo.adapters.agents.index import SqliteConversationIndex
from orfeo.adapters.agents.settings import hook_program, write_settings
from orfeo.adapters.agents.window import TerminalWindow
from orfeo.adapters.audio.pactl_captures import PactlCaptures
from orfeo.adapters.audio.pw_record import PwRecord
from orfeo.adapters.clipboard.wl_paste import WlPasteText
from orfeo.adapters.clock import LocalClock, LoopScheduler, SystemClock
from orfeo.adapters.config.toml_files import TomlConfig, TomlState, UiFragment, config_path
from orfeo.adapters.desktop.atspi_controls import AtspiControls
from orfeo.adapters.desktop.desktop_entries import DesktopEntries
from orfeo.adapters.desktop.grim_screen import GrimScreen
from orfeo.adapters.desktop.hyprctl_clients import HyprctlClients
from orfeo.adapters.desktop.hyprland_focus import HyprlandFocus, event_socket
from orfeo.adapters.desktop.mimeapps import MimeAppsBrowser
from orfeo.adapters.dictation.wl_copy import WlClipboardStore, WlCopy
from orfeo.adapters.dictation.wtype import Wtype
from orfeo.adapters.execution.notify_send import NotifySend
from orfeo.adapters.execution.subprocess_runner import SubprocessRunner
from orfeo.adapters.history.dataset import JsonlDataset
from orfeo.adapters.history.jsonl import JsonlHistory, JsonlMisroutes, JsonlPicks, JsonlRecords
from orfeo.adapters.ipc.async_client import AsyncDaemon, EventStream
from orfeo.adapters.ipc.server import socket_path
from orfeo.adapters.manifests.yaml_directory import YamlManifestDirectory
from orfeo.adapters.matching.hassil_matcher import HassilMatcher
from orfeo.adapters.matching.number_words import RbnfNumberWords
from orfeo.adapters.media.playerctl import PlayerctlFaults, PlayerctlPlayers
from orfeo.adapters.media.wpctl_outputs import WpctlOutputs
from orfeo.adapters.memory.sqlite import SqliteMemory
from orfeo.adapters.notes.vault import MarkdownVault
from orfeo.adapters.plans.yaml_cases import YamlPlanCases
from orfeo.adapters.plugins.directory import PluginDirectory
from orfeo.adapters.plugins.process import PluginProcess
from orfeo.adapters.sound.earcons import sounds_dir, write_earcons
from orfeo.adapters.sound.pw_play import PwPlay, PwPlayVoice
from orfeo.adapters.speech.models import (
    DEFAULT_WAKE_WORD,
    KOKORO,
    OPENWAKEWORD_FEATURES,
    PARAKEET,
    PHONON_ES,
    PHONON_VOICES,
    SILERO,
    WAKE_WORDS,
    ModelStore,
    WakeModelError,
    models_dir,
    pull_command,
    require_runtime,
)
from orfeo.adapters.system.proc import ProcProcesses, ProcSystem
from orfeo.adapters.system.systemd_units import SystemdUnits
from orfeo.adapters.timers.json_file import JsonTimers
from orfeo.adapters.todos.sqlite import SqliteToDos
from orfeo.application.agent import AgentPlanner
from orfeo.application.app_settings import AppSettings, PluginShelf, ShelvedPlugin
from orfeo.application.apps import FocusApp, KillApp, OpenApp, OpenAppOn
from orfeo.application.ask import AgentAnswerer
from orfeo.application.browser import browser_handlers
from orfeo.application.catalog import load_sources
from orfeo.application.choices import ForgetChoice
from orfeo.application.clipboard import ClipboardReply
from orfeo.application.config import (
    Declared,
    OutputNames,
    ProfileNames,
    ProjectNames,
    SceneNames,
    config_or_none,
)
from orfeo.application.controls import FieldStep, FillField, PointAtReply, PressControl, TypedFields
from orfeo.application.converse import Conversations
from orfeo.application.desktop import DesktopWatch
from orfeo.application.listen import Speech, SpeechFactory
from orfeo.application.llm_matcher import LayerChoice, Layered, LayerModels, LlmMatcher
from orfeo.application.lookup import Lookups, SearchAnswerer
from orfeo.application.mcp import McpServers, unpinned
from orfeo.application.media import NowPlayingReply
from orfeo.application.outputs import OUTPUT_SOURCE, SwitchOutput
from orfeo.application.page import FocusedPage
from orfeo.application.plugins import Skipped, idling, mcp_intents, plugin_handlers
from orfeo.application.ports import (
    AppDirectory,
    AudioOutputs,
    AudioSource,
    ChatModel,
    Clipboard,
    ClipboardReader,
    Clock,
    CommandRunner,
    ConfigFiles,
    ConfigSource,
    ControlPresser,
    DatasetSink,
    DefaultBrowser,
    EarconPlayer,
    Failure,
    FieldWriter,
    FocusWatch,
    HistoryLog,
    IntentHandler,
    IntentMatcher,
    LabelRecords,
    Looker,
    ManifestSource,
    McpClient,
    McpPins,
    MediaPlayers,
    MemoryStore,
    MicrophoneUsers,
    MisrouteLog,
    Missed,
    ModelServer,
    NoteStore,
    Notifier,
    OfferLog,
    PageReader,
    PickLog,
    PlanDesktop,
    PlanHandler,
    ProcessTable,
    QuestionAnswerer,
    ResultAnswerer,
    Rewriter,
    Scheduler,
    SchemaCheck,
    ScreenAnswerer,
    ScreenControls,
    SpeechDetector,
    StateStore,
    Synthesizer,
    SystemProbe,
    TextTyper,
    TimerStore,
    ToDoStore,
    Transcriber,
    ValueSource,
    WakeWordDetector,
    WebAnswerer,
    WebSearch,
    WindowLister,
)
from orfeo.application.reader import ItemReader
from orfeo.application.rewrite import TextRewriter
from orfeo.application.selection import PrimarySelection, ReplacedSelection
from orfeo.application.supervisor import ModelSupervisor, UnitControl
from orfeo.application.system import ProcessesReply, StatusReply
from orfeo.application.typing import WindowTyper
from orfeo.application.vision import PlanEyes, VisionAnswerer
from orfeo.application.voice import Narrator, Voices
from orfeo.application.web import (
    BARE_SITES_SOURCE,
    SITES_SOURCE,
    BrowserFocus,
    BrowserSearch,
    ConfigInForce,
    OpenLink,
    OpenSite,
    SiteNames,
)
from orfeo.domain.agent import FORGET_HANDLER, AgentTools
from orfeo.domain.audio import Device
from orfeo.domain.catalog import Catalog
from orfeo.domain.config import Config, Effective, Settings
from orfeo.domain.dictation import CHAT_CLASSES, PASTE_CLASSES
from orfeo.domain.intent import (
    PROFILE_SOURCE,
    PROJECT_SOURCE,
    SCENE_SOURCE,
    Intent,
    Meta,
    MetaKind,
)
from orfeo.domain.language import Language
from orfeo.domain.mcp import McpAuth, McpServer
from orfeo.domain.plan_eval import PlanSuite
from orfeo.domain.plugins import (
    Plugin,
    PluginSettings,
    Setting,
    bearer_problems,
    secret_problems,
)
from orfeo.domain.providers import LayerSettings, Privacy, Provider, ProviderKind, Trust
from orfeo.domain.search import Found, SearchKind, SearchSettings
from orfeo.domain.voice import Engine
from orfeo.entrypoints.settings_desk import SettingsPorts

_llm_log = logging.getLogger("orfeo.llm")
_plugin_log = logging.getLogger("orfeo.plugins")
_mcp_log = logging.getLogger("orfeo.mcp")


@dataclass(frozen=True, slots=True)
class Builtins:
    """What manifests may name: handlers by `handler:` target, value sources by name."""

    handlers: Mapping[str, IntentHandler]
    value_sources: Mapping[str, ValueSource]
    plan_handlers: Mapping[str, PlanHandler] = field(default_factory=dict[str, PlanHandler])
    """The handlers among `handlers` that read what a plan's earlier steps opened (D-133)."""
    presser: ControlPresser | None = None
    """What presses the control `orfeo.screen:press` finds (D-220, G1)."""
    filler: FieldWriter | None = None
    """What types into the field `orfeo.screen:fill` finds (D-226)."""
    fields: ScreenControls | None = None
    """What reads the focused window's fields for a held form (D-226, F1b)."""
    pages: PageReader | None = None
    """What reads the focused window's controls for a plan (D-246), over the connection
    to the accessibility bus the others share; None without the `gui` extra."""


def build_builtins(  # noqa: PLR0913 - one source per built-in, each optional
    apps: AppDirectory | None = None,
    windows: WindowLister | None = None,
    profiles: ValueSource | None = None,
    *,
    players: MediaPlayers | None = None,
    outputs: AudioOutputs | None = None,
    output_names: ValueSource | None = None,
    clipboard: ClipboardReader | None = None,
    config: ConfigInForce | None = None,
    browser: DefaultBrowser | None = None,
    system: SystemProbe | None = None,
    processes: ProcessTable | None = None,
    controls: ScreenControls | None = None,
    presser: ControlPresser | None = None,
    filler: FieldWriter | None = None,
    lookups: Lookups | None = None,
    memory: MemoryStore | None = None,
) -> Builtins:
    """D-037: the handler registry. Only code listed here can serve a `handler:`.

    `profiles` names the profiles `profile_set` accepts: the daemon's live settings, or
    else config.toml as it is when the matcher is built. `config` gives the config in
    force for `[web]` and `[browsers]`, the same choice. `lookups` look up a site
    `[web.sites]` does not list (D-233); without them, none is. `memory` is where
    `choice_forget` forgets (D-249), as it resolves: only what runs an intent gives it,
    never `orfeo match`, which resolves and runs nothing."""
    apps = DesktopEntries() if apps is None else apps
    windows = HyprctlClients() if windows is None else windows
    profiles = ProfileNames(build_config_source()) if profiles is None else profiles
    players = PlayerctlPlayers() if players is None else players
    outputs = WpctlOutputs() if outputs is None else outputs
    clipboard = WlPasteText() if clipboard is None else clipboard
    browser = MimeAppsBrowser(apps) if browser is None else browser
    focus = BrowserFocus(browser, windows)
    if config is None:
        source = build_config_source()
        config = partial(config_or_none, source)
    output_names = OutputNames(config) if output_names is None else output_names
    link = OpenLink(focus, apps, config)
    atspi = AtspiControls()
    controls = atspi if controls is None else controls
    return Builtins(
        handlers={
            "orfeo.apps:open": OpenApp(apps, windows),
            "orfeo.apps:open_on": OpenAppOn(apps, windows),
            "orfeo.apps:focus": FocusApp(apps, windows),
            "orfeo.apps:kill": KillApp(apps, windows),
            "orfeo.system:status": StatusReply(ProcSystem() if system is None else system),
            "orfeo.system:processes": ProcessesReply(
                ProcProcesses() if processes is None else processes
            ),
            "orfeo.media:now_playing": NowPlayingReply(players),
            "orfeo.audio:switch_output": SwitchOutput(outputs),
            "orfeo.clipboard:read": ClipboardReply(clipboard),
            "orfeo.screen:point": PointAtReply(controls),
            "orfeo.screen:press": PressControl(controls),
            "orfeo.screen:fill": FillField(controls),
            "orfeo.screen:next_field": FieldStep(windows),
            "orfeo.screen:previous_field": FieldStep(windows, back=True),
            "orfeo.web:search": BrowserSearch(config, focus),
            "orfeo.web:open": OpenSite(
                config,
                focus,
                apps=apps,
                find=None if lookups is None else partial(_site_search, lookups),
            ),
            "orfeo.web:link": link,
            FORGET_HANDLER: ForgetChoice(memory),
            **browser_handlers(config, windows),
        },
        value_sources={
            "apps": apps,
            PROFILE_SOURCE: profiles,
            SCENE_SOURCE: SceneNames(config),
            PROJECT_SOURCE: ProjectNames(config),
            OUTPUT_SOURCE: output_names,
            SITES_SOURCE: SiteNames(config),
            BARE_SITES_SOURCE: SiteNames(config, claimed=apps),
        },
        plan_handlers={"orfeo.web:link": link},
        presser=atspi if presser is None else presser,
        filler=TypedFields(atspi, build_typer()) if filler is None else filler,
        fields=controls,
        pages=None if find_spec("gi") is None else FocusedPage(atspi.read_page),
    )


def builtin_manifests() -> Path:
    return Path(str(files("orfeo") / "manifests"))


def manifest_sources(
    plugin_dirs: Sequence[Path] = (), enabled: Sequence[str] = ()
) -> list[ManifestSource]:
    """The built-in manifests, each enabled plugin, then each `--plugin` directory, once
    each. Only a directory `[plugins] enabled` names may run its handlers (D-119):
    compared resolved, so a symlink or a relative `--plugin` is the same directory."""
    trusted = {Path(path).resolve() for path in enabled}
    sources: list[ManifestSource] = [YamlManifestDirectory(builtin_manifests(), builtin=True)]
    seen: set[Path] = set()
    for path in (*(Path(path) for path in enabled), *plugin_dirs):
        if (real := path.resolve()) in seen:
            continue
        seen.add(real)
        sources.append(PluginDirectory(path, enabled=real in trusted))
    return sources


def declared_plugins(enabled: Sequence[str]) -> list[tuple[str, Declared]]:
    """Each enabled directory's `plugin.toml`, for `orfeo config check` (D-134)."""
    found: list[tuple[str, Declared]] = []
    for path in enabled:
        match PluginDirectory(Path(path), enabled=True).declared():
            case list() as problems:
                found.append((path, [str(problem) for problem in problems]))
            case plugin:
                found.append((path, plugin))
    return found


def plugin_shelf(plugin_dirs: Sequence[Path] = ()) -> PluginShelf:
    """The plugin directories for the app's plugins page (D-213): each enabled one, then
    each `--plugin` one, once each, compared resolved as `manifest_sources` does; their
    manifests and `plugin.toml` read anew on each call."""

    def shelved(enabled: Sequence[str]) -> list[ShelvedPlugin]:
        found: list[ShelvedPlugin] = []
        named = {Path(path).resolve(): path for path in reversed(enabled)}
        seen: set[Path] = set()
        for path in (*(Path(path) for path in enabled), *plugin_dirs):
            if (real := path.resolve()) in seen:
                continue
            seen.add(real)
            loaded = PluginDirectory(real, enabled=real in named).load()
            found.append(ShelvedPlugin(str(real), loaded, named.get(real)))
        return found

    return shelved


@dataclass(frozen=True, slots=True)
class Assembly:
    """The catalog and every handler its intents may name: built in, or a plugin's."""

    catalog: Catalog
    handlers: Mapping[str, IntentHandler]
    skipped: Sequence[Skipped]
    """Plugin handlers whose plugin is not enabled, or sends data past the privacy
    policy (D-134): their intents fail when heard, and are idle in `catalog` (D-151)."""
    reaches: Mapping[str, Trust] = field(default_factory=dict[str, Trust])
    """How far each plugin handler that runs sends data, past this machine (D-134)."""
    mcp: Mapping[str, Plugin] = field(default_factory=dict[str, Plugin])
    """Each intent that may call an MCP tool once its server is checked, by id, and its
    plugin (D-181). Idle in `catalog` while its server, as last checked, does not let it
    (unchecked, a tool is unpinned)."""


def build_assembly(  # noqa: PLR0913 - the sources, then what decides which plugin runs
    plugin_dirs: Sequence[Path] = (),
    builtins: Builtins | None = None,
    *,
    enabled: Sequence[str] | None = None,
    privacy: Privacy | None = None,
    settings: PluginSettings | None = None,
    servers: McpServers | None = None,
) -> Assembly:
    """`enabled` names the plugin directories whose code may run, `privacy` how far
    their handlers may send data (D-134; every cap `local` when not given) and
    `settings` what each is given (D-153). `enabled` None reads all three from
    config.toml as it is now (none when it has problems).

    `servers` are told the intents that may call an MCP tool, and say which of them are
    idle now (D-181); without them, every one is: unpinned, as its plugin's lock says,
    or unchecked."""
    builtins = build_builtins() if builtins is None else builtins
    if enabled is None:
        config = config_or_none(build_config_source())
        enabled = () if config is None else config.plugins
        privacy = privacy or (Privacy() if config is None else config.privacy)
        settings = settings or ({} if config is None else config.plugin_settings)
    privacy = privacy or Privacy()
    loaded = load_sources(
        manifest_sources(plugin_dirs, enabled),
        handlers=builtins.handlers.keys(),
        value_sources=builtins.value_sources.keys(),
    )
    found = plugin_handlers(
        loaded.plugin_handlers,
        PluginProcess,
        privacy,
        settings,
        resolve=_plugin_secret,
    )
    tools = mcp_intents(loaded.catalog, loaded.mcp_intents, privacy, settings)
    skipped = [*found.skipped, *tools.skipped]
    if servers is None:
        unchecked = unpinned(tools.unchecked, loaded.catalog, build_mcp_pins)
    else:
        why = {skip.intent: skip.reason for skip in tools.skipped if skip.intent is not None}
        servers.assemble(tools.callable, why, loaded.catalog, settings)
        idle = servers.idle()
        unchecked = [
            replace(skip, reason=idle[skip.intent])
            for skip in tools.unchecked
            if skip.intent is not None and skip.intent in idle
        ]
    refused = {skip.plugin.name: skip.reason for skip in skipped if skip.plugin.enabled}
    for name, reason in sorted(refused.items()):
        _plugin_log.warning("plugin %s: its handlers will not run: %s", name, reason)
    return Assembly(
        idling(loaded.catalog, [*skipped, *unchecked]),
        {**builtins.handlers, **found.handlers},
        [*skipped, *unchecked],
        found.reaches,
        tools.callable,
    )


def _plugin_secret(reference: str, what: str) -> str | Failure:
    """A plugin's secret (D-161), resolved as a provider's key is (D-067); why it is
    unavailable logged, which names the reference and never a secret."""
    from orfeo.adapters.llm.secrets import resolve_key  # noqa: PLC0415

    secret = resolve_key(reference, os.environ, what=what)
    if isinstance(secret, Failure):
        _plugin_log.warning("secret unavailable: %s", secret)
    return secret


@dataclass(frozen=True, slots=True)
class McpPlugin:
    """A plugin with an `[mcp]` server, for `orfeo mcp` (D-181): its intents (those of
    its own directory), a client for its server and its pins."""

    plugin: Plugin
    server: McpServer
    intents: Sequence[Intent]
    client: McpClient
    pins: McpPins


def find_mcp_plugin(name: str, plugin_dirs: Sequence[Path] = ()) -> McpPlugin | list[str]:
    """The plugin called `name` among the directories `[plugins] enabled` and `--plugin`
    name, or every problem found on the way: naming it on the command line is asking
    for its server to be reached, enabled or not (only the daemon waits for that)."""
    config = config_or_none(build_config_source())
    enabled = () if config is None else config.plugins
    settings: PluginSettings = {} if config is None else config.plugin_settings
    seen: set[Path] = set()
    for path in (*(Path(path) for path in enabled), *plugin_dirs):
        if (real := path.resolve()) in seen:
            continue
        seen.add(real)
        loaded = PluginDirectory(path).load()
        plugin = loaded.plugin
        if plugin is None or plugin.name != name:
            continue
        if loaded.problems:
            return [str(problem) for problem in loaded.problems]
        if plugin.mcp is None:
            return [f"plugin {name!r} ({plugin.root}) has no [mcp] server"]
        table = settings.get(plugin.name, {})
        if problems := [*secret_problems(plugin, table), *bearer_problems(plugin, table)]:
            return problems
        return McpPlugin(
            plugin,
            plugin.mcp,
            loaded.intents,
            build_mcp_client(plugin, plugin.mcp, table),
            build_mcp_pins(plugin),
        )
    return [f"no plugin named {name!r} in [plugins] enabled or a --plugin directory"]


def build_mcp_client(
    plugin: Plugin, server: McpServer, table: Mapping[str, Setting] | None = None
) -> McpClient:
    """A client for `server`, the `[mcp]` of `plugin`, sending what its `auth` says: no
    credential, a bearer token resolved into memory from the reference `table`, its
    settings in config.toml, gives under the key `[mcp] token` names (D-161), or the
    token `orfeo mcp login` kept in libsecret, renewed with its refresh token (D-204)."""
    from orfeo.adapters.mcp.client import Credential, Renew, StreamableHttpMcp  # noqa: PLC0415
    from orfeo.adapters.mcp.tokens import BearerToken, OAuthTokens  # noqa: PLC0415

    table = {} if table is None else table
    credential: Credential
    renew: Renew | None = None
    match server.auth:
        case McpAuth.BEARER if server.token is not None:
            what = f"plugins.config.{plugin.name}.{server.token}"
            reference = table.get(server.token)
            credential = (
                BearerToken(reference, os.environ, what=what)
                if isinstance(reference, str)
                else _unset(what)
            )
        case McpAuth.OAUTH:
            tokens = OAuthTokens(plugin.name, server.url, timeout=server.timeout_seconds)
            credential, renew = tokens.access_token, tokens.renew
        case _:
            credential = _no_credential
    return StreamableHttpMcp(plugin.name, server, credential, renew=renew)


def _no_credential() -> None:
    return None


def _unset(what: str) -> Callable[[], Failure]:
    def unset() -> Failure:
        return Failure(f"{what}: no reference to a token is set")

    return unset


def build_mcp_pins(plugin: Plugin) -> McpPins:
    from orfeo.adapters.mcp.lockfile import LockFile  # noqa: PLC0415

    return LockFile(Path(plugin.root))


def build_mcp_servers() -> McpServers:
    """The MCP servers of the enabled plugins (D-181), each reached through the SDK's
    client with its pins beside its manifests; what changes is logged."""
    return McpServers(_connect, build_schema_check(), log=_mcp_log.info)


def _connect(plugin: Plugin, table: Mapping[str, Setting]) -> tuple[McpClient, McpPins]:
    server = plugin.mcp
    if server is None:
        # `mcp_intents` hands `McpServers` only plugins with a server.
        raise ValueError(f"plugin {plugin.name!r} has no [mcp] server")
    return build_mcp_client(plugin, server, table), build_mcp_pins(plugin)


def build_schema_check() -> SchemaCheck:
    from orfeo.adapters.mcp.schema import JsonSchemaCheck  # noqa: PLC0415

    return JsonSchemaCheck()


def mcp_sign_in(found: McpPlugin, show: Callable[[str], None]) -> int | Failure:
    """`orfeo mcp login`: sign in through the browser and keep the token in libsecret;
    how many tools the server then lists."""
    from orfeo.adapters.mcp.login import sign_in  # noqa: PLC0415
    from orfeo.adapters.mcp.tokens import OAuthTokens  # noqa: PLC0415

    if found.server.auth is not McpAuth.OAUTH:
        return Failure(
            f"plugin {found.plugin.name!r}: [mcp] auth is {found.server.auth}, not oauth"
        )
    tokens = OAuthTokens(found.plugin.name, found.server.url)
    signed = sign_in(found.plugin.name, found.server, tokens, show=show)
    return signed if isinstance(signed, Failure) else signed.tools


def build_catalog(plugin_dirs: Sequence[Path] = (), builtins: Builtins | None = None) -> Catalog:
    return build_assembly(plugin_dirs, builtins).catalog


def build_matcher(
    catalog: Catalog, builtins: Builtins | None = None, slot: LayerModels | None = None
) -> IntentMatcher:
    """Templates first; then, given `slot`, the slot LLM for what they miss (D-007)."""
    builtins = build_builtins() if builtins is None else builtins
    templates = HassilMatcher(catalog, value_sources=builtins.value_sources)
    if slot is None:
        return templates
    return Layered((templates, build_slot_matcher(catalog, builtins, slot)))


def build_slot_matcher(
    catalog: Catalog,
    builtins: Builtins,
    slot: LayerModels,
    *,
    sees_screen: Callable[[Trust], bool] | None = None,
) -> LlmMatcher:
    """The slot LLM alone, which the executor asks when the templates miss (D-143).
    `sees_screen` says which providers may be told the focused window's fields (D-226):
    none without it."""
    return LlmMatcher(
        catalog,
        slot.current,
        value_sources=builtins.value_sources,
        numbers=RbnfNumberWords(),
        log=_llm_log.warning,
        sees_screen=sees_screen or (lambda _trust: False),
    )


def build_chat_model(
    provider: Provider, model: str, environ: Mapping[str, str] = os.environ
) -> ChatModel | Failure:
    """`model` at `provider`, with the provider's key resolved now."""
    # Imported here: httpx costs `orfeo run` time it only needs with a layer on.
    from orfeo.adapters.llm.chat import AnthropicChat, OllamaChat, OpenAiChat  # noqa: PLC0415
    from orfeo.adapters.llm.secrets import resolve_key  # noqa: PLC0415

    api_key: str | None = None
    if provider.api_key is not None:
        key = resolve_key(provider.api_key, environ)
        if isinstance(key, Failure):
            return Failure(f"{provider.name}: {key}")
        api_key = key
    match provider.kind:
        case ProviderKind.OLLAMA:
            return OllamaChat(
                provider.name,
                provider.base_url,
                model,
                keep_alive=provider.keep_alive,
                num_ctx=provider.num_ctx,
                api_key=api_key,
            )
        case ProviderKind.OPENAI:
            return OpenAiChat(provider.name, provider.base_url, model, api_key=api_key)
        case ProviderKind.ANTHROPIC:
            if api_key is None:
                return Failure(f"{provider.name}: an 'anthropic' provider needs an api_key")
            return AnthropicChat(provider.name, provider.base_url, model, api_key=api_key)


def build_model_server(
    provider: Provider, environ: Mapping[str, str] = os.environ
) -> ModelServer | Failure:
    """The loaded models of an Ollama `provider`, with its key resolved now (D-112)."""
    # Imported here: httpx costs `orfeo run` time it only needs with a layer on.
    from orfeo.adapters.llm.ollama_server import OllamaServer  # noqa: PLC0415
    from orfeo.adapters.llm.secrets import resolve_key  # noqa: PLC0415

    if provider.kind is not ProviderKind.OLLAMA:
        return Failure(f"{provider.name}: only an 'ollama' provider lists its loaded models")
    api_key: str | None = None
    if provider.api_key is not None:
        key = resolve_key(provider.api_key, environ)
        if isinstance(key, Failure):
            return Failure(f"{provider.name}: {key}")
        api_key = key
    return OllamaServer(
        provider.name,
        provider.base_url,
        keep_alive=provider.keep_alive,
        num_ctx=provider.num_ctx,
        api_key=api_key,
    )


def build_supervisor(
    config: Callable[[], Config], effective: Callable[[], Effective]
) -> ModelSupervisor:
    """What keeps the local models of the profile in force loaded, and only those (D-112):
    in Ollama, and as llama-server units (D-120)."""
    from orfeo.adapters.llm.llama_health import LlamaHealth  # noqa: PLC0415

    units = UnitControl(SystemdUnits(), LlamaHealth(), time.monotonic, time.sleep)
    return ModelSupervisor(config, effective, build_model_server, units)


def build_slot_models(effective: Callable[[], Effective]) -> LayerModels:
    """The slot LLM of whatever settings `effective` gives when asked: the daemon's live
    ones follow profile switches."""
    return _layer_models(effective, "slot", lambda settings: settings.slot)


def build_agent_models(effective: Callable[[], Effective]) -> LayerModels:
    """The agent LLM (D-070), followed like the slot LLM's."""
    return _layer_models(effective, "agent", lambda settings: settings.agent)


def _layer_models(
    effective: Callable[[], Effective], name: str, layer: Callable[[Settings], LayerSettings]
) -> LayerModels:
    def choice() -> LayerChoice:
        now = effective()
        settings = layer(now.settings)
        fallbacks = tuple(now.providers.get(entry.provider) for entry in settings.fallback)
        return LayerChoice(settings, now.providers.get(settings.provider or ""), fallbacks)

    return LayerModels(choice, build_chat_model, name=name, log=_llm_log.warning)


def build_text_models(effective: Callable[[], Effective]) -> LayerModels:
    """The text LLM (D-090), followed like the slot LLM's."""
    return _layer_models(effective, "text", lambda settings: settings.text)


def build_vision_models(effective: Callable[[], Effective]) -> LayerModels:
    """The vision model (D-111), followed like the slot LLM's."""
    return _layer_models(effective, "vision", lambda settings: settings.vision)


def build_reader_models(effective: Callable[[], Effective]) -> LayerModels:
    """The reader (D-196), followed like the slot LLM's."""
    return _layer_models(effective, "reader", lambda settings: settings.reader)


def build_item_reader(reader: LayerModels) -> ItemReader:
    """What reads each unread item's need (D-196): built once by the daemon, so its
    cache and the reads under way outlive a reload."""
    return ItemReader(reader.current, LocalClock())


def build_answers(agent: LayerModels) -> QuestionAnswerer:
    """The agent's answers; `ask_selection` reads the primary selection as it is (D-111),
    and only once the agent layer names a model."""
    return AgentAnswerer(agent.current, LocalClock(), PrimarySelection(WlPasteText(primary=True)))


def build_result_answers(agent: LayerModels) -> ResultAnswerer:
    """What answers from an MCP tool's result (`answer: model`, D-181): the agent layer."""
    return AgentAnswerer(agent.current, LocalClock())


def build_screen_answers(vision: LayerModels) -> ScreenAnswerer:
    """`ask_screen` (D-111): grim captures only once the vision layer names a model."""
    return VisionAnswerer(vision.current, GrimScreen(), LocalClock())


def build_search_engine(settings: SearchSettings) -> WebSearch:
    """The search engine `[search]` names (D-127); only SearXNG is built."""
    # Imported here: httpx costs `orfeo run` time it only needs with a lookup.
    from orfeo.adapters.search.searxng import SearxngSearch  # noqa: PLC0415

    match settings.kind:
        case SearchKind.SEARXNG:
            return SearxngSearch(settings.base_url, locale=settings.locale)


def _site_search(lookups: Lookups, name: str, language: Language) -> Found | Missed | Failure:
    return lookups.find(name, language)


def build_lookups(search: Callable[[], SearchSettings | None]) -> Lookups:
    """Web lookups through the `[search]` in force, its engine built at the first one."""
    return Lookups(search, build_search_engine)


def build_web_answers(agent: LayerModels, lookups: Lookups) -> WebAnswerer:
    """`ask_web` (D-127): a search, then the agent layer's model answers from it."""
    return SearchAnswerer(lookups, agent.current, LocalClock())


def build_looker(vision: LayerModels, lookups: Lookups | None = None) -> Looker:
    """A plan's looks (D-123): the primary selection, as `ask_selection` reads it, the
    screen through the vision layer, as `ask_screen` sees it, and the web through
    `lookups`, as `ask_web` searches it (D-127)."""
    screen = VisionAnswerer(vision.current, GrimScreen(), LocalClock())
    return PlanEyes(PrimarySelection(WlPasteText(primary=True)), screen, lookups)


def builtin_ids() -> frozenset[str]:
    """The ids of the intents shipped with Orfeo: the agent's tools unless denied (D-116)."""
    return frozenset(
        intent.id for intent in YamlManifestDirectory(builtin_manifests()).load().intents
    )


def build_planner(  # noqa: PLR0913 - one source per thing a plan reads
    catalog: Catalog,
    builtins: Builtins,
    agent: LayerModels,
    tools: Callable[[], AgentTools],
    vision: LayerModels,
    *,
    search: Callable[[], SearchSettings | None] | None = None,
    tells_idle: bool = True,
    presses: bool = False,
    pages: bool = False,
) -> AgentPlanner:
    """What chooses the steps of `act` (D-116), with the agent layer's model and the
    `deny` and `tools` of the settings in force; with the vision layer's, it may look at
    the screen (D-123); with a `[search]`, look up the web (D-127). `tells_idle` lists
    the tools that are idle in its prompt, with why (D-190). `pages` lets it read the
    controls of the window in focus (D-246), and `presses` choose one to press (D-249)."""
    return AgentPlanner(
        catalog,
        agent.current,
        tools,
        builtin=builtin_ids(),
        value_sources=builtins.value_sources,
        numbers=RbnfNumberWords(),
        vision=vision.current,
        search=search or _no_search,
        log=_llm_log.warning,
        tells_idle=tells_idle,
        presses=presses,
        pages=pages,
    )


def _no_search() -> SearchSettings | None:
    return None


def load_plan_cases(path: Path) -> PlanSuite | list[str]:
    """A plan cases file for `orfeo plan eval` (D-177), or every problem in it."""
    return YamlPlanCases(path).load()


def build_rewriter(text: LayerModels) -> Rewriter:
    return TextRewriter(text.current)


def build_voice(
    effective: Callable[[], Effective],
    device: Device = Device.CUDA,
    environ: Mapping[str, str] = os.environ,
) -> Narrator:
    """The voice that says answers (D-096, D-097, D-099): each voice by the engine it
    names, Phonon or Kokoro from the local store, else the provider `[tts]` names, else
    Kokoro on `device`. Builds no engine and loads nothing until tts is on and the
    daemon warms it."""

    def choice() -> LayerChoice:
        now = effective()
        remote = now.settings.tts.remote
        return LayerChoice(remote, now.providers.get(remote.provider or ""))

    def voices() -> Iterable[str]:
        return effective().settings.tts.voices.values()

    def local(engine: Engine) -> Synthesizer | Failure:
        return build_local_voice(engine, device, environ)

    def remote(chosen: LayerChoice) -> Synthesizer | Failure:
        return build_remote_voice(chosen, environ)

    engines = Voices(choice, voices, local, remote, log=_llm_log.warning)
    return Narrator(engines, PwPlayVoice())


def build_local_voice(
    engine: Engine, device: Device, environ: Mapping[str, str] = os.environ
) -> Synthesizer | Failure:
    """A local engine from the model store. Loads nothing: the model loads when the
    daemon warms the voice. Kokoro-82M runs on `device`, with espeak-ng's phonemes
    (D-097); Phonon on the CPU, Spanish only (D-099)."""
    store = build_model_store(environ)
    match engine:
        case Engine.KOKORO:
            # Imported here, like the speech models: `orfeo run` should not pay for numpy.
            from orfeo.adapters.speech.espeak import EspeakPhonemes  # noqa: PLC0415
            from orfeo.adapters.speech.kokoro import KokoroVoice  # noqa: PLC0415

            return KokoroVoice(store.directory(KOKORO), EspeakPhonemes(), device)
        case Engine.PHONON:
            from orfeo.adapters.speech.phonon import PhononVoice  # noqa: PLC0415

            models = {Language.ES: (PHONON_ES, store.directory(PHONON_ES))}
            return PhononVoice(models, store.directory(PHONON_VOICES))


def build_remote_voice(
    choice: LayerChoice, environ: Mapping[str, str] = os.environ
) -> Synthesizer | Failure:
    """A provider's `/audio/speech`, with its key resolved now."""
    # Imported here: httpx costs `orfeo run` time it only needs with a layer on.
    from orfeo.adapters.llm.secrets import resolve_key  # noqa: PLC0415
    from orfeo.adapters.llm.speech import OpenAiSpeech  # noqa: PLC0415

    layer, provider = choice.settings, choice.provider
    if provider is None or layer.model is None:
        return Failure(f"no provider {layer.provider!r}")
    if provider.kind is not ProviderKind.OPENAI:
        return Failure(f"{provider.name}: a voice needs an 'openai' provider")
    api_key: str | None = None
    if provider.api_key is not None:
        key = resolve_key(provider.api_key, environ)
        if isinstance(key, Failure):
            return Failure(f"{provider.name}: {key}")
        api_key = key
    return OpenAiSpeech(
        provider.name,
        provider.base_url,
        layer.model,
        timeout=layer.timeout_seconds,
        api_key=api_key,
    )


def build_runner() -> CommandRunner:
    return PlayerctlFaults(SubprocessRunner())


def build_windows() -> HyprctlClients:
    """The open windows and the focused one: a `WindowLister` and a `FocusedWindow`."""
    return HyprctlClients()


def build_plan_desktop() -> PlanDesktop:
    """What a plan sees of the desktop between its steps (D-241)."""
    return DesktopWatch(HyprctlClients(), PlayerctlPlayers())


def build_notifier() -> Notifier:
    return NotifySend(SubprocessRunner())


def build_earcons(environ: Mapping[str, str] = os.environ) -> EarconPlayer:
    """The daemon's earcons (D-055), written to the cache first; raises `OSError`."""
    return PwPlay(write_earcons(sounds_dir(environ)))


def state_dir(environ: Mapping[str, str] = os.environ) -> Path:
    """`$XDG_STATE_HOME/orfeo`: runtime state, never config (AGENTS.md §2)."""
    # The XDG spec says a relative value is invalid and must be ignored.
    state = Path(environ.get("XDG_STATE_HOME", ""))
    if not state.is_absolute():
        state = Path.home() / ".local" / "state"
    return state / "orfeo"


def state_path(environ: Mapping[str, str] = os.environ) -> Path:
    return state_dir(environ) / "state.toml"


def user_config_path(environ: Mapping[str, str] = os.environ) -> Path:
    return config_path(environ)


def build_config_source(path: Path | None = None) -> ConfigSource:
    """The user's `config.toml`; read, never written."""
    return TomlConfig(path or user_config_path())


def build_config_files(path: Path | None = None) -> ConfigFiles:
    """config.toml and conf.d, looked at for edits (D-113); never written."""
    return TomlConfig(path or user_config_path())


def build_settings_ports(
    in_force: Callable[[], Config],
    profile: Callable[[], str],
    path: Path | None = None,
    plugin_dirs: Sequence[Path] = (),
) -> SettingsPorts:
    """What Orfeo's app changes the settings through (D-211): config.toml and conf.d
    read, the app's own `conf.d/90-ui.toml` written, a provider's models listed over
    HTTP, its key kept in the keyring; and the plugin directories it shows (D-213)."""
    # Imported here: httpx costs `orfeo run` time it never needs.
    from orfeo.adapters.llm.models import HttpModelLister  # noqa: PLC0415
    from orfeo.adapters.llm.secrets import KeyringSecrets  # noqa: PLC0415

    path = path or user_config_path()
    settings = AppSettings(TomlConfig(path), UiFragment(path), declared_plugins, in_force, profile)
    return SettingsPorts(
        settings, HttpModelLister(os.environ), KeyringSecrets(), plugin_shelf(plugin_dirs)
    )


def build_state_store(path: Path | None = None) -> StateStore:
    return TomlState(path or state_path())


def history_path(environ: Mapping[str, str] = os.environ) -> Path:
    return state_dir(environ) / "history.jsonl"


def misroutes_path(environ: Mapping[str, str] = os.environ) -> Path:
    return state_dir(environ) / "misroutes.jsonl"


def picks_path(environ: Mapping[str, str] = os.environ) -> Path:
    return state_dir(environ) / "picks.jsonl"


def build_history(path: Path | None = None) -> HistoryLog:
    return JsonlHistory(path or history_path())


def build_misroutes(path: Path | None = None) -> MisrouteLog:
    return JsonlMisroutes(path or misroutes_path())


def build_picks(path: Path | None = None) -> PickLog:
    return JsonlPicks(path or picks_path())


def build_offer_log(path: Path | None = None) -> OfferLog:
    """The offers made and taken, beside the picks (D-194)."""
    return JsonlPicks(path or picks_path())


def build_label_records() -> LabelRecords:
    """The history, picks and misroutes, read only, for the dataset (D-114)."""
    return JsonlRecords(history_path(), picks_path(), misroutes_path())


def build_dataset_sink(path: Path) -> DatasetSink:
    return JsonlDataset(path)


def build_clock() -> Clock:
    return SystemClock()


def build_scheduler(loop: asyncio.AbstractEventLoop) -> Scheduler:
    """What rings the daemon's timers (D-085): callbacks on its event loop."""
    return LoopScheduler(loop)


def timers_path(environ: Mapping[str, str] = os.environ) -> Path:
    return state_dir(environ) / "timers.json"


def build_conversations(
    effective: Effective, environ: Mapping[str, str] = os.environ
) -> Conversations | Failure:
    """The voice sessions with Claude Code (D-137): herdr hosts them, started with the
    hooks Orfeo writes into its state directory, and an index keeps them to resume."""
    program = hook_program()
    if isinstance(program, Failure):
        return program
    state = state_dir(environ)
    settings = write_settings(state, program)
    if isinstance(settings, Failure):
        return settings
    session = effective.session
    host = HerdrHost(settings=str(settings), program=(session.herdr,))
    window = TerminalWindow(
        terminal=session.terminal,
        window_class=session.window_class,
        attach=host.attach_argv,
        windows=HyprctlClients(),
        runner=SubprocessRunner(),
    )
    return Conversations(
        host=host,
        index=SqliteConversationIndex(state / "conversations.db"),
        clock=SystemClock(),
        directory=session.directory or str(Path.home()),
        privacy=effective.privacy,
        projects=session.paths,
        icons=session.pets,
        phrases=session.phrases(),
        window=window,
        show_window=session.show_window,
    )


def build_timer_store(path: Path | None = None) -> TimerStore:
    """Where the daemon's pending timers wait out a restart (D-103)."""
    return JsonTimers(path or timers_path())


def data_dir(environ: Mapping[str, str] = os.environ) -> Path:
    """`$XDG_DATA_HOME/orfeo`: what Orfeo keeps for the user, not state it can lose."""
    # The XDG spec says a relative value is invalid and must be ignored.
    data = Path(environ.get("XDG_DATA_HOME", ""))
    if not data.is_absolute():
        data = Path.home() / ".local" / "share"
    return data / "orfeo"


def todos_path(environ: Mapping[str, str] = os.environ) -> Path:
    return data_dir(environ) / "todos.db"


def build_todo_store(path: Path | None = None) -> ToDoStore:
    """The to-dos (D-200), kept as the user's records with their history: the daemon
    and `orfeo run` both write it."""
    return SqliteToDos(path or todos_path())


def memory_path(environ: Mapping[str, str] = os.environ) -> Path:
    return data_dir(environ) / "memory.db"


def build_memory(path: Path | None = None) -> MemoryStore:
    """Where each plan is kept as an episode (D-230), and the user's choices on a site
    (D-249): the daemon and `orfeo run` both write it."""
    return SqliteMemory(path or memory_path())


def without_notes(catalog: Catalog) -> Catalog:
    """`catalog` with the note intents idle (D-200): heard, they say how to turn notes
    on; no model is offered them."""
    why = "notes are off: set [notes] vault in config.toml"
    idle = {
        intent.id: why
        for intent in catalog
        if intent.action in (Meta(MetaKind.NOTE_ADD), Meta(MetaKind.NOTE_SEARCH))
    }
    return Catalog(catalog, idle={**catalog.why_idle, **idle})


def build_note_store(effective: Effective) -> NoteStore | None:
    """The vault `[notes]` names (D-200); None while it names none."""
    return None if effective.notes is None else MarkdownVault(effective.notes)


def daemon_socket(environ: Mapping[str, str] = os.environ) -> Path:
    """`$XDG_RUNTIME_DIR/orfeo/orfeo.sock`; raises `SocketUnavailableError` without one."""
    return socket_path(environ)


def build_app_client(environ: Mapping[str, str] = os.environ) -> tuple[AsyncDaemon, EventStream]:
    """Orfeo's app's way to the daemon (D-213): requests, and the event stream, which
    starts as no feedback UI's (`ui` false), so the daemon's toasts go on while it is
    open; the chat and the quick bar make it one while they are shown (D-215).
    Raises `SocketUnavailableError` without a runtime dir."""
    path = socket_path(environ)
    return AsyncDaemon(path), EventStream(path, ui=False)


# --- audio and speech (M4, D-051, D-052, D-053) -----------------------------------------


def build_model_store(environ: Mapping[str, str] = os.environ) -> ModelStore:
    return ModelStore(models_dir(environ))


@dataclass(frozen=True, slots=True)
class SpeechModels:
    transcriber: Transcriber
    detector: SpeechDetector
    warm_up: Callable[[], Failure | None]


def build_speech_models(
    device: Device = Device.CUDA, store: ModelStore | None = None
) -> SpeechModels:
    """Speech to text and voice activity from the local store. Loads nothing yet; raises
    `ModelMissingError` (naming `orfeo models pull`) when a model is not there."""
    require_runtime()
    # Imported here: onnxruntime and numpy cost ~0.2 s, which `orfeo run` should not pay.
    from orfeo.adapters.speech.onnx_asr import (  # noqa: PLC0415
        ParakeetTranscriber,
        SileroDetector,
    )

    store = build_model_store() if store is None else store
    transcriber = ParakeetTranscriber(store.require(PARAKEET), device)
    detector = SileroDetector(store.require(SILERO))

    def warm_up() -> Failure | None:
        detector.warm_up()
        return transcriber.warm_up()

    return SpeechModels(transcriber, detector, warm_up)


def build_wakeword(
    model: str | Path = DEFAULT_WAKE_WORD, store: ModelStore | None = None
) -> WakeWordDetector:
    """A wake word detector on the CPU, loaded now: a stock model by name, or the path of
    an openWakeWord classifier (e.g. one trained for "Orfeo"). Never downloads; raises
    `ModelMissingError` or `WakeModelError` instead."""
    require_runtime()
    # Imported here, like the speech models: `orfeo run` should not pay for numpy.
    from orfeo.adapters.speech.wakeword import OpenWakeWordDetector  # noqa: PLC0415

    store = build_model_store() if store is None else store
    match model:
        case Path():
            classifier = model
        case str():
            spec = WAKE_WORDS.get(model)
            if spec is None:
                stock = ", ".join(WAKE_WORDS)
                msg = f"no stock wake word {model!r} (stock: {stock}); or give an .onnx path"
                raise WakeModelError(msg)
            classifier = store.require(spec) / spec.files[0]
    return OpenWakeWordDetector(store.require(OPENWAKEWORD_FEATURES), classifier)


def wake_model(text: str) -> str | Path:
    """A stock name as is; anything that looks like a file as its path."""
    return Path(text) if text.endswith(".onnx") or "/" in text else text


def wake_model_problem(text: str, store: ModelStore | None = None) -> str | None:
    """Why `build_wakeword` would fail on this model, found without loading anything."""
    store = build_model_store() if store is None else store
    model = wake_model(text)
    match model:
        case Path():
            if not model.is_file():
                return f"wake_word.model: no wake word model at {model}"
            specs = (OPENWAKEWORD_FEATURES,)
        case str():
            spec = WAKE_WORDS.get(model)
            if spec is None:
                stock = ", ".join(WAKE_WORDS)
                return f"wake_word.model: no stock wake word {model!r} (stock: {stock})"
            specs = (OPENWAKEWORD_FEATURES, spec)
    missing = [spec for spec in specs if not store.status(spec).present]
    if missing:
        names = ", ".join(spec.name for spec in missing)
        command = pull_command(*missing)
        return f"wake_word.model: {names} not in the model store: run `{command}`"
    return None


def wakeword_factory() -> Callable[[str], WakeWordDetector]:
    """How the daemon loads the detector `wake_word.model` names, in the background."""
    return lambda model: build_wakeword(wake_model(model))


def build_microphone(source: str | None = None) -> PwRecord:
    """An `AudioSource` recording from `source`, a PipeWire node name, or the default
    source; `running` says whether pw-record is still alive."""
    return PwRecord(target=source)


def build_microphone_users() -> MicrophoneUsers:
    """Who else records from a microphone, for the wake word to pause (D-109)."""
    return PactlCaptures()


def build_focus_watch(environ: Mapping[str, str] = os.environ) -> FocusWatch | None:
    """The focused window, for the profile auto-rule (D-117); None outside Hyprland."""
    events = event_socket(environ)
    return None if events is None else HyprlandFocus(events)


def build_typer(
    paste_classes: frozenset[str] = PASTE_CLASSES, chat_classes: frozenset[str] = CHAT_CLASSES
) -> TextTyper:
    """wtype, except into remote-desktop and chat windows, which get a paste the
    clipboard history does not keep (D-054, D-108); Return into a chat window is
    Shift+Return (D-101)."""
    return WindowTyper(
        Wtype(),
        HyprctlClients(),
        WlCopy(sensitive=True),
        WlClipboardStore(),
        SubprocessRunner(),
        paste_classes=paste_classes,
        chat_classes=chat_classes,
    )


def build_clipboard() -> Clipboard:
    return WlCopy()


def build_speech(
    source: AudioSource,
    detector: SpeechDetector,
    transcriber: Transcriber,
    paste_classes: frozenset[str] = PASTE_CLASSES,
    chat_classes: frozenset[str] = CHAT_CLASSES,
) -> Speech:
    """The daemon's audio pieces around the given microphone and models. A rewrite reads
    the primary selection, typed over it or copied (D-125)."""
    primary = PrimarySelection(WlPasteText(primary=True), rewrite=True)
    return Speech(
        source=source,
        detector=detector,
        transcriber=transcriber,
        typer=build_typer(paste_classes, chat_classes),
        clipboard=build_clipboard(),
        windows=HyprctlClients(),
        selection=ReplacedSelection(HyprctlClients(), primary, paste_classes),
        primary=primary,
        store=WlClipboardStore(),
    )


def speech_factory(
    device: Device = Device.CUDA,
    paste_classes: frozenset[str] = PASTE_CLASSES,
    chat_classes: frozenset[str] = CHAT_CLASSES,
    microphone: str | None = None,
) -> SpeechFactory:
    """How `orfeo daemon` loads audio, in the background. Missing models raise there,
    and the daemon reports audio as failed instead of stopping."""

    def load() -> Speech:
        models = build_speech_models(device)
        source = build_microphone(microphone)
        return build_speech(
            source, models.detector, models.transcriber, paste_classes, chat_classes
        )

    return load
