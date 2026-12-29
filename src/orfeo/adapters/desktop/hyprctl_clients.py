import json
from collections.abc import Sequence
from typing import cast

from orfeo.adapters.execution.subprocess_runner import run_captured
from orfeo.application.ports import Failure, WindowsNow
from orfeo.domain.apps import Window
from orfeo.domain.desktop import OpenWindow
from orfeo.domain.errors import AppError, ScreenError


class HyprctlClients:
    """Open windows, from `hyprctl clients -j`, the most recently focused first; a client
    without a usable address is skipped."""

    def __init__(self, program: str = "hyprctl", timeout: float = 2.0) -> None:
        self._program: str = program
        self._timeout: float = timeout

    def windows(self) -> Sequence[Window] | Failure:
        output = run_captured((self._program, "clients", "-j"), self._timeout)
        if isinstance(output, Failure):
            return output
        try:
            clients: object = json.loads(output)  # pyright: ignore[reportAny]
        except json.JSONDecodeError as error:
            return Failure(f"{self._program}: unreadable client list: {error}")
        if not isinstance(clients, list):
            return Failure(f"{self._program}: client list is not a JSON array")
        ordered = sorted(cast("list[object]", clients), key=_focus_rank)
        return [w for client in ordered if (w := _window(client))]

    def open_windows(self) -> WindowsNow | Failure:
        """Every open window with its title and workspace, and the focused one: an empty
        workspace has none, though `clients` still ranks the last one first."""
        clients = self._json("clients", "client list")
        active = self._json("activewindow", "active window")
        if isinstance(clients, Failure):
            return clients
        if isinstance(active, Failure):
            return active
        if not isinstance(clients, list):
            return Failure(f"{self._program}: client list is not a JSON array")
        ordered = sorted(cast("list[object]", clients), key=_focus_rank)
        return WindowsNow(_open(active), [w for client in ordered if (w := _open(client))])

    def _json(self, what: str, named: str) -> object | Failure:
        output = run_captured((self._program, what, "-j"), self._timeout)
        if isinstance(output, Failure):
            return output
        try:
            found: object = json.loads(output)  # pyright: ignore[reportAny]
        except json.JSONDecodeError as error:
            return Failure(f"{self._program}: unreadable {named}: {error}")
        return found

    def focused(self) -> Window | Failure | None:
        """The focused window, from `hyprctl activewindow -j` (`{}` when there is none)."""
        output = run_captured((self._program, "activewindow", "-j"), self._timeout)
        if isinstance(output, Failure):
            return output
        try:
            client: object = json.loads(output)  # pyright: ignore[reportAny]
        except json.JSONDecodeError as error:
            return Failure(f"{self._program}: unreadable active window: {error}")
        return _window(client)


def _focus_rank(client: object) -> int:
    """Hyprland's `focusHistoryID`: 0 is the window focused last. Unknown goes last."""
    match client:
        case {"focusHistoryID": int() as rank} if rank >= 0:
            return rank
        case _:
            return 1 << 30


def _open(client: object) -> OpenWindow | None:
    match client:
        case {"class": str() as app, "title": str() as title, "workspace": {"name": str() as name}}:
            try:
                return OpenWindow(app, name, title)
            except ScreenError:
                return None
        case _:
            return None


def _window(client: object) -> Window | None:
    match client:
        case {"class": str() as window_class, "address": str() as address} if window_class:
            try:
                return Window(window_class=window_class, address=address, pid=_pid(client))
            except AppError:
                return None
        case _:
            return None


def _pid(client: object) -> int | None:
    """The process that owns the window; Hyprland says -1 when it does not know."""
    match client:
        case {"pid": bool()}:
            return None
        case {"pid": int() as pid} if pid > 0:
            return pid
        case _:
            return None
