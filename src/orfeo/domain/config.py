"""What `config.toml` sets (M6): base settings, profiles that override part of them, and
the runtime state (`state.toml`) that picks a profile and may turn the wake word off."""

import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import partial

from orfeo.domain.agent import AgentTools
from orfeo.domain.audio import Device
from orfeo.domain.autoprofile import AutoProfile
from orfeo.domain.browser import DEFAULT_BROWSERS, Browser
from orfeo.domain.dictation import CHAT_CLASSES, PASTE_CLASSES
from orfeo.domain.errors import ConfigError
from orfeo.domain.language import Language
from orfeo.domain.latch import IDLE_SECONDS
from orfeo.domain.notes import NotesSettings
from orfeo.domain.plugins import PluginSettings, Setting, settings_problems
from orfeo.domain.projects import SessionSettings
from orfeo.domain.providers import (
    AGENT_TIMEOUT_SECONDS,
    SLOT_TIMEOUT_SECONDS,
    TEXT_TIMEOUT_SECONDS,
    VISION_TIMEOUT_SECONDS,
    DataKind,
    Fallback,
    LayerSettings,
    Privacy,
    Provider,
    ProviderKind,
    layer_problems,
    local_problems,
    unit_problems,
)
from orfeo.domain.scenes import Scene, scene_table
from orfeo.domain.search import SearchSettings, search_problems
from orfeo.domain.voice import Speak, TtsSettings
from orfeo.domain.web import Web

DEFAULT_PROFILE = "default"
LAYER_DATA: Mapping[str, tuple[DataKind, ...]] = {
    "slot": (DataKind.TRANSCRIPT,),
    # `ask_selection` sends it the selected text (D-111); `act`, what its tools report
    # (D-116), the open windows and the focused one's title (D-241), and what its looks
    # read, the selection and the vision model's account of a screenshot (D-123);
    # `ask_web` and a plan's lookups, what a search found (D-127).
    "agent": (
        DataKind.TRANSCRIPT,
        DataKind.CLIPBOARD,
        DataKind.DESKTOP,
        DataKind.SCREENSHOT,
        DataKind.SEARCH,
    ),
    # `dictate_edit` rewrites the selection, the primary selection (D-092, D-125).
    "text": (DataKind.TRANSCRIPT, DataKind.CLIPBOARD),
    # `ask_screen` (D-111): a screenshot, and the question asked about it.
    "vision": (DataKind.SCREENSHOT, DataKind.TRANSCRIPT),
    # The label and a glance at each unread mail, to say what it asks of the user (D-196).
    "reader": (DataKind.DESKTOP,),
    # What a remote voice says aloud (D-097): never a private reply.
    "tts": (DataKind.TRANSCRIPT,),
}
"""What each model layer sends its provider, each kind capped by `[privacy]` (D-067)."""
READER_LOCAL = "the reader reads mail you did not ask to hear: local only (D-196)"
"""Why every entry of the reader's chain must be `local`, even past `max_trust.desktop`."""
_PROFILE_NAME = re.compile(r"[a-z][a-z0-9_-]*")


DEFAULT_WAKE_MODEL = "hey_jarvis"
DEFAULT_WAKE_PHRASES: tuple[str, ...] = ("orfeo", "hey jarvis")
"""Both: the stock "hey jarvis" model works out of the box, and a model trained for
"Orfeo" needs no change of phrases."""


def _default_phrases() -> Mapping[Language, tuple[str, ...]]:
    return dict.fromkeys(Language, DEFAULT_WAKE_PHRASES)


def _seconds(value: float) -> bool:
    return 0 <= value < math.inf


