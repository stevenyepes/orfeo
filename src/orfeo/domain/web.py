"""Where `web_search` sends a query, what `open_url` opens (D-082, D-083, D-233), and the
links `open_link` opens (D-127)."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from urllib.parse import quote_plus, urlsplit

from orfeo.domain.apps import App
from orfeo.domain.catalog import Match
from orfeo.domain.errors import ConfigError
from orfeo.domain.intent import Handler
from orfeo.domain.transcript import folded

QUERY = "{q}"
"""Where the query goes in `search_url`. Replaced as a plain string, never formatted."""
DEFAULT_SEARCH_URL = f"https://www.google.com/search?q={QUERY}"
OPENER = "xdg-open"


@dataclass(frozen=True, slots=True)
class Web:
    """`[web]` of config.toml: the search engine's URL and the sites said by name.

    Every profile shares it. Raises `ConfigError` with every problem; site names are
    stored with whitespace collapsed and casefolded, the URLs stripped."""

    search_url: str = DEFAULT_SEARCH_URL
    sites: Mapping[str, str] = field(default_factory=dict[str, str])

    def __post_init__(self) -> None:
        search_url = self.search_url.strip()
        problems = [f"web.search_url: {p}" for p in search_url_problems(search_url)]
        problems.extend(f"web.sites: {p}" for p in site_problems(self.sites))
        if problems:
            raise ConfigError(problems)
        object.__setattr__(self, "search_url", search_url)
        sites = {site_name(said): url.strip() for said, url in self.sites.items()}
        object.__setattr__(self, "sites", sites)

    def search_argv(self, query: str) -> tuple[str, ...]:
        """Open the search for `query`, URL-encoded, in the default browser."""
        return (OPENER, self.search_url.replace(QUERY, quote_plus(query)))


def search_url_problems(url: str) -> list[str]:
    problems = url_problems(url)
    count = url.count(QUERY)
    if count != 1:
        problems.append(
            f"must hold {QUERY} exactly once, where the query goes (it holds it {count} times)"
        )
    return problems


def site_name(said: str) -> str:
    return " ".join(said.split()).casefold()


def site_problems(sites: Mapping[str, str]) -> list[str]:
    """What is wrong with `[web.sites]` as written: an empty name, two names said the
    same, a URL that is not https."""
    problems: list[str] = []
    said: dict[str, str] = {}
    for name, url in sites.items():
        key = site_name(name)
        if not key:
            problems.append("a site's spoken name must not be empty")
            continue
        if key in said:
            problems.append(f"{name!r} and {said[key]!r} are said the same")
        said[key] = name
        problems.extend(f"{name!r}: {problem}" for problem in url_problems(url.strip()))
    return problems


def url_problems(url: str) -> list[str]:
    """Why `url` cannot be opened: only https, with a host, and nothing a browser would
    read differently from what config check shows (spaces, control characters)."""
    problems: list[str] = []
    try:
        parts = urlsplit(url)
    except ValueError as error:
        return [f"{url!r} is not a URL ({error})"]
    if parts.scheme != "https":
        problems.append(f"{url!r} must be an https:// URL")
    if not parts.hostname:
        problems.append(f"{url!r} has no host")
    if any(c.isspace() or not c.isprintable() for c in url):
        problems.append(f"{url!r} must not hold spaces or control characters")
    return problems


def open_argv(url: str) -> tuple[str, ...]:
    return (OPENER, url)


LINK_SCHEMES = frozenset({"http", "https"})
"""The only links `open_link` opens, ever: xdg-open hands any other scheme to its own
handler (`file:`, `javascript:`, an app's custom one), which may do more than show a
page."""


def link_problems(url: str) -> list[str]:
    """Why `url` is not a link `open_link` may open: http or https, with a host, and
    nothing a browser would read differently from what was confirmed (spaces, control
    characters)."""
    try:
        parts = urlsplit(url)
    except ValueError as error:
        return [f"{url!r} is not a URL ({error})"]
    problems: list[str] = []
    if parts.scheme.casefold() not in LINK_SCHEMES:
        problems.append(f"{url!r} is not an http or https link")
    elif not parts.hostname:
        problems.append(f"{url!r} has no host")
    if any(c.isspace() or not c.isprintable() for c in url):
        problems.append(f"{url!r} must not hold spaces or control characters")
    return problems


def link_url(said: str) -> str:
    """The link `said` names: as said, or with `https://` before a bare host
    ("hyprland.org"), which is how a link is spoken. Anything with a scheme of its own
    keeps it, so `link_problems` refuses it."""
    said = said.strip()
    host = said.split("/", 1)[0]
    if ":" in said or "." not in host or not host.strip("."):
        return said
    return f"https://{said}"


def link_argv(said: str, browser: App | None = None) -> tuple[str, ...] | list[str]:
    """Open the link `said` names, or why it may not be: in `browser` when a plan opened
    or focused one (D-133), through the launcher `app_open` uses, which hands it to the
    app's desktop entry as a URI; in the default browser otherwise."""
    url = link_url(said)
    if problems := link_problems(url):
        return problems
    return open_argv(url) if browser is None else ("gtk-launch", browser.desktop_id, url)


LINK_HANDLER = "orfeo.web:link"
SITE_HANDLER = "orfeo.web:open"


def unlinked(found: Match) -> bool:
    """Whether `found` is an `open_link` reading whose text is no link at all, not even
    a bare host: "abre firefox en el 3" reads as a link "firefox" on workspace 3 (D-135).
    Such a reading is none, so the request goes on to other readings or the slot LLM.
    A text that has a scheme still reads as a link, and `link_problems` refuses it."""
    if found.intent.action != Handler(LINK_HANDLER):
        return False
    said = found.slots.get("url")
    return isinstance(said, str) and ":" not in said and link_url(said) == said.strip()


def unclaimed(sites: Iterable[str], claimed: Iterable[str]) -> list[str]:
    """The site names no other intent's phrase claims, compared without case, accents
    or punctuation: "abre youtube" opens an installed YouTube app, not the site (D-083)."""
    taken = {folded(phrase) for phrase in claimed}
    return [name for name in sites if folded(name) not in taken]


MIN_SITE_NAME = 3
"""Letters a name needs before a search may find its site: "tv" is in too many hosts."""


def site_of(name: str, links: Iterable[str]) -> str | None:
    """The site a search for `name` found (D-233): the first of its results' `links`,
    best first, that is http or https and whose host, its top-level domain aside,
    carries the name compared as letters and digits ("chat gpt" is chatgpt.com, "steam"
    store.steampowered.com), as `https://<host>/`. None when no host does: an address
    is never made from the name, which is how a lookalike domain would be reached."""
    wanted = _letters(name)
    if len(wanted) < MIN_SITE_NAME:
        return None
    for link in links:
        try:
            parts = urlsplit(link)
        except ValueError:
            continue
        host = parts.hostname
        if parts.scheme.casefold() not in LINK_SCHEMES or not host:
            continue
        if any(wanted in _letters(label) for label in host.split(".")[:-1]):
            return f"https://{host}/"
    return None


def _letters(text: str) -> str:
    return "".join(c for c in folded(text) if c.isalnum())
