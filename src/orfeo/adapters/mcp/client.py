"""An MCP server over Streamable HTTP (D-181), through the official SDK: a stateless
2026-07-28 server answers `server/discover`, an older one is greeted with `initialize`
and keeps its `Mcp-Session-Id`, which the SDK sends back and ends with a DELETE.

Each call opens its own connection and its own event loop, bounded by the plugin's
`timeout_seconds` until the tool answers, and by `CLOSE_SECONDS` more to end the
session: call it from a worker thread, never from a running loop.
Every response body is read up to `RESULT_BYTES_LIMIT`, by the HTTP transport itself,
whatever the SDK does with it."""

import importlib.metadata
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from typing import cast

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from mcp_types import Implementation, TextContent
from pydantic import ValidationError

from orfeo.application.ports import Failure, SignInNeeded, Unreachable
from orfeo.domain.mcp import (
    RESULT_BYTES_LIMIT,
    Json,
    McpAuth,
    McpServer,
    ToolResult,
    ToolSpec,
    clean,
    cut,
)
from orfeo.domain.trouble import PluginFault, PluginTrouble

type Credential = Callable[[], str | SignInNeeded | Failure | None]
"""The bearer token to send, None for no `Authorization`, or why there is none."""
type Renew = Callable[[str], str | SignInNeeded | Failure]
"""A token in place of the one given, which the server refused (D-204), or why not."""

PAGE_LIMIT = 20
"""Pages of `tools/list` read at most: a list that never ends is cut, and a tool past
the cut is missing, so its intents are idle."""
CLOSE_SECONDS = 2.0
"""How long ending a session may take once the tool has answered: an older server's
DELETE. Past it the session is left to the server, and the answer stands."""
MESSAGE_LIMIT = 120
"""The most of a server's own error message said, as of a plugin's (D-119)."""
UNAUTHORIZED = 401
FORBIDDEN = 403


class StreamableHttpMcp:
    """A `McpClient` for one plugin's `[mcp]` server. `credential` is asked before each
    call; a token never reaches a log or a failure's message. An `oauth` server that
    answers 401 has `renew` asked for another token, and the call made once more with
    it: a request refused that way was not carried out."""

    def __init__(  # noqa: PLR0913 - the server, then what a test may set
        self,
        plugin: str,
        server: McpServer,
        credential: Credential = lambda: None,
        *,
        renew: Renew | None = None,
        limit: int = RESULT_BYTES_LIMIT,
        transport: Callable[[], httpx2.AsyncBaseTransport] = httpx2.AsyncHTTPTransport,
        closing: float = CLOSE_SECONDS,
    ) -> None:
        self._plugin: str = plugin
        self._server: McpServer = server
        self._credential: Credential = credential
        self._renew: Renew | None = renew
        self._limit: int = limit
        self._transport: Callable[[], httpx2.AsyncBaseTransport] = transport
        self._closing: float = closing

    def list_tools(self) -> Sequence[ToolSpec] | SignInNeeded | Failure:
        return self._session(_list_tools)

    def call_tool(
        self, name: str, arguments: Mapping[str, Json]
    ) -> ToolResult | SignInNeeded | Failure:
        async def call(client: Client) -> ToolResult:
            result = await client.call_tool(name, dict(arguments))
            structured: object = result.structured_content  # pyright: ignore[reportAny]
            return ToolResult(
                None if structured is None else _object(structured),
                tuple(block.text for block in result.content if isinstance(block, TextContent)),
                result.is_error,
            )

        return self._session(call)

    def _session[T](self, use: Callable[[Client], Awaitable[T]]) -> T | SignInNeeded | Failure:
        token = self._credential()
        if isinstance(token, SignInNeeded | Failure):
            return token
        found = self._attempt(use, token)
        if not isinstance(found, SignInNeeded) or token is None or self._renew is None:
            return found
        fresh = self._renew(token)
        if isinstance(fresh, SignInNeeded | Failure):
            return fresh
        return self._attempt(use, fresh)

    def _attempt[T](
        self, use: Callable[[Client], Awaitable[T]], token: str | None
    ) -> T | SignInNeeded | Failure:
        wire = Wire(self._transport(), self._limit)
        timeout = self._server.timeout_seconds
        url = self._server.url
        closing = self._closing

        async def session() -> T:
            answered: list[T] = []
            try:
                with anyio.move_on_after(timeout) as deadline:
                    async with (
                        httpx2.AsyncClient(
                            transport=wire,
                            headers=None if token is None else {"Authorization": f"Bearer {token}"},
                            timeout=timeout,
                            # No proxy from the environment, which would see the token and
                            # take a server on this machine off it: a transport given is
                            # never proxied, and trust_env=False keeps it so without one.
                            trust_env=False,
                        ) as http,
                        Client(
                            streamable_http_client(
                                url, http_client=http, max_sse_event_size=self._limit
                            ),
                            read_timeout_seconds=timeout,
                            client_info=_ORFEO,
                            cache=None,
                        ) as client,
                    ):
                        answered.append(await use(client))
                        # The tool has answered: ending the session (an older server's
                        # DELETE) gets a deadline of its own, and missing it loses
                        # nothing, where the call's would throw the answer away.
                        deadline.deadline = anyio.current_time() + closing
            except Exception:
                if not answered:
                    raise
            if not answered:
                raise TimeoutError
            return answered[0]

        try:
            return anyio.run(session)
        # The SDK raises from inside its task groups, so whatever went wrong may come
        # wrapped in an ExceptionGroup; each is a call that got no result.
        except Exception as error:  # noqa: BLE001
            return self._failure(error, wire)

    def _failure(self, error: Exception, wire: Wire) -> SignInNeeded | Failure:
        if UNAUTHORIZED in wire.statuses and self._server.auth is McpAuth.OAUTH:
            return SignInNeeded(self._plugin)
        leaves = list(_leaves(error))
        message = f"mcp {self._plugin}: {self._reason(leaves, wire)}"
        if not wire.statuses and any(_unanswered(leaf) for leaf in leaves):
            return Unreachable(message)
        if _timed_out(leaves, wire):
            # Not unreachable, so its intents stay as they are; but to the user it is a
            # server that does not answer.
            return Failure(message, told=PluginTrouble(self._plugin, PluginFault.NOT_RESPONDING))
        return Failure(message)

    def _reason(self, leaves: list[BaseException], wire: Wire) -> str:
        """Why a call got no result, from what the wire saw first, then from what the
        SDK raised; never a header's value."""
        reason: str | None = None
        if wire.over:
            reason = f"the answer is over {self._limit // 1024} KiB"
        elif UNAUTHORIZED in wire.statuses:
            reason = (
                "the server refused the token (HTTP 401)"
                if self._server.auth is McpAuth.BEARER
                else "the server asks for a sign-in, but [mcp] auth is none"
            )
        elif FORBIDDEN in wire.statuses:
            reason = "the server refused (HTTP 403): a scope may be missing"
        elif any(isinstance(leaf, TimeoutError | httpx2.TimeoutException) for leaf in leaves):
            reason = f"no answer from {self._server.url} within {self._server.timeout_seconds:g}s"
        elif any(isinstance(leaf, httpx2.TransportError) for leaf in leaves):
            reason = f"cannot reach {self._server.url}"
        else:
            said = next((leaf for leaf in leaves if isinstance(leaf, MCPError)), None)
            if said is not None:
                reason = cut(clean(said.message), MESSAGE_LIMIT)
            elif any(isinstance(leaf, ValidationError) for leaf in leaves):
                reason = "the server's answer is not MCP"
        return reason or type(leaves[0]).__name__


