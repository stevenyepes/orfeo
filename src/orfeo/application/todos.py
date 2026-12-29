"""The to-dos Orfeo keeps (D-200): `StoredToDos` over a `ToDoStore` and a clock, and the
daemon's `TodoKeeper`, which also rings each when due.

The store is shared with `orfeo run`, so the keeper holds no list: every wake it asks
the store what is due next, and sees within `RECHECK` a to-do another process added,
finished or put off.
"""

import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from orfeo.application.ports import Alarm, Clock, Failure, Scheduler, ToDoStore
from orfeo.application.timers import RECHECK
from orfeo.domain.language import Language
from orfeo.domain.repeats import Recurrence
from orfeo.domain.todos import ToDo, ToDoLink

RING_LIMIT = 50
"""To-dos one wake rings at most: a store that never says one rang cannot loop."""

type Ring = Callable[[ToDo], None]
"""What happens when a to-do falls due; called from the scheduler's callback."""
type Warn = Callable[[Failure], None]
"""Told when the store cannot be read or written; once until it can again."""


class StoredToDos:
    """`ToDos` over a store, the time of each change from `clock`. `orfeo run`'s: it
    rings nothing."""

    def __init__(self, clock: Clock, store: ToDoStore) -> None:
        self._clock: Clock = clock
        self._store: ToDoStore = store

    def add(
        self,
        title: str,
        language: Language,
        due: datetime | None = None,
        link: ToDoLink | None = None,
        *,
        repeat: Recurrence | None = None,
    ) -> ToDo | Failure:
        return self._store.add(title, language, self._clock.now(), due, link, repeat=repeat)

    def done(self, todo_id: int) -> ToDo | Failure | None:
        return self._store.done(todo_id, self._clock.now())

    def advance(self, todo_id: int, due: datetime) -> ToDo | Failure | None:
        return self._store.advance(todo_id, due, self._clock.now())

    def unadvance(self, todo_id: int) -> ToDo | Failure | None:
        return self._store.unadvance(todo_id)

    def stop(self, todo_id: int) -> ToDo | Failure | None:
        return self._store.stop(todo_id, self._clock.now())

    def postpone(self, todo_id: int, due: datetime) -> ToDo | Failure | None:
        return self._store.postpone(todo_id, due, self._clock.now())

    def reopen(self, todo_id: int) -> ToDo | Failure | None:
        return self._store.reopen(todo_id)

    def unpostpone(self, todo_id: int) -> ToDo | Failure | None:
        return self._store.unpostpone(todo_id)

    def remove(self, todo_id: int) -> bool | Failure:
        return self._store.remove(todo_id)

    def get(self, todo_id: int) -> ToDo | Failure | None:
        return self._store.get(todo_id)

    def pending(self) -> tuple[ToDo, ...] | Failure:
        return self._store.pending()


