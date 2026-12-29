"""The shape of `config.toml` and `state.toml`. Only the shape: invariants live in the
domain. Strict, since TOML already has types: `earcons = "yes"` is an error, not True."""

from datetime import date, time
from pathlib import Path
from typing import ClassVar, Literal, cast

from pydantic import BaseModel, ConfigDict, field_validator

from orfeo.domain.audio import Device
from orfeo.domain.browser import Browser, Engine, browser_from, browser_table
from orfeo.domain.config import (
    DEFAULT_PROFILE,
    AutoProfilePatch,
    LayerPatch,
    Patch,
    State,
    TtsPatch,
    WakeWordPatch,
)
from orfeo.domain.errors import ConfigError
from orfeo.domain.language import Language
from orfeo.domain.notes import DEFAULT_FOLDER, DEFAULT_SEARCH, DEFAULT_TAGS, NotesSettings
from orfeo.domain.plugins import Setting
from orfeo.domain.projects import TERMINAL, WINDOW_CLASS, Project, SessionSettings
from orfeo.domain.providers import (
    DataKind,
    Privacy,
    Provider,
    ProviderKind,
    Trust,
    parse_fallback,
    unit_problems,
)
from orfeo.domain.scenes import Scene, SceneStep
from orfeo.domain.search import (
    DEFAULT_ENGINE_URL,
    DEFAULT_RESULTS,
    SEARCH_TIMEOUT_SECONDS,
    SearchKind,
    SearchSettings,
)
from orfeo.domain.voice import Speak
from orfeo.domain.web import DEFAULT_SEARCH_URL, Web

type TrustName = Literal["local", "lan", "cloud"]
type EngineName = Literal["gecko", "chromium"]


class _Strict(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)


class WakeWordDoc(_Strict):
    enabled: bool | None = None
    model: str | None = None
    threshold: float | None = None
    phrases: dict[Literal["es", "en"], list[str]] = {}
    follow_up_seconds: float | None = None
    pause_for_apps: bool | None = None
    ignore_apps: list[str] | None = None

    def to_patch(self) -> WakeWordPatch:
        return WakeWordPatch(
            enabled=self.enabled,
            model=self.model,
            threshold=self.threshold,
            phrases={Language(lang): tuple(said) for lang, said in self.phrases.items()},
            follow_up_seconds=self.follow_up_seconds,
            pause_for_apps=self.pause_for_apps,
            ignore_apps=None if self.ignore_apps is None else tuple(self.ignore_apps),
        )


class SttDoc(_Strict):
    device: Literal["cuda", "cpu"] | None = None


class CleanDoc(_Strict):
    classes: list[str] | None = None


class ChatDoc(_Strict):
    classes: list[str] = []


class DictationDoc(_Strict):
    paste_classes: list[str] | None = None
    latch_idle_seconds: float | None = None
    clean: CleanDoc = CleanDoc()
    chat: ChatDoc = ChatDoc()


class LayerDoc(_Strict):
    provider: str | None = None
    model: str | None = None
    timeout_seconds: float | None = None
    enabled: bool | None = None
    fallback: list[str] | None = None
    """`"provider:model"` entries, tried in order when the provider fails (D-095)."""

    def to_patch(self) -> LayerPatch:
        fallback = None if self.fallback is None else tuple(map(parse_fallback, self.fallback))
        return LayerPatch(self.provider, self.model, self.timeout_seconds, self.enabled, fallback)


class AgentLayerDoc(LayerDoc):
    deny: list[str] | None = None
    """Built-in intents `act` may not run (D-116)."""
    tools: list[str] | None = None
    """Plugin intents `act` may run (D-116)."""


class LayersDoc(_Strict):
    slot: LayerDoc = LayerDoc()
    agent: AgentLayerDoc = AgentLayerDoc()
    text: LayerDoc = LayerDoc()
    vision: LayerDoc = LayerDoc()
    reader: LayerDoc = LayerDoc()


