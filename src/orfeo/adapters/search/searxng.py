"""SearXNG's JSON API (D-127): `/search?q=…&format=json`, over httpx as the model
adapters are. SearXNG forwards the query to public engines from wherever it runs: it
hides who asked, not what was asked."""

from collections.abc import Callable

import httpx

from orfeo.application.ports import Failure, Json
from orfeo.domain.language import Language
from orfeo.domain.search import Result


class SearxngSearch:
    """A `WebSearch` at `base_url`. A failure names the server, never the request: its
    URL holds the query, which is never logged."""

    def __init__(
        self,
        base_url: str,
        transport: httpx.BaseTransport | None = None,
        *,
        locale: Callable[[Language], str] = lambda language: language.value,
    ) -> None:
        self._base_url: str = base_url
        self._locale: Callable[[Language], str] = locale
        self._client: httpx.Client = httpx.Client(base_url=base_url, transport=transport)

    def search(self, query: str, language: Language, *, timeout: float) -> list[Result] | Failure:
        params = {"q": query, "format": "json", "language": self._locale(language)}
        try:
            response = self._client.get("/search", params=params, timeout=timeout)
        except httpx.TimeoutException:
            return Failure(f"searxng: no answer from {self._base_url} within {timeout:.3g}s")
        except httpx.HTTPError as error:
            return Failure(f"searxng: {type(error).__name__} at {self._base_url}")
        if response.is_error:
            return _refused(response.status_code)
        try:
            document: Json = response.json()  # pyright: ignore[reportAny]
        except ValueError:
            return Failure("searxng: the reply is not JSON")
        return results(document)


def _refused(status: int) -> Failure:
    """Why SearXNG answered `status`, with how to fix its two usual causes."""
    match status:
        case 403:
            return Failure(
                "searxng: HTTP 403: its JSON format is off; add json to search.formats"
                + " in its settings.yml"
            )
        case 429:
            return Failure("searxng: HTTP 429: its limiter refused the request; turn it off")
        case _:
            return Failure(f"searxng: HTTP {status}")


def results(document: Json) -> list[Result] | Failure:
    """Each result with a link, as SearXNG lists them, best first; `content` is the
    snippet. A result without a link, or of the wrong shape, is skipped."""
    listed = document.get("results") if isinstance(document, dict) else None
    if not isinstance(listed, list):
        return Failure("searxng: the reply has no results list")
    found: list[Result] = []
    for item in listed:
        if not isinstance(item, dict):
            continue
        url, title, snippet = item.get("url"), item.get("title"), item.get("content")
        if not isinstance(url, str) or not url:
            continue
        found.append(
            Result(
                title if isinstance(title, str) else "",
                url,
                snippet if isinstance(snippet, str) else "",
            )
        )
    return found
