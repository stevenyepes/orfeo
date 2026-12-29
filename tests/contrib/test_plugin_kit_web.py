"""`plugin_kit.web` (D-155): JSON over urllib, every failure a `FetchError`. No real
network: the opener answers only what a test set up, and fails the test otherwise."""

import io
import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from email.message import Message

import pytest

from plugin_kit import USER_AGENT, FetchError, get_json, post_json


@dataclass
class Canned:
    status: int
    body: bytes

    def read(self) -> bytes:
        return self.body


@dataclass
class FakeOpener:
    """Answers each URL it was given once, in any order; any other request fails the test."""

    answers: dict[str, Canned | Exception]
    calls: list[tuple[urllib.request.Request, float]] = field(
        default_factory=list[tuple[urllib.request.Request, float]]
    )

    def __call__(self, request: urllib.request.Request, *, timeout: float) -> Canned:
        if request.full_url not in self.answers:
            pytest.fail(f"unexpected request to {request.full_url}")
        self.calls.append((request, timeout))
        answer = self.answers.pop(request.full_url)
        if isinstance(answer, Exception):
            raise answer
        return answer


def ok(body: object) -> Canned:
    return Canned(200, json.dumps(body).encode())


def headers(request: urllib.request.Request) -> Mapping[str, str]:
    return {name.casefold(): value for name, value in request.header_items()}


def test_get_json_sends_a_generic_user_agent_and_the_query() -> None:
    url = "https://api.example/v1/forecast?latitude=6.25&days=2"
    opener = FakeOpener({url: ok({"temp": 18.5})})
    found = get_json(
        "https://api.example/v1/forecast",
        params={"latitude": "6.25", "days": "2"},
        timeout=2.5,
        opener=opener,
    )
    assert found == {"temp": 18.5}
    [(request, timeout)] = opener.calls
    assert timeout == 2.5
    assert request.get_method() == "GET"
    assert headers(request)["user-agent"] == USER_AGENT == "orfeo-plugin/0.1"
    assert headers(request)["accept"] == "application/json"


def test_params_join_a_url_that_already_has_a_query() -> None:
    opener = FakeOpener({"https://api.example/q?a=1&b=2": ok([])})
    assert get_json("https://api.example/q?a=1", params={"b": "2"}, timeout=1, opener=opener) == []


def test_post_json_sends_its_body_as_json() -> None:
    opener = FakeOpener({"https://api.example/rates": ok({"rate": 3630.89})})
    found = post_json(
        "https://api.example/rates",
        {"pair": "USD/COP"},
        headers={"X-Api": "1"},
        timeout=1,
        opener=opener,
    )
    assert found == {"rate": 3630.89}
    [(request, _)] = opener.calls
    assert request.get_method() == "POST"
    assert request.data == b'{"pair": "USD/COP"}'
    assert headers(request)["content-type"] == "application/json"
    assert headers(request)["x-api"] == "1"
    assert headers(request)["user-agent"] == USER_AGENT


URL = "https://api.example/quote?symbol=SECRET"


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (Canned(503, b"{}"), "api.example: HTTP 503"),
        (Canned(204, b""), "api.example: not JSON"),
        (Canned(200, b"<html>busy</html>"), "api.example: not JSON"),
        (
            urllib.error.HTTPError(URL, 404, "Not Found", Message(), io.BytesIO(b"")),
            "api.example: HTTP 404",
        ),
        (urllib.error.URLError("no route"), "api.example: URLError"),
        (TimeoutError("timed out"), "api.example: TimeoutError"),
        (ConnectionRefusedError(), "api.example: ConnectionRefusedError"),
    ],
)
def test_anything_but_a_2xx_json_answer_is_a_fetch_error_that_names_only_the_host(
    answer: Canned | Exception, said: str
) -> None:
    with pytest.raises(FetchError) as failed:
        _ = get_json(URL, timeout=1, opener=FakeOpener({URL: answer}))
    assert str(failed.value) == said
    assert "SECRET" not in str(failed.value)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://files.example/x"])
def test_only_http_and_https_are_ever_opened(url: str) -> None:
    with pytest.raises(FetchError, match="not an http or https link"):
        _ = get_json(url, timeout=1, opener=FakeOpener({}))


def test_no_time_left_opens_nothing() -> None:
    with pytest.raises(FetchError, match=r"^api\.example: no time left$"):
        _ = get_json(URL, timeout=0, opener=FakeOpener({}))
