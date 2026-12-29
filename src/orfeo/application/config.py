"""The settings in force (M6): `config.toml` with the profile and switches of `state.toml`."""

import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from orfeo.application.ports import (
    ConfigProblem,
    ConfigSource,
    ConfigStamp,
    Controls,
    Failure,
    StateStore,
)
from orfeo.domain.autoprofile import GRACE_SECONDS, AutoProfile, Focus, RuleState
from orfeo.domain.browser import Browser, BrowserKey
from orfeo.domain.catalog import Catalog
from orfeo.domain.config import (
    DEFAULT_PROFILE,
    Config,
    Effective,
    Settings,
    State,
    apply_state,
    profile_phrases,
    resolve,
)
from orfeo.domain.errors import OrfeoError
from orfeo.domain.language import Language
from orfeo.domain.notes import NotesSettings
from orfeo.domain.plugins import (
    Plugin,
    PluginSettings,
    Setting,
    bearer_problems,
    plugin_refusals,
    secret_problems,
)
from orfeo.domain.projects import SessionSettings
from orfeo.domain.providers import LayerSettings, Privacy, Provider, is_reference
from orfeo.domain.scenes import Scene, scene_matches, scene_phrases
from orfeo.domain.search import SearchSettings
from orfeo.domain.voice import Engine, voice_of
from orfeo.domain.web import Web


class ConfigLoadError(OrfeoError):
    def __init__(self, problems: Sequence[ConfigProblem]) -> None:
        super().__init__("\n".join(str(p) for p in problems))
        self.problems: tuple[ConfigProblem, ...] = tuple(problems)


def load_config(source: ConfigSource) -> Config:
    """The user's config; raises `ConfigLoadError` with every problem in it."""
    match source.load():
        case Config() as config:
            return config
        case problems:
            raise ConfigLoadError(problems)


def load_state(states: StateStore) -> tuple[State, Failure | None]:
    """The saved state, or the default one and why the saved one cannot be used: a
    broken `state.toml` must never keep Orfeo from starting."""
    match states.load():
        case State() as state:
            return state, None
        case failure:
            return State(), failure


def load_settings(source: ConfigSource, states: StateStore) -> Effective:
    """The settings in force. A bad config raises `ConfigLoadError`; a bad state or a
    profile that is gone only adds to `Effective.problems`."""
    config = load_config(source)
    state, failure = load_state(states)
    return _effective(config, state, failure)


def _effective(config: Config, state: State, failure: Failure | None) -> Effective:
    effective = apply_state(config, state)
    if failure is None:
        return effective
    return replace(effective, problems=(str(failure), *effective.problems))


class ProfileNames:
    """The profiles of `config.toml`, as a `ValueSource` for `profile_set`, read when
    asked. A config with problems offers only `default`: `orfeo run` cannot switch
    profiles anyway, and `orfeo match` should still work."""

    def __init__(self, source: ConfigSource) -> None:
        self._source: ConfigSource = source

    def values(self) -> Mapping[str, str]:
        config = config_or_none(self._source)
        return profile_phrases((DEFAULT_PROFILE,) if config is None else config.names)


class OutputNames:
    """`[audio.outputs]` as the `ValueSource` of `audio_output_switch` (D-075): each
    spoken name mapped to the piece of the output's name it stands for. `config` gives
    the config in force, or None when it has problems."""

    def __init__(self, config: Callable[[], Config | None]) -> None:
        self._config: Callable[[], Config | None] = config

    def values(self) -> Mapping[str, str]:
        config = self._config()
        return {} if config is None else dict(config.outputs)


class SceneNames:
    """The scenes in force as the `ValueSource` of `scene_set` (D-112): each way a scene
    is said, mapped to its name. A config with problems offers the built-in scenes."""

    def __init__(self, config: Callable[[], Config | None]) -> None:
        self._config: Callable[[], Config | None] = config

    def values(self) -> Mapping[str, str]:
        config = self._config()
        return scene_phrases((Config() if config is None else config).scene_table)