@dataclass(frozen=True, slots=True)
class WakeWordSettings:
    enabled: bool = False
    """Off until asked for: the stock model is a placeholder (D-061)."""
    model: str = DEFAULT_WAKE_MODEL
    """A stock wake word in the local model store, or the path of an `.onnx` classifier."""
    threshold: float = 0.5
    """The detector score, strictly between 0 and 1, that counts as hearing it."""
    phrases: Mapping[Language, tuple[str, ...]] = field(default_factory=_default_phrases)
    """What a transcript must start with, per language, before it is taken as a command."""
    follow_up_seconds: float = 4.0
    """How long after a command another one is heard without the wake word."""
    pause_for_apps: bool = True
    """Pause while another app records from a microphone: a call is not for Orfeo (D-109)."""
    ignore_apps: tuple[str, ...] = ()
    """Apps (name or binary, any case) whose recording never pauses it, such as a remote
    desktop that holds the microphone for as long as it is open."""

    def __post_init__(self) -> None:
        problems: list[str] = []
        if not all(app.strip() for app in self.ignore_apps):
            problems.append("ignore_apps: an app name must not be empty")
        if not self.model.strip():
            problems.append("model: must not be empty")
        if not 0 < self.threshold < 1:
            problems.append(f"threshold: must be between 0 and 1, exclusive, not {self.threshold}")
        for language in Language:
            said = self.phrases.get(language, ())
            if not said:
                problems.append(f"phrases.{language}: needs at least one phrase")
            elif not all(phrase.strip() for phrase in said):
                problems.append(f"phrases.{language}: a phrase must not be empty")
        if not _seconds(self.follow_up_seconds):
            problems.append(
                f"follow_up_seconds: must be 0 or more, and finite, not {self.follow_up_seconds}"
            )
        if problems:
            raise ConfigError(problems)


@dataclass(frozen=True, slots=True)
class SttSettings:
    device: Device = Device.CUDA


@dataclass(frozen=True, slots=True)
class DictationSettings:
    paste_classes: frozenset[str] = PASTE_CLASSES
    """Window classes dictation pastes into instead of typing (D-054). Stored casefolded,
    as `pastes_into` compares them."""

    latch_idle_seconds: float = IDLE_SECONDS
    """How long latched dictation waits for speech before it ends by itself (D-064)."""

    clean_classes: frozenset[str] = frozenset()
    """`dictation.clean.classes`: windows whose dictation the text model tidies first
    (D-090). Stored casefolded; none by default, since tidying sends the dictation to a
    model."""

    chat_classes: frozenset[str] = CHAT_CLASSES
    """Windows where a line break is Shift+Return, since Return sends the message
    (D-101), and dictation is pasted (D-108): the built-in ones and those
    `dictation.chat.classes` adds. Stored casefolded."""

    def __post_init__(self) -> None:
        problems: list[str] = []
        classes = frozenset(name.strip().casefold() for name in self.paste_classes)
        if "" in classes:
            problems.append("paste_classes: a window class must not be empty")
        cleaned = frozenset(name.strip().casefold() for name in self.clean_classes)
        if "" in cleaned:
            problems.append("clean.classes: a window class must not be empty")
        chats = frozenset(name.strip().casefold() for name in self.chat_classes)
        if "" in chats:
            problems.append("chat.classes: a window class must not be empty")
        if not 0 < self.latch_idle_seconds < math.inf:
            problems.append(
                "latch_idle_seconds: must be more than 0, and finite,"
                + f" not {self.latch_idle_seconds}"
            )
        if problems:
            raise ConfigError(problems)
        object.__setattr__(self, "paste_classes", classes)
        object.__setattr__(self, "clean_classes", cleaned)
        object.__setattr__(self, "chat_classes", chats)


def _slot_layer() -> LayerSettings:
    return LayerSettings(timeout_seconds=SLOT_TIMEOUT_SECONDS)


def _agent_layer() -> LayerSettings:
    return LayerSettings(timeout_seconds=AGENT_TIMEOUT_SECONDS)


def _text_layer() -> LayerSettings:
    return LayerSettings(timeout_seconds=TEXT_TIMEOUT_SECONDS)


def _vision_layer() -> LayerSettings:
    return LayerSettings(timeout_seconds=VISION_TIMEOUT_SECONDS)


