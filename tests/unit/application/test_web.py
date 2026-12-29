import pytest

from orfeo.application.ports import Failure, Missed, Steps
from orfeo.application.web import BrowserFocus, BrowserSearch, OpenLink, OpenSite, SiteNames
from orfeo.domain.apps import App
from orfeo.domain.browser import Browser, Engine
from orfeo.domain.catalog import Match
from orfeo.domain.config import Config
from orfeo.domain.intent import Handler
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.search import Found, Result
from orfeo.domain.slots import DynamicSlot, IntSlot, TextSlot
from orfeo.domain.web import Web
from tests.factories import make_intent
from tests.fakes import (
    FIREFOX,
    KITTY,
    NAUTILUS,
    FixedApps,
    FixedBrowser,
    FixedValues,
    FixedWindows,
    NoWindows,
    open_windows,
)

SEARCH = make_intent(
    "web_search",
    action=Handler("orfeo.web:search"),
    slots={"query": TextSlot(name="query")},
    templates={Language.ES: ("busca {query}",), Language.EN: ("search for {query}",)},
)
OPEN = make_intent(
    "open_url",
    action=Handler("orfeo.web:open"),
    slots={
        "site": DynamicSlot(name="site", source="web_sites"),
        "bare_site": DynamicSlot(name="bare_site", source="web_sites_bare"),
        "name": TextSlot(name="name", max_length=60),
        "workspace": IntSlot(name="workspace", minimum=1, maximum=10),
    },
    templates={
        Language.ES: ("abre la web {site}", "abre {bare_site}", "abre la página de {name}"),
        Language.EN: ("open {site}", "open the {name} website"),
    },
)
LINK = make_intent(
    "open_link",
    action=Handler("orfeo.web:link"),
    slots={
        "url": TextSlot(name="url", max_length=2000),
        "workspace": IntSlot(name="workspace", minimum=1, maximum=10),
    },
    templates={Language.ES: ("abre el enlace {url}",), Language.EN: ("open the link {url}",)},
)
SITES = {"github": "https://github.com", "YouTube": "https://www.youtube.com"}
CONFIG = Config(web=Web("https://duckduckgo.com/?q={q}", SITES))


NO_FOCUS = BrowserFocus(FixedBrowser(None), NoWindows())
"""No default browser: nothing to focus, so the windows are never listed."""


def broken() -> None:
    return None


def unread() -> Config | None:
    pytest.fail("unexpected read of the config")


class NoApps:
    """For a link opened outside a plan: no app is looked up."""

    def values(self) -> dict[str, str]:
        pytest.fail("unexpected listing of the apps")

    def app(self, desktop_id: str) -> App | None:
        pytest.fail(f"unexpected look up of {desktop_id}")


def opener(focus: BrowserFocus) -> OpenLink:
    return OpenLink(focus, NoApps(), unread)


def test_a_search_goes_to_the_configured_engine() -> None:
    match = Match(SEARCH, {"query": "rust tutorials"}, "en")
    assert BrowserSearch(lambda: CONFIG, NO_FOCUS).resolve(match) == (
        "xdg-open",
        "https://duckduckgo.com/?q=rust+tutorials",
    )


def test_without_a_config_file_a_search_goes_to_google() -> None:
    match = Match(SEARCH, {"query": "pasta"}, "es")
    assert BrowserSearch(Config, NO_FOCUS).resolve(match) == (
        "xdg-open",
        "https://www.google.com/search?q=pasta",
    )


def test_a_broken_config_searches_nowhere() -> None:
    failure = Failure("config.toml has problems; `orfeo config check` lists them")
    assert (
        BrowserSearch(broken, NO_FOCUS).resolve(Match(SEARCH, {"query": "pasta"}, "es")) == failure
    )
    assert OpenSite(broken, NO_FOCUS).resolve(Match(OPEN, {"site": "github"}, "es")) == failure


def test_a_search_without_a_query_fails() -> None:
    assert BrowserSearch(lambda: CONFIG, NO_FOCUS).resolve(Match(SEARCH, {}, "es")) == Failure(
        "nothing to search for"
    )


