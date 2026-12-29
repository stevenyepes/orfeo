import math
from dataclasses import replace

import pytest

from orfeo.domain.audio import Device
from orfeo.domain.config import (
    DEFAULT_PROFILE,
    Config,
    DictationSettings,
    Effective,
    Patch,
    Settings,
    State,
    SttSettings,
    WakeWordPatch,
    WakeWordSettings,
    apply_state,
    config_from,
    profile_phrases,
    resolve,
)
from orfeo.domain.dictation import CHAT_CLASSES, PASTE_CLASSES
from orfeo.domain.errors import ConfigError
from orfeo.domain.language import Language

GAMING = Patch(wake_word=WakeWordPatch(enabled=False), stt_device=Device.CPU, earcons=False)
CONFIG = Config(profiles={"gaming": GAMING})


def problems(error: pytest.ExceptionInfo[ConfigError]) -> list[str]:
    return list(error.value.problems)


def test_the_defaults_are_todays_behaviour() -> None:
    settings = Settings()
    assert settings.stt.device is Device.CUDA
    assert settings.earcons is True
    assert settings.dictation.paste_classes == PASTE_CLASSES
    assert settings.wake_word.enabled is False


def test_the_wake_word_defaults_to_the_stock_placeholder_and_both_phrases() -> None:
    wake_word = Settings().wake_word
    assert wake_word.model == "hey_jarvis"
    both = ("orfeo", "hey jarvis")
    assert wake_word.phrases == {Language.ES: both, Language.EN: both}
    assert wake_word.follow_up_seconds == 4.0


def test_a_wake_word_reports_every_problem_at_once() -> None:
    with pytest.raises(ConfigError) as error:
        _ = WakeWordSettings(
            model=" ",
            threshold=1.0,
            phrases={Language.ES: ("orfeo", "")},
            follow_up_seconds=-1.0,
        )
    assert problems(error) == [
        "model: must not be empty",
        "threshold: must be between 0 and 1, exclusive, not 1.0",
        "phrases.es: a phrase must not be empty",
        "phrases.en: needs at least one phrase",
        "follow_up_seconds: must be 0 or more, and finite, not -1.0",
    ]


@pytest.mark.parametrize("threshold", [0.0, math.nan, -0.5])
def test_a_threshold_is_strictly_between_0_and_1(threshold: float) -> None:
    with pytest.raises(ConfigError, match="threshold"):
        _ = WakeWordSettings(threshold=threshold)


def test_a_follow_up_is_finite() -> None:
    with pytest.raises(ConfigError, match="follow_up_seconds"):
        _ = WakeWordSettings(follow_up_seconds=math.inf)


def test_paste_classes_are_casefolded_and_never_empty() -> None:
    assert DictationSettings(frozenset({" Org.Remmina.Remmina "})).paste_classes == {
        "org.remmina.remmina"
    }
    assert DictationSettings(frozenset()).paste_classes == frozenset()
    with pytest.raises(ConfigError, match="paste_classes: a window class must not be empty"):
        _ = DictationSettings(frozenset({"kitty", "  "}))


def test_clean_classes_are_casefolded_never_empty_and_none_by_default() -> None:
    assert Settings().dictation.clean_classes == frozenset()
    assert DictationSettings(clean_classes=frozenset({" Thunderbird "})).clean_classes == {
        "thunderbird"
    }
    with pytest.raises(ConfigError, match=r"clean\.classes: a window class must not be empty"):
        _ = DictationSettings(clean_classes=frozenset({"discord", ""}))


def test_the_latch_idle_wait_and_clean_classes_report_their_problems_together() -> None:
    with pytest.raises(ConfigError) as error:
        _ = Patch(clean_classes=frozenset({" "}), latch_idle_seconds=0).apply(Settings())
    assert problems(error) == [
        "dictation.clean.classes: a window class must not be empty",
        "dictation.latch_idle_seconds: must be more than 0, and finite, not 0",
    ]


def test_chat_classes_are_the_built_in_ones_and_those_added_casefolded() -> None:
    assert Settings().dictation.chat_classes == CHAT_CLASSES
    added = Patch(chat_classes=frozenset({" Beeper "})).apply(Settings())
    assert added.dictation.chat_classes == CHAT_CLASSES | {"beeper"}
    # A profile adds to what the top level added; nothing takes a class away.
    again = Patch(chat_classes=frozenset({"Kitty"})).apply(added)
    assert again.dictation.chat_classes == CHAT_CLASSES | {"beeper", "kitty"}
    assert Patch().apply(added).dictation.chat_classes == added.dictation.chat_classes


