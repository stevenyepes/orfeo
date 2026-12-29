import pytest

from orfeo.domain.apps import App, Window
from orfeo.domain.browser import (
    DEFAULT_BROWSERS,
    Browser,
    BrowserKey,
    Engine,
    Shortcut,
    browser_from,
    browser_table,
    engine_of,
    new_window_argv,
    parse_mods,
    parse_shortcut,
    press_argvs,
    target,
)
from orfeo.domain.errors import ConfigError
from tests.fakes import open_windows

GECKO = Browser(Engine.GECKO)
CHROMIUM = Browser(Engine.CHROMIUM)


def keys(browser: Browser, key: BrowserKey, tab: str = "") -> str:
    return str(browser.shortcut(key, tab))


@pytest.mark.parametrize(
    ("key", "pressed"),
    [
        (BrowserKey.TAB_NEXT, "CTRL+Page_Down"),
        (BrowserKey.TAB_PREV, "CTRL+Page_Up"),
        (BrowserKey.TAB_CLOSE, "CTRL+w"),
        (BrowserKey.TAB_REOPEN, "CTRL+SHIFT+t"),
        (BrowserKey.TAB_NEW, "CTRL+t"),
        (BrowserKey.PAGE_RELOAD, "F5"),
        (BrowserKey.PAGE_BACK, "ALT+Left"),
        (BrowserKey.PAGE_FORWARD, "ALT+Right"),
    ],
)
def test_both_engines_share_every_key_but_going_to_a_tab(key: BrowserKey, pressed: str) -> None:
    assert keys(GECKO, key) == keys(CHROMIUM, key) == pressed


def test_going_to_a_tab_is_alt_in_gecko_and_ctrl_in_chromium() -> None:
    assert keys(GECKO, BrowserKey.TAB_GO, "3") == "ALT+3"
    assert keys(CHROMIUM, BrowserKey.TAB_GO, "3") == "CTRL+3"


def test_the_last_tab_is_the_9_key() -> None:
    assert keys(GECKO, BrowserKey.TAB_GO, "last") == "ALT+9"


@pytest.mark.parametrize("tab", ["0", "9", "10", "", "x", "²"])
def test_a_tab_without_a_key_of_its_own_is_refused(tab: str) -> None:
    with pytest.raises(ConfigError, match="has no key"):
        _ = GECKO.shortcut(BrowserKey.TAB_GO, tab)


def test_a_shortcut_is_parsed_with_its_modifiers_in_order() -> None:
    shortcut = parse_shortcut("shift + ctrl+Tab")
    assert shortcut == Shortcut(("CTRL", "SHIFT"), "Tab")
    assert (shortcut.mask, str(shortcut)) == ("CTRLSHIFT", "CTRL+SHIFT+Tab")


def test_every_problem_of_a_shortcut_is_reported() -> None:
    with pytest.raises(ConfigError) as caught:
        _ = parse_shortcut("CTRL+HYPER+CTRL+a b")
    assert caught.value.problems == (
        "'HYPER' is not a modifier (CTRL, SHIFT, ALT, SUPER)",
        "'CTRL' is given twice",
        "'a b' is not a key name (letters, digits and '_')",
    )


@pytest.mark.parametrize("text", ["CTRL+", "", 'CTRL+t", window = "x'])
def test_a_shortcut_without_a_plain_key_name_is_refused(text: str) -> None:
    with pytest.raises(ConfigError, match="is not a key name"):
        _ = parse_shortcut(text)


def test_tab_go_is_overridden_by_its_modifiers_only() -> None:
    assert parse_mods("ctrl+alt") == ("CTRL", "ALT")
    with pytest.raises(ConfigError, match="'1' is not a modifier"):
        _ = parse_mods("ALT+1")


def test_an_entry_replaces_only_the_keys_it_names() -> None:
    browser = browser_from(Engine.GECKO, {"tab_next": "CTRL+Tab", "tab_go": "CTRL"})
    assert keys(browser, BrowserKey.TAB_NEXT) == "CTRL+Tab"
    assert keys(browser, BrowserKey.TAB_GO, "2") == "CTRL+2"
    assert keys(browser, BrowserKey.TAB_PREV) == "CTRL+Page_Up"


def test_every_problem_of_an_entry_is_reported_with_its_key() -> None:
    with pytest.raises(ConfigError) as caught:
        _ = browser_from(
            Engine.CHROMIUM, {"tab_nxt": "CTRL+Tab", "tab_close": "META+w", "tab_go": "ALT+1"}
        )
    assert caught.value.problems == (
        "keys.tab_nxt: not a browser intent (tab_next, tab_prev, tab_go, tab_close,"
        + " tab_reopen, tab_new, page_reload, page_back, page_forward)",
        "keys.tab_close: 'META' is not a modifier (CTRL, SHIFT, ALT, SUPER)",
        "keys.tab_go: '1' is not a modifier (CTRL, SHIFT, ALT, SUPER)",
    )