class TodoKeeper:
    """`ToDos` that ring: one alarm on the scheduler, armed for the next to-do due or
    `RECHECK`, whichever is sooner, and armed again on every wake and every change.

    A to-do is marked rung in the store before it rings, so a crash or a second wake
    never rings it twice. Changes come from the executor's worker threads while the
    alarm rings on the event loop, hence the lock; `ring` is called outside it.

    A to-do that repeats and was left undone comes back at its next time all the same,
    moved there and rung again; one that missed several times, the daemon down, rings
    once, at the last of them (D-208).
    """

    def __init__(
        self,
        clock: Clock,
        scheduler: Scheduler,
        ring: Ring,
        store: ToDoStore,
        warn: Warn | None = None,
    ) -> None:
        self._clock: Clock = clock
        self._scheduler: Scheduler = scheduler
        self._ring: Ring = ring
        self._store: ToDoStore = store
        self._todos: StoredToDos = StoredToDos(clock, store)
        self._warn: Warn | None = warn
        self._alarm: Alarm | None = None
        self._lock: threading.Lock = threading.Lock()
        self._closed: bool = False
        self._failing: bool = False
        """The store failed last time: warned once, quiet until it works again."""

    def restore(self) -> tuple[ToDo, ...] | Failure:
        """At the daemon's start: mark rung, and hand back for the caller to ring as
        missed, every to-do that fell due while it was down, however long ago; then
        arm the alarm. On a store that fails, the alarm is armed all the same, to try
        again."""
        with self._lock:
            found, failure = self._claim(self._clock.now())
            self._arm()
        return failure if failure is not None and not found else found

    def add(
        self,
        title: str,
        language: Language,
        due: datetime | None = None,
        link: ToDoLink | None = None,
        *,
        repeat: Recurrence | None = None,
    ) -> ToDo | Failure:
        return self._changed(self._todos.add(title, language, due, link, repeat=repeat))

    def done(self, todo_id: int) -> ToDo | Failure | None:
        return self._changed(self._todos.done(todo_id))

    def advance(self, todo_id: int, due: datetime) -> ToDo | Failure | None:
        return self._changed(self._todos.advance(todo_id, due))

    def unadvance(self, todo_id: int) -> ToDo | Failure | None:
        return self._changed(self._todos.unadvance(todo_id))

    def stop(self, todo_id: int) -> ToDo | Failure | None:
        return self._changed(self._todos.stop(todo_id))

    def postpone(self, todo_id: int, due: datetime) -> ToDo | Failure | None:
        return self._changed(self._todos.postpone(todo_id, due))

    def reopen(self, todo_id: int) -> ToDo | Failure | None:
        return self._changed(self._todos.reopen(todo_id))

    def unpostpone(self, todo_id: int) -> ToDo | Failure | None:
        return self._changed(self._todos.unpostpone(todo_id))

    def remove(self, todo_id: int) -> bool | Failure:
        return self._changed(self._todos.remove(todo_id))

    def get(self, todo_id: int) -> ToDo | Failure | None:
        return self._todos.get(todo_id)

    def pending(self) -> tuple[ToDo, ...] | Failure:
        return self._todos.pending()

    def close(self) -> None:
        """Disarm the alarm for good: nothing rings after this, and a change a worker
        thread finishes later is kept in the store without arming one."""
        with self._lock:
            self._closed = True
            alarm, self._alarm = self._alarm, None
        if alarm is not None:
            alarm.cancel()

    def _changed[T](self, result: T) -> T:
        with self._lock:
            self._arm()
        return result

    def _wake(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._alarm = None
            found, failure = self._claim(self._clock.now())
            if failure is not None:
                self._failed(failure)
            self._arm()
        for todo in found:
            self._ring(todo)

    def _claim(self, now: datetime) -> tuple[tuple[ToDo, ...], Failure | None]:
        """Every to-do due by `now` that has yet to ring, each marked rung first: only
        the ones this call marked, should another have marked one meanwhile. One that
        repeats is moved to the last of its times come by `now` as it is marked, and so
        is one that rang and whose next time has come. Those marked before the store
        failed are handed back with the failure, to ring."""
        claimed: list[ToDo] = []
        for _ in range(RING_LIMIT):
            todo = self._store.next_due()
            if isinstance(todo, Failure):
                return tuple(claimed), todo
            if todo is None or not todo.rings(now):
                break
            rolled = self._roll(todo, now)
            if isinstance(rolled, Failure):
                return tuple(claimed), rolled
            if rolled is not None:
                claimed.append(rolled)
                continue
            marked = self._store.mark_rung(todo.id)
            if isinstance(marked, Failure):
                return tuple(claimed), marked
            if marked:
                claimed.append(todo)
        repeating = self._store.repeating()
        if isinstance(repeating, Failure):
            return tuple(claimed), repeating
        for todo in repeating[:RING_LIMIT]:
            rolled = self._roll(todo, now)
            if isinstance(rolled, Failure):
                return tuple(claimed), rolled
            if rolled is not None:
                claimed.append(rolled)
        self._failing = False
        return tuple(claimed), None

    def _roll(self, todo: ToDo, now: datetime) -> ToDo | Failure | None:
        """`todo`, moved to the last of its times come by `now` and marked rung, when it
        repeats and one has come since its due time; else None."""
        if todo.repeat is None or todo.due is None:
            return None
        local = now.astimezone()
        latest = todo.repeat.latest(todo.due, local)
        if latest is None:
            return None
        return self._store.roll(todo.id, todo.due, latest, now)

    def _failed(self, failure: Failure) -> None:
        if not self._failing and self._warn is not None:
            self._warn(failure)
        self._failing = True

    def _arm(self) -> None:
        """Under the lock: the alarm for the next to-do due, at most `RECHECK` away."""
        if self._alarm is not None:
            self._alarm.cancel()
            self._alarm = None
        if self._closed:
            return
        now = self._clock.now()
        wait = RECHECK
        upcoming = self._store.next_due()
        if isinstance(upcoming, Failure):
            self._failed(upcoming)
        elif upcoming is not None and upcoming.due is not None:
            wait = min(max(upcoming.due - now, timedelta(0)), wait)
        repeating = self._store.repeating()
        if isinstance(repeating, Failure):
            self._failed(repeating)
        else:
            for todo in repeating:
                if todo.repeat is not None and todo.due is not None:
                    comes = todo.repeat.after(todo.due.astimezone())
                    wait = min(max(comes - now, timedelta(0)), wait)
        self._alarm = self._scheduler.later(wait, self._wake)
