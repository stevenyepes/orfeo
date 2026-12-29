"""The daemon's timers and reminders (D-085): a `Timers` over a clock and a scheduler,
saved in a `TimerStore` across restarts (D-103)."""

import threading
from collections.abc import Callable
from datetime import timedelta
from functools import partial

from orfeo.application.ports import Alarm, Clock, Failure, Scheduler, TimerStore
from orfeo.domain.language import Language
from orfeo.domain.timers import Resumed, Timer, TimerBook, resume

RECHECK = timedelta(seconds=10)
"""The longest an alarm waits before looking at the wall clock again (D-086). The loop's
clock is monotonic and stops while the machine sleeps: armed for the whole length, a
timer that fell due during a suspend would ring only its remaining monotonic time after
resume. Armed at most this long, it rings at most this late."""

type Ring = Callable[[Timer], None]
"""What happens when a timer goes off; called from the scheduler's callback."""
type Warn = Callable[[Failure], None]
"""Told when the book could not be saved; the timers still ring while the daemon runs."""


class Timekeeper:
    """Pending timers, each with its alarm armed on the scheduler. With a `store`, every
    change to the book is saved, and `restore` picks up what a stopped daemon left.

    The executor sets and cancels timers from worker threads while alarms ring on the
    event loop, hence the lock; `ring` is called outside it. Saving happens under it, so
    the file never goes back to an older book.
    """

    def __init__(
        self,
        clock: Clock,
        scheduler: Scheduler,
        ring: Ring,
        store: TimerStore | None = None,
        warn: Warn | None = None,
    ) -> None:
        self._clock: Clock = clock
        self._scheduler: Scheduler = scheduler
        self._ring: Ring = ring
        self._store: TimerStore | None = store
        self._warn: Warn | None = warn
        self._book: TimerBook = TimerBook()
        self._alarms: dict[int, Alarm] = {}
        self._lock: threading.Lock = threading.Lock()
        self._unsaved: bool = False
        """The last save failed: the store holds an older book."""

    @property
    def saves(self) -> bool:
        """Whether the store holds the book as it stands: false without one."""
        with self._lock:
            return self._store is not None and not self._unsaved

    def restore(self) -> Resumed | Failure:
        """Load the saved book, before any timer is set: arm the timers still to come and
        hand back the ones that fell due meanwhile, for the caller to ring as missed. A
        book that cannot be loaded leaves this one empty, and says why."""
        if self._store is None:
            return Resumed(TimerBook())
        loaded = self._store.load()
        if isinstance(loaded, Failure):
            return loaded
        with self._lock:
            now = self._clock.now()
            resumed = resume(loaded, now)
            self._book = resumed.book
            for timer in self._book.timers:
                self._arm(timer.id, timer.left(now))
            if resumed.missed or resumed.dropped:
                self._save()
        return resumed

    def start(self, length: timedelta, language: Language, note: str | None = None) -> Timer:
        with self._lock:
            self._book, timer = self._book.add(length, self._clock.now(), language, note)
            self._arm(timer.id, length)
            self._save()
        return timer

    def cancel(self, timer_id: int) -> Timer | None:
        with self._lock:
            timer = self._book.get(timer_id)
            if timer is None:
                return None
            self._book = self._book.without(timer_id)
            alarm = self._alarms.pop(timer_id, None)
            self._save()
        if alarm is not None:
            alarm.cancel()
        return timer

    def pending(self) -> tuple[Timer, ...]:
        with self._lock:
            return self._book.timers

    def close(self) -> tuple[Timer, ...]:
        """Disarm every alarm and stop saving; return the timers still pending, which stay
        in the store for the next start (or, without one, will never go off)."""
        with self._lock:
            pending, self._book = self._book.timers, TimerBook(last_id=self._book.last_id)
            alarms, self._alarms = list(self._alarms.values()), {}
            # Anything set after this (a worker thread finishing) must not overwrite the
            # saved book with one that lacks the timers just handed back.
            self._store = None
        for alarm in alarms:
            alarm.cancel()
        return pending

    def _arm(self, timer_id: int, delay: timedelta) -> None:
        wait = min(delay, RECHECK)
        self._alarms[timer_id] = self._scheduler.later(wait, partial(self._due, timer_id))

    def _save(self) -> None:
        if self._store is None:
            return
        failure = self._store.save(self._book)
        self._unsaved = failure is not None
        if failure is not None and self._warn is not None:
            self._warn(failure)

    def _due(self, timer_id: int) -> None:
        with self._lock:
            timer = self._book.get(timer_id)
            if timer is None:
                return
            now = self._clock.now()
            if not timer.is_due(now):
                # Ring only once the wall-clock time it was set for has come: the
                # loop's monotonic clock can run ahead of it, or (RECHECK) behind.
                self._arm(timer_id, timer.left(now))
                return
            self._book = self._book.without(timer_id)
            _ = self._alarms.pop(timer_id, None)
            self._save()
        self._ring(timer)
