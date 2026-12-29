"""The daemon's socket for a client that lives on an event loop: Orfeo's app (D-213).

Each request opens a connection of its own: the daemon answers one connection's
requests in order, so a slow one (a provider listing its models, a reload) would hold
up every other on a shared connection, while separate connections are served side by
side. The events come on one long-lived `subscribe` connection that is made again
whenever the daemon goes away, until the stream is closed.
"""

import asyncio
import contextlib
import itertools
import json
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure

ANSWER_LIMIT = 16 * 1024 * 1024
"""The longest answer line read: a request is capped at 64 KiB, an answer is not, and
`config_get` carries the whole merged config."""
REQUEST_TIMEOUT = 10.0
"""How long an answer may take by default: past `provider_models`' own 5 s."""
RETRY_SECONDS = 0.5
RETRY_MOST_SECONDS = 5.0

_ANSWER: TypeAdapter[dict[str, object]] = TypeAdapter(dict[str, object])


@dataclass(frozen=True, slots=True)
class Connected:
    """The event stream reached the daemon: what was shown may be stale, so ask again."""


@dataclass(frozen=True, slots=True)
class Disconnected:
    """The daemon is not answering; the stream tries again by itself."""

    reason: str


@dataclass(frozen=True, slots=True)
class Event:
    """One event the daemon published, as it sent it."""

    body: dict[str, object]

    @property
    def name(self) -> str:
        name = self.body.get("event")
        return name if isinstance(name, str) else ""


type StreamItem = Connected | Disconnected | Event


class AsyncDaemon:
    """Requests to the daemon at `path`, each answered or failed as a value."""

    def __init__(self, path: Path, timeout: float = REQUEST_TIMEOUT) -> None:
        self._path: Path = path
        self._timeout: float = timeout
        self._ids: itertools.count[int] = itertools.count(1)

    @property
    def path(self) -> Path:
        return self._path

    async def ask(
        self, request: dict[str, Json], *, within: float | None = None
    ) -> dict[str, object] | Failure:
        """The daemon's answer to `request`, its `id` taken off, or why there is none;
        `within` seconds at most, the client's own timeout when not given."""
        request_id = next(self._ids)
        try:
            async with asyncio.timeout(self._timeout if within is None else within):
                line = await self._exchange({**request, "id": request_id})
        except TimeoutError:
            return Failure(f"the daemon did not answer {request.get('cmd')!r} in time")
        if isinstance(line, Failure):
            return line
        try:
            answer = _ANSWER.validate_json(line)
        except ValidationError:
            return Failure(
                "the daemon gave no answer" if not line else "the daemon's answer is not JSON"
            )
        if answer.pop("id", None) != request_id:
            return Failure("the daemon answered another request")
        return answer

    async def _exchange(self, request: dict[str, Json]) -> bytes | Failure:
        connected = await _connect(self._path)
        if isinstance(connected, Failure):
            return connected
        reader, writer = connected
        try:
            writer.write(_line(request))
            await writer.drain()
            return await reader.readline()
        except ValueError:
            return Failure(f"the daemon's answer is longer than {ANSWER_LIMIT} bytes")
        except OSError as error:
            return Failure(f"the daemon hung up: {error.strerror or error}")
        finally:
            await _close(writer)


class EventStream:
    """The daemon's events, as a `subscribe` connection brings them, with `Connected`
    and `Disconnected` as the daemon comes and goes.

    `ui` stays false for a window that shows no feedback of its own: a subscriber with
    `ui` true silences the daemon's toasts while it is connected (D-055). `want_ui`
    changes it while the stream runs (D-215): the stream subscribes again at once, as
    the other kind, and goes on without a `Connected`, since nothing it showed is stale
    but what came in between."""

    def __init__(
        self,
        path: Path,
        *,
        ui: bool = False,
        retry: float = RETRY_SECONDS,
        retry_most: float = RETRY_MOST_SECONDS,
    ) -> None:
        self._path: Path = path
        self._ui: bool = ui
        self._retry: float = retry
        self._retry_most: float = retry_most
        self._switch: asyncio.Event = asyncio.Event()

    @property
    def ui(self) -> bool:
        return self._ui

    def want_ui(self, ui: bool) -> None:  # noqa: FBT001 - one flag, the stream's kind
        """Subscribe as a feedback UI (`ui` true) or not, from now on."""
        if ui != self._ui:
            self._ui = ui
            self._switch.set()

    async def items(self) -> AsyncGenerator[StreamItem]:
        """Each item, for as long as it is iterated; a lost daemon is waited for, at
        doubling waits up to `retry_most`, and told once until it is back."""
        wait = self._retry
        told: str | None = None
        again = False  # the last subscription ended only to subscribe as the other kind
        while True:
            connected = await _connect(self._path)
            if isinstance(connected, Failure):
                again = False
                if told != connected.message:
                    told = connected.message
                    yield Disconnected(connected.message)
                await asyncio.sleep(wait)
                wait = min(wait * 2, self._retry_most)
                continue
            reader, writer = connected
            self._switch.clear()
            try:
                reason = await self._subscribe(reader, writer)
                if reason is None:
                    wait = self._retry
                    if not again:
                        told = None
                        yield Connected()
                    again = False
                    async for event in self._events(reader):
                        yield event
                    if self._switch.is_set():
                        again = True
                        continue
                    reason = "the daemon closed the event stream"
            finally:
                await _close(writer)
            again = False
            if told != reason:
                told = reason
                yield Disconnected(reason)
            await asyncio.sleep(wait)
            wait = min(wait * 2, self._retry_most)

    async def _subscribe(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> str | None:
        """None once subscribed, else why not."""
        try:
            writer.write(_line({"cmd": "subscribe", "ui": self._ui}))
            await writer.drain()
            line = await reader.readline()
        except (OSError, ValueError) as error:
            return f"cannot subscribe: {error}"
        try:
            answer = _ANSWER.validate_json(line)
        except ValidationError:
            return "the daemon did not take the subscription"
        if answer.get("subscribed") is not True:
            return f"the daemon refused the subscription: {answer.get('error', answer)}"
        return None

    async def _events(self, reader: asyncio.StreamReader) -> AsyncGenerator[Event]:
        """The events of one subscription, until it ends or `want_ui` asks for the
        other kind."""
        while True:
            line_read = asyncio.ensure_future(reader.readline())
            switched = asyncio.ensure_future(self._switch.wait())
            try:
                _ = await asyncio.wait({line_read, switched}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                _ = switched.cancel()
                if not line_read.done():
                    _ = line_read.cancel()
            if not line_read.done():
                return
            try:
                line = line_read.result()
            except OSError, ValueError:
                return
            if not line:
                return
            with contextlib.suppress(ValidationError):
                yield Event(_ANSWER.validate_json(line))


async def _connect(
    path: Path,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter] | Failure:
    try:
        return await asyncio.open_unix_connection(path, limit=ANSWER_LIMIT)
    except FileNotFoundError, ConnectionRefusedError:
        return Failure(f"the daemon is not running (no answer on {path})")
    except OSError as error:
        return Failure(f"cannot reach the daemon on {path}: {error.strerror or error}")


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()


def _line(request: dict[str, Json]) -> bytes:
    return json.dumps(request, ensure_ascii=False).encode() + b"\n"
