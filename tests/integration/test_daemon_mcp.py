"""The daemon and its MCP servers (D-181): checked at start, on a reload and, while an
intent is idle, every `mcp_every` seconds; the executor rebuilt when what is idle
changes; a sign-in asked for told once. The server is a fake that fails a call it was
not set up for; the plugin, its manifest, the catalog and the socket are real."""

import asyncio
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import override

import pytest

from orfeo.adapters.clock import SystemClock
from orfeo.application.execute import Executor
from orfeo.application.mcp import McpServers
from orfeo.application.ports import McpClient, McpPins, SignInNeeded, Unreachable
from orfeo.domain.mcp import Json, ToolResult, ToolSpec, schema_hash
from orfeo.domain.plugins import Plugin, Setting
from orfeo.domain.window import WindowFields
from orfeo.entrypoints.bootstrap import build_assembly, build_builtins, build_matcher
from tests.fakes import (
    FIREFOX,
    KITTY,
    FixedApps,
    FixedBrowser,
    FixedPins,
    FixedValues,
    FixedWindows,
    Listed,
    MemoryHistory,
    NoClipboard,
    NoMisroutes,
    NoOutputs,
    NoPicks,
    NoPlayers,
    ScriptedNotifier,
    ScriptedRunner,
    ScriptedServer,
)
from tests.fakes import Answered as Called
from tests.integration.daemon_harness import (
    MESSAGE,
    MESSAGES,
    TIMEOUT,
    Client,
    Message,
    ask,
    running,
    until_event,
)
from tests.integration.test_mcp_end_to_end import UNREAD

SCHEMA: dict[str, Json] = {"type": "object"}
LIVE = [ToolSpec("list_threads", SCHEMA)]
PINS = {"list_threads": schema_hash(SCHEMA)}
LISTED = ToolResult(texts=('[{"id": "t1", "lastSender": "Ana", "subject": "Factura"}]',))
SIGN_IN = SignInNeeded("mailspring")
GONE = Unreachable("mcp mailspring: cannot reach http://127.0.0.1:2525/mcp")
HEARD = "my 1 unread mails"


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    root = tmp_path / "mail"
    root.mkdir()
    toml = 'name = "mailspring"\n[mcp]\nurl = "http://127.0.0.1:2525/mcp"\n'
    _ = (root / "plugin.toml").write_text(toml, encoding="utf-8")
    _ = (root / "mail_unread.yaml").write_text(UNREAD, encoding="utf-8")
    return root


class GatedServer(ScriptedServer):
    """Lists nothing until `gate` is set: the test subscribes first."""

    def __init__(self, *listings: Listed, answers: Sequence[Called] = ()) -> None:
        super().__init__(*listings, answers=answers)
        self.gate: threading.Event = threading.Event()

    @override
    def list_tools(self) -> Listed:
        assert self.gate.wait(TIMEOUT), "never let through"
        return super().list_tools()


class AnySchema:
    def problems(self, schema: Mapping[str, Json], instance: Json) -> list[str]:
        del schema, instance
        return []


class PrimedSlot:
    """A slot LLM that hears nothing, and keeps how many intents its catalog had idle
    each time it was primed."""

    def __init__(self, primed: list[int], idle: int) -> None:
        self._primed: list[int] = primed
        self._idle: int = idle

    def ask(self, text: str, window: WindowFields | None = None) -> None:
        del text, window

    def prime(self) -> None:
        self._primed.append(self._idle)


class Rig:
    def __init__(self, plugin: Path, server: GatedServer, *toasts: None) -> None:
        self.server: GatedServer = server
        self.notifier: ScriptedNotifier = ScriptedNotifier(*toasts)

        def connect(found: Plugin, table: Mapping[str, Setting]) -> tuple[McpClient, McpPins]:
            del table
            assert found.name == "mailspring"
            return server, FixedPins(PINS)

        self.servers: McpServers = McpServers(connect, AnySchema())
        self.primed: list[int] = []
        builtins = build_builtins(
            FixedApps(FIREFOX, KITTY),
            FixedWindows([]),
            players=NoPlayers(),
            outputs=NoOutputs(),
            output_names=FixedValues({}),
            clipboard=NoClipboard(),
            browser=FixedBrowser(None),
        )

        def build() -> Executor:
            assembly = build_assembly(
                [plugin], builtins, enabled=[str(plugin)], servers=self.servers
            )
            return Executor(
                catalog=assembly.catalog,
                matcher=build_matcher(assembly.catalog, builtins),
                slot=PrimedSlot(self.primed, len(assembly.catalog.idle)),
                runner=ScriptedRunner(),
                notifier=self.notifier,
                history=MemoryHistory(),
                misroutes=NoMisroutes(),
                picks=NoPicks(),
                clock=SystemClock(),
                handlers=assembly.handlers,
                confirms=True,
                mcp=self.servers,
            )

        self.build: Callable[[], Executor] = build


