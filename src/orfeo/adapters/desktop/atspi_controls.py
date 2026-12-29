"""The focused window's controls from its accessibility tree (D-220): the window by
`hyprctl activewindow -j`, its app by pid on the AT-SPI bus, through PyGObject's `Atspi`
(the `gui` extra). The bus is the one `AT_SPI_BUS_ADDRESS` names, else the session's."""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from dataclasses import dataclass

from orfeo.adapters.execution.subprocess_runner import run_captured
from orfeo.application.ports import Failure
from orfeo.domain.controls import Bounds, Control, Pressable, Seen
from orfeo.domain.errors import ScreenError
from orfeo.domain.page import PageRead
from orfeo.domain.screen import Region


@dataclass(frozen=True, slots=True)
class _Focused:
    pid: int
    window: Region
    title: str


class AtspiControls:
    """A `ScreenControls`, a `ControlPresser` and `EditableFields`. Every call into
    libatspi runs on one thread of its own: it keeps one connection per process, and a
    hung app must not block the daemon's loop past the bounds."""

    def __init__(
        self, hyprctl: str = "hyprctl", timeout: float = 2.0, bounds: Bounds | None = None
    ) -> None:
        self._hyprctl: str = hyprctl
        self._timeout: float = timeout
        self._bounds: Bounds = Bounds() if bounds is None else bounds
        self._worker: ThreadPoolExecutor = ThreadPoolExecutor(1, thread_name_prefix="atspi")

    def read(self) -> Seen | Failure:
        focused = self._focused()
        if isinstance(focused, Failure):
            return focused
        walk = self._worker.submit(_walk, focused.pid, self._bounds)
        try:
            controls = walk.result(timeout=self._bounds.seconds + self._timeout)
        except Late:
            return Failure("the accessibility bus did not answer in time")
        if isinstance(controls, Failure):
            return controls
        return Seen(focused.window, focused.title, controls, focused.pid)

    def read_page(self) -> PageRead | Failure:
        """The focused window's controls with where each one sits, and the web page it
        shows (D-246)."""
        focused = self._focused()
        if isinstance(focused, Failure):
            return focused
        reading = self._worker.submit(_read_page, focused.pid, focused.title, self._bounds)
        try:
            return reading.result(timeout=self._bounds.seconds + self._timeout)
        except Late:
            return Failure("the accessibility bus did not answer in time")

    def press(self, control: Pressable) -> Failure | None:
        pressing = self._worker.submit(_press, control, self._bounds)
        try:
            return pressing.result(timeout=self._bounds.seconds + self._timeout)
        except Late:
            return Failure("the accessibility bus did not answer in time")

    def write(self, field: Pressable, text: str, *, append: bool) -> str | Failure | None:
        return self._on_worker(_write, field, text, self._bounds, append)

    def focus(self, field: Pressable, *, select: bool) -> str | Failure:
        focused = self._on_worker(_focus, field, self._bounds, select)
        return (
            Failure("nothing came back from the accessibility bus") if focused is None else focused
        )

    def _on_worker[**P](
        self, call: Callable[P, str | Failure | None], *args: P.args, **kwargs: P.kwargs
    ) -> str | Failure | None:
        running = self._worker.submit(call, *args, **kwargs)
        try:
            return running.result(timeout=self._bounds.seconds + self._timeout)
        except Late:
            return Failure("the accessibility bus did not answer in time")

    def _focused(self) -> _Focused | Failure:
        output = run_captured((self._hyprctl, "activewindow", "-j"), self._timeout)
        if isinstance(output, Failure):
            return output
        try:
            client: object = json.loads(output)  # pyright: ignore[reportAny]
        except json.JSONDecodeError as error:
            return Failure(f"{self._hyprctl}: unreadable active window: {error}")
        match client:
            case {
                "pid": int() as pid,
                "at": [int() as x, int() as y],
                "size": [int() as width, int() as height],
            } if pid > 0 and not isinstance(pid, bool):
                try:
                    window = Region(x, y, width, height)
                except ScreenError as error:
                    return Failure(str(error))
                return _Focused(pid, window, _title(client))
            case _:
                return Failure("no window has the focus, or its process is not known")


def _title(client: object) -> str:
    match client:
        case {"title": str() as title}:
            return title
        case _:
            return ""


def _walk(pid: int, bounds: Bounds) -> tuple[Control, ...] | Failure:
    try:
        from orfeo.adapters.desktop import atspi_tree  # noqa: PLC0415 - the gui extra is optional
    except (ImportError, ValueError) as error:
        return Failure(f"controls on screen need the gui extra and at-spi2-core: {error}")
    return atspi_tree.walk(pid, bounds)


def _read_page(pid: int, title: str, bounds: Bounds) -> PageRead | Failure:
    try:
        from orfeo.adapters.desktop import atspi_tree  # noqa: PLC0415 - the gui extra is optional
    except (ImportError, ValueError) as error:
        return Failure(f"controls on screen need the gui extra and at-spi2-core: {error}")
    return atspi_tree.read_page(pid, title, bounds)


def _press(control: Pressable, bounds: Bounds) -> Failure | None:
    try:
        from orfeo.adapters.desktop import atspi_tree  # noqa: PLC0415 - the gui extra is optional
    except (ImportError, ValueError) as error:
        return Failure(f"controls on screen need the gui extra and at-spi2-core: {error}")
    return atspi_tree.press(control, bounds)


def _write(field: Pressable, text: str, bounds: Bounds, append: bool) -> str | Failure | None:  # noqa: FBT001 - positional for the worker
    try:
        from orfeo.adapters.desktop import atspi_tree  # noqa: PLC0415 - the gui extra is optional
    except (ImportError, ValueError) as error:
        return Failure(f"controls on screen need the gui extra and at-spi2-core: {error}")
    return atspi_tree.write(field, text, bounds, append=append)


def _focus(field: Pressable, bounds: Bounds, select: bool) -> str | Failure:  # noqa: FBT001 - positional for the worker
    try:
        from orfeo.adapters.desktop import atspi_tree  # noqa: PLC0415 - the gui extra is optional
    except (ImportError, ValueError) as error:
        return Failure(f"controls on screen need the gui extra and at-spi2-core: {error}")
    return atspi_tree.focus(field, bounds, select=select)