def test_a_browser_cannot_hold_a_whole_shortcut_for_tab_go() -> None:
    with pytest.raises(ConfigError, match="tab_mods"):
        _ = Browser(Engine.GECKO, {BrowserKey.TAB_GO: Shortcut(("ALT",), "1")})


def test_the_common_browsers_are_known_without_config() -> None:
    table = browser_table({})
    assert table["zen"].engine is Engine.GECKO
    assert table["firefox"].engine is Engine.GECKO
    assert table["google-chrome"].engine is Engine.CHROMIUM
    assert table["brave-browser"].engine is Engine.CHROMIUM
    assert table == DEFAULT_BROWSERS


def test_an_entry_is_added_or_replaces_a_builtin_by_its_casefolded_class() -> None:
    mine = Browser(Engine.CHROMIUM)
    table = browser_table({"Zen": mine, "thorium": mine})
    assert (table["zen"], table["thorium"], table["firefox"]) == (mine, mine, GECKO)


def test_every_problem_of_the_table_is_reported() -> None:
    with pytest.raises(ConfigError) as caught:
        _ = browser_table({" ": GECKO, "Zen": GECKO, "zen": GECKO, "": GECKO})
    assert caught.value.problems == (
        "a window class must not be empty",
        "'zen' and 'Zen' are the same window class",
        "a window class must not be empty",
    )


def test_the_focused_window_wins_when_it_is_a_browser() -> None:
    windows = open_windows("google-chrome", "zen")
    assert target(windows, DEFAULT_BROWSERS) == (windows[0], CHROMIUM)


def test_else_the_most_recently_focused_browser_window() -> None:
    windows = open_windows("kitty", "Zen", "google-chrome")
    assert target(windows, DEFAULT_BROWSERS) == (windows[1], GECKO)


def test_no_browser_window_is_no_target() -> None:
    assert target(open_windows("kitty", "org.gnome.Nautilus"), DEFAULT_BROWSERS) is None


def test_a_shortcut_is_pressed_and_released_in_the_window_by_its_address() -> None:
    window = Window(window_class="zen", address="0xabc")
    assert press_argvs(window, Shortcut(("CTRL", "SHIFT"), "t")) == (
        (
            "hyprctl",
            "dispatch",
            'hl.dsp.send_key_state({ mods = "CTRLSHIFT", key = "t", state = "down",'
            + ' window = "address:0xabc" })',
        ),
        (
            "hyprctl",
            "dispatch",
            'hl.dsp.send_key_state({ mods = "CTRLSHIFT", key = "t", state = "up",'
            + ' window = "address:0xabc" })',
        ),
    )


ZEN = App(desktop_id="zen.desktop", name="Zen", program="/opt/zen/zen-bin")
CHROME = App(desktop_id="google-chrome.desktop", name="Chrome", program="google-chrome-stable")


def test_firefox_forks_and_chromium_open_a_link_in_a_new_window_with_the_same_option() -> None:
    """D-135: the program, the engine's option, then the link as one argument."""
    assert engine_of(ZEN, DEFAULT_BROWSERS) is Engine.GECKO
    assert engine_of(CHROME, DEFAULT_BROWSERS) is Engine.CHROMIUM
    assert new_window_argv(ZEN, "https://hypr.land/", DEFAULT_BROWSERS) == (
        "/opt/zen/zen-bin",
        "--new-window",
        "https://hypr.land/",
    )
    assert new_window_argv(CHROME, "https://hypr.land/", DEFAULT_BROWSERS) == (
        "google-chrome-stable",
        "--new-window",
        "https://hypr.land/",
    )


def test_no_new_window_for_an_engine_without_the_option_a_non_browser_or_no_program() -> None:
    url = "https://hypr.land/"
    assert new_window_argv(ZEN, url, DEFAULT_BROWSERS, {Engine.CHROMIUM: "--new-window"}) is None
    epiphany = App(desktop_id="org.gnome.Epiphany.desktop", name="Web", program="epiphany")
    assert engine_of(epiphany, DEFAULT_BROWSERS) is None
    assert new_window_argv(epiphany, url, DEFAULT_BROWSERS) is None
    wrapped = App(desktop_id="firefox.desktop", name="Firefox")
    assert new_window_argv(wrapped, url, DEFAULT_BROWSERS) is None
    added = {**DEFAULT_BROWSERS, "org.gnome.epiphany": GECKO}
    assert new_window_argv(epiphany, url, added) == ("epiphany", "--new-window", url)