class TtsDoc(_Strict):
    enabled: bool | None = None
    when: Literal["always", "without_ui"] | None = None
    voices: dict[Literal["es", "en"], str] = {}
    provider: str | None = None
    model: str | None = None
    timeout_seconds: float | None = None

    def to_patch(self) -> TtsPatch:
        return TtsPatch(
            enabled=self.enabled,
            when=None if self.when is None else Speak(self.when),
            voices={Language(lang): voice for lang, voice in self.voices.items()},
            remote=LayerPatch(self.provider, self.model, self.timeout_seconds),
        )


class AutoProfileDoc(_Strict):
    profile: str | None = None
    classes: list[str] | None = None

    def to_patch(self) -> AutoProfilePatch:
        classes = None if self.classes is None else tuple(self.classes)
        return AutoProfilePatch(self.profile, classes)


class SettingsDoc(_Strict):
    """What the top of the file or one profile may set."""

    wake_word: WakeWordDoc = WakeWordDoc()
    stt: SttDoc = SttDoc()
    earcons: bool | None = None
    dictation: DictationDoc = DictationDoc()
    layers: LayersDoc = LayersDoc()
    tts: TtsDoc = TtsDoc()
    auto_profile: AutoProfileDoc = AutoProfileDoc()

    def to_patch(self) -> Patch:
        classes = self.dictation.paste_classes
        cleaned = self.dictation.clean.classes
        return Patch(
            wake_word=self.wake_word.to_patch(),
            stt_device=None if self.stt.device is None else Device(self.stt.device),
            earcons=self.earcons,
            paste_classes=None if classes is None else frozenset(classes),
            latch_idle_seconds=self.dictation.latch_idle_seconds,
            clean_classes=None if cleaned is None else frozenset(cleaned),
            chat_classes=frozenset(self.dictation.chat.classes),
            slot=self.layers.slot.to_patch(),
            agent=self.layers.agent.to_patch(),
            agent_deny=_names(self.layers.agent.deny),
            agent_tools=_names(self.layers.agent.tools),
            text=self.layers.text.to_patch(),
            vision=self.layers.vision.to_patch(),
            reader=self.layers.reader.to_patch(),
            tts=self.tts.to_patch(),
            auto_profile=self.auto_profile.to_patch(),
        )


def _names(names: list[str] | None) -> frozenset[str] | None:
    return None if names is None else frozenset(name.strip() for name in names)


class ProviderDoc(_Strict):
    kind: Literal["openai", "ollama", "anthropic"]
    base_url: str
    trust: TrustName
    api_key: str | None = None
    keep_alive: str | None = None
    num_ctx: int | None = None
    unit: str | None = None

    def to_provider(self, name: str) -> Provider:
        """Raises `ConfigError` with every problem of this provider."""
        return Provider(
            name=name,
            kind=ProviderKind(self.kind),
            base_url=self.base_url,
            trust=Trust(self.trust),
            api_key=self.api_key,
            keep_alive=self.keep_alive,
            num_ctx=self.num_ctx,
            unit=self.unit,
        )


class MaxTrustDoc(_Strict):
    audio: TrustName | None = None
    screenshot: TrustName | None = None
    transcript: TrustName | None = None
    clipboard: TrustName | None = None
    desktop: TrustName | None = None
    search: TrustName | None = None
    plugin: TrustName | None = None
    session: TrustName | None = None


class PrivacyDoc(_Strict):
    max_trust: MaxTrustDoc = MaxTrustDoc()

    def to_privacy(self) -> Privacy:
        caps = Privacy().max_trust
        given = self.max_trust.model_dump(exclude_none=True)
        return Privacy({kind: Trust(given.get(kind.value, caps[kind])) for kind in DataKind})


class AudioDoc(_Strict):
    outputs: dict[str, str] = {}
    source: str | None = None


class WebDoc(_Strict):
    search_url: str = DEFAULT_SEARCH_URL
    sites: dict[str, str] = {}

    def to_web(self) -> Web:
        """Raises `ConfigError` with every problem of `[web]`."""
        return Web(self.search_url, self.sites)


