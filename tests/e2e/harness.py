"""The real daemon in a process of its own and the real app on the Broadway display.

`orfeo daemon --no-audio --no-sounds --plugin contrib/demo-plugin` runs from this
checkout's venv with every XDG directory, HOME and the runtime dir throwaway, a PATH of
fakes only (`fakes.Programs`) and no session bus, over a seeded `config.toml` whose
provider is a fake Ollama. The app is wired as `OrfeoApp` wires it (a `Desk`, a `Talk`,
an `AsyncDaemon`, an `EventStream`, the `Shell` and the `QuickBar`), minus the
`Adw.Application`, which would claim its name on a session bus; it runs on PyGObject's
asyncio loop over GLib's main context, and the tests press its widgets from inside that
loop, as a click would."""

import asyncio
import contextlib
import html
import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from dataclasses import dataclass
from pathlib import Path

from gi.events import GLibEventLoop

from orfeo.adapters.ipc.async_client import AsyncDaemon, Event, EventStream
from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.day_desk import DayDesk, day_of
from orfeo.entrypoints.app.desk import Desk
from orfeo.entrypoints.app.strings import Lang, Strings
from orfeo.entrypoints.app.talk import Talk, Talked
from orfeo.entrypoints.app.ui.bar import QuickBar
from orfeo.entrypoints.app.ui.gtk import Adw, GLib, Gtk
from orfeo.entrypoints.app.ui.window import Shell
from tests.e2e.fakes import FakeOllama, Programs

ROOT = Path(__file__).resolve().parents[2]
DEMO_PLUGIN = ROOT / "contrib" / "demo-plugin"
ORFEO = Path(sys.executable).parent / "orfeo"
START_SECONDS = 30.0
WAIT_SECONDS = 10.0
STOP_SECONDS = 10.0

CONFIG = """\
earcons = false

[providers.ollama]
kind = "ollama"
base_url = "{url}"
trust = "local"

[providers.cloud]
kind = "openai"
base_url = "https://cloud.invalid/v1"
trust = "cloud"
api_key = "env:ORFEO_E2E_NO_KEY"

[layers.slot]
provider = "ollama"
model = "qwen3:4b"

[profiles.gaming.layers.slot]
model = "qwen3:1.7b"

[plugins]
enabled = ["{plugin}"]
"""


@dataclass(frozen=True, slots=True)
class Dirs:
    """Every directory the daemon may write, all throwaway; the socket's is pytest's
    short private runtime dir, since a socket path must fit in 108 bytes."""

    root: Path
    runtime: Path

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def config(self) -> Path:
        return self.root / "config"

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def state(self) -> Path:
        return self.root / "state"

    @property
    def cache(self) -> Path:
        return self.root / "cache"

    @property
    def log(self) -> Path:
        return self.root / "daemon.log"

    @property
    def config_toml(self) -> Path:
        return self.config / "orfeo" / "config.toml"

    @property
    def fragment(self) -> Path:
        return self.config / "orfeo" / "conf.d" / "90-ui.toml"

    @property
    def socket(self) -> Path:
        return self.runtime / "orfeo" / "orfeo.sock"

    def written(self) -> list[Path]:
        """What the daemon could have written: config, data, state, cache, home, the
        runtime dir, and its log."""
        found = [self.log] if self.log.exists() else []
        for top in (self.config, self.data, self.state, self.cache, self.home, self.runtime):
            found.extend(path for path in top.rglob("*") if path.is_file())
        return found


def made_dirs(root: Path, runtime: Path, ollama: FakeOllama) -> Dirs:
    dirs = Dirs(root, runtime)
    for path in (dirs.home, dirs.data, dirs.state, dirs.cache, dirs.config_toml.parent):
        path.mkdir(parents=True, exist_ok=True)
    _ = dirs.config_toml.write_text(
        CONFIG.format(url=ollama.url, plugin=DEMO_PLUGIN), encoding="utf-8"
    )
    return dirs


