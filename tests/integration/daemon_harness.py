"""A real daemon on a real Unix socket in a temp runtime dir, driven from the test's loop."""

import asyncio
import json
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from pydantic import TypeAdapter

from orfeo.adapters.clock import SystemClock
from orfeo.adapters.ipc.server import Events
from orfeo.application.config import LiveSettings
from orfeo.application.execute import Executor
from orfeo.application.listen import SpeechFactory
from orfeo.application.llm_matcher import LayerModels
from orfeo.application.mcp import McpServers
from orfeo.application.ports import (
    ClipboardReader,
    Clock,
    CommandRunner,
    ConfigFiles,
    EarconPlayer,
    FocusedWindow,
    FocusWatch,
    MicrophoneUsers,
    Notifier,
    PickLog,
    Planner,
    QuestionAnswerer,
    Rewriter,
    Scheduler,
    TimerStore,
    ToDoStore,
    WebAnswerer,
    WindowLister,
)
from orfeo.application.voice import Narrator
from orfeo.domain.clip import MAX_PRESS_SECONDS
from orfeo.domain.session import CHOICE_WINDOW, CONFIRM_WINDOW
from orfeo.entrypoints.bootstrap import (
    build_builtins,
    build_catalog,
    build_matcher,
    build_slot_matcher,
)
from orfeo.entrypoints.daemon import (
    NO_OVERRIDES,
    Daemon,
    Overrides,
    Supervise,
    WakeWordFactory,
    WarmUp,
    serve,
)
from orfeo.entrypoints.settings_desk import SettingsPorts
from tests.fakes import (
    FIREFOX,
    KITTY,
    FixedApps,
    FixedBrowser,
    FixedValues,
    FixedWindows,
    MemoryHistory,
    NoClipboard,
    NoMisroutes,
    NoOutputs,
    NoPicks,
    NoPlayers,
)

type Message = dict[str, object]

MESSAGE: TypeAdapter[Message] = TypeAdapter(dict[str, object])
MESSAGES: TypeAdapter[list[Message]] = TypeAdapter(list[dict[str, object]])

PROBES = {
    "probe_green": ("green", "run: ['true']"),
    "probe_red": ("red", "run: ['true']"),
    "probe_float": ("green", "run: ['true', 'on']\nundo: ['true', 'off']"),
}
TIMEOUT = 5.0


def write_plugin(directory: Path, probes: dict[str, tuple[str, str]] = PROBES) -> Path:
    for intent_id, (risk, action) in probes.items():
        word = intent_id.removeprefix("probe_")
        lines = [
            f"id: {intent_id}",
            f"risk: {risk}",
            f"templates: {{es: ['sonda de prueba {word}'], en: ['test probe {word}']}}",
            action,
        ]
        (directory / f"{intent_id}.yaml").write_text("\n".join(lines), encoding="utf-8")
    return directory


def factory(
    plugin: Path,
    *,
    runner: CommandRunner,
    notifier: Notifier,
    history: MemoryHistory,
    window: timedelta = CONFIRM_WINDOW,
    settings: LiveSettings | None = None,
    slot: LayerModels | None = None,
    picks: PickLog | None = None,
    choice_window: timedelta = CHOICE_WINDOW,
    answers: QuestionAnswerer | None = None,
    clock: Clock | None = None,
    clipboard: ClipboardReader | None = None,
    windows: WindowLister | None = None,
    focus: FocusedWindow | None = None,
    planner: Planner | None = None,
    web: WebAnswerer | None = None,
) -> Callable[[], Executor]:
    """Builds an executor over the real catalog and matcher; side effects are fakes."""

    def build() -> Executor:
        builtins = build_builtins(
            FixedApps(FIREFOX, KITTY),
            FixedWindows([]) if windows is None else windows,
            settings,
            players=NoPlayers(),
            outputs=NoOutputs(),
            output_names=FixedValues({}),
            clipboard=NoClipboard() if clipboard is None else clipboard,
            browser=FixedBrowser(None),
        )
        catalog = build_catalog([plugin], builtins)
        return Executor(
            catalog=catalog,
            matcher=build_matcher(catalog, builtins),
            slot=None if slot is None else build_slot_matcher(catalog, builtins, slot),
            runner=runner,
            notifier=notifier,
            history=history,
            misroutes=NoMisroutes(),
            picks=picks or NoPicks(),
            clock=SystemClock() if clock is None else clock,
            handlers=builtins.handlers,
            confirms=True,
            confirm_window=window,
            choice_window=choice_window,
            controls=settings,
            scenes=settings,
            answers=answers,
            planner=planner,
            web=web,
            focus=focus,
            windows=windows,
        )

    return build