class ProjectNames:
    """`[session.projects]` as the `ValueSource` of `session_open` (D-137): each way a
    project is said, mapped to its name. A config with problems offers none."""

    def __init__(self, config: Callable[[], Config | None]) -> None:
        self._config: Callable[[], Config | None] = config

    def values(self) -> Mapping[str, str]:
        config = self._config()
        return {} if config is None else config.session.phrases()


def config_or_none(source: ConfigSource) -> Config | None:
    """The config as it is now, or None when it has problems."""
    match source.load():
        case Config() as config:
            return config
        case _:
            return None


class LiveSettings:
    """The daemon's settings while it runs: the config it read, the state it keeps, and
    the settings they give. It is the `Controls` of the profile, wake-word, voice and
    sounds meta intents and the `ValueSource` of profile names. A change is saved to
    `state.toml` first and adopted only once saved; config.toml is never written.

    It also follows the profile auto-rule (D-117): fed the focused window, it puts the
    rule's profile in force over the one chosen, in memory only. state.toml keeps the
    profile chosen by voice, CLI or scene, which is what comes back when the window
    goes. The rule in force is the chosen profile's. A manual switch overrules it until
    its window stops matching. `clock` is monotonic seconds, for the `grace`.

    Thread-safe: the executor calls it from a worker thread.
    """

    def __init__(
        self,
        source: ConfigSource,
        states: StateStore,
        clock: Callable[[], float] = time.monotonic,
        grace: float = GRACE_SECONDS,
    ) -> None:
        """Loads both files; raises `ConfigLoadError` for a bad config."""
        self._source: ConfigSource = source
        self._states: StateStore = states
        self._clock: Callable[[], float] = clock
        self._grace: float = grace
        self._lock: threading.Lock = threading.Lock()
        config = load_config(source)
        state, failure = load_state(states)
        self._config: Config = config
        self._state: State = state
        self._failure: Failure | None = failure
        self._focus: Focus | None = None
        self._rule: RuleState = RuleState()
        self._effective: Effective = self._compute()

    @property
    def effective(self) -> Effective:
        with self._lock:
            return self._effective

    @property
    def config(self) -> Config:
        """The config read at start or at the last good reload."""
        with self._lock:
            return self._config

    @property
    def names(self) -> tuple[str, ...]:
        with self._lock:
            return self._config.names

    @property
    def rule_wait(self) -> float | None:
        """How many seconds from now `rule_due` should be called, when the auto-rule's
        grace ends; None when no grace is running."""
        with self._lock:
            until = self._rule.until
            return None if until is None else max(0.0, until - self._clock())

    def values(self) -> Mapping[str, str]:
        return profile_phrases(self.names)

    def scene(self, name: str) -> Scene | None:
        """A scene in force, built in or written (D-112): the `Scenes` of `scene_set`."""
        return self.config.scene_table.get(name)

    def set_wake_word(self, *, enabled: bool) -> Failure | None:
        with self._lock:
            return self._adopt(replace(self._state, wake_word=enabled))

    def set_voice(self, *, enabled: bool) -> Failure | None:
        with self._lock:
            return self._adopt(replace(self._state, tts=enabled))

    def set_sounds(self, *, enabled: bool) -> Failure | None:
        with self._lock:
            return self._adopt(replace(self._state, earcons=enabled))

    def set_profile(self, name: str) -> Failure | None:
        """Switching profile also drops the wake-word, voice and sounds switches said
        earlier: a profile that turns the wake word off (gaming) must turn it off, and
        so with the others (D-142). It overrules the auto-rule."""
        with self._lock:
            if name not in self._config.names:
                known = ", ".join(self._config.names)
                return Failure(f"no profile {name!r} in the config (known: {known})")
            return self._adopt(State(profile=name), overrule=True)

    def focused(self, focus: Focus | None) -> None:
        """The window that has the focus now, None for none: the auto-rule may put its
        profile in force, or start the grace before the chosen one comes back."""
        with self._lock:
            self._focus = focus
            self._follow()

    def rule_due(self) -> None:
        """The grace may be over: the chosen profile comes back if the window has not."""
        with self._lock:
            self._rule = self._rule.due(self._clock())
            self._effective = self._compute()

    def reload(self) -> Sequence[ConfigProblem] | None:
        """Read both files again. A bad config changes nothing and returns its problems;
        a bad state is ignored, as at start. The auto-rule is looked at again, since its
        classes or profile may have changed."""
        with self._lock:
            match self._source.load():
                case Config() as config:
                    pass
                case problems:
                    return problems
            state, failure = load_state(self._states)
            self._config, self._state, self._failure = config, state, failure
            self._follow()
            return None

    def _follow(self) -> None:
        rule = self._chosen_rule()
        self._rule = self._rule.seen(rule, self._focus, self._clock(), self._grace)
        self._effective = self._compute()

    def _chosen_rule(self) -> AutoProfile:
        return resolve(self._config, self._state.profile).settings.auto_profile

    def _compute(self) -> Effective:
        held = self._rule.held
        if held is None or held == self._state.profile or held not in self._config.names:
            return _effective(self._config, self._state, self._failure)
        effective = _effective(self._config, replace(self._state, profile=held), self._failure)
        return replace(effective, auto=True)

    def _adopt(self, state: State, *, overrule: bool = False) -> Failure | None:
        if (failure := self._states.save(state)) is not None:
            return failure
        self._state, self._failure = state, None
        if overrule:
            self._rule = self._rule.overruled()
        self._effective = self._compute()
        return None


