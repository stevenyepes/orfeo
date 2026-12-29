from collections.abc import Sequence

import pytest

from orfeo.application.config import (
    ConfigLoadError,
    EditWatch,
    Guarded,
    LiveSettings,
    OutputNames,
    ProfileNames,
    ProjectNames,
    load_settings,
    output_lines,
    session_lines,
    settings_lines,
    web_lines,
)
from orfeo.application.ports import ConfigProblem, Failure, FileStamp
from orfeo.domain.audio import Device
from orfeo.domain.autoprofile import GRACE_SECONDS, Focus
from orfeo.domain.config import (
    AutoProfilePatch,
    Config,
    LayerPatch,
    Patch,
    Settings,
    State,
    TtsPatch,
    WakeWordPatch,
)
from orfeo.domain.dictation import CHAT_CLASSES
from orfeo.domain.language import Language
from orfeo.domain.projects import Project, SessionSettings
from orfeo.domain.voice import Speak
from orfeo.domain.web import Web

CONFIG = Config(profiles={"gaming": Patch(stt_device=Device.CPU)})
BROKEN = Failure("ignoring state.toml: Invalid value (at line 1, column 11)")


class Source:
    def __init__(self, loaded: Config | Sequence[ConfigProblem]) -> None:
        self.loaded: Config | Sequence[ConfigProblem] = loaded

    def load(self) -> Config | Sequence[ConfigProblem]:
        return self.loaded


class States:
    """Only ever read here: a save would be a bug."""

    def __init__(self, loaded: State | Failure) -> None:
        self._loaded: State | Failure = loaded

    def load(self) -> State | Failure:
        return self._loaded

    def save(self, state: State) -> Failure | None:
        pytest.fail(f"saved {state}")


def test_the_state_picks_a_profile_of_the_config() -> None:
    effective = load_settings(Source(CONFIG), States(State("gaming", wake_word=False)))
    assert effective.profile == "gaming"
    assert effective.settings.stt.device is Device.CPU
    assert effective.settings.wake_word.enabled is False
    assert effective.problems == ()


def test_a_bad_config_raises_every_problem() -> None:
    found = [ConfigProblem("config.toml", "earcons: bad"), ConfigProblem("config.toml", "x: bad")]
    with pytest.raises(ConfigLoadError) as error:
        _ = load_settings(Source(found), States(State()))
    assert error.value.problems == tuple(found)
    assert str(error.value) == "config.toml: earcons: bad\nconfig.toml: x: bad"


def test_a_broken_state_is_a_warning_and_the_default_state() -> None:
    effective = load_settings(Source(CONFIG), States(BROKEN))
    assert effective.profile == "default"
    assert effective.settings == Settings()
    assert effective.problems == (str(BROKEN),)


def test_a_profile_gone_from_the_config_is_a_warning() -> None:
    effective = load_settings(Source(Config()), States(State("gone")))
    assert effective.problems == (
        "profile 'gone' is not in the config (known: default); using default",
    )


def test_each_voice_shows_the_engine_that_makes_it() -> None:
    remote = LayerPatch("homelab", "kokoro")
    patch = Patch(tts=TtsPatch(voices={Language.EN: "af_heart"}, remote=remote))
    lines = dict(settings_lines(patch.apply(Settings())))
    assert lines["tts.voices.es"] == '"ef_dora" (provider homelab)'
    assert lines["tts.voices.en"] == '"af_heart" (provider homelab)'
    assert lines["tts.provider"] == '"homelab"'