def test_a_site_opens_by_either_slot() -> None:
    sites = OpenSite(lambda: CONFIG, NO_FOCUS)
    assert sites.resolve(Match(OPEN, {"site": "youtube"}, "es")) == (
        "xdg-open",
        "https://www.youtube.com",
    )
    assert sites.resolve(Match(OPEN, {"bare_site": "github"}, "es")) == (
        "xdg-open",
        "https://github.com",
    )


def test_a_site_gone_from_the_config_fails_and_none_named_fails() -> None:
    sites = OpenSite(Config, NO_FOCUS)
    assert sites.resolve(Match(OPEN, {"site": "github"}, "es")) == Failure(
        "no site 'github' in [web.sites]"
    )
    assert sites.resolve(Match(OPEN, {}, "es")) == Failure("no site named")


def test_site_names_offer_every_site_or_only_those_no_app_claims() -> None:
    apps = FixedValues({"youtube": "youtube-pwa.desktop", "firefox": "firefox.desktop"})
    assert SiteNames(lambda: CONFIG).values() == {"github": "github", "youtube": "youtube"}
    assert SiteNames(lambda: CONFIG, claimed=apps).values() == {"github": "github"}
    assert SiteNames(broken, claimed=apps).values() == {}


FOCUS_SECOND = ("hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0x2" })')


def test_a_running_browser_is_focused_after_it_opens_the_link() -> None:
    focus = BrowserFocus(FixedBrowser(FIREFOX), FixedWindows(open_windows("kitty", "firefox")))
    search = BrowserSearch(lambda: CONFIG, focus).resolve(Match(SEARCH, {"query": "pasta"}, "es"))
    site = OpenSite(lambda: CONFIG, focus).resolve(Match(OPEN, {"site": "github"}, "es"))
    assert search == Steps(
        (("xdg-open", "https://duckduckgo.com/?q=pasta"), FOCUS_SECOND), opens=FIREFOX
    )
    assert site == Steps((("xdg-open", "https://github.com"), FOCUS_SECOND), opens=FIREFOX)


def test_the_browsers_most_recently_focused_window_is_the_one_focused() -> None:
    windows = FixedWindows(open_windows("kitty", "firefox", "firefox"))
    focus = BrowserFocus(FixedBrowser(FIREFOX), windows)
    assert focus.then_focus(("xdg-open", "https://github.com")) == Steps(
        (("xdg-open", "https://github.com"), FOCUS_SECOND), opens=FIREFOX
    )


def test_a_browser_not_running_only_opens_the_link() -> None:
    windows = FixedWindows(open_windows("kitty"))
    focus = BrowserFocus(FixedBrowser(FIREFOX), windows)
    assert focus.then_focus(("xdg-open", "https://github.com")) == (
        "xdg-open",
        "https://github.com",
    )
    assert windows.calls == 1


def test_unlisted_windows_still_open_the_link() -> None:
    focus = BrowserFocus(FixedBrowser(FIREFOX), FixedWindows(Failure("hyprctl: gone")))
    assert focus.then_focus(("xdg-open", "https://github.com")) == (
        "xdg-open",
        "https://github.com",
    )


def test_a_link_opens_in_the_browser_and_focuses_it() -> None:
    focus = BrowserFocus(FixedBrowser(FIREFOX), FixedWindows(open_windows("kitty", "firefox")))
    link = opener(focus).resolve(Match(LINK, {"url": "https://hyprland.org/news"}, "es"))
    assert link == Steps((("xdg-open", "https://hyprland.org/news"), FOCUS_SECOND), opens=FIREFOX)


def test_a_bare_host_opens_as_https() -> None:
    link = opener(NO_FOCUS).resolve(Match(LINK, {"url": "hyprland.org"}, "en"))
    assert link == ("xdg-open", "https://hyprland.org")