async def subscribed(sock: Path) -> Client:
    watcher = await Client.connect(sock)
    _ = await watcher.ask({"cmd": "subscribe"})
    return watcher


async def offered(sock: Path) -> list[object]:
    sheet = await ask(sock, {"cmd": "help", "lang": "en"})
    return [entry["id"] for entry in MESSAGES.validate_python(sheet["intents"])]


async def idle_now(sock: Path, expected: dict[str, str]) -> Message:
    deadline = time.monotonic() + TIMEOUT
    while True:
        status = await ask(sock, {"cmd": "status"})
        if status.get("mcp_idle") == expected or time.monotonic() > deadline:
            return status
        await asyncio.sleep(0.01)


async def events_for(watcher: Client, seconds: float) -> list[Message]:
    seen: list[Message] = []
    deadline = time.monotonic() + seconds
    while (left := deadline - time.monotonic()) > 0:
        try:
            line = await asyncio.wait_for(watcher.reader.readline(), left)
        except TimeoutError:
            break
        seen.append(MESSAGE.validate_json(line))
    return seen


def test_a_server_checked_at_start_lets_its_intent_be_offered_and_called(
    plugin: Path, sock: Path
) -> None:
    rig = Rig(plugin, GatedServer(LIVE, answers=(LISTED,)), None)

    async def scenario() -> tuple[list[object], Message, list[object], Message, Message]:
        async with running(rig.build, sock, mcp=rig.servers):
            before = await offered(sock)
            unchecked = await ask(sock, {"cmd": "status"})
            watcher = await subscribed(sock)
            rig.server.gate.set()
            reloaded = await until_event(watcher, "reloaded")
            await watcher.close()
            after = await offered(sock)
            answer = await ask(sock, {"cmd": "transcript", "text": HEARD})
            return before, unchecked, after, reloaded[-1], answer

    before, unchecked, after, reloaded, answer = asyncio.run(scenario())
    assert "mail_unread" not in before
    assert unchecked["mcp_idle"] == {"mail_unread": "not checked against its server yet"}
    assert reloaded["via"] == "mcp"
    assert "mail_unread" in after
    assert answer["ok"] is True
    assert rig.notifier.calls == [(HEARD, "1 unread: Ana: Factura")]
    assert rig.server.calls == [("list_threads", {"unread": True, "limit": 1})]


def test_the_slot_model_reads_the_catalog_again_once_a_server_answers(
    plugin: Path, sock: Path
) -> None:
    rig = Rig(plugin, GatedServer(LIVE))

    async def scenario() -> None:
        async with running(rig.build, sock, mcp=rig.servers, warm_up=lambda: None):
            watcher = await subscribed(sock)
            rig.server.gate.set()
            _ = await until_event(watcher, "reloaded")
            await watcher.close()
            await asyncio.sleep(0.1)

    asyncio.run(scenario())
    assert rig.primed == [0]


def test_a_server_not_reached_at_start_is_checked_again_until_it_is(
    plugin: Path, sock: Path
) -> None:
    rig = Rig(plugin, GatedServer(GONE, GONE, LIVE))
    rig.server.gate.set()

    async def scenario() -> Message:
        async with running(rig.build, sock, mcp=rig.servers, mcp_every=0.02):
            return await idle_now(sock, {})

    status = asyncio.run(scenario())
    assert status["mcp_idle"] == {}
    assert rig.server.lists == 3


def test_a_server_reached_is_not_checked_again_by_the_timer(plugin: Path, sock: Path) -> None:
    rig = Rig(plugin, GatedServer(LIVE))
    rig.server.gate.set()

    async def scenario() -> None:
        async with running(rig.build, sock, mcp=rig.servers, mcp_every=0.02):
            _ = await idle_now(sock, {})
            await asyncio.sleep(0.2)

    asyncio.run(scenario())
    assert rig.server.lists == 1