@dataclass(frozen=True, slots=True)
class Settings:
    """Everything `config.toml` decides, for one profile."""

    wake_word: WakeWordSettings = field(default_factory=WakeWordSettings)
    stt: SttSettings = field(default_factory=SttSettings)
    earcons: bool = True
    dictation: DictationSettings = field(default_factory=DictationSettings)
    slot: LayerSettings = field(default_factory=_slot_layer)
    """`[layers.slot]`: the LLM that resolves what the templates miss (v0.2)."""
    agent: LayerSettings = field(default_factory=_agent_layer)
    """`[layers.agent]`: the LLM that answers questions (`ask_general`, D-070), and
    about the selection (`ask_selection`, D-111), and carries out `act` (D-116)."""
    tools: AgentTools = field(default_factory=AgentTools)
    """`[layers.agent] deny` and `tools`: the intents `act` may run (D-116)."""
    text: LayerSettings = field(default_factory=_text_layer)
    """`[layers.text]`: the LLM that tidies, translates and rewrites text (D-090)."""
    vision: LayerSettings = field(default_factory=_vision_layer)
    """`[layers.vision]`: the model that answers about a screenshot (`ask_screen`, D-111)."""
    reader: LayerSettings = field(default_factory=LayerSettings)
    """`[layers.reader]`: the model that reads what each unread mail asks (D-196); off
    unless named, and local only."""
    tts: TtsSettings = field(default_factory=TtsSettings)
    """`[tts]`: whether answers are said aloud (D-096)."""
    auto_profile: AutoProfile = field(default_factory=AutoProfile)
    """`[auto_profile]`: the profile a fullscreen window brings in (D-117)."""

    @property
    def clean_classes(self) -> frozenset[str]:
        """The windows whose dictation is tidied now: none while the text layer is off."""
        return self.dictation.clean_classes if self.text.active else frozenset()

    @property
    def model_layers(self) -> Mapping[str, LayerSettings]:
        """Every LLM layer by name: what the model supervisor keeps loaded (D-112)."""
        return {"slot": self.slot, "agent": self.agent, "text": self.text, "reader": self.reader}


@dataclass(frozen=True, slots=True)
class LayerPatch:
    provider: str | None = None
    model: str | None = None
    timeout_seconds: float | None = None
    enabled: bool | None = None
    fallback: tuple[Fallback, ...] | None = None
    """Replaces the whole list; `()` clears it."""

    def apply(self, layer: LayerSettings) -> LayerSettings:
        return LayerSettings(
            provider=_pick(self.provider, layer.provider),
            model=_pick(self.model, layer.model),
            timeout_seconds=_pick(self.timeout_seconds, layer.timeout_seconds),
            enabled=_pick(self.enabled, layer.enabled),
            fallback=_pick(self.fallback, layer.fallback),
        )


@dataclass(frozen=True, slots=True)
class WakeWordPatch:
    enabled: bool | None = None
    model: str | None = None
    threshold: float | None = None
    phrases: Mapping[Language, tuple[str, ...]] = field(
        default_factory=dict[Language, tuple[str, ...]]
    )
    """Replaces the phrases of the languages it names; the others are kept."""
    follow_up_seconds: float | None = None
    pause_for_apps: bool | None = None
    ignore_apps: tuple[str, ...] | None = None
    """Replaces the whole list."""

    def apply(self, wake_word: WakeWordSettings) -> WakeWordSettings:
        return WakeWordSettings(
            enabled=_pick(self.enabled, wake_word.enabled),
            model=_pick(self.model, wake_word.model),
            threshold=_pick(self.threshold, wake_word.threshold),
            phrases={**wake_word.phrases, **self.phrases},
            follow_up_seconds=_pick(self.follow_up_seconds, wake_word.follow_up_seconds),
            pause_for_apps=_pick(self.pause_for_apps, wake_word.pause_for_apps),
            ignore_apps=_pick(self.ignore_apps, wake_word.ignore_apps),
        )


@dataclass(frozen=True, slots=True)
class TtsPatch:
    enabled: bool | None = None
    when: Speak | None = None
    voices: Mapping[Language, str] = field(default_factory=dict[Language, str])
    """Replaces the voices of the languages it names; the others are kept."""
    remote: LayerPatch = field(default_factory=LayerPatch)

    def apply(self, tts: TtsSettings) -> TtsSettings:
        problems: list[str] = []
        remote = _section("", lambda: self.remote.apply(tts.remote), problems)
        voices = _section(
            "",
            lambda: TtsSettings(
                _pick(self.enabled, tts.enabled),
                _pick(self.when, tts.when),
                {**tts.voices, **{k: v.strip() for k, v in self.voices.items()}},
            ),
            problems,
        )
        if remote is None or voices is None:
            raise ConfigError(problems)
        return replace(voices, remote=remote)


@dataclass(frozen=True, slots=True)
class AutoProfilePatch:
    profile: str | None = None
    classes: tuple[str, ...] | None = None
    """Replaces the whole list; `()` turns the rule off."""

    def apply(self, rule: AutoProfile) -> AutoProfile:
        return AutoProfile(_pick(self.profile, rule.profile), _pick(self.classes, rule.classes))