class SearchDoc(_Strict):
    """`[search]` (D-127): its presence turns web lookups on."""

    kind: Literal["searxng"] = "searxng"
    base_url: str = DEFAULT_ENGINE_URL
    trust: TrustName = "local"
    timeout_seconds: float = SEARCH_TIMEOUT_SECONDS
    results: int = DEFAULT_RESULTS
    locales: dict[Literal["es", "en"], str] = {}

    def to_search(self) -> SearchSettings:
        """Raises `ConfigError` with every problem of `[search]`."""
        try:
            return SearchSettings(
                kind=SearchKind(self.kind),
                base_url=self.base_url,
                trust=Trust(self.trust),
                timeout_seconds=self.timeout_seconds,
                results=self.results,
                locales=tuple(sorted((Language(lang), loc) for lang, loc in self.locales.items())),
            )
        except ConfigError as error:
            raise ConfigError([f"search.{problem}" for problem in error.problems]) from error


class ProjectDoc(_Strict):
    """A `[session.projects]` entry said otherwise than by its name; a bare path needs
    none."""

    path: str
    say: list[str] = []
    icon: str | None = None


class SessionDoc(_Strict):
    """`[session]` (D-137). `~` is the home directory, here and in a project's path; a
    relative path is left as written, for the domain to refuse."""

    directory: str | None = None
    projects: dict[str, str | ProjectDoc] = {}
    herdr: str = "herdr"
    terminal: list[str] = list(TERMINAL)
    window_class: str = WINDOW_CLASS
    show_window: bool = False

    def to_session(self) -> SessionSettings:
        """Raises `ConfigError` with every problem of `[session]`."""
        problems: list[str] = []
        projects: list[Project] = []
        for name, doc in self.projects.items():
            path, say, icon = (
                (doc, [], None) if isinstance(doc, str) else (doc.path, doc.say, doc.icon)
            )
            try:
                projects.append(Project(name=name, path=_home(path), say=tuple(say), icon=icon))
            except ConfigError as error:
                problems.extend(f"session.projects.{name}: {p}" for p in error.problems)
        directory = None if self.directory is None else _home(self.directory)
        try:
            herdr = _home(self.herdr) if self.herdr.startswith("~") else self.herdr
            session = SessionSettings(
                directory,
                tuple(projects),
                herdr,
                tuple(self.terminal),
                self.window_class,
                show_window=self.show_window,
            )
        except ConfigError as error:
            problems.extend(f"session.{problem}" for problem in error.problems)
            raise ConfigError(problems) from error
        if problems:
            raise ConfigError(problems)
        return session


class NotesDoc(_Strict):
    """`[notes]` (D-200): its `vault` turns notes on. `~` is the home directory there; a
    relative path is left as written, for the domain to refuse."""

    vault: str | None = None
    folder: str = DEFAULT_FOLDER
    search: list[str] = list(DEFAULT_SEARCH)
    tags: list[str] = list(DEFAULT_TAGS)

    def to_notes(self) -> NotesSettings | None:
        """None without a `vault`; raises `ConfigError` with every problem of `[notes]`."""
        if self.vault is None:
            return None
        try:
            return NotesSettings(
                vault=_home(self.vault),
                folder=self.folder,
                search=tuple(self.search),
                tags=tuple(self.tags),
            )
        except ConfigError as error:
            raise ConfigError([f"notes.{problem}" for problem in error.problems]) from error


def _home(path: str) -> str:
    """`path` with a leading `~` as the home directory; an empty one stays empty, for the
    domain to report."""
    return str(Path(path).expanduser()) if path.strip() else path


class PluginsDoc(_Strict):
    enabled: list[str] = []
    config: dict[str, dict[str, Setting]] = {}
    """`[plugins.config.<name>]` (D-153): plain TOML data, a date or time refused here."""

    @field_validator("config", mode="before")
    @classmethod
    def _plain(cls, value: object) -> object:
        # Without this, one date is six errors, one per kind of value it is not.
        if dated := sorted(_dated(value, "")):
            raise ValueError(f"a date or time is not a plugin setting: {', '.join(dated)}")
        return value


