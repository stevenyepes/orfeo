import json

from orfeo.adapters.execution.subprocess_runner import run_captured, run_captured_bytes
from orfeo.application.ports import Failure
from orfeo.domain.errors import ScreenError
from orfeo.domain.screen import GRIM, Region, capture_argv, screen_target


class GrimScreen:
    """A `Screen` (D-111): the focused window's region from `hyprctl activewindow -j`, or
    else the output of `hyprctl activeworkspace -j`, captured by grim to its stdout. The
    PNG is read from an unlinked temporary file into memory and never written anywhere
    a name can reach."""

    def __init__(self, hyprctl: str = "hyprctl", grim: str = GRIM, timeout: float = 5.0) -> None:
        self._hyprctl: str = hyprctl
        self._grim: str = grim
        self._timeout: float = timeout

    def capture(self) -> bytes | Failure:
        window = self._query("activewindow")
        if isinstance(window, Failure):
            return window
        region = _region(window)
        output = None
        if region is None:
            workspace = self._query("activeworkspace")
            if isinstance(workspace, Failure):
                return workspace
            output = _monitor(workspace)
        target = screen_target(region, output)
        if target is None:
            return Failure("no window has the focus, and the output in focus is not known")
        return run_captured_bytes(capture_argv(target, self._grim), self._timeout)

    def _query(self, what: str) -> object | Failure:
        output = run_captured((self._hyprctl, what, "-j"), self._timeout)
        if isinstance(output, Failure):
            return output
        try:
            parsed: object = json.loads(output)  # pyright: ignore[reportAny]
        except json.JSONDecodeError as error:
            return Failure(f"{self._hyprctl}: unreadable {what}: {error}")
        return parsed


def _region(window: object) -> Region | None:
    """The window's `at` and `size`; `{}` when no window has the focus."""
    match window:
        case {"at": [int() as x, int() as y], "size": [int() as width, int() as height]}:
            try:
                return Region(x, y, width, height)
            except ScreenError:
                return None
        case _:
            return None


def _monitor(workspace: object) -> str | None:
    match workspace:
        case {"monitor": str() as name}:
            return name
        case _:
            return None
