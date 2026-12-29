"""The daemon's Unix socket (D-022, D-046): one request per line, one response per request,
and a `subscribe` that turns a connection into an event stream."""

import asyncio
import contextlib
import logging
import socket
import stat
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path

from orfeo.adapters.ipc.protocol import (
    MAX_LINE,
    Json,
    Request,
    RequestError,
    RequestId,
    SubscribeRequest,
    ToolRequest,
    encode,
    parse_request,
)
from orfeo.application.feedback import Presence
from orfeo.domain.errors import OrfeoError

type Handler = Callable[[Request], Awaitable[dict[str, Json]]]

_log = logging.getLogger(__name__)

# How many events a subscriber may fall behind before it is disconnected.
EVENT_BACKLOG = 256

HANGUP_POLL = 0.25
"""How often a request held for the user checks that its asker still waits (seconds)."""


class SocketUnavailableError(OrfeoError):
    """The daemon cannot listen: no runtime dir, a non-socket in the way, or another daemon."""


def socket_path(environ: Mapping[str, str]) -> Path:
    """`$XDG_RUNTIME_DIR/orfeo/orfeo.sock`. No fallback: the runtime dir is what makes the
    socket private to this user and gone at logout."""
    runtime = environ.get("XDG_RUNTIME_DIR", "")
    if not runtime:
        raise SocketUnavailableError("XDG_RUNTIME_DIR is not set")
    if not Path(runtime).is_absolute():
        raise SocketUnavailableError(f"XDG_RUNTIME_DIR is not an absolute path: {runtime!r}")
    return Path(runtime) / "orfeo" / "orfeo.sock"