@dataclass(frozen=True, slots=True)
class Patch:
    """Part of the `Settings`: what the top of `config.toml` or one profile sets. None,
    or an empty mapping, keeps what it is applied to."""

    wake_word: WakeWordPatch = field(default_factory=WakeWordPatch)
    stt_device: Device | None = None
    earcons: bool | None = None
    paste_classes: frozenset[str] | None = None
    latch_idle_seconds: float | None = None
    clean_classes: frozenset[str] | None = None
    chat_classes: frozenset[str] = frozenset()
    """Added to the chat classes in force (D-101): a class is never taken away."""
    slot: LayerPatch = field(default_factory=LayerPatch)
    agent: LayerPatch = field(default_factory=LayerPatch)
    agent_deny: frozenset[str] | None = None
    """Replaces the whole list (D-116)."""
    agent_tools: frozenset[str] | None = None
    """Replaces the whole list (D-116)."""
    text: LayerPatch = field(default_factory=LayerPatch)
    vision: LayerPatch = field(default_factory=LayerPatch)
    reader: LayerPatch = field(default_factory=LayerPatch)
    tts: TtsPatch = field(default_factory=TtsPatch)
    auto_profile: AutoProfilePatch = field(default_factory=AutoProfilePatch)

    def apply(self, settings: Settings) -> Settings:
        """The settings with this patch on top; raises `ConfigError` with every problem."""
        problems: list[str] = []
        wake_word = _section(
            "wake_word", lambda: self.wake_word.apply(settings.wake_word), problems
        )
        dictation = _section(
            "dictation",
            lambda: DictationSettings(
                _pick(self.paste_classes, settings.dictation.paste_classes),
                _pick(self.latch_idle_seconds, settings.dictation.latch_idle_seconds),
                _pick(self.clean_classes, settings.dictation.clean_classes),
                settings.dictation.chat_classes | self.chat_classes,
            ),
            problems,
        )
        slot = _section("layers.slot", lambda: self.slot.apply(settings.slot), problems)
        agent = _section("layers.agent", lambda: self.agent.apply(settings.agent), problems)
        text = _section("layers.text", lambda: self.text.apply(settings.text), problems)
        vision = _section("layers.vision", lambda: self.vision.apply(settings.vision), problems)
        reader = _section("layers.reader", lambda: self.reader.apply(settings.reader), problems)
        tts = _section("tts", lambda: self.tts.apply(settings.tts), problems)
        auto_profile = _section(
            "auto_profile", lambda: self.auto_profile.apply(settings.auto_profile), problems
        )
        if (
            wake_word is None
            or dictation is None
            or slot is None
            or agent is None
            or text is None
            or vision is None
            or reader is None
            or tts is None
            or auto_profile is None
        ):
            raise ConfigError(problems)
        return Settings(
            wake_word=wake_word,
            stt=SttSettings(_pick(self.stt_device, settings.stt.device)),
            earcons=_pick(self.earcons, settings.earcons),
            dictation=dictation,
            slot=slot,
            agent=agent,
            tools=AgentTools(
                _pick(self.agent_deny, settings.tools.deny),
                _pick(self.agent_tools, settings.tools.plugins),
            ),
            text=text,
            vision=vision,
            reader=reader,
            tts=tts,
            auto_profile=auto_profile,
        )


def _pick[T](value: T | None, kept: T) -> T:
    return kept if value is None else value


def _section[T](prefix: str, build: Callable[[], T], problems: list[str]) -> T | None:
    try:
        return build()
    except ConfigError as error:
        problems.extend(f"{prefix}.{problem}" if prefix else problem for problem in error.problems)
        return None


_DEFAULT_PHRASES: tuple[str, ...] = ("default", "normal", "por defecto")


def profile_phrases(names: Iterable[str]) -> dict[str, str]:
    """How each profile is said, mapped to its name: "gaming_night" and "gaming-night"
    are said "gaming night"; `default` is also "normal" and "por defecto", unless a
    profile of that name takes the phrase."""
    names = list(names)
    spoken: dict[str, str] = {}
    if DEFAULT_PROFILE in names:
        spoken.update(dict.fromkeys(_DEFAULT_PHRASES, DEFAULT_PROFILE))
    spoken.update({name.replace("_", " ").replace("-", " "): name for name in names})
    return spoken


