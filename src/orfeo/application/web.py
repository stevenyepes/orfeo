"""Built-in handlers `orfeo.web:search` (D-082), `orfeo.web:open` (D-083, D-233) and
`orfeo.web:link` (D-127)."""

from collections.abc import Callable, Mapping
from dataclasses import replace

from orfeo.application.ports import (
    AppDirectory,
    DefaultBrowser,
    Failure,
    Missed,
    Steps,
    ValueSource,
    WindowLister,
)
from orfeo.domain.apps import App, focus_argv, workspace_argv
from orfeo.domain.browser import last_browser, new_window_argv
from orfeo.domain.catalog import Match
from orfeo.domain.config import Config
from orfeo.domain.language import Language
from orfeo.domain.search import Found
from orfeo.domain.transcript import folded
from orfeo.domain.web import link_argv, link_url, open_argv, site_of, unclaimed

QUERY_SLOT = "query"
SITE_SLOT = "site"
"""A site said after "la página" / "the site": any name in `[web.sites]`."""
BARE_SITE_SLOT = "bare_site"
"""A site said alone ("abre github"): only a name no app claims."""
NAME_SLOT = "name"
"""A site said by any name, which `[web.sites]` may not list (D-233): looked up then."""
LINK_SLOT = "url"
"""A link said whole, or read in a search result by a plan and confirmed aloud."""
WORKSPACE_SLOT = "workspace"
"""Where `open_link` (D-135) or `open_url` (D-256) opens its page, in a new window."""
SITES_SOURCE = "web_sites"
BARE_SITES_SOURCE = "web_sites_bare"

type ConfigInForce = Callable[[], Config | None]
"""The config in force, or None when it has problems."""
type SiteSearch = Callable[[str, Language], Found | Missed | Failure]
"""A web search through `[search]` (D-127), for a site's name (D-233)."""

_BROKEN = Failure("config.toml has problems; `orfeo config check` lists them")


class BrowserFocus:
    """Bring the browser forward after `xdg-open` hands it a link (D-088): a running
    browser opens the tab in its last used window but Hyprland does not focus it, since
    `xdg-open` carries no activation token. Focusing the browser's most recently
    focused window is a second step; a browser not running opens focused by itself."""

    def __init__(self, browser: DefaultBrowser, windows: WindowLister) -> None:
        self._browser: DefaultBrowser = browser
        self._windows: WindowLister = windows

    def default(self) -> App | None:
        """The default browser, read now."""
        return self._browser.browser()

    def then_focus(self, argv: tuple[str, ...], app: App | None = None) -> tuple[str, ...] | Steps:
        """`argv`, then focus `app`, or the default browser when it is None: the window
        `argv` opens, when the browser opens one for it (D-256), else its last used."""
        app = self._browser.browser() if app is None else app
        if app is None:
            return argv
        windows = self._windows.windows()
        if isinstance(windows, Failure):
            return argv
        focus = focus_argv(app, windows)
        return argv if focus is None else Steps((argv, focus), opens=app)

    def on_workspace(
        self,
        workspace: int,
        url: str,
        argv: tuple[str, ...],
        in_force: ConfigInForce,
        browser: App | None = None,
    ) -> Steps:
        """Switch to the workspace, then open the link in a new window of `browser`, or
        the default one (D-135). A running browser handed a link opens it in its last
        used window, wherever that is, so switching first is not enough. The new window
        maps on the workspace and Hyprland focuses it as it maps: no focus step follows.

        A browser that cannot open a new window opens the link as with no workspace,
        `argv` then its window focused, and the steps say so."""
        target = self.default() if browser is None else browser
        config = None if target is None else in_force()
        if target is not None and config is not None:
            new = new_window_argv(target, url, config.browsers)
            if new is not None:
                return Steps((workspace_argv(workspace), new))
        name = "the default browser" if target is None else target.name
        note = (
            f"{name} cannot open a new window on workspace {workspace}, "
            + "so the link opened in its open window"
        )
        match self.then_focus(argv, target):
            case Steps() as steps:
                return replace(steps, note=note)
            case single:
                return Steps((single,), note=note)


class BrowserSearch:
    """Search the web for what was said, with the engine of `[web] search_url`. A config
    with problems searches nowhere: the engine is the user's choice, never guessed."""

    def __init__(self, config: ConfigInForce, focus: BrowserFocus) -> None:
        self._config: ConfigInForce = config
        self._focus: BrowserFocus = focus

    def resolve(self, match: Match) -> tuple[str, ...] | Steps | Failure:
        config = self._config()
        if config is None:
            return _BROKEN
        query = match.slots.get(QUERY_SLOT)
        if query is None:
            return Failure("nothing to search for")
        return self._focus.then_focus(config.web.search_argv(str(query)))


