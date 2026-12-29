"""The SearXNG adapter (D-127) over httpx's mock transport: the JSON API asked, results
read, and every failure named without the query."""

import httpx
import pytest

from orfeo.adapters.search.searxng import SearxngSearch, results
from orfeo.application.ports import Failure, Json
from orfeo.domain.language import Language
from orfeo.domain.search import Result, SearchSettings

BASE = "http://127.0.0.1:8888"
QUERY = "el tiempo en Bogotá"
DOCUMENT: Json = {
    "results": [
        {"url": "https://tiempo.example/bogota", "title": "Bogotá", "content": "24 °C"},
        {"url": "https://clima.example/co", "title": "Clima", "content": None},
        {"title": "no link"},
        "not a result",
    ]
}


def engine(
    answer: httpx.Response | Exception,
    seen: list[httpx.Request] | None = None,
    settings: SearchSettings | None = None,
) -> SearxngSearch:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    transport = httpx.MockTransport(handle)
    if settings is None:
        return SearxngSearch(BASE, transport=transport)
    return SearxngSearch(BASE, transport=transport, locale=settings.locale)


def test_a_search_asks_the_json_api_in_the_language_and_reads_the_results() -> None:
    seen: list[httpx.Request] = []
    found = engine(httpx.Response(200, json=DOCUMENT), seen).search(QUERY, Language.ES, timeout=4.0)
    assert found == [
        Result("Bogotá", "https://tiempo.example/bogota", "24 °C"),
        Result("Clima", "https://clima.example/co", ""),
    ]
    [request] = seen
    assert (request.url.path, dict(request.url.params)) == (
        "/search",
        {"q": QUERY, "format": "json", "language": "es"},
    )
    assert request.extensions["timeout"]["read"] == 4.0


def test_a_search_is_asked_in_the_language_s_configured_locale() -> None:
    seen: list[httpx.Request] = []
    settings = SearchSettings(locales=((Language.ES, "es-CO"),))
    searxng = engine(httpx.Response(200, json=DOCUMENT), seen, settings)
    _ = searxng.search(QUERY, Language.ES, timeout=4.0)
    _ = searxng.search("weather", Language.EN, timeout=4.0)
    assert [request.url.params["language"] for request in seen] == ["es-CO", "en"]


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        (
            httpx.Response(403),
            "searxng: HTTP 403: its JSON format is off; add json to search.formats"
            + " in its settings.yml",
        ),
        (
            httpx.Response(429),
            "searxng: HTTP 429: its limiter refused the request; turn it off",
        ),
        (httpx.Response(502), "searxng: HTTP 502"),
        (httpx.Response(200, text="<html>"), "searxng: the reply is not JSON"),
        (httpx.Response(200, json={"answers": []}), "searxng: the reply has no results list"),
        (httpx.ReadTimeout("slow"), f"searxng: no answer from {BASE} within 4s"),
        (httpx.ConnectError("refused"), f"searxng: ConnectError at {BASE}"),
    ],
)
def test_every_failure_names_the_server_never_the_query(
    answer: httpx.Response | Exception, failure: str
) -> None:
    found = engine(answer).search(QUERY, Language.EN, timeout=4.0)
    assert found == Failure(failure)
    assert "Bogot" not in str(found)


def test_a_document_that_is_not_an_object_has_no_results() -> None:
    assert results(["x"]) == Failure("searxng: the reply has no results list")