def test_settings_are_listed_by_their_config_keys() -> None:
    patch = Patch(
        wake_word=WakeWordPatch(enabled=False),
        paste_classes=frozenset({"b", "a"}),
        latch_idle_seconds=5.5,
        clean_classes=frozenset({"Thunderbird", "discord"}),
        chat_classes=frozenset({"Beeper"}),
        tts=TtsPatch(enabled=True, when=Speak.WITHOUT_UI, voices={Language.ES: "em_alex"}),
    )
    assert settings_lines(patch.apply(Settings())) == [
        ("wake_word.enabled", "false"),
        ("wake_word.model", '"hey_jarvis"'),
        ("wake_word.threshold", "0.5"),
        ("wake_word.phrases.en", '["orfeo", "hey jarvis"]'),
        ("wake_word.phrases.es", '["orfeo", "hey jarvis"]'),
        ("wake_word.follow_up_seconds", "4.0"),
        ("stt.device", '"cuda"'),
        ("earcons", "true"),
        ("dictation.paste_classes", '["a", "b"]'),
        ("dictation.latch_idle_seconds", "5.5"),
        ("dictation.clean.classes", '["discord", "thunderbird"]'),
        ("dictation.chat.classes", _quoted(CHAT_CLASSES | {"beeper"})),
        ("layers.slot", "off (no provider)"),
        ("layers.agent", "off (no provider)"),
        ("layers.agent.deny", "[]"),
        ("layers.agent.tools", "[]"),
        ("layers.text", "off (no provider)"),
        ("layers.vision", "off (no provider)"),
        ("layers.reader", "off (no provider)"),
        ("tts.enabled", "true"),
        ("tts.when", '"without_ui"'),
        ("tts.voices.en", '"af_heart" (kokoro)'),
        ("tts.voices.es", '"em_alex" (kokoro)'),
        ("tts.provider", "none (voices are made on this machine)"),
        ("auto_profile", "off (no classes)"),
    ]


def test_the_auto_rule_is_listed_by_its_config_keys() -> None:
    rule = Patch(auto_profile=AutoProfilePatch("gaming", ("steam_app_*", "CS2")))
    assert settings_lines(rule.apply(Settings()))[-2:] == [
        ("auto_profile.profile", '"gaming"'),
        ("auto_profile.classes", '["steam_app_*", "cs2"]'),
    ]


class SavedStates:
    """Answers only the saves it was given results for; any other save fails the test."""

    def __init__(self, loaded: State | Failure, *saves: Failure | None) -> None:
        self.loaded: State | Failure = loaded
        self._saves: list[Failure | None] = list(saves)
        self.saved: list[State] = []

    def load(self) -> State | Failure:
        return self.loaded

    def save(self, state: State) -> Failure | None:
        if not self._saves:
            pytest.fail(f"unexpected save of {state}")
        self.saved.append(state)
        return self._saves.pop(0)


GAMING_OFF = Config(
    profiles={"gaming": Patch(wake_word=WakeWordPatch(enabled=False)), "late-night": Patch()}
)
WAKE_ON = Patch(wake_word=WakeWordPatch(enabled=True)).apply(Settings())


def live(states: SavedStates, config: Config = GAMING_OFF) -> LiveSettings:
    return LiveSettings(Source(config), states)


def test_live_settings_start_from_both_files() -> None:
    settings = live(SavedStates(State("gaming")))
    assert settings.effective.profile == "gaming"
    assert settings.names == ("default", "gaming", "late-night")


def test_live_settings_raise_for_a_bad_config() -> None:
    with pytest.raises(ConfigLoadError):
        _ = LiveSettings(Source([ConfigProblem("config.toml", "bad")]), SavedStates(State()))


def test_the_wake_word_switch_is_saved_then_beats_the_profile() -> None:
    states = SavedStates(State("gaming"), None)
    settings = live(states)
    assert settings.set_wake_word(enabled=True) is None
    assert states.saved == [State("gaming", wake_word=True)]
    assert settings.effective.settings.wake_word.enabled is True
    assert settings.effective.profile == "gaming"


def test_a_switch_that_cannot_be_saved_changes_nothing() -> None:
    states = SavedStates(State(), Failure("disk full"))
    settings = live(states)
    assert settings.set_wake_word(enabled=True) == Failure("disk full")
    assert settings.effective.settings.wake_word.enabled is Settings().wake_word.enabled
    assert states.saved == [State(wake_word=True)]


def test_switching_profile_drops_the_spoken_wake_word_switch() -> None:
    states = SavedStates(State(wake_word=True), None)
    settings = live(states)
    assert settings.set_profile("gaming") is None
    assert states.saved == [State("gaming")]
    assert settings.effective.profile == "gaming"
    assert settings.effective.settings.wake_word.enabled is False


