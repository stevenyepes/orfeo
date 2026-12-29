import pytest

from orfeo.domain.apps import Window
from orfeo.domain.autoprofile import GRACE_SECONDS, AutoProfile, Focus, RuleState
from orfeo.domain.config import (
    AutoProfilePatch,
    Config,
    Patch,
    Settings,
    config_from,
)
from orfeo.domain.errors import AppError, ConfigError

RULE = AutoProfile("gaming", ("steam_app_*", "CS2"))
GAME = Focus("steam_app_730", fullscreen=True)
WINDOWED = Focus("steam_app_730", fullscreen=False)
BROWSER = Focus("zen", fullscreen=True)


@pytest.mark.parametrize(
    ("focus", "matches"),
    [
        (GAME, True),
        (Focus("cs2", fullscreen=True), True),
        (Focus("Steam_App_1", fullscreen=True), True),
        (WINDOWED, False),
        (BROWSER, False),
        (Focus("steam", fullscreen=True), False),
        (Focus("xcs2", fullscreen=True), False),
        (None, False),
    ],
)
def test_a_fullscreen_window_of_a_listed_class_matches(
    focus: Focus | None, *, matches: bool
) -> None:
    assert RULE.matches(focus) is matches


def test_a_dot_in_a_class_is_no_wildcard() -> None:
    assert not AutoProfile("gaming", ("a.b",)).matches(Focus("axb", fullscreen=True))


def test_without_classes_or_a_profile_there_is_no_rule() -> None:
    assert not AutoProfile("gaming").matches(GAME)
    assert not AutoProfile().active


def test_every_problem_of_a_rule_is_reported() -> None:
    with pytest.raises(ConfigError) as error:
        _ = AutoProfile(None, ("game", " "))
    assert list(error.value.problems) == [
        "classes: a window class must not be empty",
        "profile: needed when classes are named",
    ]


def test_the_rule_holds_its_profile_while_its_window_matches() -> None:
    state = RuleState().seen(RULE, GAME, 10.0)
    assert state.held == "gaming"
    assert state.until is None


def test_the_profile_stays_through_the_grace_and_goes_after_it() -> None:
    state = RuleState().seen(RULE, GAME, 10.0).seen(RULE, BROWSER, 20.0)
    assert state.held == "gaming"
    assert state.until == 20.0 + GRACE_SECONDS
    assert state.due(20.0 + GRACE_SECONDS - 0.1).held == "gaming"
    assert state.due(20.0 + GRACE_SECONDS) == RuleState()


def test_an_alt_tab_back_within_the_grace_keeps_the_profile() -> None:
    state = RuleState().seen(RULE, GAME, 10.0).seen(RULE, BROWSER, 20.0).seen(RULE, GAME, 22.0)
    assert state.held == "gaming"
    assert state.until is None
    assert state.due(20.0 + GRACE_SECONDS) == state


def test_leaving_fullscreen_counts_as_the_window_going() -> None:
    state = RuleState().seen(RULE, GAME, 10.0).seen(RULE, WINDOWED, 11.0)
    assert state.until == 11.0 + GRACE_SECONDS


def test_the_grace_counts_from_when_the_window_went_not_from_the_last_look() -> None:
    state = RuleState().seen(RULE, GAME, 0.0).seen(RULE, BROWSER, 1.0).seen(RULE, None, 3.0)
    assert state.until == 1.0 + GRACE_SECONDS
    assert RuleState().seen(RULE, GAME, 0.0).seen(RULE, BROWSER, 1.0, grace=0.5).until == 1.5
    assert state.seen(RULE, BROWSER, 1.0 + GRACE_SECONDS) == RuleState()


def test_a_window_that_never_matched_starts_no_grace() -> None:
    assert RuleState().seen(RULE, BROWSER, 1.0) == RuleState()


def test_a_manual_switch_while_it_matches_quiets_the_rule_until_the_window_goes() -> None:
    state = RuleState().seen(RULE, GAME, 0.0).overruled()
    assert state.held is None
    assert state.seen(RULE, GAME, 5.0).held is None
    gone = state.seen(RULE, BROWSER, 6.0)
    assert gone.held is None
    back_soon = gone.seen(RULE, GAME, 7.0)
    assert back_soon.held is None
    later = gone.due(6.0 + GRACE_SECONDS)
    assert later == RuleState()
    assert later.seen(RULE, GAME, 20.0).held == "gaming"


def test_a_manual_switch_in_the_grace_ends_the_hold_without_quiet() -> None:
    state = RuleState().seen(RULE, GAME, 0.0).seen(RULE, BROWSER, 1.0).overruled()
    assert state == RuleState()
    assert state.seen(RULE, GAME, 2.0).held == "gaming"


def test_a_rule_turned_off_lets_its_profile_go_after_the_grace() -> None:
    state = RuleState().seen(RULE, GAME, 0.0).seen(AutoProfile(), GAME, 1.0)
    assert state.held == "gaming"
    assert state.until == 1.0 + GRACE_SECONDS


def test_a_rule_naming_another_profile_holds_that_one() -> None:
    other = AutoProfile("heavy", ("steam_app_*",))
    assert RuleState().seen(RULE, GAME, 0.0).seen(other, GAME, 1.0).held == "heavy"


def test_a_profile_patches_the_rule() -> None:
    config = config_from(
        Patch(auto_profile=AutoProfilePatch("gaming", ("cs2",))),
        {
            "gaming": Patch(),
            "work": Patch(auto_profile=AutoProfilePatch(classes=())),
            "night": Patch(auto_profile=AutoProfilePatch(classes=("Steam_App_*",))),
        },
    )
    assert config.settings.auto_profile == AutoProfile("gaming", ("cs2",))
    assert not config.profiles["work"].apply(config.settings).auto_profile.active
    night = config.profiles["night"].apply(config.settings).auto_profile
    assert night == AutoProfile("gaming", ("steam_app_*",))


def test_a_rule_naming_no_profile_of_the_config_is_a_problem_everywhere_it_is() -> None:
    with pytest.raises(ConfigError) as error:
        _ = Config(
            Patch(auto_profile=AutoProfilePatch("gamer", ("cs2",))).apply(Settings()),
            {"gaming": Patch(), "work": Patch(auto_profile=AutoProfilePatch(profile="nope"))},
        )
    assert list(error.value.problems) == [
        "auto_profile.profile: no profile 'gamer' (known: default, gaming, work)",
        "profiles.gaming.auto_profile.profile: no profile 'gamer' (known: default, gaming, work)",
        "profiles.work.auto_profile.profile: no profile 'nope' (known: default, gaming, work)",
    ]


def test_a_bad_rule_in_a_profile_is_reported_under_it() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(Patch(), {"gaming": Patch(auto_profile=AutoProfilePatch(classes=("",)))})
    assert list(error.value.problems) == [
        "profiles.gaming.auto_profile.classes: a window class must not be empty",
        "profiles.gaming.auto_profile.profile: needed when classes are named",
    ]


def test_a_focus_with_an_address_is_a_window_to_act_on() -> None:
    focus = Focus("kitty", fullscreen=False, address="0x1f")
    assert focus.window == Window(window_class="kitty", address="0x1f")
    assert Focus("kitty", fullscreen=False).window is None


def test_a_focus_refuses_an_address_lua_may_not_be_given() -> None:
    with pytest.raises(AppError, match="not a window address"):
        _ = Focus("kitty", fullscreen=False, address='0x1"})')