QUIET_SECONDS = 0.5
"""How long the config files must stay as they are before an edit is taken: an editor's
save is a burst (a temporary file, a rename, a chmod), and a reload per step would read
a half-saved file and warn about it."""


class EditWatch:
    """Tells when the config files were edited and have settled (D-113): fed a stamp of
    the files and the time on each look, it says yes once per edit, when a stamp other
    than the last one taken has held for `quiet` seconds."""

    def __init__(self, taken: ConfigStamp, quiet: float = QUIET_SECONDS) -> None:
        self._taken: ConfigStamp = taken
        self._quiet: float = quiet
        self._pending: ConfigStamp | None = None
        self._since: float = 0.0

    def taken(self, stamp: ConfigStamp) -> None:
        """The files as they stand were taken already, by a reload the daemon ran itself
        for a change it wrote (D-211): no edit to tell."""
        self._taken, self._pending = stamp, None

    def seen(self, stamp: ConfigStamp, now: float) -> bool:
        if stamp == self._taken:
            self._pending = None
            return False
        if stamp != self._pending:
            self._pending, self._since = stamp, now
            return False
        if now - self._since < self._quiet:
            return False
        self._taken, self._pending = stamp, None
        return True


def settings_lines(settings: Settings) -> list[tuple[str, str]]:
    """Every setting as `config.toml` names it, with its value as TOML would write it."""
    wake_word = settings.wake_word
    phrases = [
        (f"wake_word.phrases.{language}", _list(said))
        for language, said in sorted(wake_word.phrases.items())
    ]
    return [
        ("wake_word.enabled", _bool(wake_word.enabled)),
        ("wake_word.model", _string(wake_word.model)),
        ("wake_word.threshold", str(wake_word.threshold)),
        *phrases,
        ("wake_word.follow_up_seconds", str(wake_word.follow_up_seconds)),
        ("stt.device", _string(settings.stt.device)),
        ("earcons", _bool(settings.earcons)),
        ("dictation.paste_classes", _list(sorted(settings.dictation.paste_classes))),
        ("dictation.latch_idle_seconds", str(settings.dictation.latch_idle_seconds)),
        ("dictation.clean.classes", _list(sorted(settings.dictation.clean_classes))),
        ("dictation.chat.classes", _list(sorted(settings.dictation.chat_classes))),
        *_layer_lines("layers.slot", settings.slot),
        *_layer_lines("layers.agent", settings.agent),
        ("layers.agent.deny", _list(sorted(settings.tools.deny))),
        ("layers.agent.tools", _list(sorted(settings.tools.plugins))),
        *_layer_lines("layers.text", settings.text),
        *_layer_lines("layers.vision", settings.vision),
        *_layer_lines("layers.reader", settings.reader),
        ("tts.enabled", _bool(settings.tts.enabled)),
        ("tts.when", _string(settings.tts.when)),
        *(
            (f"tts.voices.{language}", f"{_string(voice)} ({_engine(voice, settings.tts.remote)})")
            for language, voice in sorted(settings.tts.voices.items())
        ),
        *_tts_lines(settings.tts.remote),
        *_rule_lines(settings.auto_profile),
    ]