def _dated(value: object, where: str) -> list[str]:
    """Where in raw TOML data a date or a time is."""
    if isinstance(value, date | time):
        return [where]
    table: dict[object, object] = {}
    if isinstance(value, dict):
        table = cast("dict[object, object]", value)
    elif isinstance(value, list):
        table = dict(enumerate(cast("list[object]", value)))
    return [
        found for key, item in table.items() for found in _dated(item, f"{where}.{key}".strip("."))
    ]


class BrowserDoc(_Strict):
    """A `[browsers]` entry with keys of its own; a bare engine name needs none."""

    engine: EngineName
    keys: dict[str, str] = {}


class StepDoc(_Strict):
    """A scene's step with slot values; a bare intent id needs none."""

    intent: str
    slots: dict[str, int | str] = {}


class SceneDoc(_Strict):
    profile: str | None = None
    steps: list[str | StepDoc] = []
    phrases: list[str] = []

    def to_scene(self, name: str) -> Scene:
        """Raises `ConfigError` with every problem of this scene."""
        steps = tuple(
            SceneStep(step) if isinstance(step, str) else SceneStep(step.intent, step.slots)
            for step in self.steps
        )
        return Scene(name=name, profile=self.profile, steps=steps, phrases=tuple(self.phrases))


class ConfigDoc(SettingsDoc):
    """The whole file. `audio`, `web`, `search`, `session` and `notes` are here, not in
    `SettingsDoc`: no profile changes them."""

    profiles: dict[str, SettingsDoc] = {}
    providers: dict[str, ProviderDoc] = {}
    privacy: PrivacyDoc = PrivacyDoc()
    audio: AudioDoc = AudioDoc()
    web: WebDoc = WebDoc()
    browsers: dict[str, EngineName | BrowserDoc] = {}
    scenes: dict[str, SceneDoc] = {}
    plugins: PluginsDoc = PluginsDoc()
    search: SearchDoc | None = None
    session: SessionDoc = SessionDoc()
    notes: NotesDoc = NotesDoc()

    def to_scenes(self) -> tuple[dict[str, Scene], list[str]]:
        """`[scenes]` as written, and every problem of each: the scenes that are fine
        are returned too, for the config to check what it can of them."""
        scenes: dict[str, Scene] = {}
        problems: list[str] = []
        for name, doc in self.scenes.items():
            try:
                scenes[name] = doc.to_scene(name)
            except ConfigError as error:
                problems.extend(f"scenes.{name}: {problem}" for problem in error.problems)
        return scenes, problems

    def to_browsers(self) -> dict[str, Browser]:
        """`[browsers]` over the built-in ones; raises `ConfigError` with every problem."""
        written: dict[str, Browser] = {}
        problems: list[str] = []
        for window_class, doc in self.browsers.items():
            engine, keys = (doc, {}) if isinstance(doc, str) else (doc.engine, doc.keys)
            try:
                written[window_class] = browser_from(Engine(engine), keys)
            except ConfigError as error:
                problems.extend(f"browsers.{window_class}.{p}" for p in error.problems)
        try:
            table = browser_table(written)
        except ConfigError as error:
            problems.extend(f"browsers: {problem}" for problem in error.problems)
            table = {}
        if problems:
            raise ConfigError(problems)
        return table

    def to_providers(self) -> dict[str, Provider]:
        """Every provider; raises `ConfigError` with the problems of all of them."""
        providers: dict[str, Provider] = {}
        problems: list[str] = []
        for name, doc in self.providers.items():
            try:
                providers[name] = doc.to_provider(name)
            except ConfigError as error:
                problems.extend(f"providers.{name}.{problem}" for problem in error.problems)
        problems.extend(unit_problems(providers))
        if problems:
            raise ConfigError(problems)
        return providers


class StateDoc(_Strict):
    profile: str | None = None
    wake_word: bool | None = None
    tts: bool | None = None
    earcons: bool | None = None

    def to_state(self) -> State:
        profile = DEFAULT_PROFILE if self.profile is None else self.profile
        return State(profile, self.wake_word, tts=self.tts, earcons=self.earcons)
