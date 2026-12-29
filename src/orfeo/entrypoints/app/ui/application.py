"""`orfeo app`: the `Adw.Application` (D-213). PyGObject runs asyncio on GLib's main
loop while the application runs, so the socket's requests and its event stream are
coroutines on the same thread as the widgets. One instance: `orfeo app --bar`, or the
`bar` action (`gapplication action dev.orfeo.App bar`), opens the quick bar of the
running one at once (D-215)."""

import asyncio
import logging
from collections.abc import Coroutine

from gi.events import GLibEventLoopPolicy

from orfeo.adapters.ipc.async_client import AsyncDaemon, EventStream
from orfeo.entrypoints.app.desk import Desk
from orfeo.entrypoints.app.strings import Strings
from orfeo.entrypoints.app.talk import Talk, Talked
from orfeo.entrypoints.app.ui.bar import QuickBar
from orfeo.entrypoints.app.ui.gtk import Adw, Gio, GLib
from orfeo.entrypoints.app.ui.window import Shell

APP_ID = "dev.orfeo.App"
BAR_OPTION = "bar"

_log = logging.getLogger(__name__)


class OrfeoApp:
    """One window, however many times it is launched: a second launch shows it."""

    def __init__(self, client: AsyncDaemon, events: EventStream, strings: Strings) -> None:
        self._desk: Desk = Desk(client, strings)
        self._talk: Talk = Talk(self._desk)
        self._events: EventStream = events
        self._tasks: set[asyncio.Task[None]] = set()
        self._shell: Shell | None = None
        self._bar: QuickBar | None = None
        self._bar_first: bool = False
        self._listening: bool = False
        self.app: Adw.Application = Adw.Application(
            application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS
        )
        self.app.add_main_option(
            BAR_OPTION,
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            "Open the quick bar",
            None,
        )
        self.app.connect("handle-local-options", self._local_options)
        self.app.connect("activate", self._activated)
        self.app.connect("shutdown", self._shut_down)
        action = Gio.SimpleAction.new(BAR_OPTION, None)
        action.connect("activate", self._bar_asked)
        self.app.add_action(action)
        _ = self._talk.listen(self._presence)

    def run(self, *, bar: bool = False) -> int:
        # The policy is what makes Gio.Application.run drive asyncio's loop as well.
        with GLibEventLoopPolicy():
            return self.app.run(["orfeo", f"--{BAR_OPTION}"] if bar else ["orfeo"])

    def _local_options(self, app: Adw.Application, options: GLib.VariantDict) -> int:
        """`--bar`: the running instance opens its bar, and this one exits; else this
        one starts on the bar alone."""
        if not options.contains(BAR_OPTION):
            return -1
        _ = app.register(None)
        if app.get_is_remote():
            app.activate_action(BAR_OPTION, None)
            return 0
        self._bar_first = True
        return -1

    def _bar_asked(self, _action: Gio.SimpleAction, _value: GLib.Variant | None) -> None:
        self.open_bar()

    def _presence(self, changed: Talked) -> None:
        if changed is Talked.PRESENCE:
            self._events.want_ui(self._talk.ui_wanted)

    def spawn(self, coroutine: Coroutine[None, None, None]) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            _log.error("orfeo app: %s", error, exc_info=error)

    def _activated(self, _app: Adw.Application) -> None:
        if self._bar_first:
            self._bar_first = False
            self.open_bar()
            return
        self._shell_window().present()

    def _shell_window(self) -> Adw.ApplicationWindow:
        if self._shell is None:
            self._shell = Shell(self.app, self._desk, self.spawn, self._talk)
        self._listen_once()
        return self._shell.window

    def _listen_once(self) -> None:
        if not self._listening:
            self._listening = True
            self.spawn(self._listen())

    def open_bar(self) -> None:
        if self._bar is None:
            self._bar = QuickBar(self.app, self._talk, self.spawn, self.open_chat)
            self._bar.window.connect("close-request", self._bar_closed)
        self._listen_once()
        self._bar.present()

    def _bar_closed(self, _window: object) -> bool:
        self._bar = None
        return False

    def open_chat(self, line: str) -> None:
        """«Abrir en el chat»: the chat shown with the line in its field, unsent."""
        window = self._shell_window()
        if self._shell is not None:
            self._shell.show("chat")
        if line.strip():
            self._talk.offer_draft(line)
        window.present()

    async def _listen(self) -> None:
        async for item in self._events.items():
            await self._desk.heard(item)
            await self._talk.heard(item)

    def _shut_down(self, _app: Adw.Application) -> None:
        for task in list(self._tasks):
            _ = task.cancel()