def profile_name_problem(name: str) -> str | None:
    """Why `name` cannot name a profile, or None. `default` names the base settings."""
    if name == DEFAULT_PROFILE or _PROFILE_NAME.fullmatch(name):
        return None
    return (
        f"{name!r} is not a profile name: lower-case letters, digits, '-' and '_',"
        + " starting with a letter"
    )


@dataclass(frozen=True, slots=True)
class Config:
    """`config.toml`: the base settings (profile `default`) and named profiles, each of
    which applies cleanly on top of them; the providers and the privacy policy, which
    every profile shares. Every profile's layers must name a provider the policy allows
    (D-011), so no profile switch can send data where the config forbids it."""

    settings: Settings = field(default_factory=Settings)
    profiles: Mapping[str, Patch] = field(default_factory=dict[str, Patch])
    providers: Mapping[str, Provider] = field(default_factory=dict[str, Provider])
    privacy: Privacy = field(default_factory=Privacy)
    outputs: Mapping[str, str] = field(default_factory=dict[str, str])
    """`[audio.outputs]`: how an audio output is said, mapped to a piece of its PipeWire
    name ("altavoces" = "E2x2"), for `audio_output_switch` (D-075). Every profile shares
    them. Stored with the spoken name casefolded and both stripped."""
    microphone: str | None = None
    """`[audio] source`: the PipeWire source Orfeo records from, by node name, such as an
    echo-cancelled one (D-109); None is the default source. Applies at restart."""
    web: Web = field(default_factory=Web)
    """`[web]`: the search engine and the sites said by name (D-082, D-083)."""
    browsers: Mapping[str, Browser] = field(default_factory=lambda: dict(DEFAULT_BROWSERS))
    """`[browsers]` over the built-in ones: window class (casefolded) to the browser
    whose keys the tab intents press (D-089). Every profile shares it."""
    scenes: Mapping[str, Scene] = field(default_factory=dict[str, Scene])
    """`[scenes.<name>]` as written; `scene_table` adds the built-in ones (D-112)."""
    plugins: tuple[str, ...] = ()
    """`[plugins] enabled`: the plugin directories whose handlers may run, absolute
    (D-119). Named by path, not by name: a plugin names itself."""
    search: SearchSettings | None = None
    """`[search]`: the search engine web lookups ask (D-127); None without the table,
    and then nothing is looked up. Every profile shares it."""
    session: SessionSettings = field(default_factory=SessionSettings)
    """`[session]`: where a voice session with the coding agent starts (D-137). Every
    profile shares it."""
    plugin_settings: PluginSettings = field(default_factory=dict[str, dict[str, Setting]])
    """`[plugins.config.<name>]`: what the enabled plugin of that name is given on stdin
    (D-153). Every profile shares it."""
    notes: NotesSettings | None = None
    """`[notes]`: the vault notes are written into (D-200); None without a `vault`, and
    then nothing is noted. Every profile shares it."""

    def __post_init__(self) -> None:
        problems: list[str] = []
        problems.extend(search_problems(self.search, self.privacy))
        if any(not path.strip() for path in self.plugins):
            problems.append("plugins.enabled: a path must not be empty")
        problems.extend(settings_problems(self.plugin_settings))
        problems.extend(scene_table(self.scenes, self.names)[1])
        outputs = {said.strip().casefold(): part.strip() for said, part in self.outputs.items()}
        problems.extend(f"audio.outputs: {problem}" for problem in output_problems(self.outputs))
        object.__setattr__(self, "outputs", outputs)
        if self.microphone is not None and not self.microphone.strip():
            problems.append("audio.source: must not be empty; leave it out for the default")
        problems.extend(
            f"providers.{key}: name does not match the table, {provider.name!r}"
            for key, provider in self.providers.items()
            if key != provider.name
        )
        problems.extend(unit_problems(self.providers))
        problems.extend(self._layer_problems("", self.settings))
        for name, patch in self.profiles.items():
            where = f"profiles.{name}"
            if name == DEFAULT_PROFILE:
                problems.append(f"{where}: 'default' is the base settings; set those at the top")
            elif (problem := profile_name_problem(name)) is not None:
                problems.append(f"{where}: {problem}")
            elif (
                settings := _section(where, partial(patch.apply, self.settings), problems)
            ) is not None:
                problems.extend(self._layer_problems(f"{where}.", settings))
        if problems:
            raise ConfigError(problems)

    def _layer_problems(self, where: str, settings: Settings) -> list[str]:
        # Every layer sends the transcript, and each what `LAYER_DATA` adds to it: the
        # selection (D-092, D-111), a screenshot (D-111).
        layers = {
            "slot": (settings.slot, LAYER_DATA["slot"]),
            "agent": (settings.agent, LAYER_DATA["agent"]),
            "text": (settings.text, LAYER_DATA["text"]),
            "vision": (settings.vision, LAYER_DATA["vision"]),
            "reader": (settings.reader, LAYER_DATA["reader"]),
        }
        # A layer sending two kinds names an unknown provider once, not once per kind.
        problems = [
            f"{where}layers.{name}.{problem}"
            for name, (layer, kinds) in layers.items()
            for kind in kinds
            for problem in layer_problems(layer, kind, self.providers, self.privacy)
        ]
        problems.extend(
            f"{where}layers.reader.{problem}"
            for problem in local_problems(settings.reader, self.providers, READER_LOCAL)
        )
        # A remote voice is sent what is said aloud: answers that restate the question,
        # replies, a reminder's own words. The user chose to cap it as the transcript.
        remote = settings.tts.remote
        problems.extend(
            f"{where}tts.{problem}"
            for kind in LAYER_DATA["tts"]
            for problem in layer_problems(remote, kind, self.providers, self.privacy)
        )
        provider = self.providers.get(remote.provider or "")
        if provider is not None and provider.kind is not ProviderKind.OPENAI:
            problems.append(
                f"{where}tts.provider: {provider.name!r} is an {provider.kind.value!r} provider;"
                + " a voice needs an 'openai' one, which serves /audio/speech"
            )
        problems.extend(self._rule_problems(where, settings.auto_profile))
        return list(dict.fromkeys(problems))

    def _rule_problems(self, where: str, rule: AutoProfile) -> list[str]:
        if rule.profile is None or rule.profile in self.names:
            return []
        known = ", ".join(self.names)
        return [f"{where}auto_profile.profile: no profile {rule.profile!r} (known: {known})"]

    @property
    def names(self) -> tuple[str, ...]:
        """Every profile that can be chosen, `default` first."""
        return (DEFAULT_PROFILE, *sorted(self.profiles))

    @property
    def scene_table(self) -> Mapping[str, Scene]:
        """The scenes in force: the built-in ones under those written (D-112)."""
        return scene_table(self.scenes, self.names)[0]


