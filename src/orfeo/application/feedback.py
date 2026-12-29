"""Who shows feedback (D-055): toasts only while no feedback UI is watching."""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

from orfeo.application.ports import Failure, Notifier


class Presence:
    """How many feedback UIs are connected. Flipped on the daemon's loop; read from
    worker threads, where a stale answer costs one toast too many or too few."""

    def __init__(self) -> None:
        self._watchers: int = 0

    @property
    def watched(self) -> bool:
        return self._watchers > 0

    @contextmanager
    def watching(self) -> Generator[None]:
        """While inside, a UI is present."""
        self._watchers += 1
        try:
            yield
        finally:
            self._watchers -= 1


@dataclass(frozen=True, slots=True)
class UnlessWatched:
    """A `Notifier` that stays quiet while a UI shows the same thing from events.

    A toast not shown for that reason is not a failure: nothing went wrong, so it
    answers None and no `toast not shown` warning follows.
    """

    notifier: Notifier
    presence: Presence

    def notify(self, summary: str, body: str) -> Failure | None:
        if self.presence.watched:
            return None
        return self.notifier.notify(summary, body)