def test_no_link_but_http_or_https_ever_opens() -> None:
    """D-127: xdg-open hands any other scheme to its own handler."""
    for said in ("file:///etc/passwd", "javascript:alert(1)", "steam://run/570"):
        assert opener(NO_FOCUS).resolve(Match(LINK, {"url": said}, "en")) == Failure(
            f"{said!r} is not an http or https link"
        )
    assert opener(NO_FOCUS).resolve(Match(LINK, {}, "en")) == Failure("no link to open")


CHROME = App(desktop_id="google-chrome.desktop", name="Chrome")
APPS = FixedApps(FIREFOX, KITTY, NAUTILUS, CHROME)
LINK_TO = Match(LINK, {"url": "https://hypr.land/"}, "es")
IN_FIREFOX = ("gtk-launch", "firefox.desktop", "https://hypr.land/")


class NoDefault:
    """For a link opened in the plan's browser: the default one is never asked for."""

    def browser(self) -> App | None:
        pytest.fail("unexpected look for the default browser")


def test_in_a_plan_a_link_opens_in_the_browser_it_opened_and_focuses_it() -> None:
    """D-133: gtk-launch hands the link to the browser's desktop entry as a URI."""
    focus = BrowserFocus(NoDefault(), FixedWindows(open_windows("kitty", "firefox")))
    resolved = OpenLink(focus, APPS, Config).resolve_after(LINK_TO, ("firefox.desktop",))
    assert resolved == Steps((IN_FIREFOX, FOCUS_SECOND), opens=FIREFOX)


def test_the_browser_a_plan_opened_last_is_the_one_and_other_apps_do_not_count() -> None:
    focus = BrowserFocus(NoDefault(), FixedWindows(open_windows("google-chrome", "firefox")))
    opened = ("google-chrome.desktop", "firefox.desktop", "kitty.desktop", "gone.desktop")
    resolved = OpenLink(focus, APPS, Config).resolve_after(LINK_TO, opened)
    assert resolved == Steps((IN_FIREFOX, FOCUS_SECOND), opens=FIREFOX)


def test_a_browser_is_one_of_browsers_classes_including_one_the_user_adds() -> None:
    focus = BrowserFocus(FixedBrowser(None), FixedWindows(open_windows("nautilus")))
    files = ("org.gnome.Nautilus.desktop",)
    assert OpenLink(focus, APPS, Config).resolve_after(LINK_TO, files) == (
        "xdg-open",
        "https://hypr.land/",
    )
    added = Config(browsers={"nautilus": Browser(Engine.GECKO)})
    assert OpenLink(focus, APPS, lambda: added).resolve_after(LINK_TO, files) == Steps(
        (
            ("gtk-launch", "org.gnome.Nautilus.desktop", "https://hypr.land/"),
            ("hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0x1" })'),
        ),
        opens=NAUTILUS,
    )


def test_after_no_browser_or_with_a_broken_config_a_plan_s_link_uses_xdg_open() -> None:
    focus = BrowserFocus(FixedBrowser(None), NoWindows())
    for config, opened in ((Config, "kitty.desktop"), (broken, "firefox.desktop")):
        assert OpenLink(focus, APPS, config).resolve_after(LINK_TO, (opened,)) == (
            "xdg-open",
            "https://hypr.land/",
        )


def test_no_link_but_http_or_https_opens_in_the_plan_s_browser_either() -> None:
    focus = BrowserFocus(NoDefault(), NoWindows())
    said = Match(LINK, {"url": "file:///etc/passwd"}, "es")
    assert OpenLink(focus, APPS, Config).resolve_after(said, ("firefox.desktop",)) == Failure(
        "'file:///etc/passwd' is not an http or https link"
    )


# --- a link on a workspace, in a new window (D-135) --------------------------------------

ZEN = App(desktop_id="zen.desktop", name="Zen", wm_class="zen", program="/opt/zen/zen-bin")
CHROMIUM = App(desktop_id="chromium.desktop", name="Chromium", program="chromium")
EPIPHANY = App(desktop_id="org.gnome.Epiphany.desktop", name="Web", program="epiphany")
WRAPPED = App(desktop_id="firefox.desktop", name="Firefox")
"""A browser whose `Exec` runs a wrapper (`env …`, `flatpak run …`): no program."""
ON_THREE = Match(LINK, {"url": "https://hypr.land/", "workspace": 3}, "es")
SWITCH_TO_THREE = ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 3 })")