def _rule_lines(rule: AutoProfile) -> list[tuple[str, str]]:
    if not rule.active or rule.profile is None:
        return [("auto_profile", "off (no classes)")]
    return [
        ("auto_profile.profile", _string(rule.profile)),
        ("auto_profile.classes", _list(rule.classes)),
    ]


def _engine(voice: str, remote: LayerSettings) -> str:
    """Which engine says `voice` (D-099): the one it names, else the provider, else
    Kokoro. The settings were checked, so the voice reads."""
    engine = voice_of(voice).engine
    if engine is None and remote.active:
        return f"provider {remote.provider}"
    return engine or Engine.KOKORO


def _tts_lines(remote: LayerSettings) -> list[tuple[str, str]]:
    if remote.provider is None or remote.model is None:
        return [("tts.provider", "none (voices are made on this machine)")]
    return [
        ("tts.provider", _string(remote.provider)),
        ("tts.model", _string(remote.model)),
        ("tts.timeout_seconds", str(remote.timeout_seconds)),
    ]


def _layer_lines(prefix: str, layer: LayerSettings) -> list[tuple[str, str]]:
    if layer.provider is None or layer.model is None:
        return [(f"{prefix}", "off (no provider)")]
    return [
        (f"{prefix}.provider", _string(layer.provider)),
        (f"{prefix}.model", _string(layer.model)),
        (f"{prefix}.timeout_seconds", str(layer.timeout_seconds)),
        (f"{prefix}.enabled", _bool(layer.enabled)),
        # The chain in the order it is tried (D-095); the timeout bounds all of it.
        (f"{prefix}.fallback", _list([str(entry) for entry in layer.fallback])),
    ]


def provider_lines(providers: Mapping[str, Provider]) -> list[tuple[str, str]]:
    """Each provider's protocol, address and trust. The key's reference is shown, never
    a key: config.toml holds only references."""
    lines: list[tuple[str, str]] = []
    for name, provider in sorted(providers.items()):
        where = f"providers.{name}"
        lines.extend(
            [
                (f"{where}.kind", _string(provider.kind)),
                (f"{where}.base_url", _string(provider.base_url)),
                (f"{where}.trust", _string(provider.trust)),
            ]
        )
        if provider.api_key is not None:
            lines.append((f"{where}.api_key", _string(provider.api_key)))
        if provider.keep_alive is not None:
            lines.append((f"{where}.keep_alive", _string(provider.keep_alive)))
        if provider.unit is not None:
            lines.append((f"{where}.unit", _string(f"orfeo-llm@{provider.unit}")))
    return lines


def scene_lines(scenes: Mapping[str, Scene]) -> list[tuple[str, str]]:
    """Each scene in force: its profile, its steps in order, and how it is said."""
    lines: list[tuple[str, str]] = []
    for name, scene in sorted(scenes.items()):
        where = f"scenes.{name}"
        profile = (
            "none (keeps the one in force)" if scene.profile is None else _string(scene.profile)
        )
        lines.extend(
            [
                (f"{where}.profile", profile),
                (f"{where}.steps", _list([str(step) for step in scene.steps])),
                (f"{where}.phrases", _list(scene.said)),
            ]
        )
    return lines


def scene_problems(scenes: Mapping[str, Scene], catalog: Catalog) -> list[str]:
    """What a scene's steps would fail on, checked before any runs it: a red or meta
    intent, slot values it does not take. A step `catalog` does not hold is skipped, since
    it may be a plugin's, checked when the scene runs."""
    problems: list[str] = []
    for name, scene in sorted(scenes.items()):
        known = tuple(step for step in scene.steps if step.intent in catalog)
        if not known:
            continue
        found = scene_matches(replace(scene, steps=known), catalog, Language.ES)
        if isinstance(found, list):
            problems.extend(f"scenes.{name}.steps: {problem}" for problem in found)
    return problems