def test_the_voice_and_sounds_switches_are_saved_then_beat_the_profile() -> None:
    states = SavedStates(State("gaming", wake_word=True), None, None)
    settings = live(states)
    assert settings.set_voice(enabled=True) is None
    assert settings.set_sounds(enabled=False) is None
    assert states.saved == [
        State("gaming", wake_word=True, tts=True),
        State("gaming", wake_word=True, tts=True, earcons=False),
    ]
    in_force = settings.effective.settings
    assert (in_force.tts.enabled, in_force.earcons) == (True, False)


def test_a_voice_switch_that_cannot_be_saved_changes_nothing() -> None:
    settings = live(SavedStates(State(), Failure("disk full"), Failure("disk full")))
    assert settings.set_voice(enabled=True) == Failure("disk full")
    assert settings.set_sounds(enabled=False) == Failure("disk full")
    assert settings.effective.settings == Settings()


def test_switching_profile_drops_the_voice_and_sounds_switches_too() -> None:
    states = SavedStates(State(tts=True, earcons=False), None)
    settings = live(states)
    assert settings.set_profile("late-night") is None
    assert states.saved == [State("late-night")]
    assert (settings.effective.settings.tts.enabled, settings.effective.settings.earcons) == (
        False,
        True,
    )


def test_an_unknown_profile_is_refused_and_nothing_is_saved() -> None:
    settings = live(SavedStates(State()))
    failure = settings.set_profile("office")
    assert failure == Failure(
        "no profile 'office' in the config (known: default, gaming, late-night)"
    )
    assert settings.effective.profile == "default"


def test_a_profile_switch_that_cannot_be_saved_changes_nothing() -> None:
    settings = live(SavedStates(State(), Failure("read-only")))
    assert settings.set_profile("gaming") == Failure("read-only")
    assert settings.effective.profile == "default"


def test_profile_names_are_offered_as_spoken_phrases() -> None:
    assert live(SavedStates(State())).values() == {
        "default": "default",
        "normal": "default",
        "por defecto": "default",
        "gaming": "gaming",
        "late night": "late-night",
    }


def test_reload_reads_both_files_again() -> None:
    source, states = Source(Config()), SavedStates(State())
    settings = LiveSettings(source, states)
    source.loaded, states.loaded = GAMING_OFF, State("gaming", wake_word=True)
    assert settings.reload() is None
    assert settings.effective.profile == "gaming"
    assert settings.effective.settings == WAKE_ON
    assert "gaming" in settings.values().values()


def test_reload_of_a_bad_config_keeps_the_settings_in_force() -> None:
    source = Source(GAMING_OFF)
    settings = LiveSettings(source, SavedStates(State("gaming")))
    before = settings.effective
    problems = [ConfigProblem("config.toml", "earcons: bad")]
    source.loaded = problems
    assert settings.reload() == problems
    assert settings.effective == before
    assert settings.names == ("default", "gaming", "late-night")


def test_reload_of_a_broken_state_is_a_warning() -> None:
    states = SavedStates(State("gaming"))
    settings = live(states)
    states.loaded = BROKEN
    assert settings.reload() is None
    assert settings.effective.profile == "default"
    assert settings.effective.problems == (str(BROKEN),)


def test_profile_names_from_the_config_file_read_it_when_asked() -> None:
    source = Source(Config())
    names = ProfileNames(source)
    assert set(names.values().values()) == {"default"}
    source.loaded = GAMING_OFF
    assert names.values()["gaming"] == "gaming"
    source.loaded = [ConfigProblem("config.toml", "bad")]
    assert set(names.values().values()) == {"default"}


def test_output_names_follow_the_live_config_through_a_reload() -> None:
    source = Source(Config())
    settings = LiveSettings(source, SavedStates(State()))
    names = OutputNames(lambda: settings.config)
    assert names.values() == {}
    source.loaded = Config(outputs={" Altavoces ": " E2x2 ", "monitor": "Odyssey"})
    assert names.values() == {}
    assert settings.reload() is None
    assert names.values() == {"altavoces": "E2x2", "monitor": "Odyssey"}
    assert settings.effective.outputs == names.values()


