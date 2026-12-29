"""Browser control, level 1 (D-089): a browser's own tab and page shortcuts, pressed in
its window through Hyprland, so it need not be focused."""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from orfeo.domain.apps import App, Window, key_argv
from orfeo.domain.errors import ConfigError


class Engine(StrEnum):
    GECKO = "gecko"
    CHROMIUM = "chromium"


class BrowserKey(StrEnum):
    """What a shortcut does; each is the intent of the same id."""

    TAB_NEXT = "tab_next"
    TAB_PREV = "tab_prev"
    TAB_GO = "tab_go"
    TAB_CLOSE = "tab_close"
    TAB_REOPEN = "tab_reopen"
    TAB_NEW = "tab_new"
    PAGE_RELOAD = "page_reload"
    PAGE_BACK = "page_back"
    PAGE_FORWARD = "page_forward"


MODIFIERS: tuple[str, ...] = ("CTRL", "SHIFT", "ALT", "SUPER")
"""In the order a shortcut is written. Hyprland reads a mod mask by the names it holds,
so they are joined with nothing between them ("CTRLSHIFT")."""
# An xkb key name, spliced into a Lua expression for hyprctl (D-043).
_KEY_NAME = re.compile(r"[A-Za-z0-9_]+")

LAST_TAB = "last"
"""`tab_go`'s last tab: the 9 key, which both engines take as the last tab, not the
ninth. So a tab number goes up to 8."""
TAB_NUMBERS = range(1, 9)


@dataclass(frozen=True, slots=True)
class Shortcut:
    """Modifiers held while one key is pressed, written "CTRL+SHIFT+t"."""

    mods: tuple[str, ...]
    key: str

    def __post_init__(self) -> None:
        problems = _mod_problems(self.mods)
        if not _KEY_NAME.fullmatch(self.key):
            problems.append(f"{self.key!r} is not a key name (letters, digits and '_')")
        if problems:
            raise ConfigError(problems)
        object.__setattr__(self, "mods", _ordered(self.mods))

    @property
    def mask(self) -> str:
        return "".join(self.mods)

    def __str__(self) -> str:
        return "+".join((*self.mods, self.key))


def _mod_problems(mods: Iterable[str]) -> list[str]:
    mods = list(mods)
    problems = [
        f"{mod!r} is not a modifier ({', '.join(MODIFIERS)})"
        for mod in mods
        if mod not in MODIFIERS
    ]
    problems.extend(
        f"{mod!r} is given twice" for mod in sorted({m for m in mods if mods.count(m) > 1})
    )
    return problems


def _ordered(mods: Iterable[str]) -> tuple[str, ...]:
    held = set(mods)
    return tuple(mod for mod in MODIFIERS if mod in held)


def parse_shortcut(text: str) -> Shortcut:
    """ "CTRL+SHIFT+t" → its modifiers (any case) and the key (as written); raises
    `ConfigError` with every problem."""
    *mods, key = (part.strip() for part in text.split("+"))
    return Shortcut(tuple(mod.upper() for mod in mods), key)


def parse_mods(text: str) -> tuple[str, ...]:
    """ "CTRL+ALT" → the modifiers `tab_go` holds with the tab's digit; raises
    `ConfigError` with every problem."""
    mods = [part.strip().upper() for part in text.split("+")]
    if problems := _mod_problems(mods):
        raise ConfigError(problems)
    return _ordered(mods)


def _keys(mods: str, key: str) -> Shortcut:
    return Shortcut(tuple(mods.split()), key)


# Both engines agree on everything but `tab_go`: Firefox and Chrome on Linux. Ctrl+Page
# Down rather than Ctrl+Tab, which Firefox can set to switch in recently used order.
DEFAULT_KEYS: Mapping[BrowserKey, Shortcut] = {
    BrowserKey.TAB_NEXT: _keys("CTRL", "Page_Down"),
    BrowserKey.TAB_PREV: _keys("CTRL", "Page_Up"),
    BrowserKey.TAB_CLOSE: _keys("CTRL", "w"),
    BrowserKey.TAB_REOPEN: _keys("CTRL SHIFT", "t"),
    BrowserKey.TAB_NEW: _keys("CTRL", "t"),
    BrowserKey.PAGE_RELOAD: _keys("", "F5"),
    BrowserKey.PAGE_BACK: _keys("ALT", "Left"),
    BrowserKey.PAGE_FORWARD: _keys("ALT", "Right"),
}
TAB_MODS: Mapping[Engine, tuple[str, ...]] = {
    Engine.GECKO: ("ALT",),
    Engine.CHROMIUM: ("CTRL",),
}
"""Held with a digit to go to that tab: Alt+N in Firefox and Zen on Linux, Ctrl+N in
Chromium."""


@dataclass(frozen=True, slots=True)
class Browser:
    """One `[browsers]` entry: the engine, whose keys it uses, and the keys it presses
    instead. `tab_mods` replaces only the modifiers of `tab_go`: the digit is the tab."""

    engine: Engine
    keys: Mapping[BrowserKey, Shortcut] = field(default_factory=dict[BrowserKey, Shortcut])
    tab_mods: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if BrowserKey.TAB_GO in self.keys:
            raise ConfigError(["keys.tab_go: names only the modifiers; it is set by tab_mods"])

    def shortcut(self, key: BrowserKey, tab: str = "") -> Shortcut:
        """The shortcut for `key`; for `tab_go`, `tab` is a number of `TAB_NUMBERS` or
        `LAST_TAB`."""
        if key is not BrowserKey.TAB_GO:
            return self.keys.get(key, DEFAULT_KEYS[key])
        mods = TAB_MODS[self.engine] if self.tab_mods is None else self.tab_mods
        return Shortcut(mods, tab_digit(tab))