def output_lines(outputs: Mapping[str, str]) -> list[tuple[str, str]]:
    """Each spoken output name and the piece of the output's name it stands for."""
    return [
        (f"audio.outputs.{_string(said)}", _string(part)) for said, part in sorted(outputs.items())
    ]


def web_lines(web: Web) -> list[tuple[str, str]]:
    """Where a spoken search goes, always shown since it leaves the machine (D-082), and
    each site said by name with its URL."""
    sites = [
        (f"web.sites.{_string(name)}", _string(url)) for name, url in sorted(web.sites.items())
    ]
    return [("web.search_url", _string(web.search_url)), *sites]


def search_lines(search: SearchSettings | None) -> list[tuple[str, str]]:
    """Where a web lookup's query goes, always shown since it may leave the machine
    (D-127)."""
    if search is None:
        return [("search", "off (no [search]: nothing is looked up)")]
    return [
        ("search.kind", _string(search.kind)),
        ("search.base_url", _string(search.base_url)),
        ("search.trust", _string(search.trust)),
        ("search.timeout_seconds", str(search.timeout_seconds)),
        ("search.results", str(search.results)),
        *((f"search.locales.{language}", _string(locale)) for language, locale in search.locales),
    ]


def session_lines(session: SessionSettings) -> list[tuple[str, str]]:
    """Where a voice session starts without a project, and each project with its
    directory and how it is said (D-137)."""
    directory = "home" if session.directory is None else _string(session.directory)
    lines = [
        ("session.directory", directory),
        ("session.herdr", _string(session.herdr)),
        ("session.terminal", _list(session.terminal)),
        ("session.window_class", _string(session.window_class)),
        ("session.show_window", _bool(session.show_window)),
    ]
    for project in sorted(session.projects, key=lambda project: project.name):
        where = f"session.projects.{project.name}"
        lines.extend(
            [
                (f"{where}.path", _string(project.path)),
                (f"{where}.say", _list(project.said)),
                (f"{where}.icon", _string(project.pet)),
            ]
        )
    return lines


def notes_lines(notes: NotesSettings | None) -> list[tuple[str, str]]:
    """The vault notes are written into, and where in it (D-200)."""
    if notes is None:
        return [("notes", "off (no [notes] vault: nothing is noted)")]
    return [
        ("notes.vault", _string(notes.vault)),
        ("notes.folder", _string(notes.folder)),
        ("notes.search", _list(notes.search)),
        ("notes.tags", _list(notes.tags)),
    ]


type Declared = Plugin | Sequence[str] | None
"""An enabled directory's `plugin.toml`: the plugin, its problems, or None without one."""


def plugin_lines(
    declared: Sequence[tuple[str, Declared]],
    privacy: Privacy,
    settings: PluginSettings | None = None,
    available: Mapping[str, str] | None = None,
) -> tuple[list[tuple[str, str]], list[str]]:
    """Each enabled plugin, how far its handlers send data, always shown since it may
    leave the machine (D-134), its MCP server and whether its intents may call it now,
    as `available` says by plugin (D-181), and the settings it is given, as JSON
    (D-153); and the problems: a `plugin.toml` that does not read, a plugin the privacy
    policy refuses, whose handlers will not run, and settings no enabled plugin is
    given."""
    settings = {} if settings is None else settings
    available = {} if available is None else available
    lines = [("plugins.enabled", _list([path for path, _ in declared]))]
    problems: list[str] = []
    names = {found.name for _, found in declared if isinstance(found, Plugin)}
    for path, found in declared:
        match found:
            case None:
                lines.append((f"plugins.{_string(path)}", "manifests only (no plugin.toml)"))
            case Plugin() as plugin:
                where = f"plugins.{plugin.name}"
                refusals = plugin_refusals(plugin, privacy)
                reaches = _string(plugin.reaches)
                lines.extend(
                    [
                        (f"{where}.root", _string(path)),
                        (f"{where}.reaches", f"{reaches} (refused)" if refusals else reaches),
                        (f"{where}.sends", _list(plugin.kinds)),
                    ]
                )
                if plugin.mcp is not None:
                    scopes = f" {_list(plugin.mcp.scopes)}" if plugin.mcp.scopes else ""
                    if plugin.mcp.token is not None:
                        # The key whose reference it is, shown among the settings (D-161).
                        scopes = f": plugins.config.{plugin.name}.{plugin.mcp.token}"
                    lines.append(
                        (f"{where}.mcp", f"{_string(plugin.mcp.url)} ({plugin.mcp.auth}{scopes})")
                    )
                    if (state := available.get(plugin.name)) is not None:
                        lines.append((f"{where}.mcp.available", state))
                problems.extend(
                    f"{where}: {refusal}; its handlers will not run" for refusal in refusals
                )
                table = settings.get(plugin.name, {})
                problems.extend(
                    f"{problem}; its handlers will not run"
                    for problem in secret_problems(plugin, table)
                )
                problems.extend(
                    f"{problem}; its tools will not be called"
                    for problem in bearer_problems(plugin, table)
                )
                lines.extend(
                    (f"{where}.config.{key}", _setting(plugin, key, value))
                    for key, value in table.items()
                )
            case reported:
                lines.append((f"plugins.{_string(path)}", "plugin.toml has problems"))
                problems.extend(reported)
    problems.extend(
        f"plugins.config.{name}: no enabled plugin is named {name!r}; it is given to none"
        for name in settings
        if name not in names
    )
    return lines, problems