def test_an_empty_chat_class_is_reported_with_the_other_problems() -> None:
    with pytest.raises(ConfigError) as error:
        _ = Patch(chat_classes=frozenset({""}), clean_classes=frozenset({" "})).apply(Settings())
    assert problems(error) == [
        "dictation.clean.classes: a window class must not be empty",
        "dictation.chat.classes: a window class must not be empty",
    ]


def test_latched_dictation_ends_after_eight_idle_seconds_unless_set() -> None:
    assert Settings().dictation.latch_idle_seconds == 8.0
    assert Patch(latch_idle_seconds=3.5).apply(Settings()).dictation.latch_idle_seconds == 3.5


@pytest.mark.parametrize("seconds", [0.0, -1.0, math.inf, math.nan])
def test_the_latch_idle_wait_is_positive_and_finite(seconds: float) -> None:
    with pytest.raises(ConfigError) as error:
        _ = DictationSettings(frozenset({""}), latch_idle_seconds=seconds)
    assert problems(error) == [
        "paste_classes: a window class must not be empty",
        f"latch_idle_seconds: must be more than 0, and finite, not {seconds}",
    ]


def test_an_empty_patch_keeps_everything() -> None:
    assert Patch().apply(Settings()) == Settings()


def test_a_patch_sets_only_what_it_names() -> None:
    patch = Patch(
        wake_word=WakeWordPatch(threshold=0.7, phrases={Language.EN: ("hey orfeo",)}),
        paste_classes=frozenset({"kitty"}),
    )
    settings = patch.apply(Settings())
    assert settings.wake_word.threshold == 0.7
    assert settings.wake_word.phrases == {
        Language.ES: ("orfeo", "hey jarvis"),
        Language.EN: ("hey orfeo",),
    }
    assert settings.wake_word.enabled is False
    assert settings.dictation.paste_classes == {"kitty"}
    assert settings.stt == SttSettings()


def test_a_patch_reports_every_section_with_its_path() -> None:
    patch = Patch(wake_word=WakeWordPatch(threshold=2.0, model=""), paste_classes=frozenset({""}))
    with pytest.raises(ConfigError) as error:
        _ = patch.apply(Settings())
    assert problems(error) == [
        "wake_word.model: must not be empty",
        "wake_word.threshold: must be between 0 and 1, exclusive, not 2.0",
        "dictation.paste_classes: a window class must not be empty",
    ]


def test_a_config_reports_the_top_level_and_every_profile() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(wake_word=WakeWordPatch(threshold=0.0)),
            {
                "gaming": Patch(wake_word=WakeWordPatch(follow_up_seconds=-1.0)),
                "default": Patch(earcons=False),
                "Loud Mode": Patch(),
                "quiet": Patch(earcons=False),
            },
        )
    assert problems(error) == [
        "wake_word.threshold: must be between 0 and 1, exclusive, not 0.0",
        "profiles.gaming.wake_word.follow_up_seconds: must be 0 or more, and finite, not -1.0",
        "profiles.default: 'default' is the base settings; set those at the top",
        "profiles.Loud Mode: 'Loud Mode' is not a profile name: lower-case letters, digits,"
        + " '-' and '_', starting with a letter",
    ]


def test_a_profile_applies_on_top_of_the_top_level() -> None:
    config = config_from(Patch(earcons=False, stt_device=Device.CPU), {"loud": Patch(earcons=True)})
    assert config.settings.earcons is False
    loud = resolve(config, "loud")
    assert loud == Effective(
        "loud", replace(config.settings, earcons=True), scenes=config.scene_table
    )


def test_the_default_profile_is_the_top_level() -> None:
    assert resolve(CONFIG, DEFAULT_PROFILE) == Effective(
        DEFAULT_PROFILE, Settings(), scenes=CONFIG.scene_table
    )
    assert CONFIG.names == ("default", "gaming")