def output_problems(outputs: Mapping[str, str]) -> list[str]:
    """What is wrong with `[audio.outputs]`: an empty name or name piece, or two names
    that are said the same."""
    problems: list[str] = []
    said: dict[str, str] = {}
    for name, part in outputs.items():
        key = name.strip().casefold()
        if not key:
            problems.append("an output's spoken name must not be empty")
            continue
        if not part.strip():
            problems.append(f"{name!r}: the piece of the output's name must not be empty")
        if key in said:
            problems.append(f"{name!r} and {said[key]!r} are said the same")
        said[key] = name
    return problems


def config_from(  # noqa: PLR0913 - one argument per section of the file
    base: Patch,
    profiles: Mapping[str, Patch],
    providers: Mapping[str, Provider] | None = None,
    privacy: Privacy | None = None,
    outputs: Mapping[str, str] | None = None,
    *,
    web: Web | None = None,
    browsers: Mapping[str, Browser] | None = None,
    microphone: str | None = None,
    scenes: Mapping[str, Scene] | None = None,
    plugins: tuple[str, ...] = (),
    search: SearchSettings | None = None,
    session: SessionSettings | None = None,
    plugin_settings: PluginSettings | None = None,
    notes: NotesSettings | None = None,
) -> Config:
    """The config whose top level is `base` over the defaults; raises `ConfigError` with
    every problem, those of the profiles too even when the top level has some."""
    problems: list[str] = []
    settings = _section("", partial(base.apply, Settings()), problems)
    built = _section(
        "",
        partial(
            Config,
            settings or Settings(),
            profiles,
            {} if providers is None else providers,
            Privacy() if privacy is None else privacy,
            {} if outputs is None else outputs,
            web=Web() if web is None else web,
            browsers=dict(DEFAULT_BROWSERS) if browsers is None else browsers,
            microphone=microphone,
            scenes={} if scenes is None else scenes,
            plugins=plugins,
            search=search,
            session=SessionSettings() if session is None else session,
            plugin_settings={} if plugin_settings is None else plugin_settings,
            notes=notes,
        ),
        problems,
    )
    if settings is None or built is None:
        raise ConfigError(problems)
    return built