def _setting(plugin: Plugin, key: str, value: Setting) -> str:
    """A setting as the plugin reads it, in JSON; under a key it declares secret
    (D-161), the reference marked, and never a value written in its place."""
    if key not in plugin.secrets:
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and is_reference(value):
        return f"{json.dumps(value)} (secret)"
    return "(secret)"


def browser_lines(browsers: Mapping[str, Browser]) -> list[tuple[str, str]]:
    """Each window class taken for a browser, built in or written, with its engine and
    the keys it presses instead of the engine's (D-089)."""
    lines: list[tuple[str, str]] = []
    for window_class, browser in sorted(browsers.items()):
        where = f"browsers.{_string(window_class)}"
        lines.append((f"{where}.engine", _string(browser.engine)))
        if browser.tab_mods is not None:
            lines.append((f"{where}.keys.{BrowserKey.TAB_GO}", _string("+".join(browser.tab_mods))))
        lines.extend(
            (f"{where}.keys.{key}", _string(str(shortcut)))
            for key, shortcut in sorted(browser.keys.items())
        )
    return lines


def _bool(value: bool) -> str:  # noqa: FBT001 - a value to show, not a flag
    return "true" if value else "false"


def _string(value: str) -> str:
    return f'"{value}"'


def _list(values: Sequence[str]) -> str:
    return f"[{', '.join(_string(value) for value in values)}]"


class Refusal(Protocol):
    """Why a switch to `enabled` cannot be made now, or None."""

    def __call__(self, *, enabled: bool) -> str | None: ...


def _never(*, enabled: bool) -> str | None:
    """A `Refusal` that refuses nothing."""
    _ = enabled
    return None


@dataclass(frozen=True, slots=True)
class Guarded:
    """`Controls` that refuse a switch the daemon could not carry out, rather than save
    it and leave it failed: the wake word on without a microphone (`missing` says why
    audio is unusable, or None), the voice on without an engine, the earcons against
    what the command line pinned or without the sounds written (D-142). `voiceless`
    and `soundless` say why the switch asked for cannot be made, or None."""

    controls: Controls
    missing: Callable[[], str | None]
    voiceless: Refusal = _never
    soundless: Refusal = _never

    def set_wake_word(self, *, enabled: bool) -> Failure | None:
        if enabled and (why := self.missing()) is not None:
            return Failure(f"no microphone: {why}")
        return self.controls.set_wake_word(enabled=enabled)

    def set_voice(self, *, enabled: bool) -> Failure | None:
        if (why := self.voiceless(enabled=enabled)) is not None:
            return Failure(why)
        return self.controls.set_voice(enabled=enabled)

    def set_sounds(self, *, enabled: bool) -> Failure | None:
        if (why := self.soundless(enabled=enabled)) is not None:
            return Failure(why)
        return self.controls.set_sounds(enabled=enabled)

    def set_profile(self, name: str) -> Failure | None:
        return self.controls.set_profile(name)
