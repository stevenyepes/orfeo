"""Built-in handlers `orfeo.browser:<intent>`, one per browser intent (D-089): the
browser's own shortcut for the intent, pressed in its window."""

from collections.abc import Mapping

from orfeo.application.ports import Failure, IntentHandler, Steps, WindowLister
from orfeo.application.web import ConfigInForce
from orfeo.domain.browser import LAST_TAB, BrowserKey, press_argvs, target
from orfeo.domain.catalog import Match
from orfeo.domain.errors import ConfigError

TAB_SLOT = "tab"
"""`tab_go`'s tab said as a number."""
NTH_SLOT = "nth"
"""`tab_go`'s tab said as an ordinal, or the last one (`LAST_TAB`)."""
HANDLER_PREFIX = "orfeo.browser:"

_BROKEN = Failure("config.toml has problems; `orfeo config check` lists them")
_NO_BROWSER = Failure("no browser window is open")


class BrowserKeys:
    """Press `key`'s shortcut in the focused window when it is a browser's, else in the
    most recently focused browser window. The shortcut is fixed by the intent and the
    browser's engine; a tab number only picks a digit key from a table, so nothing said
    reaches Hyprland."""

    def __init__(self, key: BrowserKey, config: ConfigInForce, windows: WindowLister) -> None:
        self._key: BrowserKey = key
        self._config: ConfigInForce = config
        self._windows: WindowLister = windows

    def resolve(self, match: Match) -> Steps | Failure:
        config = self._config()
        if config is None:
            return _BROKEN
        tab = ""
        if self._key is BrowserKey.TAB_GO:
            tab = str(match.slots.get(TAB_SLOT, match.slots.get(NTH_SLOT, "")))
            if not tab:
                return Failure(f"{match.intent.id}: no tab number or {LAST_TAB!r} said")
        windows = self._windows.windows()
        if isinstance(windows, Failure):
            return windows
        found = target(windows, config.browsers)
        if found is None:
            return _NO_BROWSER
        window, browser = found
        try:
            return Steps(press_argvs(window, browser.shortcut(self._key, tab)))
        except ConfigError as error:
            return Failure("; ".join(error.problems))


def browser_handlers(config: ConfigInForce, windows: WindowLister) -> Mapping[str, IntentHandler]:
    """Every browser intent's handler, by its `handler:` target."""
    return {f"{HANDLER_PREFIX}{key}": BrowserKeys(key, config, windows) for key in BrowserKey}