def bind_socket(path: Path) -> socket.socket:
    """A listening socket at `path`: directory 0700, socket 0600.

    A socket file nobody listens on is left over from a crash and is replaced; one a
    daemon answers on is not, and neither is anything that is not a socket.
    """
    path.parent.mkdir(mode=0o700, exist_ok=True)
    path.parent.chmod(0o700)
    _clear_stale(path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(str(path))
        path.chmod(0o600)
        sock.listen()
        sock.setblocking(False)  # noqa: FBT003 - stdlib signature
    except OSError as error:
        sock.close()
        raise SocketUnavailableError(
            f"cannot listen on {path}: {error.strerror or error}"
        ) from error
    return sock


def _clear_stale(path: Path) -> None:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(mode):
        raise SocketUnavailableError(f"{path} exists and is not a socket; not removing it")
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(1.0)
    try:
        probe.connect(str(path))
    except ConnectionRefusedError:
        path.unlink(missing_ok=True)
        return
    except OSError as error:
        raise SocketUnavailableError(f"cannot probe {path}: {error.strerror or error}") from error
    finally:
        probe.close()
    raise SocketUnavailableError(f"another Orfeo daemon is already listening on {path}")


class Events:
    """Fans event lines out to subscribers.

    Each subscriber has its own bounded queue and writer, so a slow one never holds up
    the others or the daemon: once it falls `backlog` events behind, it is cut off.
    An event published `ui_only` (the microphone's level, D-139) reaches only the
    subscribers that said they are a feedback UI.
    """

    def __init__(self, backlog: int = EVENT_BACKLOG) -> None:
        self._backlog: int = backlog
        self._subscribers: dict[asyncio.Queue[bytes], tuple[asyncio.StreamWriter, bool]] = {}

    def __len__(self) -> int:
        return len(self._subscribers)

    def publish(self, event: dict[str, Json], *, ui_only: bool = False) -> None:
        line = encode(event)
        for queue, (writer, ui) in list(self._subscribers.items()):
            if ui_only and not ui:
                continue
            try:
                queue.put_nowait(line)
            except asyncio.QueueFull:
                del self._subscribers[queue]
                writer.transport.abort()

    async def stream(self, writer: asyncio.StreamWriter, *, ui: bool = False) -> None:
        """Write events to `writer` until it goes away or is cut off."""
        queue: asyncio.Queue[bytes] = asyncio.Queue(self._backlog)
        self._subscribers[queue] = (writer, ui)
        try:
            while True:
                writer.write(await queue.get())
                await writer.drain()
        finally:
            self._subscribers.pop(queue, None)


class SocketServer:
    """Serves `handler` on a bound socket. Bad input gets an error line, never a crash.

    A `subscribe` with `ui` counts as present in `presence` until it hangs up (D-055).
    """

    def __init__(
        self,
        sock: socket.socket,
        handler: Handler,
        events: Events,
        presence: Presence,
        hangup_poll: float = HANGUP_POLL,
    ) -> None:
        self._sock: socket.socket = sock
        self._handler: Handler = handler
        self._events: Events = events
        self._presence: Presence = presence
        self._hangup_poll: float = hangup_poll
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        # cleanup_socket: closing removes the socket file, unless another daemon has
        # replaced it since.
        self._server = await asyncio.start_unix_server(
            self._connection, sock=self._sock, limit=MAX_LINE, cleanup_socket=True
        )

    async def close(self) -> None:
        if self._server is None:
            return
        self._server.close()
        self._server.close_clients()
        await self._server.wait_closed()

    async def _connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await self._serve(reader, writer)
        except ConnectionError:
            pass
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while True:
            try:
                line = await reader.readline()
            except ValueError:
                # Longer than MAX_LINE: the rest of it cannot be framed, so hang up.
                await _send(writer, _error(None, f"request line longer than {MAX_LINE} bytes"))
                return
            if not line:
                return
            if not line.strip():
                continue
            try:
                request = parse_request(line)
            except RequestError as error:
                await _send(writer, _error(error.request_id, str(error)))
                continue
            if isinstance(request, SubscribeRequest):
                # Present before the answer: once a UI reads it, no toast doubles its view.
                watching = self._presence.watching() if request.ui else contextlib.nullcontext()
                with watching:
                    await _send(writer, _reply(request.id, {"ok": True, "subscribed": True}))
                    await self._subscribed(reader, writer, ui=request.ui)
                return
            if isinstance(request, ToolRequest):
                answer = await self._respond_while_waited(reader, request)
                if answer is None:
                    return
                await _send(writer, _reply(request.id, answer))
                continue
            await _send(writer, _reply(request.id, await self._respond(request)))

    async def _respond_while_waited(
        self, reader: asyncio.StreamReader, request: Request
    ) -> dict[str, Json] | None:
        """Answer a request held for the user (a tool call, D-169), cancelling it once its
        asker hangs up: a hook that gave up has already had its own answer applied, so
        the call must not be asked, or confirmed, after it. Polled rather than read, since
        a read would take the asker's next line."""
        answering = asyncio.create_task(self._respond(request))
        while not answering.done():
            if reader.at_eof():
                _ = answering.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await answering
                return None
            _ = await asyncio.wait({answering}, timeout=self._hangup_poll)
        return answering.result()

    async def _respond(self, request: Request) -> dict[str, Json]:
        try:
            return await self._handler(request)
        except Exception as error:  # noqa: BLE001 - one bad request must not stop the daemon
            _log.exception("request %s failed", request.cmd)
            return {"ok": False, "error": f"internal error: {type(error).__name__}"}

    async def _subscribed(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *, ui: bool
    ) -> None:
        """Stream events until the subscriber hangs up; anything it sends is ignored."""
        events = asyncio.create_task(self._events.stream(writer, ui=ui))
        hangup = asyncio.create_task(_until_eof(reader))
        _ = await asyncio.wait({events, hangup}, return_when=asyncio.FIRST_COMPLETED)
        for task in (events, hangup):
            _ = task.cancel()
            with contextlib.suppress(asyncio.CancelledError, ConnectionError):
                await task


async def _until_eof(reader: asyncio.StreamReader) -> None:
    while await reader.read(4096):
        pass


def _reply(request_id: RequestId, body: dict[str, Json]) -> dict[str, Json]:
    return body if request_id is None else {"id": request_id, **body}


def _error(request_id: RequestId, message: str) -> dict[str, Json]:
    return _reply(request_id, {"ok": False, "error": message})


async def _send(writer: asyncio.StreamWriter, message: dict[str, Json]) -> None:
    writer.write(encode(message))
    await writer.drain()