@dataclass(frozen=True, slots=True)
class State:
    """`state.toml`: what Orfeo itself remembers between runs. Never in `config.toml`."""

    profile: str = DEFAULT_PROFILE
    wake_word: bool | None = None
    """Whether the wake word was turned on or off by voice or CLI; None follows the
    profile."""
    tts: bool | None = None
    """Whether answers are said aloud, as `voice_on` / `voice_off` left it (D-142);
    None follows the profile's `[tts] enabled`."""
    earcons: bool | None = None
    """Whether earcons play, as `sounds_on` / `sounds_off` left it (D-142); None
    follows the profile's `earcons`."""

    def __post_init__(self) -> None:
        if (problem := profile_name_problem(self.profile)) is not None:
            raise ConfigError([f"profile: {problem}"])


@dataclass(frozen=True, slots=True)
class Effective:
    """The settings in force, the profile they came from, and what was wrong on the way
    (a profile that no longer exists, say). Those problems never stop Orfeo."""

    profile: str
    settings: Settings
    problems: tuple[str, ...] = ()
    providers: Mapping[str, Provider] = field(default_factory=dict[str, Provider])
    """Every provider of the config; the settings' layers name them."""
    outputs: Mapping[str, str] = field(default_factory=dict[str, str])
    """`[audio.outputs]`, which every profile shares (D-075)."""
    web: Web = field(default_factory=Web)
    """`[web]`, which every profile shares (D-082)."""
    browsers: Mapping[str, Browser] = field(default_factory=lambda: dict(DEFAULT_BROWSERS))
    """`[browsers]` with the built-in ones, which every profile shares (D-089)."""
    scenes: Mapping[str, Scene] = field(default_factory=dict[str, Scene])
    """The scenes in force, built in or written (D-112), which every profile shares."""
    auto: bool = False
    """Whether `profile` is the auto-rule's (D-117), not the one chosen in state.toml."""
    search: SearchSettings | None = None
    """`[search]`, which every profile shares (D-127); None looks nothing up."""
    plugins: tuple[str, ...] = ()
    """`[plugins] enabled`, which every profile shares (D-119)."""
    privacy: Privacy = field(default_factory=Privacy)
    """`[privacy]`, which every profile shares: what an enabled plugin's `[network]` is
    held to (D-134)."""
    session: SessionSettings = field(default_factory=SessionSettings)
    """`[session]`, which every profile shares (D-137)."""
    plugin_settings: PluginSettings = field(default_factory=dict[str, dict[str, Setting]])
    """`[plugins.config]`, which every profile shares (D-153)."""
    notes: NotesSettings | None = None
    """`[notes]`, which every profile shares (D-200); None notes nothing."""


def resolve(config: Config, profile: str) -> Effective:
    """The settings of one profile; an unknown profile falls back to `default`."""
    shared = partial(
        Effective,
        providers=config.providers,
        outputs=config.outputs,
        web=config.web,
        browsers=config.browsers,
        scenes=config.scene_table,
        search=config.search,
        plugins=config.plugins,
        privacy=config.privacy,
        session=config.session,
        plugin_settings=config.plugin_settings,
        notes=config.notes,
    )
    if profile == DEFAULT_PROFILE:
        return shared(profile, config.settings)
    patch = config.profiles.get(profile)
    if patch is None:
        known = ", ".join(config.names)
        problem = f"profile {profile!r} is not in the config (known: {known}); using default"
        return shared(DEFAULT_PROFILE, config.settings, (problem,))
    return shared(profile, patch.apply(config.settings))


def apply_state(config: Config, state: State) -> Effective:
    """The settings in force: the state's profile, then its switches of the wake word,
    the voice and the earcons, each over the profile's own choice."""
    effective = resolve(config, state.profile)
    settings = effective.settings
    if state.wake_word is not None:
        settings = replace(settings, wake_word=replace(settings.wake_word, enabled=state.wake_word))
    if state.tts is not None:
        settings = replace(settings, tts=replace(settings.tts, enabled=state.tts))
    if state.earcons is not None:
        settings = replace(settings, earcons=state.earcons)
    if settings is effective.settings:
        return effective
    return replace(effective, settings=settings)