@asynccontextmanager
async def running(
    build: Callable[[], Executor],
    path: Path,
    events: Events | None = None,
    *,
    speech: SpeechFactory | None = None,
    max_press: float = MAX_PRESS_SECONDS,
    sounds: EarconPlayer | None = None,
    settings: LiveSettings | None = None,
    wakeword: WakeWordFactory | None = None,
    overrides: Overrides = NO_OVERRIDES,
    warm_up: WarmUp | None = None,
    supervise: Supervise | None = None,
    scheduler: Scheduler | None = None,
    rewriter: Rewriter | None = None,
    voice: Narrator | None = None,
    timer_store: TimerStore | None = None,
    todo_store: ToDoStore | None = None,
    microphone_users: MicrophoneUsers | None = None,
    config_files: ConfigFiles | None = None,
    watch_every: float = 0.01,
    quiet: float = 0.05,
    focus_watch: FocusWatch | None = None,
    mcp: McpServers | None = None,
    mcp_every: float = 60.0,
    models_retry: float = 60.0,
    models_retry_most: float = 60.0,
    app: SettingsPorts | None = None,
) -> AsyncGenerator[Daemon]:
    events = Events() if events is None else events
    daemon = Daemon(
        build,
        events,
        speech,
        max_press=max_press,
        sounds=sounds,
        settings=settings,
        wakeword=wakeword,
        overrides=overrides,
        warm_up=warm_up,
        supervise=supervise,
        scheduler=scheduler,
        rewriter=rewriter,
        voice=voice,
        timer_store=timer_store,
        todo_store=todo_store,
        microphone_users=microphone_users,
        config_files=config_files,
        watch_every=watch_every,
        quiet=quiet,
        focus_watch=focus_watch,
        mcp=mcp,
        mcp_every=mcp_every,
        models_retry=models_retry,
        models_retry_most=models_retry_most,
        app=app,
    )
    stop, ready = asyncio.Event(), asyncio.Event()
    serving = asyncio.create_task(serve(daemon, path, events, stop, ready))
    waiting = asyncio.create_task(ready.wait())
    _ = await asyncio.wait({serving, waiting}, timeout=TIMEOUT, return_when="FIRST_COMPLETED")
    if serving.done():
        _ = waiting.cancel()
        serving.result()
    try:
        yield daemon
    finally:
        stop.set()
        await asyncio.wait_for(serving, TIMEOUT)


class Client:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader: asyncio.StreamReader = reader
        self.writer: asyncio.StreamWriter = writer

    @classmethod
    async def connect(cls, path: Path) -> Client:
        reader, writer = await asyncio.open_unix_connection(str(path), limit=1 << 20)
        return cls(reader, writer)

    async def send(self, request: Message | bytes) -> None:
        line = request if isinstance(request, bytes) else json.dumps(request).encode() + b"\n"
        self.writer.write(line)
        await self.writer.drain()

    async def receive(self) -> Message:
        line = await asyncio.wait_for(self.reader.readline(), TIMEOUT)
        assert line, "the daemon hung up"
        return MESSAGE.validate_json(line)

    async def ask(self, request: Message | bytes) -> Message:
        await self.send(request)
        return await self.receive()

    async def close(self) -> None:
        self.writer.close()
        await self.writer.wait_closed()


async def ask(path: Path, request: Message | bytes) -> Message:
    client = await Client.connect(path)
    try:
        return await client.ask(request)
    finally:
        await client.close()


async def until_event(client: Client, name: str) -> list[Message]:
    """Every event up to and including the first called `name`."""
    seen: list[Message] = []
    while not seen or seen[-1].get("event") != name:
        seen.append(await client.receive())
    return seen


def events_named(messages: Sequence[Message]) -> list[object]:
    return [m.get("event") for m in messages]