def test_on_a_workspace_a_link_opens_in_a_new_window_of_the_default_browser_there() -> None:
    """Switch first, then the browser's own program with `--new-window`: a running
    browser handed the link alone opens a tab in its open window, wherever it is. No
    focus step: the new window maps focused on the workspace, and the browser's last
    used window, which is all `hyprctl clients` can name yet, is elsewhere."""
    focus = BrowserFocus(FixedBrowser(ZEN), NoWindows())
    resolved = OpenLink(focus, NoApps(), Config).resolve(ON_THREE)
    assert resolved == Steps(
        (SWITCH_TO_THREE, ("/opt/zen/zen-bin", "--new-window", "https://hypr.land/"))
    )


def test_on_a_workspace_the_plan_s_browser_is_preferred_over_the_default() -> None:
    focus = BrowserFocus(NoDefault(), NoWindows())
    apps = FixedApps(ZEN, CHROMIUM, KITTY)
    opened = ("chromium.desktop", "kitty.desktop")
    resolved = OpenLink(focus, apps, Config).resolve_after(ON_THREE, opened)
    assert resolved == Steps((SWITCH_TO_THREE, ("chromium", "--new-window", "https://hypr.land/")))


def test_a_bare_host_on_a_workspace_opens_as_https_after_the_option() -> None:
    focus = BrowserFocus(FixedBrowser(ZEN), NoWindows())
    said = Match(LINK, {"url": "hyprland.org", "workspace": 2}, "en")
    assert OpenLink(focus, NoApps(), Config).resolve(said) == Steps(
        (
            ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 2 })"),
            ("/opt/zen/zen-bin", "--new-window", "https://hyprland.org"),
        )
    )


def test_a_browser_with_no_new_window_opens_the_link_as_without_a_workspace_and_says_so() -> None:
    """Not of `[browsers]`, so no engine and no new-window option; or a browser whose
    entry runs a wrapper. The link opens where it would with no workspace, and the
    steps carry a note for the history and the plan's model."""
    windows = FixedWindows(open_windows("kitty", "org.gnome.Epiphany"))
    focus = BrowserFocus(FixedBrowser(EPIPHANY), windows)
    resolved = OpenLink(focus, NoApps(), Config).resolve(ON_THREE)
    assert resolved == Steps(
        (("xdg-open", "https://hypr.land/"), FOCUS_SECOND),
        note="Web cannot open a new window on workspace 3, so the link opened in its open window",
        opens=EPIPHANY,
    )
    wrapped = BrowserFocus(FixedBrowser(WRAPPED), FixedWindows(open_windows("firefox")))
    assert OpenLink(wrapped, NoApps(), Config).resolve(ON_THREE) == Steps(
        (
            ("xdg-open", "https://hypr.land/"),
            ("hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0x1" })'),
        ),
        note="Firefox cannot open a new window on workspace 3, "
        + "so the link opened in its open window",
        opens=WRAPPED,
    )


def test_with_no_browser_at_all_a_link_on_a_workspace_still_opens_and_says_so() -> None:
    resolved = OpenLink(NO_FOCUS, NoApps(), unread).resolve(ON_THREE)
    assert resolved == Steps(
        (("xdg-open", "https://hypr.land/"),),
        note="the default browser cannot open a new window on workspace 3, "
        + "so the link opened in its open window",
    )


def test_without_a_workspace_the_new_window_is_never_used() -> None:
    focus = BrowserFocus(FixedBrowser(ZEN), FixedWindows(open_windows("kitty", "zen")))
    assert opener(focus).resolve(LINK_TO) == Steps(
        (("xdg-open", "https://hypr.land/"), FOCUS_SECOND), opens=ZEN
    )


