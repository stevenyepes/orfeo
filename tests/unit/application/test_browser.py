import pytest

from orfeo.application.browser import BrowserKeys, browser_handlers
from orfeo.application.ports import Failure, Steps
from orfeo.domain.browser import Browser, BrowserKey, Engine, Shortcut, browser_table
from orfeo.domain.catalog import Match
from orfeo.domain.config import Config
from orfeo.domain.intent import Handler
from orfeo.domain.language import Language
from orfeo.domain.slots import ChoiceSlot, IntSlot
from tests.factories import make_intent
from tests.fakes import FixedWindows, NoWindows, open_windows

NEXT = make_intent(
    "tab_next",
    action=Handler("orfeo.browser:tab_next"),
    slots={},
    templates={Language.ES: ("siguiente pestaña",), Language.EN: ("next tab",)},
)
GO = make_intent(
    "tab_go",
    action=Handler("orfeo.browser:tab_go"),
    slots={
        "tab": IntSlot(name="tab", minimum=1, maximum=8),
        "nth": ChoiceSlot(name="nth", values={"tercera": "3", "última": "last"}),
    },
    templates={
        Language.ES: ("pestaña {tab}", "la {nth} pestaña"),
        Language.EN: ("tab {tab}", "the {nth} tab"),
    },
)
CONFIG = Config()
KITTY_THEN_ZEN = FixedWindows(open_windows("kitty", "zen", "google-chrome"))


def key_state(mods: str, key: str, state: str, address: str = "0x2") -> tuple[str, ...]:
    return (
        "hyprctl",
        "dispatch",
        f'hl.dsp.send_key_state({{ mods = "{mods}", key = "{key}", state = "{state}",'
        + f' window = "address:{address}" }})',
    )


def pressed(mods: str, key: str, address: str = "0x2") -> Steps:
    return Steps((key_state(mods, key, "down", address), key_state(mods, key, "up", address)))


def broken() -> None:
    return None


def test_the_key_goes_to_the_most_recently_focused_browser() -> None:
    handler = BrowserKeys(BrowserKey.TAB_NEXT, lambda: CONFIG, KITTY_THEN_ZEN)
    assert handler.resolve(Match(NEXT, {}, "es")) == pressed("CTRL", "Page_Down")


def test_a_focused_chromium_window_gets_chromium_keys() -> None:
    windows = FixedWindows(open_windows("google-chrome", "zen"))
    handler = BrowserKeys(BrowserKey.TAB_GO, lambda: CONFIG, windows)
    assert handler.resolve(Match(GO, {"tab": 4}, "es")) == pressed("CTRL", "4", "0x1")


@pytest.mark.parametrize(
    ("slots", "key"), [({"tab": 2}, "2"), ({"nth": "3"}, "3"), ({"nth": "last"}, "9")]
)
def test_a_tab_said_as_a_number_an_ordinal_or_the_last(
    slots: dict[str, int | str], key: str
) -> None:
    handler = BrowserKeys(BrowserKey.TAB_GO, lambda: CONFIG, KITTY_THEN_ZEN)
    assert handler.resolve(Match(GO, slots, "es")) == pressed("ALT", key)


def test_a_tab_go_without_a_tab_fails_before_listing_windows() -> None:
    handler = BrowserKeys(BrowserKey.TAB_GO, lambda: CONFIG, NoWindows())
    assert handler.resolve(Match(GO, {}, "es")) == Failure("tab_go: no tab number or 'last' said")


def test_a_tab_without_a_key_fails() -> None:
    handler = BrowserKeys(BrowserKey.TAB_GO, lambda: CONFIG, KITTY_THEN_ZEN)
    assert handler.resolve(Match(GO, {"nth": "12"}, "es")) == Failure(
        "tab '12' has no key: a number from 1 to 8, or 'last'"
    )


def test_the_config_s_keys_are_pressed_for_its_browsers() -> None:
    mine = Browser(Engine.GECKO, {BrowserKey.TAB_NEXT: Shortcut(("CTRL",), "Tab")})
    config = Config(browsers=browser_table({"kitty": mine}))
    handler = BrowserKeys(BrowserKey.TAB_NEXT, lambda: config, KITTY_THEN_ZEN)
    assert handler.resolve(Match(NEXT, {}, "es")) == pressed("CTRL", "Tab", "0x1")


def test_without_a_browser_window_it_fails_clearly() -> None:
    windows = FixedWindows(open_windows("kitty", "org.gnome.Nautilus"))
    handler = BrowserKeys(BrowserKey.TAB_NEXT, lambda: CONFIG, windows)
    assert handler.resolve(Match(NEXT, {}, "en")) == Failure("no browser window is open")


def test_windows_that_cannot_be_listed_fail_with_why() -> None:
    failure = Failure("hyprctl: exit status 1")
    handler = BrowserKeys(BrowserKey.TAB_NEXT, lambda: CONFIG, FixedWindows(failure))
    assert handler.resolve(Match(NEXT, {}, "en")) == failure


def test_a_broken_config_presses_nothing() -> None:
    handler = BrowserKeys(BrowserKey.TAB_NEXT, broken, NoWindows())
    assert handler.resolve(Match(NEXT, {}, "en")) == Failure(
        "config.toml has problems; `orfeo config check` lists them"
    )


def test_every_browser_intent_has_a_handler() -> None:
    handlers = browser_handlers(lambda: CONFIG, NoWindows())
    assert sorted(handlers) == sorted(f"orfeo.browser:{key}" for key in BrowserKey)