def test_a_server_lost_mid_call_leaves_its_intent_idle_until_it_is_back(
    plugin: Path, sock: Path
) -> None:
    rig = Rig(plugin, GatedServer(LIVE, LIVE, GONE, LIVE, answers=(GONE,)))
    rig.server.gate.set()

    async def scenario() -> tuple[Message, Message]:
        async with running(rig.build, sock, mcp=rig.servers, mcp_every=0.05):
            _ = await idle_now(sock, {})
            failed = await ask(sock, {"cmd": "transcript", "text": HEARD})
            return failed, await idle_now(sock, {})

    failed, back = asyncio.run(scenario())
    assert failed == {"ok": True, "outcome": "failed", "intent": "mail_unread", "detail": str(GONE)}
    assert back["mcp_idle"] == {}
    assert rig.server.lists >= 2


def test_a_sign_in_asked_for_is_toasted_once_however_often_it_is_checked(
    plugin: Path, sock: Path
) -> None:
    rig = Rig(plugin, GatedServer(LIVE, LIVE, SIGN_IN, answers=(SIGN_IN,)), None, None)
    rig.server.gate.set()

    async def scenario() -> tuple[Message, list[Message], Message]:
        async with running(rig.build, sock, mcp=rig.servers, mcp_every=0.02):
            _ = await idle_now(sock, {})
            watcher = await subscribed(sock)
            failed = await ask(sock, {"cmd": "transcript", "text": HEARD})
            seen = await events_for(watcher, 0.4)
            await watcher.close()
            return failed, seen, await ask(sock, {"cmd": "status"})

    failed, seen, status = asyncio.run(scenario())
    assert failed == {
        "ok": True,
        "outcome": "failed",
        "intent": "mail_unread",
        "detail": SIGN_IN.reason,
    }
    told = [event for event in seen if event.get("event") == "sign_in_needed"]
    assert told == [
        {
            "event": "sign_in_needed",
            "plugin": "mailspring",
            "detail": "needs sign-in: orfeo mcp login mailspring",
            "command": "orfeo mcp login mailspring",
        }
    ]
    assert rig.notifier.calls == [
        ("Orfeo", "mailspring: needs sign-in: orfeo mcp login mailspring")
    ]
    assert status["mcp_idle"] == {"mail_unread": "needs sign-in: orfeo mcp login mailspring"}
    assert status["mcp_sign_in"] == {"mailspring": "orfeo mcp login mailspring"}
    assert rig.server.lists >= 3


def test_a_sign_in_needed_is_in_the_inbox_and_is_not_confirmed_there(
    plugin: Path, sock: Path
) -> None:
    """D-212: told in the inbox, by its id, until a check succeeds; never confirmed."""
    rig = Rig(plugin, GatedServer(LIVE, LIVE, SIGN_IN, answers=(SIGN_IN,)), None, None)
    rig.server.gate.set()

    async def scenario() -> tuple[Message, Message, Message]:
        async with running(rig.build, sock, mcp=rig.servers, mcp_every=60.0):
            _ = await idle_now(sock, {})
            ui = await Client.connect(sock)
            _ = await ui.ask({"cmd": "subscribe", "ui": True})
            _ = await ask(sock, {"cmd": "transcript", "text": HEARD})
            shown = (await until_event(ui, "inbox"))[-1]
            await ui.close()
            listed = await ask(sock, {"cmd": "inbox"})
            confirmed = await ask(sock, {"cmd": "confirm", "held": "mcp:mailspring"})
            return shown, listed, confirmed

    shown, listed, confirmed = asyncio.run(scenario())
    item: Message = {
        "id": "mcp:mailspring",
        "source": "mcp",
        "kind": "sign_in",
        "plugin": "mailspring",
        "label": "mailspring needs you to sign in",
        "detail": "orfeo mcp login mailspring",
        "risk": None,
        "lang": None,
    }
    assert shown == {"event": "inbox", "items": [item], "decided": []}
    assert listed == {"ok": True, "items": [item], "decided": []}
    assert confirmed == {
        "ok": False,
        "error": "a sign-in is not confirmed: it is done with orfeo mcp login",
    }


def test_a_reload_checks_the_servers_again(plugin: Path, sock: Path) -> None:
    changed: dict[str, Json] = {"type": "object", "required": ["x"]}
    rig = Rig(plugin, GatedServer(LIVE, [ToolSpec("list_threads", changed)]))
    rig.server.gate.set()

    async def scenario() -> Message:
        async with running(rig.build, sock, mcp=rig.servers):
            _ = await idle_now(sock, {})
            reloaded = await ask(sock, {"cmd": "reload"})
            assert reloaded["ok"] is True
            return await idle_now(
                sock,
                {
                    "mail_unread": "tool list_threads changed since pinned: review it, then"
                    + " orfeo mcp pin mailspring"
                },
            )

    status = asyncio.run(scenario())
    assert "changed since pinned" in str(status["mcp_idle"])
    assert rig.server.lists == 2