def test_a_site_on_a_workspace_opens_in_a_new_window_there() -> None:
    """D-256: listed or looked up, as `open_link` opens a link on one (D-135)."""
    focus = BrowserFocus(FixedBrowser(ZEN), NoWindows())
    listed = OpenSite(lambda: CONFIG, focus).resolve(
        Match(OPEN, {"site": "github", "workspace": 3}, "en")
    )
    assert listed == Steps(
        (SWITCH_TO_THREE, ("/opt/zen/zen-bin", "--new-window", "https://github.com"))
    )
    sites = OpenSite(lambda: CONFIG, focus, apps=INSTALLED, find=Finder("Netflix", NETFLIX))
    assert sites.resolve(Match(OPEN, {"name": "Netflix", "workspace": 3}, "en")) == Steps(
        (SWITCH_TO_THREE, ("/opt/zen/zen-bin", "--new-window", "https://www.netflix.com/")),
        note="Opened www.netflix.com, found by searching for “Netflix”.",
    )


def test_a_site_that_could_not_go_to_the_workspace_says_both_things() -> None:
    windows = FixedWindows(open_windows("kitty", "org.gnome.Epiphany"))
    focus = BrowserFocus(FixedBrowser(EPIPHANY), windows)
    sites = OpenSite(lambda: CONFIG, focus, apps=INSTALLED, find=Finder("Netflix", NETFLIX))
    assert sites.resolve(Match(OPEN, {"name": "Netflix", "workspace": 3}, "en")) == Steps(
        (("xdg-open", "https://www.netflix.com/"), FOCUS_SECOND),
        note="Opened www.netflix.com, found by searching for “Netflix”. Web cannot open a new "
        + "window on workspace 3, so the link opened in its open window",
        opens=EPIPHANY,
    )


def test_on_a_workspace_no_link_but_http_or_https_ever_opens() -> None:
    focus = BrowserFocus(NoDefault(), NoWindows())
    for said in ("file:///etc/passwd", "javascript:alert(1)", "--new-tab"):
        match = Match(LINK, {"url": said, "workspace": 3}, "es")
        resolved = OpenLink(focus, NoApps(), unread).resolve(match)
        assert isinstance(resolved, Failure)


def test_the_program_is_the_desktop_entry_s_never_a_value_the_model_gave() -> None:
    """Whatever the slots hold, argv[0] is the app's own `program`, and the link is one
    whole argument after the option."""
    focus = BrowserFocus(FixedBrowser(ZEN), NoWindows())
    said = Match(LINK, {"url": "https://a.example/ /bin/sh -c x", "workspace": 3}, "es")
    assert OpenLink(focus, NoApps(), Config).resolve(said) == Failure(
        "'https://a.example/ /bin/sh -c x' must not hold spaces or control characters"
    )
    said = Match(LINK, {"url": "https://a.example/?x=--private-window", "workspace": 3}, "es")
    resolved = OpenLink(focus, NoApps(), Config).resolve(said)
    assert resolved == Steps(
        (
            SWITCH_TO_THREE,
            ("/opt/zen/zen-bin", "--new-window", "https://a.example/?x=--private-window"),
        )
    )


class Finder:
    """A search for a site that answers what it was set up with, once, for one query."""

    def __init__(self, query: str, answer: Found | Missed | Failure) -> None:
        self._query: str = query
        self._answer: Found | Missed | Failure = answer
        self.asked: list[tuple[str, Language]] = []

    def __call__(self, query: str, language: Language) -> Found | Missed | Failure:
        assert query == self._query, f"unexpected search for {query!r}"
        assert not self.asked, "searched twice"
        self.asked.append((query, language))
        return self._answer


def never(query: str, language: Language) -> Found | Missed | Failure:
    pytest.fail(f"unexpected search for {query!r} in {language}")


def links(*urls: str) -> Found:
    return Found(tuple(Result("t", url, "s") for url in urls), Trust.LOCAL)


NETFLIX = links("https://es.wikipedia.org/wiki/Netflix", "https://www.netflix.com/co/")
INSTALLED = FixedValues({"firefox": "firefox.desktop", "steam": "steam.desktop"})


