"""The controls of the window in focus as a plan reads them between its steps (D-246):
pruned for its request, and read again until the page has loaded."""

import time
from collections.abc import Callable

from orfeo.application.ports import Failure
from orfeo.domain.page import Page, PageRead, page_of

LOAD_SECONDS = 8.0
"""How long a page is waited for at most."""
AGREE_SECONDS = 0.3
"""How far apart the two reads are that must agree before a page counts as loaded."""
RESULTS_SECONDS = 5.0
"""How long a search typed in a page is given to list a result (D-252)."""
UNREADABLE_SECONDS = 2.0
"""How long a window that cannot be read at all is waited for: a browser off the
accessibility bus never will be."""


class FocusedPage:
    """A `PageReader` over `read`, the window in focus as it is now."""

    def __init__(
        self,
        read: Callable[[], PageRead | Failure],
        clock: Callable[[], float] = time.monotonic,
        pause: Callable[[float], None] = time.sleep,
    ) -> None:
        self._read: Callable[[], PageRead | Failure] = read
        self._clock: Callable[[], float] = clock
        self._pause: Callable[[float], None] = pause

    def now(self, request: str) -> Page | Failure:
        read = self._read()
        return read if isinstance(read, Failure) else page_of(read, request)

    def settle(
        self, stopped: Callable[[], bool], shows: Callable[[PageRead], bool] | None = None
    ) -> None:
        """A window that cannot be read is waited for too: a program that starts is not
        on the accessibility bus at once. With `shows`, a page at rest that does not show it
        yet is waited for until `RESULTS_SECONDS`."""
        started = self._clock()
        deadline = started + LOAD_SECONDS
        unread_since: float | None = None
        before: object = None
        while not stopped():
            asked = self._clock()
            read = self._read()
            if not isinstance(read, Failure):
                unread_since = None
            elif unread_since is None:
                unread_since = asked
            elif self._clock() - unread_since >= UNREADABLE_SECONDS:
                return
            now = None if isinstance(read, Failure) or read.busy else _shown(read)
            if now is not None and now == before:
                waits = shows is not None and self._clock() - started < RESULTS_SECONDS
                if not waits or isinstance(read, Failure) or shows is None or shows(read):
                    return
            before = now
            if self._clock() + AGREE_SECONDS > deadline:
                return
            self._pause(AGREE_SECONDS)


def _shown(read: PageRead) -> object:
    """What two reads of a loaded page agree on: not its boxes, which move while it
    scrolls or plays."""
    return (
        read.pid,
        read.host,
        read.title,
        read.dialog,
        tuple(
            (placed.control.name, placed.control.role, placed.control.enabled, placed.heading)
            for placed in read.controls
        ),
    )
