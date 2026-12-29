"""The focused window, its address and whether it is fullscreen, from Hyprland (D-117,
D-166).

Hyprland's event socket (`.socket2.sock`) says when the focus, a fullscreen state or a
workspace changes; each burst of such events is answered by one `hyprctl activewindow
-j`, as `hyprctl` is how the rest of Orfeo asks Hyprland. The events alone are not
enough: focusing a window that is already fullscreen sends no `fullscreen` event.
"""

import contextlib
import json
import logging
import socket
import threading
from collections.abc import Callable, Mapping
from pathlib import Path

from orfeo.adapters.execution.subprocess_runner import run_captured
from orfeo.application.ports import Failure
from orfeo.domain.apps import is_address
from orfeo.domain.autoprofile import Focus

_log = logging.getLogger(__name__)

RETRY_SECONDS = 2.0
"""How long to wait before connecting again after Hyprland closes the event socket."""
_READ_SECONDS = 0.5
"""How often a blocked read wakes to see whether the watch was stopped."""
_EVENTS = frozenset(
    {
        "activewindow",
        "activewindowv2",
        "fullscreen",
        "closewindow",
        "openwindow",
        "workspace",
        "workspacev2",
        "focusedmon",
        "focusedmonv2",
        "movewindow",
        "movewindowv2",
    }
)
"""The events after which the focused window, or its fullscreen state, may differ."""
_FULLSCREEN = 2
"""Hyprland's `fullscreen` is a mask: 1 maximized, 2 fullscreen. Maximized is not
fullscreen: a maximized browser is no game."""
_MAXIMIZED_MODE = 1
"""Before Hyprland 0.42, `fullscreen` was a bool and `fullscreenMode` 1 meant maximized."""


def event_socket(environ: Mapping[str, str]) -> Path | None:
    """`$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock`, or None
    outside Hyprland."""
    instance = environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    runtime = environ.get("XDG_RUNTIME_DIR")
    if not instance or not runtime:
        return None
    return Path(runtime) / "hypr" / instance / ".socket2.sock"


class HyprlandFocus:
    """A `FocusWatch`. The sink hears the focus at start, then only when it differs from
    what it heard last."""

    def __init__(
        self,
        events: Path,
        hyprctl: str = "hyprctl",
        timeout: float = 2.0,
        retry: float = RETRY_SECONDS,
    ) -> None:
        self._events: Path = events
        self._hyprctl: str = hyprctl
        self._timeout: float = timeout
        self._retry: float = retry
        self._stopping: threading.Event = threading.Event()
        self._changed: threading.Event = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self, sink: Callable[[Focus | None], None]) -> Failure | None:
        if self._threads:
            return Failure("already watching the focused window")
        connection = self._connect()
        if isinstance(connection, Failure):
            return connection
        self._stopping.clear()
        self._changed.set()
        self._threads = [
            threading.Thread(
                target=self._follow, args=(connection,), name="hypr-events", daemon=True
            ),
            threading.Thread(target=self._look, args=(sink,), name="hypr-focus", daemon=True),
        ]
        for thread in self._threads:
            thread.start()
        return None

    def stop(self) -> None:
        self._stopping.set()
        self._changed.set()
        for thread in self._threads:
            thread.join()
        self._threads = []

    def _connect(self) -> socket.socket | Failure:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.settimeout(_READ_SECONDS)
        try:
            connection.connect(str(self._events))
        except OSError as error:
            connection.close()
            return Failure(f"Hyprland's event socket {self._events}: {error.strerror or error}")
        return connection

    def _follow(self, connection: socket.socket) -> None:
        """Mark a change on every event that may move the focus; connect again if
        Hyprland closes the socket."""
        warned = False
        while not self._stopping.is_set():
            with connection:
                self._read(connection)
            if self._stopping.wait(self._retry):
                return
            reconnected = self._connect()
            if isinstance(reconnected, Failure):
                if not warned:
                    _log.warning("not following the focused window: %s", reconnected)
                    warned = True
                while isinstance(reconnected, Failure):
                    if self._stopping.wait(self._retry):
                        return
                    reconnected = self._connect()
            warned = False
            connection = reconnected
            self._changed.set()

    def _read(self, connection: socket.socket) -> None:
        pending = b""
        while not self._stopping.is_set():
            try:
                chunk = connection.recv(4096)
            except TimeoutError:
                continue
            except OSError:
                return
            if not chunk:
                return
            *lines, pending = (pending + chunk).split(b"\n")
            if any(_moves_focus(line) for line in lines):
                self._changed.set()

    def _look(self, sink: Callable[[Focus | None], None]) -> None:
        last: Focus | Failure | None = Failure("nothing heard yet")
        while True:
            _ = self._changed.wait()
            if self._stopping.is_set():
                return
            self._changed.clear()
            focus = self.focus()
            if isinstance(focus, Failure):
                _log.warning("cannot tell the focused window: %s", focus)
                continue
            if focus == last:
                continue
            last = focus
            try:
                sink(focus)
            except Exception:  # noqa: BLE001 - a broken sink must not end the watch
                _log.exception("the focused window's sink failed")

    def focus(self) -> Focus | Failure | None:
        """The focused window now, from `hyprctl activewindow -j`."""
        output = run_captured((self._hyprctl, "activewindow", "-j"), self._timeout)
        if isinstance(output, Failure):
            return output
        return parse_focus(output)


def _moves_focus(line: bytes) -> bool:
    name, _, _ = line.partition(b">>")
    with contextlib.suppress(UnicodeDecodeError):
        return name.decode() in _EVENTS
    return False


def parse_focus(output: str) -> Focus | Failure | None:
    """`hyprctl activewindow -j` as a focus: `{}` is no window focused."""
    try:
        client: object = json.loads(output)  # pyright: ignore[reportAny]
    except json.JSONDecodeError as error:
        return Failure(f"hyprctl: unreadable active window: {error}")
    match client:
        case {"class": str() as window_class} if window_class:
            return Focus(window_class, fullscreen=_fullscreen(client), address=_address(client))
        case dict():
            return None
        case _:
            return Failure("hyprctl: the active window is not a JSON object")


def _address(client: object) -> str | None:
    """The window's address, or None when it is missing or not one Lua may be given."""
    match client:
        case {"address": str() as address} if is_address(address):
            return address
        case _:
            return None


def _fullscreen(client: object) -> bool:
    match client:
        case {"fullscreen": bool() as on}:
            return on and _mode(client) != _MAXIMIZED_MODE
        case {"fullscreen": int() as mask}:
            return bool(mask & _FULLSCREEN)
        case _:
            return False


def _mode(client: object) -> int | None:
    match client:
        case {"fullscreenMode": int() as mode}:
            return mode
        case _:
            return None