def tab_digit(tab: str) -> str:
    """The digit key for a tab: its number, or 9 for the last one."""
    if tab == LAST_TAB:
        return "9"
    if tab.isdecimal() and int(tab) in TAB_NUMBERS:
        return str(int(tab))
    raise ConfigError([f"tab {tab!r} has no key: a number from 1 to 8, or {LAST_TAB!r}"])


def browser_from(engine: Engine, written: Mapping[str, str]) -> Browser:
    """A `[browsers]` entry as written, keys by intent id; raises `ConfigError` with every
    problem, each prefixed with `keys.<intent>`."""
    problems: list[str] = []
    keys: dict[BrowserKey, Shortcut] = {}
    tab_mods: tuple[str, ...] | None = None
    for name, text in written.items():
        where = f"keys.{name}"
        if name not in BrowserKey:
            known = ", ".join(BrowserKey)
            problems.append(f"{where}: not a browser intent ({known})")
            continue
        try:
            if name == BrowserKey.TAB_GO:
                tab_mods = parse_mods(text)
            else:
                keys[BrowserKey(name)] = parse_shortcut(text)
        except ConfigError as error:
            problems.extend(f"{where}: {problem}" for problem in error.problems)
    if problems:
        raise ConfigError(problems)
    return Browser(engine, keys, tab_mods)


DEFAULT_BROWSERS: Mapping[str, Browser] = {
    **dict.fromkeys(
        ("firefox", "firefox-esr", "firefox-developer-edition", "librewolf", "zen", "floorp"),
        Browser(Engine.GECKO),
    ),
    **dict.fromkeys(
        (
            "google-chrome",
            "chromium",
            "brave-browser",
            "vivaldi-stable",
            "microsoft-edge",
        ),
        Browser(Engine.CHROMIUM),
    ),
}
"""Window classes known to be browsers with no config: each engine's common ones."""


def browser_table(written: Mapping[str, Browser]) -> dict[str, Browser]:
    """`[browsers]` over the defaults, each class casefolded; raises `ConfigError` with
    every problem: an empty class, two classes written the same."""
    problems: list[str] = []
    said: dict[str, str] = {}
    table = dict(DEFAULT_BROWSERS)
    for window_class, browser in written.items():
        key = window_class.strip().casefold()
        if not key:
            problems.append("a window class must not be empty")
            continue
        if key in said:
            problems.append(f"{window_class!r} and {said[key]!r} are the same window class")
        said[key] = window_class
        table[key] = browser
    if problems:
        raise ConfigError(problems)
    return table


def target(
    windows: Iterable[Window], browsers: Mapping[str, Browser]
) -> tuple[Window, Browser] | None:
    """The browser window to press keys in: of `windows`, most recently focused first,
    the first whose class is a browser's. The focused window wins when it is one."""
    known = {window_class.casefold(): browser for window_class, browser in browsers.items()}
    for window in windows:
        browser = known.get(window.window_class.casefold())
        if browser is not None:
            return window, browser
    return None


def press_argvs(window: Window, shortcut: Shortcut) -> tuple[tuple[str, ...], ...]:
    """Press and release the shortcut's key in `window`, its modifiers declared held.

    Not pressed as keys of their own, as a paste into a remote desktop needs (D-054): a
    browser reads the declared state, a lone Alt press and release would open Firefox's
    menu bar, and a modifier left down by a failed step would stay held.
    """
    return (
        key_argv(window, shortcut.key, "down", shortcut.mask),
        key_argv(window, shortcut.key, "up", shortcut.mask),
    )


def is_browser(app: App, browsers: Mapping[str, Browser]) -> bool:
    """Whether `app` is a browser of the `[browsers]` table: one of its window classes
    is the app's (D-133)."""
    return any(app.owns(window_class) for window_class in browsers)


def last_browser(apps: Sequence[App], browsers: Mapping[str, Browser]) -> App | None:
    """Of `apps`, in the order a plan opened or focused them, the last that is a
    browser: where a link the plan opens goes (D-133)."""
    return next((app for app in reversed(apps) if is_browser(app, browsers)), None)


NEW_WINDOW: Mapping[Engine, str] = {
    Engine.GECKO: "--new-window",
    Engine.CHROMIUM: "--new-window",
}
"""The option that has a browser open a link in a window of its own, even when it is
already running (D-135): Firefox and its forks, and every Chromium, take the same one.
An engine missing here opens no new window."""


def engine_of(app: App, browsers: Mapping[str, Browser]) -> Engine | None:
    """The engine of `app`, when it owns a window class of the `[browsers]` table."""
    return next(
        (browser.engine for window_class, browser in browsers.items() if app.owns(window_class)),
        None,
    )


def new_window_argv(
    app: App,
    url: str,
    browsers: Mapping[str, Browser],
    options: Mapping[Engine, str] = NEW_WINDOW,
) -> tuple[str, ...] | None:
    """Open `url` in a new window of `app` (D-135): the program its desktop entry runs,
    the engine's option, then the link as one argument. None when the app is no browser
    of `browsers`, its engine has no such option, or its entry names no plain program.

    `url` must already have passed `link_problems`."""
    engine = engine_of(app, browsers)
    option = None if engine is None else options.get(engine)
    if option is None or app.program is None:
        return None
    return (app.program, option, url)
