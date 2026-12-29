"""`FocusedPage`: the page told pruned, and the wait for it to load (D-246)."""

from collections.abc import Callable

from orfeo.application.page import RESULTS_SECONDS, FocusedPage
from orfeo.application.ports import Failure, PageReader
from orfeo.domain.controls import Control, ControlRole
from orfeo.domain.page import Page, PageRead, PlacedControl
from orfeo.domain.screen import Region

GONE = Failure("process 7 is not on the accessibility bus")


class Window:
    """What each read finds, the last one held after; `takes` seconds a read."""

    def __init__(self, *reads: PageRead | Failure, takes: float = 0.0) -> None:
        self.reads: list[PageRead | Failure] = list(reads)
        self.takes: float = takes
        self.now: float = 0.0
        self.at: list[float] = []

    def read(self) -> PageRead | Failure:
        self.at.append(round(self.now, 3))
        self.now += self.takes
        return self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]

    def clock(self) -> float:
        return self.now

    def pause(self, seconds: float) -> None:
        self.now += seconds


def reader(window: Window) -> PageReader:
    return FocusedPage(window.read, window.clock, window.pause)


def settled(window: Window, stopped: Callable[[], bool] = lambda: False) -> list[float]:
    """When each read was made."""
    reader(window).settle(stopped)
    return window.at


def loaded(*names: str, busy: bool = False, x: int = 0, host: str = "b.test") -> PageRead:
    controls = tuple(
        PlacedControl(Control(name, ControlRole.LINK, Region(x, 0, 10, 10)), in_document=True)
        for name in names
    )
    return PageRead("Inicio", controls, host, busy, 7)


def test_the_page_now_is_pruned_for_the_request() -> None:
    names = [f"n{n}" for n in range(70)] + ["Naruto"]
    page = reader(Window(loaded(*names))).now("busca naruto")
    assert isinstance(page, Page)
    assert page.controls[-1].control.name == "Naruto"
    assert page.left_out == 11


def test_a_window_that_cannot_be_read_says_why() -> None:
    assert reader(Window(GONE)).now("x") == GONE


def test_a_loaded_page_settles_once_two_reads_agree() -> None:
    assert settled(Window(loaded("a"))) == [0.0, 0.3]


def test_a_page_that_loads_is_waited_for_until_it_is_there_and_still() -> None:
    window = Window(
        loaded("a", busy=True), loaded("a", busy=True), GONE, GONE, loaded("a"), loaded("a", "b")
    )
    assert settled(window) == [0.0, 0.3, 0.6, 0.9, 1.2, 1.5, 1.8]


def test_a_page_whose_address_changed_is_another_page() -> None:
    assert settled(Window(loaded("a"), loaded("a", host="c.test"))) == [0.0, 0.3, 0.6]


def test_boxes_that_move_do_not_keep_a_page_from_settling() -> None:
    assert settled(Window(loaded("a"), loaded("a", x=5))) == [0.0, 0.3]


def test_a_page_that_never_loads_is_left_after_eight_seconds() -> None:
    at = settled(Window(loaded("a", busy=True), takes=0.5))
    assert len(at) > 5
    assert 7.0 < at[-1] <= 8.0


def test_a_window_that_can_never_be_read_is_left_after_two_seconds() -> None:
    at = settled(Window(GONE))
    assert 1.7 < at[-1] <= 2.3


def test_a_plan_stopped_stops_the_wait() -> None:
    window = Window(loaded("a", busy=True))
    assert settled(window, lambda: len(window.at) == 2) == [0.0, 0.3]
    assert settled(Window(loaded("a")), lambda: True) == []


def test_a_page_at_rest_is_waited_for_until_it_shows_what_was_searched() -> None:
    window = Window(*(loaded("a"),) * 4, loaded("a", "Naruto"))
    reader(window).settle(lambda: False, lambda read: len(read.controls) == 2)
    assert window.at == [0.0, 0.3, 0.6, 0.9, 1.2, 1.5]


def test_what_never_shows_is_waited_for_five_seconds() -> None:
    window = Window(loaded("a"))
    reader(window).settle(lambda: False, lambda _read: False)
    assert RESULTS_SECONDS <= window.at[-1] < RESULTS_SECONDS + 0.31