def test_a_site_named_that_the_config_lists_opens_without_a_search() -> None:
    sites = OpenSite(lambda: CONFIG, NO_FOCUS, apps=INSTALLED, find=never)
    assert sites.resolve(Match(OPEN, {"name": "GitHub"}, "es")) == (
        "xdg-open",
        "https://github.com",
    )


def test_a_site_named_that_no_config_lists_is_the_search_s_first_host_with_the_name() -> None:
    find = Finder("Netflix", NETFLIX)
    sites = OpenSite(lambda: CONFIG, NO_FOCUS, apps=INSTALLED, find=find)
    assert sites.resolve(Match(OPEN, {"name": "Netflix"}, "es")) == Steps(
        (("xdg-open", "https://www.netflix.com/"),),
        note="Abrí www.netflix.com: lo encontré buscando «Netflix».",
    )
    assert find.asked == [("Netflix", Language.ES)]
    english = OpenSite(lambda: CONFIG, NO_FOCUS, apps=INSTALLED, find=Finder("netflix", NETFLIX))
    assert english.resolve(Match(OPEN, {"name": "netflix"}, "en")) == Steps(
        (("xdg-open", "https://www.netflix.com/"),),
        note="Opened www.netflix.com, found by searching for “netflix”.",
    )


def test_a_site_found_by_a_search_focuses_a_running_browser_too() -> None:
    focus = BrowserFocus(FixedBrowser(FIREFOX), FixedWindows(open_windows("kitty", "firefox")))
    sites = OpenSite(lambda: CONFIG, focus, apps=INSTALLED, find=Finder("Netflix", NETFLIX))
    assert sites.resolve(Match(OPEN, {"name": "Netflix"}, "es")) == Steps(
        (("xdg-open", "https://www.netflix.com/"), FOCUS_SECOND),
        note="Abrí www.netflix.com: lo encontré buscando «Netflix».",
        opens=FIREFOX,
    )


def test_an_installed_app_s_name_is_never_searched_for_as_a_site() -> None:
    sites = OpenSite(lambda: CONFIG, NO_FOCUS, apps=INSTALLED, find=never)
    assert sites.resolve(Match(OPEN, {"name": "Steam"}, "es")) == Failure(
        "'Steam' is an installed app: app_open opens it, not a site"
    )


def test_a_site_no_host_carries_or_no_search_finds_is_never_guessed() -> None:
    news = OpenSite(
        lambda: CONFIG,
        NO_FOCUS,
        apps=INSTALLED,
        find=Finder("hacker news", links("https://news.ycombinator.com/")),
    )
    assert news.resolve(Match(OPEN, {"name": "hacker news"}, "en")) == Failure(
        "no result of a search for 'hacker news' is a site by that name"
    )
    down = Failure("searxng: unreachable")
    missed = OpenSite(
        lambda: CONFIG, NO_FOCUS, apps=INSTALLED, find=Finder("netflix", Missed(down, Trust.LOCAL))
    )
    assert missed.resolve(Match(OPEN, {"name": "netflix"}, "es")) == Failure(
        "no site 'netflix' in [web.sites], and the search for it failed: searxng: unreachable"
    )
    off = Finder("netflix", Failure("off"))
    none = OpenSite(lambda: CONFIG, NO_FOCUS, apps=INSTALLED, find=off)
    assert none.resolve(Match(OPEN, {"name": "netflix"}, "es")) == Failure(
        "no site 'netflix' in [web.sites], and the search for it failed: off"
    )


def test_without_a_search_a_site_the_config_does_not_list_fails_as_before() -> None:
    sites = OpenSite(lambda: CONFIG, NO_FOCUS, apps=INSTALLED)
    assert sites.resolve(Match(OPEN, {"name": "netflix"}, "es")) == Failure(
        "no site 'netflix' in [web.sites], and no [search] to look it up"
    )
    listed = OpenSite(Config, NO_FOCUS, apps=INSTALLED, find=never)
    assert listed.resolve(Match(OPEN, {"site": "github"}, "es")) == Failure(
        "no site 'github' in [web.sites]"
    )