def test_a_profile_overrides_the_settings() -> None:
    gaming = resolve(CONFIG, "gaming")
    assert gaming.profile == "gaming"
    assert gaming.settings.wake_word.enabled is False
    assert gaming.settings.stt.device is Device.CPU
    assert gaming.settings.earcons is False
    assert gaming.problems == ()


def test_an_unknown_profile_falls_back_to_default_and_says_so() -> None:
    effective = resolve(CONFIG, "heavy")
    assert effective.profile == DEFAULT_PROFILE
    assert effective.settings == Settings()
    assert effective.problems == (
        "profile 'heavy' is not in the config (known: default, gaming); using default",
    )


def test_the_state_picks_the_profile() -> None:
    assert apply_state(CONFIG, State("gaming")) == resolve(CONFIG, "gaming")
    assert apply_state(CONFIG, State()) == resolve(CONFIG, DEFAULT_PROFILE)


@pytest.mark.parametrize(("profile", "switch"), [("gaming", True), (DEFAULT_PROFILE, False)])
def test_the_state_wake_word_switch_overrides_the_profile(profile: str, switch: bool) -> None:
    effective = apply_state(CONFIG, State(profile, wake_word=switch))
    assert effective.profile == profile
    assert effective.settings.wake_word.enabled is switch
    assert effective.settings.stt == resolve(CONFIG, profile).settings.stt


@pytest.mark.parametrize(("profile", "switch"), [("gaming", True), (DEFAULT_PROFILE, False)])
def test_the_state_voice_and_sounds_switches_override_the_profile(
    profile: str, switch: bool
) -> None:
    effective = apply_state(CONFIG, State(profile, tts=switch, earcons=switch))
    profiled = resolve(CONFIG, profile).settings
    assert effective.settings.tts == replace(profiled.tts, enabled=switch)
    assert effective.settings.earcons is switch
    assert effective.settings.wake_word == profiled.wake_word


def test_a_state_without_switches_leaves_the_profile_as_it_is() -> None:
    effective = apply_state(CONFIG, State("gaming", tts=None, earcons=None))
    assert effective == resolve(CONFIG, "gaming")


def test_a_state_names_a_profile_properly() -> None:
    with pytest.raises(ConfigError, match=r"profile: 'a b' is not a profile name"):
        _ = State("a b")


def test_profiles_are_said_with_spaces_and_default_also_as_normal() -> None:
    assert profile_phrases(("default", "gaming", "late_night", "deep-work")) == {
        "default": "default",
        "normal": "default",
        "por defecto": "default",
        "gaming": "gaming",
        "late night": "late_night",
        "deep work": "deep-work",
    }


def test_a_profile_named_like_a_default_phrase_keeps_its_name() -> None:
    assert profile_phrases(("default", "normal"))["normal"] == "normal"
    assert profile_phrases(("gaming",)) == {"gaming": "gaming"}


def test_the_wake_word_pauses_for_any_app_by_default() -> None:
    wake_word = WakeWordSettings()
    assert (wake_word.pause_for_apps, wake_word.ignore_apps) == (True, ())


def test_a_patch_replaces_the_ignored_apps_and_the_pause() -> None:
    base = Patch(wake_word=WakeWordPatch(ignore_apps=("FreeRDP",))).apply(Settings())
    patch = Patch(wake_word=WakeWordPatch(pause_for_apps=False, ignore_apps=("Discord",)))
    wake_word = patch.apply(base).wake_word
    assert (wake_word.pause_for_apps, wake_word.ignore_apps) == (False, ("Discord",))
    assert Patch().apply(base).wake_word.ignore_apps == ("FreeRDP",)


def test_an_empty_ignored_app_is_reported_with_the_other_problems() -> None:
    with pytest.raises(ConfigError) as error:
        _ = WakeWordSettings(ignore_apps=("FreeRDP", " "), threshold=2.0)
    assert problems(error) == [
        "ignore_apps: an app name must not be empty",
        "threshold: must be between 0 and 1, exclusive, not 2.0",
    ]


def test_the_microphone_is_the_default_source_unless_named() -> None:
    assert Config().microphone is None
    named = config_from(Patch(), {}, microphone="orfeo.echo-cancel")
    assert named.microphone == "orfeo.echo-cancel"


def test_an_empty_microphone_source_is_a_problem() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(Patch(), {}, microphone=" ")
    assert problems(error) == ["audio.source: must not be empty; leave it out for the default"]