def test_without_a_config_there_are_no_output_names() -> None:
    assert OutputNames(lambda: None).values() == {}


def test_output_names_are_listed_by_their_config_keys() -> None:
    assert output_lines({"monitor": "Odyssey", "altavoces": "E2x2"}) == [
        ('audio.outputs."altavoces"', '"E2x2"'),
        ('audio.outputs."monitor"', '"Odyssey"'),
    ]


class RecordingControls:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def set_wake_word(self, *, enabled: bool) -> Failure | None:
        self.calls.append(("wake_word", enabled))
        return None

    def set_voice(self, *, enabled: bool) -> Failure | None:
        self.calls.append(("voice", enabled))
        return None

    def set_sounds(self, *, enabled: bool) -> Failure | None:
        self.calls.append(("sounds", enabled))
        return None

    def set_profile(self, name: str) -> Failure | None:
        self.calls.append(("profile", name))
        return None


def test_without_a_microphone_the_wake_word_is_not_turned_on() -> None:
    inner = RecordingControls()
    guarded = Guarded(inner, lambda: "audio failed")
    assert guarded.set_wake_word(enabled=True) == Failure("no microphone: audio failed")
    assert inner.calls == []


def test_without_a_microphone_the_wake_word_can_still_be_turned_off_and_profiles_switch() -> None:
    inner = RecordingControls()
    guarded = Guarded(inner, lambda: "audio is off")
    assert guarded.set_wake_word(enabled=False) is None
    assert guarded.set_profile("gaming") is None
    assert inner.calls == [("wake_word", False), ("profile", "gaming")]


def test_with_a_microphone_the_wake_word_is_turned_on() -> None:
    inner = RecordingControls()
    assert Guarded(inner, lambda: None).set_wake_word(enabled=True) is None
    assert inner.calls == [("wake_word", True)]


def _no_voice(*, enabled: bool) -> str | None:
    return "no voice engine" if enabled else None


def _pinned_off(*, enabled: bool) -> str | None:
    return "pinned off" if enabled else None


def test_a_voice_or_sounds_switch_the_daemon_cannot_make_is_refused_unsaved() -> None:
    inner = RecordingControls()
    guarded = Guarded(inner, lambda: None, voiceless=_no_voice, soundless=_pinned_off)
    assert guarded.set_voice(enabled=True) == Failure("no voice engine")
    assert guarded.set_sounds(enabled=True) == Failure("pinned off")
    assert inner.calls == []


def test_a_voice_or_sounds_switch_the_daemon_can_make_goes_through() -> None:
    inner = RecordingControls()
    guarded = Guarded(inner, lambda: "audio is off", voiceless=_no_voice, soundless=_pinned_off)
    assert guarded.set_voice(enabled=False) is None
    assert guarded.set_sounds(enabled=False) is None
    assert Guarded(inner, lambda: None).set_voice(enabled=True) is None
    assert Guarded(inner, lambda: None).set_sounds(enabled=True) is None
    assert inner.calls == [("voice", False), ("sounds", False), ("voice", True), ("sounds", True)]


def test_the_search_engine_is_always_listed_and_each_site_by_its_key() -> None:
    assert web_lines(Web()) == [("web.search_url", '"https://www.google.com/search?q={q}"')]
    web = Web(
        sites={"youtube": "https://www.youtube.com", "Hacker News": "https://news.ycombinator.com"}
    )
    assert web_lines(web)[1:] == [
        ('web.sites."hacker news"', '"https://news.ycombinator.com"'),
        ('web.sites."youtube"', '"https://www.youtube.com"'),
    ]


def test_web_follows_the_live_config_through_a_reload() -> None:
    source = Source(Config())
    settings = LiveSettings(source, SavedStates(State()))
    source.loaded = Config(web=Web(sites={"github": "https://github.com"}))
    assert settings.reload() is None
    assert settings.effective.web.sites == {"github": "https://github.com"}


