"""The app's socket client (D-213) on a real Unix socket: a request on a connection of
its own, answered by id or failed as a value, and an event stream that comes back with
the daemon."""

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from orfeo.adapters.ipc.async_client import (
    AsyncDaemon,
    Connected,
    Disconnected,
    Event,
    EventStream,
    StreamItem,
)
from orfeo.application.ports import Failure
from tests.integration.daemon_harness import MESSAGE

type Serve = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo.sock"


@asynccontextmanager
async def serving(path: Path, serve: Serve) -> AsyncGenerator[asyncio.Server]:
    server = await asyncio.start_unix_server(serve, path=str(path))
    try:
        yield server
    finally:
        server.close()
        server.close_clients()
        await server.wait_closed()


def answering(reply: Callable[[dict[str, object]], bytes]) -> Serve:
    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(reply(MESSAGE.validate_json(await reader.readline())))
        await writer.drain()
        writer.close()

    return serve


def echo(request: dict[str, object]) -> bytes:
    return json.dumps({"id": request["id"], "ok": True, "asked": request["cmd"]}).encode() + b"\n"


def test_each_request_is_answered_by_its_id(sock: Path) -> None:
    async def scenario() -> list[dict[str, object] | Failure]:
        async with serving(sock, answering(echo)):
            client = AsyncDaemon(sock)
            return list(
                await asyncio.gather(*(client.ask({"cmd": c}) for c in ("status", "plugins")))
            )

    assert asyncio.run(scenario()) == [
        {"ok": True, "asked": "status"},
        {"ok": True, "asked": "plugins"},
    ]


def nothing(_request: dict[str, object]) -> bytes:
    return b""


def garbage(_request: dict[str, object]) -> bytes:
    return b"not json\n"


def another(_request: dict[str, object]) -> bytes:
    return b'{"id": 999, "ok": true}\n'


@pytest.mark.parametrize(
    ("reply", "failure"),
    [
        (nothing, "the daemon gave no answer"),
        (garbage, "the daemon's answer is not JSON"),
        (another, "the daemon answered another request"),
    ],
)
def test_an_answer_that_is_not_one_is_a_failure(
    sock: Path, reply: Callable[[dict[str, object]], bytes], failure: str
) -> None:
    async def scenario() -> dict[str, object] | Failure:
        async with serving(sock, answering(reply)):
            return await AsyncDaemon(sock).ask({"cmd": "status"})

    assert asyncio.run(scenario()) == Failure(failure)


def test_no_daemon_and_a_slow_one_are_failures(sock: Path) -> None:
    async def silent(reader: asyncio.StreamReader, _writer: asyncio.StreamWriter) -> None:
        _ = await reader.read()

    async def scenario() -> tuple[object, object]:
        absent = await AsyncDaemon(sock).ask({"cmd": "status"})
        async with serving(sock, silent):
            slow = await AsyncDaemon(sock, timeout=5.0).ask({"cmd": "status"}, within=0.05)
        return absent, slow

    absent, slow = asyncio.run(scenario())
    assert absent == Failure(f"the daemon is not running (no answer on {sock})")
    assert slow == Failure("the daemon did not answer 'status' in time")


def test_the_event_stream_comes_back_with_the_daemon(sock: Path) -> None:
    subscribed: list[dict[str, object]] = []

    async def daemon(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        subscribed.append(MESSAGE.validate_json(await reader.readline()))
        writer.write(b'{"ok": true, "subscribed": true}\n')
        writer.write(b'{"event": "reloaded", "via": "app"}\nnot json\n')
        await writer.drain()
        writer.close()

    async def scenario() -> list[StreamItem]:
        seen: list[StreamItem] = []
        stream = EventStream(sock, retry=0.01, retry_most=0.02)
        items = stream.items()
        seen.append(await anext(items))
        async with serving(sock, daemon):
            while len(seen) < 4:
                seen.append(await anext(items))
        await asyncio.to_thread(sock.unlink, missing_ok=True)
        while not isinstance(seen[-1], Disconnected) or len(seen) < 5:
            seen.append(await anext(items))
        async with serving(sock, daemon):
            seen.append(await anext(items))
        await items.aclose()
        return seen

    seen = asyncio.run(scenario())
    assert seen[0] == Disconnected(f"the daemon is not running (no answer on {sock})")
    assert seen[1:4] == [
        Connected(),
        Event({"event": "reloaded", "via": "app"}),
        Disconnected("the daemon closed the event stream"),
    ]
    assert seen[-1] == Connected()
    assert subscribed[0] == {"cmd": "subscribe", "ui": False}
    assert Event({"event": "reloaded"}).name == "reloaded"
    assert Event({"event": 3}).name == ""


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (b'{"ok": false, "error": "no"}\n', "the daemon refused the subscription: no"),
        (b"\n", "the daemon did not take the subscription"),
    ],
)
def test_a_refused_subscription_is_told_once(sock: Path, reply: bytes, reason: str) -> None:
    async def daemon(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        _ = await reader.readline()
        writer.write(reply)
        await writer.drain()
        writer.close()

    async def scenario() -> StreamItem:
        async with serving(sock, daemon):
            items = EventStream(sock, ui=True, retry=0.01).items()
            first = await anext(items)
            await items.aclose()
            return first

    assert asyncio.run(scenario()) == Disconnected(reason)


def test_the_stream_subscribes_again_as_a_ui_when_asked(sock: Path) -> None:
    subscribed: list[dict[str, object]] = []

    async def daemon(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request = MESSAGE.validate_json(await reader.readline())
        subscribed.append(request)
        writer.write(b'{"ok": true, "subscribed": true}\n')
        writer.write(json.dumps({"event": "heard", "ui": request["ui"]}).encode() + b"\n")
        await writer.drain()
        _ = await reader.read()
        writer.close()

    async def scenario() -> list[StreamItem]:
        async with asyncio.timeout(5), serving(sock, daemon):
            stream = EventStream(sock, retry=0.01)
            items = stream.items()
            seen = [await anext(items), await anext(items)]
            stream.want_ui(True)
            stream.want_ui(True)
            seen.append(await anext(items))
            stream.want_ui(False)
            seen.append(await anext(items))
            await items.aclose()
            return seen

    seen = asyncio.run(scenario())
    assert seen == [
        Connected(),
        Event({"event": "heard", "ui": False}),
        Event({"event": "heard", "ui": True}),
        Event({"event": "heard", "ui": False}),
    ]
    assert [request["ui"] for request in subscribed] == [False, True, False]
