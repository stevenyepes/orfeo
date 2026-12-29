"""Reads a page of the rig as a plan would (D-246), run as a program over the bus
`AT_SPI_BUS_ADDRESS` names: libatspi keeps one connection per process.

`page_probe.py PID` prints the page `PID`'s window shows once it settles, as the planner
is told it; `page_probe.py gecko HOST [NAME…]` the browser's, once it shows a page of
`HOST`, and again after each control `NAME` is pressed, or filled as `NAME=TEXT`."""

import sys
import time

import gi

gi.require_version("Atspi", "2.0")
# The typelibs are generated at run time: only pygobject-stubs describes them.
from gi.repository import Atspi  # noqa: E402  # pyright: ignore[reportMissingModuleSource]

from orfeo.adapters.desktop import atspi_tree  # noqa: E402
from orfeo.application.page import FocusedPage  # noqa: E402
from orfeo.application.ports import Failure  # noqa: E402
from orfeo.domain.controls import Bounds, Seen, pressable  # noqa: E402
from orfeo.domain.page import PageRead, page_text  # noqa: E402
from orfeo.domain.screen import Region  # noqa: E402

START_SECONDS = 25.0
BOUNDS = Bounds()
# Once, soon after it starts, Firefox adds a toolbar that moves the page along its tree:
# a press found before and made after is refused, and found again it is made.
MOVED = "the window changed: the control is gone"


def _browser() -> int:
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        desktop = Atspi.get_desktop(0)
        for index in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(index)
            if app.get_toolkit_name() == "Gecko":
                return app.get_process_id()
        time.sleep(0.1)
    raise SystemExit("no browser reached the accessibility bus")


def _told(reader: FocusedPage) -> None:
    reader.settle(lambda: False)
    page = reader.now("busca naruto")
    print(page.message if isinstance(page, Failure) else page_text(page))  # noqa: T201


def _done(pid: int, name: str, text: str) -> Failure | None:
    """Press the control `name` as the page is now, or fill it with `text`."""
    controls = atspi_tree.walk(pid, BOUNDS)
    assert not isinstance(controls, Failure), controls
    found = next(control for control in controls if control.name == name)
    target = pressable(Seen(Region(0, 0, 1, 1), "", controls, pid), found)
    assert target is not None
    if not text:
        return atspi_tree.press(target, BOUNDS)
    before = atspi_tree.write(target, text, BOUNDS, append=False)
    if isinstance(before, Failure):
        return before
    assert before == "", before
    return None


def main(argv: list[str]) -> None:
    pid = _browser() if argv[0] == "gecko" else int(argv[0])

    def read() -> PageRead | Failure:
        return atspi_tree.read_page(pid, "Ventana", BOUNDS)

    deadline = time.monotonic() + START_SECONDS
    while argv[1:] and time.monotonic() < deadline:
        now = read()
        if isinstance(now, PageRead) and now.host == argv[1]:
            break
        time.sleep(0.1)
    reader = FocusedPage(read)
    _told(reader)
    for step in argv[2:]:
        name, _, text = step.partition("=")
        failure = _done(pid, name, text)
        if failure is not None and failure.message == MOVED:
            failure = _done(pid, name, text)
        assert failure is None, failure
        print("---")  # noqa: T201
        _told(reader)


if __name__ == "__main__":
    main(sys.argv[1:])