def _quoted(classes: frozenset[str]) -> str:
    return "[" + ", ".join(f'"{name}"' for name in sorted(classes)) + "]"


# --- noticing an edit (D-113) ---------------------------------------------------------

SAVED = (FileStamp("config.toml", 1, 10, 7),)
EDITED = (FileStamp("config.toml", 2, 12, 7),)
RENAMED = (FileStamp("config.toml", 3, 12, 8),)
FRAGMENT = (*EDITED, FileStamp("conf.d/llm.toml", 3, 40, 9))


def test_an_unchanged_stamp_is_no_edit() -> None:
    watch = EditWatch(SAVED, quiet=0.5)
    assert [watch.seen(SAVED, now) for now in (0.0, 1.0, 10.0)] == [False, False, False]


def test_an_edit_is_taken_once_it_has_settled() -> None:
    watch = EditWatch(SAVED, quiet=0.5)
    assert watch.seen(EDITED, 1.0) is False
    assert watch.seen(EDITED, 1.4) is False
    assert watch.seen(EDITED, 1.5) is True
    assert watch.seen(EDITED, 2.0) is False


def test_a_burst_of_saves_is_taken_once_after_the_last() -> None:
    watch = EditWatch(SAVED, quiet=0.5)
    assert watch.seen(EDITED, 1.0) is False
    assert watch.seen(RENAMED, 1.3) is False
    assert watch.seen(FRAGMENT, 1.6) is False
    assert watch.seen(FRAGMENT, 2.0) is False
    assert watch.seen(FRAGMENT, 2.1) is True


def test_an_edit_undone_before_it_settles_is_no_edit() -> None:
    watch = EditWatch(SAVED, quiet=0.5)
    assert watch.seen(EDITED, 1.0) is False
    assert watch.seen(SAVED, 1.2) is False
    assert watch.seen(EDITED, 1.4) is False
    assert watch.seen(EDITED, 1.8) is False
    assert watch.seen(EDITED, 1.9) is True


def test_a_file_removed_is_an_edit() -> None:
    watch = EditWatch(FRAGMENT, quiet=0.0)
    assert watch.seen(EDITED, 1.0) is False
    assert watch.seen(EDITED, 1.0) is True


class Clock:
    def __init__(self) -> None:
        self.now: float = 100.0

    def __call__(self) -> float:
        return self.now


GAME = Focus("steam_app_730", fullscreen=True)
BROWSER = Focus("zen", fullscreen=True)
RULED = Config(
    Patch(auto_profile=AutoProfilePatch("gaming", ("steam_app_*",))).apply(Settings()),
    {
        "gaming": Patch(wake_word=WakeWordPatch(enabled=False)),
        "work": Patch(auto_profile=AutoProfilePatch(classes=())),
    },
)


def ruled(states: SavedStates, clock: Clock, config: Config = RULED) -> LiveSettings:
    return LiveSettings(Source(config), states, clock)


def test_the_rule_puts_its_profile_in_force_without_saving_it() -> None:
    settings = ruled(SavedStates(State()), Clock())
    settings.focused(GAME)
    effective = settings.effective
    assert (effective.profile, effective.auto) == ("gaming", True)
    assert effective.settings.wake_word.enabled is False


def test_the_chosen_profile_comes_back_once_the_grace_is_over() -> None:
    clock = Clock()
    settings = ruled(SavedStates(State()), clock)
    settings.focused(GAME)
    settings.focused(BROWSER)
    assert settings.rule_wait == GRACE_SECONDS
    clock.now += GRACE_SECONDS - 1
    settings.rule_due()
    assert settings.effective.profile == "gaming"
    assert settings.rule_wait == 1
    clock.now += 1
    settings.rule_due()
    assert (settings.effective.profile, settings.effective.auto) == ("default", False)
    assert settings.rule_wait is None