def _timed_out(leaves: list[BaseException], wire: Wire) -> bool:
    """A call whose reason is the timeout: nothing the wire saw comes before it."""
    refused = UNAUTHORIZED in wire.statuses or FORBIDDEN in wire.statuses
    return (
        not wire.over
        and not refused
        and any(isinstance(leaf, TimeoutError | httpx2.TimeoutException) for leaf in leaves)
    )


def _unanswered(leaf: BaseException) -> bool:
    """A connection that never got an answer: refused, a name not found, cut off. A
    timeout is not one: the server may be working on it."""
    return isinstance(leaf, httpx2.TransportError) and not isinstance(leaf, httpx2.TimeoutException)


async def _list_tools(client: Client) -> list[ToolSpec]:
    tools: list[ToolSpec] = []
    cursor: str | None = None
    for _ in range(PAGE_LIMIT):
        page = await client.list_tools(cursor=cursor)
        tools.extend(ToolSpec(tool.name, _object(tool.input_schema)) for tool in page.tools)
        cursor = page.next_cursor
        if cursor is None:
            break
    return tools


def _orfeo() -> Implementation:
    try:
        version = importlib.metadata.version("orfeo")
    except importlib.metadata.PackageNotFoundError:
        version = "0"
    return Implementation(name="orfeo", version=version)


_ORFEO = _orfeo()


def _leaves(error: BaseException) -> Iterator[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        for inner in error.exceptions:
            yield from _leaves(inner)
    else:
        yield error


def _object(value: object) -> dict[str, Json]:
    """A JSON object the SDK parsed, typed: an input schema, a structured result."""
    found = _json(value)
    return found if isinstance(found, dict) else {}


def _json(value: object) -> Json:
    """`value`, which the SDK parsed from JSON, typed as JSON."""
    match value:
        case bool() | int() | float() | str() | None:
            return value
        case list():
            return [_json(item) for item in cast("list[object]", value)]
        case dict():
            entries = cast("dict[object, object]", value)
            return {str(key): _json(item) for key, item in entries.items()}
        case _:
            return str(value)


class _TooLarge(httpx2.StreamError):
    """A body past the limit: a `StreamError`, which the SDK turns into an error for the
    request that waits on it, where another exception would leave it waiting."""


class Wire(httpx2.AsyncBaseTransport):
    """The HTTP transport of one call: it counts the bytes of each response body and
    stops past `limit`, and keeps every status, for a failure to say what happened."""

    def __init__(self, inner: httpx2.AsyncBaseTransport, limit: int) -> None:
        self._inner: httpx2.AsyncBaseTransport = inner
        self._limit: int = limit
        self.statuses: list[int] = []
        self.over: bool = False

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        response = await self._inner.handle_async_request(request)
        self.statuses.append(response.status_code)
        stream = response.stream
        if isinstance(stream, httpx2.AsyncByteStream):
            response.stream = _Capped(stream, self)
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()

    def limit(self) -> int:
        return self._limit


class _Capped(httpx2.AsyncByteStream):
    def __init__(self, inner: httpx2.AsyncByteStream, wire: Wire) -> None:
        self._inner: httpx2.AsyncByteStream = inner
        self._wire: Wire = wire

    async def __aiter__(self) -> AsyncIterator[bytes]:
        read = 0
        async for chunk in self._inner:
            read += len(chunk)
            if read > self._wire.limit():
                self._wire.over = True
                raise _TooLarge("the response is over the limit")
            yield chunk

    async def aclose(self) -> None:
        await self._inner.aclose()
