"""JSON over HTTP with the standard library: a timeout on every call, a generic
User-Agent, and anything but a 2xx JSON answer a `FetchError`."""

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Protocol, cast

VERSION = "0.1"
USER_AGENT = f"orfeo-plugin/{VERSION}"
"""Names the client, never the user: no address, account or machine."""


class FetchError(Exception):
    """A call that gave no usable JSON: refused, failed, timed out or not JSON. The
    message names the host, never the query, so it is safe for the log."""


class Response(Protocol):
    status: int

    def read(self) -> bytes: ...


class Opener(Protocol):
    """`urllib.request.urlopen`, or a test's fake."""

    def __call__(self, request: urllib.request.Request, *, timeout: float) -> Response: ...


def _urlopen(request: urllib.request.Request, *, timeout: float) -> Response:
    # `_call` has checked the scheme: http or https, never `file:`.
    return cast("Response", urllib.request.urlopen(request, timeout=timeout))  # noqa: S310


def get_json(
    url: str,
    *,
    params: Mapping[str, str] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float,
    opener: Opener = _urlopen,
) -> object:
    """The JSON at `url`, with `params` as its query."""
    if params:
        url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode(params)}"
    # S310: `_call` refuses any scheme but http and https before anything is opened.
    request = urllib.request.Request(url, headers=_headers(headers))  # noqa: S310
    return _call(request, timeout, opener)


def post_json(
    url: str,
    body: object,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float,
    opener: Opener = _urlopen,
) -> object:
    """The JSON `url` answers to `body`, sent as JSON."""
    sent = {**_headers(headers), "Content-Type": "application/json"}
    data = json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=sent, method="POST")  # noqa: S310
    return _call(request, timeout, opener)


def _headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    return {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}


def _call(request: urllib.request.Request, timeout: float, opener: Opener) -> object:
    host = urllib.parse.urlsplit(request.full_url).hostname or "?"
    if request.type not in {"http", "https"}:
        raise FetchError(f"{host}: not an http or https link")
    if timeout <= 0:
        raise FetchError(f"{host}: no time left")
    try:
        response = opener(request, timeout=timeout)
        status = response.status
        body = response.read()
    except urllib.error.HTTPError as failed:
        raise FetchError(f"{host}: HTTP {failed.code}") from failed
    except (OSError, ValueError) as failed:
        # URLError, a timeout and a refused connection are all OSErrors.
        raise FetchError(f"{host}: {type(failed).__name__}") from failed
    if not 200 <= status < 300:
        raise FetchError(f"{host}: HTTP {status}")
    try:
        parsed: object = json.loads(body)  # pyright: ignore[reportAny]
    except ValueError as failed:
        raise FetchError(f"{host}: not JSON") from failed
    return parsed