class DaemonProcess:
    def __init__(self, dirs: Dirs, programs: Programs, extra: dict[str, str] | None = None) -> None:
        self.dirs: Dirs = dirs
        self.programs: Programs = programs
        self.extra: dict[str, str] = extra or {}
        self.process: subprocess.Popen[bytes] | None = None
        self.exits: list[int] = []

    def environ(self) -> dict[str, str]:
        dirs = self.dirs
        return (
            {
                "HOME": str(dirs.home),
                "PATH": str(self.programs.bin),
                "XDG_CONFIG_HOME": str(dirs.config),
                "XDG_DATA_HOME": str(dirs.data),
                "XDG_STATE_HOME": str(dirs.state),
                "XDG_CACHE_HOME": str(dirs.cache),
                "XDG_RUNTIME_DIR": str(dirs.runtime),
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={dirs.root / 'no-bus'}",
                "LANG": "es_ES.UTF-8",
                "PYTHONUNBUFFERED": "1",
            }
            | ({"TZ": zone} if (zone := os.environ.get("TZ")) else {})
            | self.extra
        )

    def start(self) -> None:
        log = self.dirs.log.open("ab")
        try:
            self.process = subprocess.Popen(  # noqa: S603 - this checkout's own entry point
                [str(ORFEO), "daemon", "--no-audio", "--no-sounds", "--plugin", str(DEMO_PLUGIN)],
                env=self.environ(),
                cwd=self.dirs.home,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        finally:
            log.close()
        deadline = time.monotonic() + START_SECONDS
        while not _answers(self.dirs.socket):
            if self.process.poll() is not None or time.monotonic() > deadline:
                self.stop()
                msg = f"orfeo daemon did not start:\n{self.log()}"
                raise AssertionError(msg)
            time.sleep(0.05)

    def stop(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                _ = process.wait(timeout=STOP_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                _ = process.wait()
        self.exits.append(process.returncode)

    def log(self) -> str:
        return (
            self.dirs.log.read_text(encoding="utf-8", errors="replace")
            if self.dirs.log.exists()
            else ""
        )


def _answers(path: Path) -> bool:
    if not path.exists():
        return False
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(1.0)
        try:
            probe.connect(str(path))
            probe.sendall(b'{"cmd": "status"}\n')
            return b'"ok":true' in probe.recv(65536).replace(b" ", b"")
        except OSError:
            return False


class Observer:
    """Every event the daemon publishes, from a subscription of the test's own."""

    def __init__(self, path: Path) -> None:
        self.stream: EventStream = EventStream(path, retry=0.1, retry_most=0.2)
        self.events: list[dict[str, object]] = []

    async def run(self) -> None:
        async for item in self.stream.items():
            if isinstance(item, Event):
                self.events.append(item.body)

    def named(self, name: str) -> list[dict[str, object]]:
        return [event for event in self.events if event.get("event") == name]


class App:
    """The app's window and quick bar over the real daemon, wired as `OrfeoApp` is."""

    def __init__(self, path: Path) -> None:
        settings = Gtk.Settings.get_default()
        assert settings is not None
        # A crossfade keeps the page it leaves on screen for a while; a test reads the
        # window as it settles, not mid-animation.
        settings.set_property("gtk-enable-animations", False)
        self.loop: GLibEventLoop = GLibEventLoop(GLib.MainContext.default())
        self.client: AsyncDaemon = AsyncDaemon(path)
        self.events: EventStream = EventStream(path)
        self.strings: Strings = Strings(Lang.ES)
        self.desk: Desk = Desk(self.client, self.strings)
        self.talk: Talk = Talk(self.desk)
        self.observer: Observer = Observer(path)
        self.errors: list[BaseException] = []
        self._tasks: set[asyncio.Task[None]] = set()
        _ = self.talk.listen(self._presence)
        self.shell: Shell = Shell(None, self.desk, self.spawn, self.talk)
        self.bar: QuickBar | None = None
        self.spawn(self._listen())
        self.spawn(self.observer.run())
        self.shell.window.present()

    @property
    def day(self) -> DayDesk:
        return day_of(self.desk)

    # --- OrfeoApp's wiring ----------------------------------------------------------

    def _presence(self, changed: Talked) -> None:
        if changed is Talked.PRESENCE:
            self.events.want_ui(self.talk.ui_wanted)

    def spawn(self, coroutine: Coroutine[None, None, None]) -> None:
        task = self.loop.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            self.errors.append(error)

    async def _listen(self) -> None:
        async for item in self.events.items():
            await self.desk.heard(item)
            await self.talk.heard(item)

    def open_bar(self) -> QuickBar:
        if self.bar is None:
            self.bar = QuickBar(None, self.talk, self.spawn, self.open_chat)
            self.bar.window.connect("close-request", self._bar_closed)
        self.bar.present()
        return self.bar

    def _bar_closed(self, _window: object) -> bool:
        self.bar = None
        return False

    def open_chat(self, line: str) -> None:
        self.shell.show("chat")
        if line.strip():
            self.talk.offer_draft(line)
        self.shell.window.present()

    # --- driving it -----------------------------------------------------------------

    def act(self, action: Callable[[], object]) -> None:
        """A press, made inside the running loop as a click's handler runs."""

        async def pressed() -> None:
            _ = action()
            await asyncio.sleep(0)

        self.loop.run_until_complete(pressed())

    def emit(self, target: Gtk.Widget | Gtk.EventController, signal: str, *args: object) -> None:
        """A widget's signal, emitted as a user's gesture would, inside the loop."""

        def emitted() -> None:
            target.emit(signal, *args)

        self.act(emitted)

    def click(self, pressed: Gtk.Button) -> None:
        self.emit(pressed, "clicked")

    def type_in(self, field: Gtk.Editable, text: str, signal: str) -> None:
        """`text` typed into `field`, then `signal`: Enter (`activate`) or an entry
        row's ✓ (`apply`)."""

        def typed() -> None:
            field.set_text(text)
            field.emit(signal)

        self.act(typed)

    def ask(self, request: dict[str, Json]) -> dict[str, object]:
        """The daemon asked directly, as the test's own client."""
        answer = self.loop.run_until_complete(self.client.ask(request))
        assert not isinstance(answer, Failure), answer.message
        return answer

    def until(self, check: Callable[[], object], what: str, within: float = WAIT_SECONDS) -> None:
        """The loop turned until `check` holds; else the test fails saying what was
        awaited and what the window showed."""

        async def waited() -> bool:
            deadline = time.monotonic() + within
            while time.monotonic() < deadline:
                if self.errors:
                    return False
                if check():
                    return True
                await asyncio.sleep(0.02)
            return bool(check())

        if not self.loop.run_until_complete(waited()):
            shown = "\n  ".join(shown_texts(self.shell.window))
            msg = f"waited {within} s for {what}; app errors {self.errors!r}; shown:\n  {shown}"
            raise AssertionError(msg)

    def turn(self, seconds: float) -> None:
        """The loop left to run for a while: for what must *not* happen, or a grace."""
        self.loop.run_until_complete(asyncio.sleep(seconds))

    def run[T](self, awaited: Awaitable[T]) -> T:
        async def run() -> T:
            return await awaited

        return self.loop.run_until_complete(run())

    def close(self) -> None:
        for task in list(self._tasks):
            _ = task.cancel()
        if self.bar is not None:
            self.bar.window.destroy()
        self.shell.window.destroy()
        with contextlib.suppress(Exception):
            self.loop.run_until_complete(asyncio.sleep(0.05))
        self.loop.close()


# --- the widgets ---------------------------------------------------------------------


def walk(widget: Gtk.Widget) -> Iterator[Gtk.Widget]:
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from walk(child)
        child = child.get_next_sibling()


def shown(root: Gtk.Widget) -> Iterator[Gtk.Widget]:
    """The widgets on screen: a page the stack hides is not."""
    return (widget for widget in walk(root) if widget.get_mapped())


def shown_texts(root: Gtk.Widget) -> list[str]:
    found: list[str] = []
    for widget in shown(root):
        if isinstance(widget, Gtk.Label):
            found.append(widget.get_label())
        elif isinstance(widget, Adw.ActionRow):
            titles = (widget.get_title(), widget.get_subtitle() or "")
            found.extend(_plain(title) for title in titles if title)
        elif isinstance(widget, Adw.PreferencesRow):
            found.append(_plain(widget.get_title()))
    return found


def _plain(markup: str) -> str:
    """A row's title as shown: the pages escape what the daemon says into markup."""
    return html.unescape(markup)


def has_text(root: Gtk.Widget, text: str) -> bool:
    return any(text in found for found in shown_texts(root))


def buttons(root: Gtk.Widget, label: str) -> list[Gtk.Button]:
    """The buttons on screen labelled `label`, by their label or a label inside them."""
    found: list[Gtk.Button] = []
    for widget in shown(root):
        if not isinstance(widget, Gtk.Button):
            continue
        if widget.get_label() == label or any(
            isinstance(inner, Gtk.Label) and inner.get_label() == label for inner in walk(widget)
        ):
            found.append(widget)
    return found


def button(root: Gtk.Widget, label: str) -> Gtk.Button:
    found = buttons(root, label)
    assert found, f"no button «{label}» on screen: {shown_texts(root)}"
    return found[-1]


def group(root: Gtk.Widget, title: str) -> Gtk.Widget:
    """The card (`card-o`) whose header's title (`card-title`) is `title`."""
    found = [
        w
        for w in shown(root)
        if w.has_css_class("card-o")
        and any(
            isinstance(label, Gtk.Label)
            and label.has_css_class("card-title")
            and label.get_label() == title
            for label in walk(w)
        )
    ]
    assert found, f"no card «{title}» on screen"
    return found[0]


def entry(root: Gtk.Widget, placeholder: str) -> Gtk.Entry:
    found = [
        w
        for w in shown(root)
        if isinstance(w, Gtk.Entry) and w.get_placeholder_text() == placeholder
    ]
    assert found, f"no field «{placeholder}» on screen"
    return found[0]


def toggle(root: Gtk.Widget, label: str) -> Gtk.ToggleButton:
    """A choice of a segmented control, by its label."""
    found = [w for w in shown(root) if isinstance(w, Gtk.ToggleButton) and w.get_label() == label]
    assert found, f"no choice «{label}» on screen"
    return found[0]


def entry_row(root: Gtk.Widget, title: str) -> Adw.EntryRow:
    found = [w for w in shown(root) if isinstance(w, Adw.EntryRow) and w.get_title() == title]
    assert found, f"no entry «{title}» on screen"
    return found[0]


def of_type[W: Gtk.Widget](root: Gtk.Widget, kind: type[W]) -> list[W]:
    return [widget for widget in shown(root) if isinstance(widget, kind)]


def entries(path: Path) -> list[dict[str, object]]:
    """A JSON-lines file, such as the history."""
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