class OpenSite:
    """Open a site of `[web.sites]` by its spoken name, read from the config in force
    when resolving, so a reload that drops the site cannot open its old URL.

    A `name` the config does not list is looked up through `find` (D-233), and the
    first result whose host carries the name opens, with a note naming it; never the
    name of one of `apps`, which `app_open` opens, and never an address made from it.
    Given a workspace, in a new window of the default browser on it (D-256)."""

    def __init__(
        self,
        config: ConfigInForce,
        focus: BrowserFocus,
        *,
        apps: ValueSource | None = None,
        find: SiteSearch | None = None,
    ) -> None:
        self._config: ConfigInForce = config
        self._focus: BrowserFocus = focus
        self._apps: ValueSource | None = apps
        self._find: SiteSearch | None = find

    def resolve(self, match: Match) -> tuple[str, ...] | Steps | Failure:
        config = self._config()
        if config is None:
            return _BROKEN
        named = match.slots.get(NAME_SLOT)
        name = match.slots.get(SITE_SLOT, match.slots.get(BARE_SITE_SLOT, named))
        if name is None:
            return Failure("no site named")
        wanted = folded(str(name))
        on = match.slots.get(WORKSPACE_SLOT)
        workspace = on if isinstance(on, int) else None
        url = next((url for said, url in config.web.sites.items() if folded(said) == wanted), None)
        if url is not None:
            return self._open(url, workspace, config)
        if named is None:
            return Failure(f"no site {name!r} in [web.sites]")
        return self._look_up(str(named), Language(match.language), workspace, config)

    def _open(self, url: str, workspace: int | None, config: Config) -> tuple[str, ...] | Steps:
        argv = open_argv(url)
        if workspace is None:
            return self._focus.then_focus(argv)
        return self._focus.on_workspace(workspace, url, argv, lambda: config)

    def _look_up(
        self, name: str, language: Language, workspace: int | None, config: Config
    ) -> Steps | Failure:
        if self._apps is not None and not unclaimed([name], self._apps.values()):
            return Failure(f"{name!r} is an installed app: app_open opens it, not a site")
        if self._find is None:
            return Failure(f"no site {name!r} in [web.sites], and no [search] to look it up")
        match self._find(name, language):
            case Found(results=results):
                site = site_of(name, (result.url for result in results))
            case Missed(failure=Failure(message=why)) | Failure(message=why):
                return Failure(
                    f"no site {name!r} in [web.sites], and the search for it failed: {why}"
                )
        if site is None:
            return Failure(f"no result of a search for {name!r} is a site by that name")
        opened = self._open(site, workspace, config)
        steps = opened if isinstance(opened, Steps) else Steps((opened,))
        host = site.removeprefix("https://").removesuffix("/")
        note = (
            f"Abrí {host}: lo encontré buscando «{name}»."
            if language is Language.ES
            else f"Opened {host}, found by searching for “{name}”."
        )
        return replace(steps, note=note if steps.note is None else f"{note} {steps.note}")


class OpenLink:
    """Open a link in the default browser (D-127): http or https only, ever, whoever
    wrote it. A bare host is taken as https. In a plan, after a step opened or focused
    a browser of `[browsers]`, in that browser instead (D-133). Given a workspace, in a
    new window of that browser on it (D-135)."""

    def __init__(self, focus: BrowserFocus, apps: AppDirectory, config: ConfigInForce) -> None:
        self._focus: BrowserFocus = focus
        self._apps: AppDirectory = apps
        self._config: ConfigInForce = config

    def resolve(self, match: Match) -> tuple[str, ...] | Steps | Failure:
        return self.resolve_after(match, ())

    def resolve_after(
        self, match: Match, opened: tuple[str, ...]
    ) -> tuple[str, ...] | Steps | Failure:
        said = match.slots.get(LINK_SLOT)
        if not isinstance(said, str) or not said.strip():
            return Failure("no link to open")
        browser = self._browser(opened)
        argv = link_argv(said, browser)
        if isinstance(argv, list):
            return Failure("; ".join(argv))
        workspace = match.slots.get(WORKSPACE_SLOT)
        if isinstance(workspace, int):
            return self._focus.on_workspace(workspace, link_url(said), argv, self._config, browser)
        return self._focus.then_focus(argv, browser)

    def _browser(self, opened: tuple[str, ...]) -> App | None:
        """The browser the plan opened or focused last; None outside a plan, after no
        browser, or with a config that has problems, whose `[browsers]` is unknown."""
        if not opened:
            return None
        config = self._config()
        if config is None:
            return None
        apps = [app for desktop_id in opened if (app := self._apps.app(desktop_id)) is not None]
        return last_browser(apps, config.browsers)


class SiteNames:
    """`[web.sites]` as a `ValueSource`: each spoken name for itself. Given `claimed`,
    only the names none of its phrases take, for templates with the name alone."""

    def __init__(self, config: ConfigInForce, claimed: ValueSource | None = None) -> None:
        self._config: ConfigInForce = config
        self._claimed: ValueSource | None = claimed

    def values(self) -> Mapping[str, str]:
        config = self._config()
        if config is None:
            return {}
        names = list(config.web.sites)
        if self._claimed is not None:
            names = unclaimed(names, self._claimed.values())
        return {name: name for name in names}