def test_the_rule_keeps_a_spoken_wake_word_switch() -> None:
    states = SavedStates(State(), None)
    settings = ruled(states, Clock())
    settings.focused(GAME)
    assert settings.set_wake_word(enabled=True) is None
    assert states.saved == [State("default", wake_word=True)]
    effective = settings.effective
    assert (effective.profile, effective.settings.wake_word.enabled) == ("gaming", True)


def test_a_manual_switch_wins_until_the_window_goes() -> None:
    clock = Clock()
    states = SavedStates(State(), None)
    settings = ruled(states, clock)
    settings.focused(GAME)
    assert settings.set_profile("default") is None
    assert states.saved == [State("default")]
    assert settings.effective.profile == "default"
    settings.focused(GAME)
    assert settings.effective.profile == "default"
    settings.focused(BROWSER)
    clock.now += GRACE_SECONDS
    settings.rule_due()
    settings.focused(GAME)
    assert settings.effective.profile == "gaming"


def test_the_rule_in_force_is_the_chosen_profiles() -> None:
    settings = ruled(SavedStates(State("work")), Clock())
    settings.focused(GAME)
    assert (settings.effective.profile, settings.effective.auto) == ("work", False)


def test_a_rule_naming_the_chosen_profile_changes_nothing() -> None:
    settings = ruled(SavedStates(State("gaming")), Clock())
    settings.focused(GAME)
    assert (settings.effective.profile, settings.effective.auto) == ("gaming", False)


def test_a_reload_looks_at_the_focused_window_again() -> None:
    clock = Clock()
    source = Source(Config(profiles={"gaming": Patch()}))
    settings = LiveSettings(source, SavedStates(State()), clock)
    settings.focused(GAME)
    assert settings.effective.profile == "default"
    source.loaded = RULED
    assert settings.reload() is None
    assert (settings.effective.profile, settings.effective.auto) == ("gaming", True)
    source.loaded = Config(profiles={"gaming": Patch()})
    assert settings.reload() is None
    assert settings.effective.profile == "gaming"
    assert settings.rule_wait == GRACE_SECONDS


ORFEO = Project(name="orfeo", path="/p/orfeo")
DEMETEO = Project(name="demeteo", path="/p/demeteo", say=("dimitrio",), icon="🦉")


def test_project_names_follow_the_live_config_and_none_without_one() -> None:
    source = Source(Config())
    settings = LiveSettings(source, SavedStates(State()))
    names = ProjectNames(lambda: settings.config)
    assert names.values() == {}
    source.loaded = Config(session=SessionSettings(None, (DEMETEO,)))
    assert settings.reload() is None
    assert names.values() == {"demeteo": "demeteo", "dimitrio": "demeteo"}
    assert settings.effective.session == SessionSettings(None, (DEMETEO,))
    assert ProjectNames(lambda: None).values() == {}


def test_the_session_is_listed_with_each_project_by_name() -> None:
    assert session_lines(SessionSettings()) == [
        ("session.directory", "home"),
        ("session.herdr", '"herdr"'),
        (
            "session.terminal",
            '["kitty", "-o", "confirm_os_window_close=0", "--class", "orfeo-session", "-e"]',
        ),
        ("session.window_class", '"orfeo-session"'),
        ("session.show_window", "false"),
    ]
    shown = SessionSettings(
        "/w", (ORFEO, DEMETEO), "/opt/herdr", ("foot", "--app-id=v", "--"), "v", show_window=True
    )
    assert session_lines(shown) == [
        ("session.directory", '"/w"'),
        ("session.herdr", '"/opt/herdr"'),
        ("session.terminal", '["foot", "--app-id=v", "--"]'),
        ("session.window_class", '"v"'),
        ("session.show_window", "true"),
        ("session.projects.demeteo.path", '"/p/demeteo"'),
        ("session.projects.demeteo.say", '["demeteo", "dimitrio"]'),
        ("session.projects.demeteo.icon", '"🦉"'),
        ("session.projects.orfeo.path", '"/p/orfeo"'),
        ("session.projects.orfeo.say", '["orfeo"]'),
        ("session.projects.orfeo.icon", '"🐙"'),
    ]
