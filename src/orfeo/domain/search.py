"""Web lookups (D-127): the search engine `[search]` names, what it found, and how a
model reads it. Results are data a stranger wrote: they reach a model marked off as
such, and a value read from them fills a slot only once confirmed aloud (D-123)."""

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from orfeo.domain.errors import ConfigError
from orfeo.domain.language import Language
from orfeo.domain.providers import DataKind, Privacy, Trust, base_url_problems
from orfeo.domain.web import link_problems

DEFAULT_ENGINE_URL = "http://127.0.0.1:8888"
"""SearXNG on this machine, on its usual port; its contrib unit ships on its own branch."""
SEARCH_TIMEOUT_SECONDS = 5.0
DEFAULT_RESULTS = 5
MAX_RESULTS = 10
RESULTS_LIMIT = 2000
"""Characters of results a model reads in all: snippets, never a page (D-127)."""
_SNIPPET_LIMIT = 400
SOURCE_TITLE_LIMIT = 120
"""Characters of a source's title the answer panel shows (D-144)."""
_LOCALE = re.compile(r"[a-z]{2}(-[A-Z]{2})?")


class SearchKind(StrEnum):
    """The engine's API. Only SearXNG is built; each other would be its own adapter
    behind the same port."""

    SEARXNG = "searxng"


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchSettings:
    """`[search]`: where a lookup's query goes, and how far that is (`trust`, capped by
    `max_trust.search`). Every profile shares it. Raises `ConfigError` with every
    problem."""

    kind: SearchKind = SearchKind.SEARXNG
    base_url: str = DEFAULT_ENGINE_URL
    trust: Trust = Trust.LOCAL
    timeout_seconds: float = SEARCH_TIMEOUT_SECONDS
    results: int = DEFAULT_RESULTS
    """How many results a model reads, at most `MAX_RESULTS`."""
    locales: tuple[tuple[Language, str], ...] = ()
    """The engine's locale per language (`es-CO`): a bare `es` reads as Spain, whose
    dollar is quoted in euros. A tuple, not a mapping: settings key a cache."""

    def __post_init__(self) -> None:
        problems = base_url_problems(self.base_url, self.trust)
        if not 0 < self.timeout_seconds < math.inf:
            problems.append(
                f"timeout_seconds: must be more than 0, and finite, not {self.timeout_seconds}"
            )
        if not 1 <= self.results <= MAX_RESULTS:
            problems.append(f"results: must be from 1 to {MAX_RESULTS}, not {self.results}")
        problems.extend(
            f"locales.{language}: must be like es or es-CO, not {locale!r}"
            for language, locale in self.locales
            if not _LOCALE.fullmatch(locale)
        )
        if problems:
            raise ConfigError(problems)

    def locale(self, language: Language) -> str:
        """What the engine is told the query's language is: `locales`, else `language`."""
        return dict(self.locales).get(language, language.value)


def search_problems(search: SearchSettings | None, privacy: Privacy) -> list[str]:
    """Why `search` may not be sent a query (D-011: fail closed, at load): its trust is
    past `max_trust.search`. The words of a query are not capped by `max_trust.transcript`:
    allowing a search engine is not allowing a model to hear everything."""
    if search is None or privacy.allows(DataKind.SEARCH, search.trust):
        return []
    cap = privacy.max_trust.get(DataKind.SEARCH, Trust.LOCAL)
    return [f"search.trust: {search.trust}, but privacy.max_trust.search is {cap}"]


@dataclass(frozen=True, slots=True)
class Result:
    """One search result: what a model reads of it, never the page."""

    title: str
    url: str
    snippet: str


@dataclass(frozen=True, slots=True)
class Source:
    """A result a web answer came from (D-127, D-144): its link, and its title for the
    answer panel. The title is a stranger's text: kept with its whitespace collapsed,
    without control or format characters (a bidi override would reorder what is shown),
    cut to `SOURCE_TITLE_LIMIT` characters; it may be empty. Raises `ValueError` for a
    link `open_link` would refuse."""

    url: str
    title: str = ""

    def __post_init__(self) -> None:
        if problems := link_problems(self.url):
            raise ValueError("; ".join(problems))
        shown = "".join(c for c in self.title if c.isprintable() or c.isspace())
        object.__setattr__(self, "title", _clip(_line(shown), SOURCE_TITLE_LIMIT))


def usable(result: Result) -> bool:
    """Whether a result may reach a model: an http or https link, as only those can
    be opened (`open_link`), and a title or a snippet to read."""
    url = result.url.strip()
    return not link_problems(url) and bool(result.title.strip() or result.snippet.strip())


def read_results(results: Iterable[Result], limit: int) -> tuple[Result, ...]:
    """The first `limit` usable results, each on one line, a snippet cut short, as many
    as fit in `RESULTS_LIMIT` characters (`fitting`)."""
    kept: list[Result] = []
    for result in results:
        if len(kept) >= limit:
            break
        if usable(result):
            title, snippet = _line(result.title), _line(result.snippet)
            kept.append(Result(title, result.url.strip(), _clip(snippet, _SNIPPET_LIMIT)))
    return fitting(kept)


def _entry(index: int, result: Result) -> str:
    entry = f"{index}. {result.title}\n   {result.url}"
    return f"{entry}\n   {result.snippet}" if result.snippet else entry


def fitting(results: Sequence[Result], limit: int = RESULTS_LIMIT) -> tuple[Result, ...]:
    """The results a model reads: those that fit in `limit` characters as
    `results_text` writes them. One that would not fit whole is left out, and so is
    every one after it."""
    size = 0
    for index, result in enumerate(results, 1):
        size += len(_entry(index, result)) + 1
        if size - 1 > limit:
            return tuple(results[: index - 1])
    return tuple(results)


def results_text(results: Sequence[Result]) -> str:
    """`results` as a model reads them, numbered from 1, as `read_results` keeps them."""
    return "\n".join(_entry(index, result) for index, result in enumerate(results, 1))


def result_sources(results: Iterable[Result]) -> tuple[str, ...]:
    """What a plan's value may be copied from (D-123): each result's title, URL and
    snippet, each alone, so no value is stitched from two of them."""
    return tuple(part for r in results for part in (r.title, r.url, r.snippet) if part)


def _line(text: str) -> str:
    return " ".join(text.split())


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


@dataclass(frozen=True, slots=True)
class Found:
    """What one search found that a model may read, and how far the query went."""

    results: tuple[Result, ...]
    trust: Trust
