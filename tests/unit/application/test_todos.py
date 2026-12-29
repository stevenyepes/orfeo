"""The to-dos Orfeo keeps (D-200): `StoredToDos`, and the daemon's keeper ringing them."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from time import tzset

import pytest

from orfeo.application.ports import Failure
from orfeo.application.timers import RECHECK
from orfeo.application.todos import RING_LIMIT, StoredToDos, TodoKeeper
from orfeo.domain.dates import Every
from orfeo.domain.language import Language
from orfeo.domain.repeats import Recurrence
from orfeo.domain.todos import Status, ToDo, ToDoLink
from tests.fakes import START, ManualClock, ManualScheduler, MemoryToDoStore

ES = Language.ES
LINK = ToDoLink("mail.thread", "mailspring", "<a@b>", "t-1")
RINGS = ("next_due", "mark_rung", "repeating")
CHANGES = ("add", "done", "postpone", "reopen", "unpostpone", "remove", "get", "pending")


def todo(todo_id: int, due: timedelta | None = None, *, rung: bool = False) -> ToDo:
    when = None if due is None else START + due
    return ToDo(todo_id, f"tarea {todo_id}", START - timedelta(days=1), ES, when, rung=rung)


class Keeper:
    """A keeper over a manual clock and scheduler, keeping what rang and the store as it
    stood at each ring."""

    def __init__(self, store: MemoryToDoStore) -> None:
        self.clock: ManualClock = ManualClock()
        self.scheduler: ManualScheduler = ManualScheduler()
        self.store: MemoryToDoStore = store
        self.rang: list[ToDo] = []
        self.stored_at_ring: list[ToDo | None] = []
        self.warned: list[Failure] = []
        self.keeper: TodoKeeper = TodoKeeper(
            self.clock, self.scheduler, self.ring, store, self.warned.append
        )

    def ring(self, rung: ToDo) -> None:
        self.rang.append(rung)
        self.stored_at_ring.append(self.store.todos.get(rung.id))

    def wait(self, delay: timedelta) -> None:
        """Let the armed alarm ring once its delay has gone by on the clock."""
        alarm = self.scheduler.alarms[-1]
        assert alarm.delay == delay
        self.clock.advance(delay.total_seconds())
        self.scheduler.ring()

    def delays(self) -> list[timedelta]:
        return [alarm.delay for alarm in self.scheduler.alarms]


def test_stored_to_dos_take_the_time_of_each_change_from_the_clock() -> None:
    store = MemoryToDoStore(*CHANGES)
    clock = ManualClock()
    todos = StoredToDos(clock, store)
    added = todos.add("comprar pan", ES, START + timedelta(days=2), LINK)
    assert added == ToDo(1, "comprar pan", START, ES, START + timedelta(days=2), link=LINK)
    clock.advance(60)
    assert todos.postpone(1, START + timedelta(days=3)) == replace(
        added, due=START + timedelta(days=3), postponed=1
    )
    assert todos.unpostpone(1) == added
    done = todos.done(1)
    assert done == replace(added, status=Status.DONE, done_at=START + timedelta(minutes=1))
    assert todos.pending() == ()
    assert todos.get(1) == done
    assert todos.reopen(1) == added
    assert todos.remove(1) is True
    assert store.calls == [
        "add",
        "postpone",
        "unpostpone",
        "done",
        "pending",
        "get",
        "reopen",
        "remove",
    ]


def test_a_to_do_due_days_ahead_looks_at_the_wall_clock_every_few_seconds() -> None:
    far = timedelta(days=3)
    k = Keeper(MemoryToDoStore(*RINGS, todos=[todo(1, far)]))
    assert k.keeper.restore() == ()
    assert k.delays() == [RECHECK]
    # A day or more of wakes, every one a look at the wall clock; the last is short.
    k.clock.advance((far - timedelta(seconds=4)).total_seconds())
    k.scheduler.ring()
    assert k.rang == []
    k.wait(timedelta(seconds=4))
    assert k.rang == [todo(1, far)]
    assert k.delays()[-1] == RECHECK


def test_a_to_do_is_marked_rung_in_the_store_before_it_rings() -> None:
    k = Keeper(MemoryToDoStore(*RINGS, todos=[todo(1, timedelta(seconds=5))]))
    _ = k.keeper.restore()
    k.wait(timedelta(seconds=5))
    assert k.rang == [todo(1, timedelta(seconds=5))]
    assert k.stored_at_ring == [todo(1, timedelta(seconds=5), rung=True)]
    k.wait(RECHECK)
    assert len(k.rang) == 1


class RacedStore(MemoryToDoStore):
    """Another process marks each to-do rung just before this one tries to."""

    def mark_rung(self, todo_id: int) -> bool | Failure:
        self.todos[todo_id] = replace(self.todos[todo_id], rung=True)
        return super().mark_rung(todo_id)


def test_one_another_process_rang_first_does_not_ring_again() -> None:
    k = Keeper(RacedStore(*RINGS, todos=[todo(1, timedelta(seconds=5))]))
    _ = k.keeper.restore()
    k.wait(timedelta(seconds=5))
    assert k.rang == []


def test_to_dos_that_fell_due_while_the_daemon_was_down_are_missed_not_rung() -> None:
    gone = [todo(1, -timedelta(days=9)), todo(2, -timedelta(hours=1)), todo(3, timedelta(hours=1))]
    already = todo(4, -timedelta(hours=2), rung=True)
    store = MemoryToDoStore(*RINGS, todos=[*gone, already])
    k = Keeper(store)
    assert k.keeper.restore() == (gone[0], gone[1])
    assert k.rang == []
    assert store.todos[1].rung
    assert store.todos[2].rung
    assert not store.todos[3].rung
    assert k.delays() == [RECHECK]


def test_a_to_do_another_process_added_rings_on_the_next_wake() -> None:
    store = MemoryToDoStore(*RINGS)
    k = Keeper(store)
    assert k.keeper.restore() == ()
    store.todos[7] = todo(7, timedelta(seconds=3))
    k.wait(RECHECK)
    assert k.rang == [todo(7, timedelta(seconds=3))]


def test_a_to_do_another_process_finished_never_rings() -> None:
    store = MemoryToDoStore(*RINGS, todos=[todo(1, timedelta(seconds=20))])
    k = Keeper(store)
    _ = k.keeper.restore()
    store.todos[1] = replace(todo(1, timedelta(seconds=20)), status=Status.DONE, done_at=START)
    k.wait(RECHECK)
    k.wait(RECHECK)
    assert k.rang == []


def test_every_change_arms_the_alarm_for_the_next_due_again() -> None:
    store = MemoryToDoStore(*RINGS, *CHANGES)
    k = Keeper(store)
    _ = k.keeper.restore()
    added = k.keeper.add("pagar", ES, START + timedelta(seconds=4))
    assert isinstance(added, ToDo)
    assert k.delays() == [RECHECK, timedelta(seconds=4)]
    assert k.scheduler.alarms[0].cancelled
    assert k.keeper.postpone(added.id, START + timedelta(seconds=6)) is not None
    assert k.keeper.unpostpone(added.id) is not None
    assert k.keeper.done(added.id) is not None
    assert k.keeper.reopen(added.id) is not None
    assert k.keeper.remove(added.id) is True
    assert k.keeper.get(added.id) is None
    assert k.keeper.pending() == ()
    assert k.delays()[1:] == [
        timedelta(seconds=4),
        timedelta(seconds=6),
        timedelta(seconds=4),
        RECHECK,
        timedelta(seconds=4),
        RECHECK,
    ]
    assert all(alarm.cancelled for alarm in k.scheduler.alarms[:-1])


def test_closing_disarms_and_nothing_rings_or_arms_after() -> None:
    store = MemoryToDoStore(*RINGS, "add", todos=[todo(1, timedelta(seconds=5))])
    k = Keeper(store)
    _ = k.keeper.restore()
    armed = k.scheduler.alarms[-1]
    k.keeper.close()
    assert armed.cancelled
    # An alarm already on its way when closed: the loop calls it anyway.
    k.clock.advance(5)
    armed.callback()
    assert k.rang == []
    # A worker thread finishing an add after the close: kept, and no alarm armed.
    assert isinstance(k.keeper.add("tarde", ES, START + timedelta(seconds=6)), ToDo)
    assert len(k.scheduler.alarms) == 1
    assert len(store.todos) == 2


def test_a_store_that_fails_is_warned_about_once_and_tried_again() -> None:
    store = MemoryToDoStore(*RINGS, todos=[todo(1, timedelta(seconds=35))])
    k = Keeper(store)
    _ = k.keeper.restore()
    for _ in range(4):
        store.fail("next_due", Failure("cannot read the next to-do due: SQLITE_BUSY"))
    k.wait(RECHECK)
    k.wait(RECHECK)
    assert k.warned == [Failure("cannot read the next to-do due: SQLITE_BUSY")]
    assert k.delays() == [RECHECK, RECHECK, RECHECK]
    k.wait(RECHECK)
    assert k.rang == []
    assert k.delays()[-1] == timedelta(seconds=5)
    store.fail("mark_rung", Failure("cannot mark to-do 1 rung: SQLITE_FULL"))
    k.wait(timedelta(seconds=5))
    assert k.rang == []
    assert k.warned == [
        Failure("cannot read the next to-do due: SQLITE_BUSY"),
        Failure("cannot mark to-do 1 rung: SQLITE_FULL"),
    ]
    k.wait(timedelta(0))
    assert k.rang == [todo(1, timedelta(seconds=35))]


def test_a_restore_the_store_fails_says_why_and_tries_again() -> None:
    store = MemoryToDoStore(*RINGS, todos=[todo(1, -timedelta(hours=1))])
    store.fail("next_due", Failure("cannot read the next to-do due: SQLITE_CORRUPT"))
    k = Keeper(store)
    assert k.keeper.restore() == Failure("cannot read the next to-do due: SQLITE_CORRUPT")
    assert k.warned == []
    assert k.delays() == [timedelta(0)]
    k.wait(timedelta(0))
    assert k.rang == [todo(1, -timedelta(hours=1))]


class SecondMarkFails(MemoryToDoStore):
    def mark_rung(self, todo_id: int) -> bool | Failure:
        if self.calls.count("mark_rung") == 1:
            return Failure("cannot mark to-do 2 rung: SQLITE_FULL")
        return super().mark_rung(todo_id)


def test_those_marked_before_the_store_failed_are_still_handed_back() -> None:
    store = SecondMarkFails(
        *RINGS, todos=[todo(1, -timedelta(hours=2)), todo(2, -timedelta(hours=1))]
    )
    k = Keeper(store)
    assert k.keeper.restore() == (todo(1, -timedelta(hours=2)),)


def test_a_wake_rings_at_most_so_many_to_dos() -> None:
    many = [todo(n, -timedelta(minutes=n)) for n in range(1, RING_LIMIT + 3)]
    store = MemoryToDoStore(*RINGS, todos=many)
    k = Keeper(store)
    missed = k.keeper.restore()
    assert isinstance(missed, tuple)
    assert len(missed) == RING_LIMIT
    k.wait(timedelta(0))
    assert len(k.rang) == 2


# --- to-dos that repeat (D-208) ---------------------------------------------------------

BOGOTA = timezone(timedelta(hours=-5))
EIGHT = datetime(2026, 11, 18, 8, 0, tzinfo=BOGOTA)
"""Today at eight in Bogotá: `START` is 4:00 there."""
DAILY = Recurrence(Every.DAYS, 1, time(8), date(2026, 11, 1))


@pytest.fixture
def bogota(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TZ", "America/Bogota")
    tzset()
    yield
    monkeypatch.undo()
    tzset()


def daily(todo_id: int, due: datetime, *, rung: bool = False) -> ToDo:
    return ToDo(
        todo_id, f"tarea {todo_id}", START - timedelta(days=30), ES, due, rung, repeat=DAILY
    )


@pytest.mark.usefixtures("bogota")
def test_a_to_do_that_repeats_left_undone_comes_back_at_its_next_time() -> None:
    store = MemoryToDoStore(*RINGS, "roll", todos=[daily(1, EIGHT)])
    k = Keeper(store)
    assert k.keeper.restore() == ()
    k.clock.advance(timedelta(hours=4).total_seconds())
    k.scheduler.ring()
    assert k.rang == [daily(1, EIGHT)]
    assert k.delays()[-1] == RECHECK
    k.clock.advance(timedelta(days=1).total_seconds())
    k.scheduler.ring()
    tomorrow = EIGHT + timedelta(days=1)
    assert k.rang[1:] == [daily(1, tomorrow, rung=True)]
    assert store.todos[1] == daily(1, tomorrow, rung=True)
    k.wait(RECHECK)
    assert len(k.rang) == 2


@pytest.mark.usefixtures("bogota")
def test_the_alarm_is_armed_for_the_next_time_of_one_that_rang() -> None:
    store = MemoryToDoStore(*RINGS, "roll", todos=[daily(1, EIGHT - timedelta(days=1), rung=True)])
    k = Keeper(store)
    k.clock.advance((timedelta(hours=4) - timedelta(seconds=5)).total_seconds())
    assert k.keeper.restore() == ()
    assert k.delays() == [timedelta(seconds=5)]
    k.wait(timedelta(seconds=5))
    assert k.rang == [daily(1, EIGHT, rung=True)]


@pytest.mark.usefixtures("bogota")
def test_one_that_repeats_and_missed_several_times_while_down_is_missed_once_at_the_last() -> None:
    week_ago = EIGHT - timedelta(days=7)
    unrung, rung = daily(1, week_ago), daily(2, week_ago - timedelta(days=1), rung=True)
    store = MemoryToDoStore(*RINGS, "roll", todos=[unrung, rung])
    k = Keeper(store)
    yesterday = EIGHT - timedelta(days=1)
    assert k.keeper.restore() == (daily(1, yesterday, rung=True), daily(2, yesterday, rung=True))
    assert k.rang == []
    assert k.delays() == [RECHECK]


def test_every_change_to_one_that_repeats_arms_the_alarm_again() -> None:
    store = MemoryToDoStore(*RINGS, "add", "advance", "unadvance", "stop", "reopen")
    k = Keeper(store)
    _ = k.keeper.restore()
    added = k.keeper.add("regar", ES, START + timedelta(seconds=4), repeat=DAILY)
    assert isinstance(added, ToDo)
    assert added.repeat == DAILY
    assert k.keeper.advance(added.id, START + timedelta(seconds=6)) is not None
    assert k.keeper.unadvance(added.id) == added
    stopped = k.keeper.stop(added.id)
    assert isinstance(stopped, ToDo)
    assert (stopped.open, stopped.stopped) == (False, True)
    assert k.keeper.reopen(added.id) == added
    assert k.delays() == [
        RECHECK,
        timedelta(seconds=4),
        timedelta(seconds=6),
        timedelta(seconds=4),
        RECHECK,
        timedelta(seconds=4),
    ]
