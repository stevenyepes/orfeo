"""Timers and reminders (D-085): the keeper over a scheduler, and the executor's intents."""

from datetime import timedelta

import pytest

from orfeo.application.execute import Answered, Executor, Failed, Handled
from orfeo.application.ports import Failure
from orfeo.application.timers import RECHECK, Timekeeper
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.history import Outcome
from orfeo.domain.intent import Command, Intent, Meta, MetaKind
from orfeo.domain.language import Language
from orfeo.domain.session import Session
from orfeo.domain.slots import ChoiceSlot, TextSlot
from orfeo.domain.timers import MISSED_LIMIT, Resumed, Timer, TimerBook
from tests.factories import TIMER_SLOTS, make_intent
from tests.fakes import (
    START,
    ManualClock,
    ManualScheduler,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    ScriptedClock,
    ScriptedNotifier,
    ScriptedRunner,
    ScriptedTimerStore,
    TableMatcher,
)

ES, EN = Language.ES, Language.EN
FIVE = timedelta(minutes=5)


def keeper(
    clock: ScriptedClock | ManualClock, rang: list[Timer]
) -> tuple[Timekeeper, ManualScheduler]:
    scheduler = ManualScheduler()
    return Timekeeper(clock, scheduler, rang.append), scheduler


# --- the keeper ------------------------------------------------------------------------


def test_a_timer_is_armed_for_its_length_and_rings_once_due() -> None:
    rang: list[Timer] = []
    timers, scheduler = keeper(ScriptedClock(START, START + FIVE), rang)
    timer = timers.start(FIVE, ES)
    assert timers.pending() == (timer,)
    scheduler.ring()
    assert rang == [timer]
    assert timers.pending() == ()


def test_an_alarm_that_rings_early_is_armed_again_for_the_rest() -> None:
    rang: list[Timer] = []
    short = timedelta(seconds=8)
    early = START + short - timedelta(seconds=2)
    timers, scheduler = keeper(ScriptedClock(START, early, START + short), rang)
    timer = timers.start(short, ES)
    scheduler.ring()
    assert rang == []
    assert [a.delay for a in scheduler.alarms] == [short, timedelta(seconds=2)]
    scheduler.ring()
    assert rang == [timer]


def test_a_long_timer_looks_at_the_wall_clock_every_few_seconds() -> None:
    rang: list[Timer] = []
    ten = timedelta(minutes=10)
    timers, scheduler = keeper(ScriptedClock(START, START + RECHECK), rang)
    _ = timers.start(ten, ES)
    scheduler.ring()
    assert rang == []
    assert [a.delay for a in scheduler.alarms] == [RECHECK, RECHECK]


def test_a_timer_that_fell_due_while_the_machine_slept_rings_on_the_next_look() -> None:
    rang: list[Timer] = []
    ten = timedelta(minutes=10)
    resumed = START + timedelta(hours=1)
    timers, scheduler = keeper(ScriptedClock(START, START + RECHECK, resumed), rang)
    timer = timers.start(ten, ES)
    scheduler.ring()
    scheduler.ring()
    assert rang == [timer]
    assert [a.delay for a in scheduler.alarms] == [RECHECK, RECHECK]


def test_a_cancelled_timer_disarms_its_alarm_and_never_rings() -> None:
    rang: list[Timer] = []
    timers, scheduler = keeper(ScriptedClock(START), rang)
    timer = timers.start(FIVE, EN, "call mom")
    assert timers.cancel(timer.id) == timer
    assert scheduler.alarms[0].cancelled
    assert timers.cancel(timer.id) is None
    assert timers.pending() == ()


def test_an_alarm_for_a_timer_already_gone_does_nothing() -> None:
    rang: list[Timer] = []
    timers, scheduler = keeper(ScriptedClock(START), rang)
    timer = timers.start(FIVE, ES)
    _ = timers.cancel(timer.id)
    scheduler.alarms[0].callback()
    assert rang == []


def test_closing_disarms_everything_and_says_what_is_lost() -> None:
    rang: list[Timer] = []
    timers, scheduler = keeper(ScriptedClock(START, START, START), rang)
    first = timers.start(FIVE, ES)
    second = timers.start(timedelta(hours=1), ES, "sacar la ropa")
    assert timers.close() == (first, second)
    assert all(a.cancelled for a in scheduler.alarms)
    assert timers.pending() == ()
    assert timers.start(FIVE, ES).id == 3


# --- saved across a restart (D-103) ------------------------------------------------------


def stored(
    clock: ScriptedClock | ManualClock, store: ScriptedTimerStore, rang: list[Timer]
) -> tuple[Timekeeper, ManualScheduler, list[Failure]]:
    scheduler, warned = ManualScheduler(), list[Failure]()
    return Timekeeper(clock, scheduler, rang.append, store, warned.append), scheduler, warned


def test_every_change_to_the_book_is_saved() -> None:
    rang: list[Timer] = []
    store = ScriptedTimerStore(None, None, None, None, None)
    clock = ScriptedClock(START, START, START + FIVE)
    timers, scheduler, warned = stored(clock, store, rang)
    first = timers.start(FIVE, ES)
    second = timers.start(timedelta(hours=1), EN, "call mom")
    assert timers.cancel(second.id) == second
    scheduler.ring(0)
    assert rang == [first]
    assert store.saved == [
        TimerBook((first,), last_id=1),
        TimerBook((first, second), last_id=2),
        TimerBook((first,), last_id=2),
        TimerBook((), last_id=2),
    ]
    assert (warned, timers.saves) == ([], True)


def test_a_restored_timer_is_armed_for_what_it_has_left() -> None:
    rang: list[Timer] = []
    soon = Timer(3, FIVE, START + timedelta(seconds=8), ES)
    later = Timer(5, timedelta(hours=1), START + timedelta(minutes=40), EN, "call mom")
    store = ScriptedTimerStore(TimerBook((soon, later), last_id=6), None)
    clock = ScriptedClock(START, START + timedelta(seconds=8))
    timers, scheduler, _ = stored(clock, store, rang)
    assert timers.restore() == Resumed(TimerBook((soon, later), last_id=6))
    assert timers.pending() == (soon, later)
    assert [a.delay for a in scheduler.alarms] == [timedelta(seconds=8), RECHECK]
    assert store.saved == []
    scheduler.ring(0)
    assert rang == [soon]
    assert store.saved == [TimerBook((later,), last_id=6)]


def test_timers_due_while_the_daemon_was_down_are_handed_back_as_missed() -> None:
    rang: list[Timer] = []
    missed = Timer(2, FIVE, START - timedelta(minutes=3), ES, "sacar la ropa")
    gone = Timer(1, FIVE, START - MISSED_LIMIT - timedelta(seconds=1), ES)
    later = Timer(4, FIVE, START + timedelta(minutes=2), ES)
    store = ScriptedTimerStore(TimerBook((gone, missed, later), last_id=4), None)
    timers, scheduler, _ = stored(ScriptedClock(START), store, rang)
    resumed = timers.restore()
    assert resumed == Resumed(TimerBook((later,), last_id=4), missed=(missed,), dropped=(gone,))
    assert store.saved == [TimerBook((later,), last_id=4)]
    assert timers.pending() == (later,)
    assert len(scheduler.alarms) == 1
    assert rang == []


def test_an_id_is_never_given_twice_after_a_restart() -> None:
    rang: list[Timer] = []
    store = ScriptedTimerStore(TimerBook((), last_id=9), None)
    timers, _, _ = stored(ScriptedClock(START, START), store, rang)
    _ = timers.restore()
    assert timers.start(FIVE, ES).id == 10


def test_a_book_that_cannot_be_loaded_leaves_no_timers_and_says_why() -> None:
    rang: list[Timer] = []
    bad = Failure("ignoring timers.json: <root>: Invalid JSON")
    store = ScriptedTimerStore(bad, None)
    timers, scheduler, _ = stored(ScriptedClock(START), store, rang)
    assert timers.restore() == bad
    assert (timers.pending(), scheduler.alarms, store.saved) == ((), [], [])
    assert timers.start(FIVE, ES).id == 1


def test_a_failed_save_is_told_and_the_timer_still_runs() -> None:
    rang: list[Timer] = []
    full = Failure("cannot save timers.json: No space left on device")
    store = ScriptedTimerStore(None, full, None)
    timers, scheduler, warned = stored(ScriptedClock(START, START), store, rang)
    timer = timers.start(FIVE, ES)
    assert (warned, timers.saves, timers.pending()) == ([full], False, (timer,))
    assert len(scheduler.alarms) == 1
    _ = timers.start(FIVE, ES)
    assert timers.saves


def test_closing_keeps_the_saved_book_and_saves_nothing_after() -> None:
    rang: list[Timer] = []
    store = ScriptedTimerStore(None, None)
    timers, _, _ = stored(ScriptedClock(START, START), store, rang)
    timer = timers.start(FIVE, ES)
    assert timers.close() == (timer,)
    assert not timers.saves
    _ = timers.start(FIVE, ES)
    assert store.saved == [TimerBook((timer,), last_id=1)]


# --- the intents in the executor --------------------------------------------------------


def meta(kind: MetaKind, **slots: ChoiceSlot | TextSlot) -> Intent:
    return make_intent(kind.value, action=Meta(kind), slots=slots, templates={})


TIMER_SET = make_intent(
    "timer_set", action=Meta(MetaKind.TIMER_SET), slots=TIMER_SLOTS, templates={}
)
REMIND = make_intent(
    "remind",
    action=Meta(MetaKind.REMIND),
    slots={**TIMER_SLOTS, "note": TextSlot(name="note")},
    templates={},
)
CANCEL = meta(
    MetaKind.TIMER_CANCEL,
    which=ChoiceSlot(name="which", values={"el temporizador": "last", "todos": "all"}),
)
STATUS = meta(MetaKind.TIMER_STATUS)
UNDO = meta(MetaKind.UNDO)
FLOAT = make_intent("window_float", undo=Command(("hyprctl", "dispatch", "unfloat", "{ws}")))

TABLE = {
    "pon un temporizador de 5 minutos": Match(TIMER_SET, {"amount": 5, "unit": "min"}, "es"),
    "timer for 25 hours": Match(TIMER_SET, {"amount": 25, "unit": "h"}, "en"),
    "recuérdame en 20 minutos sacar la ropa": Match(
        REMIND, {"amount": 20, "unit": "min", "note": "sacar la ropa"}, "es"
    ),
    "pon una alarma a las 7": Match(TIMER_SET, {"amount": 7, "unit": "h"}, "es"),
    "remind me in an hour that the meeting is at 3": Match(
        REMIND, {"amount": 1, "unit": "h", "note": "that the meeting is at 3"}, "en"
    ),
    "cancela el temporizador": Match(CANCEL, {"which": "last"}, "es"),
    "cancela todos": Match(CANCEL, {"which": "all"}, "es"),
    "cuánto falta?": Match(STATUS, {}, "es"),
    "deshaz": Match(UNDO, {}, "es"),
    "flota": Match(FLOAT, {"ws": 1}, "es"),
}


def executor(
    timers: Timekeeper | None,
    notifier: ScriptedNotifier,
    clock: ManualClock,
    history: MemoryHistory | None = None,
    runner: ScriptedRunner | None = None,
) -> Executor:
    return Executor(
        catalog=Catalog({m.intent.id: m.intent for m in TABLE.values()}.values()),
        matcher=TableMatcher(TABLE),
        runner=runner or ScriptedRunner(),
        notifier=notifier,
        history=history or MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=clock,
        confirms=True,
        timers=timers,
    )


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock()


@pytest.fixture
def rang() -> list[Timer]:
    return []


@pytest.fixture
def timers(clock: ManualClock, rang: list[Timer]) -> Timekeeper:
    return Timekeeper(clock, ManualScheduler(), rang.append)


@pytest.mark.parametrize(
    "text",
    ["pon un temporizador de 5 minutos", "cancela el temporizador", "¿cuánto falta?"],
)
def test_without_the_daemon_a_timer_intent_fails_and_says_so(text: str, clock: ManualClock) -> None:
    report = executor(None, ScriptedNotifier(), clock).run(text)
    assert isinstance(report.execution, Failed)
    assert "needs the daemon (orfeo daemon)" in str(report.execution.failure)


def test_setting_a_timer_says_how_long_and_makes_it_undoable(
    timers: Timekeeper, clock: ManualClock
) -> None:
    notifier = ScriptedNotifier(None)
    history = MemoryHistory()
    report = executor(timers, notifier, clock, history).run("pon un temporizador de 5 minutos")
    (timer,) = timers.pending()
    assert (timer.length, timer.due, timer.language, timer.note) == (FIVE, START + FIVE, ES, None)
    assert notifier.calls == [("Orfeo", "Temporizador de 5 min")]
    assert report.execution == Handled(
        TABLE["pon un temporizador de 5 minutos"], "timer 1 set for 300 s", None, timer=1
    )
    assert (report.session.undoable, report.session.timer) == (
        TABLE["pon un temporizador de 5 minutos"],
        1,
    )
    assert history.entries[0].outcome is Outcome.RAN
    assert history.entries[0].meta is MetaKind.TIMER_SET


def test_a_reminder_keeps_what_to_remind(timers: Timekeeper, clock: ManualClock) -> None:
    notifier = ScriptedNotifier(None)
    _ = executor(timers, notifier, clock).run("recuérdame en 20 minutos sacar la ropa")
    (timer,) = timers.pending()
    assert (timer.length, timer.note) == (timedelta(minutes=20), "sacar la ropa")
    assert notifier.calls == [("Orfeo", "Te lo recuerdo en 20 min: sacar la ropa")]


def test_a_timer_past_a_day_fails_and_sets_nothing(timers: Timekeeper, clock: ManualClock) -> None:
    report = executor(timers, ScriptedNotifier(), clock).run("timer for 25 hours")
    assert isinstance(report.execution, Failed)
    assert str(report.execution.failure) == "25 h is longer than the limit of 24 h"
    assert timers.pending() == ()
    assert report.session == Session()


def test_a_time_of_day_is_refused_and_sets_nothing(timers: Timekeeper, clock: ManualClock) -> None:
    report = executor(timers, ScriptedNotifier(), clock).run("pon una alarma a las 7")
    assert isinstance(report.execution, Failed)
    assert "not a time of day" in str(report.execution.failure)
    assert timers.pending() == ()


def test_a_time_of_day_in_a_reminder_s_words_is_fine(
    timers: Timekeeper, clock: ManualClock
) -> None:
    text = "remind me in an hour that the meeting is at 3"
    report = executor(timers, ScriptedNotifier(None), clock).run(text)
    assert isinstance(report.execution, Handled)
    (timer,) = timers.pending()
    assert timer.note == "that the meeting is at 3"


def test_the_status_is_an_answer(timers: Timekeeper, clock: ManualClock) -> None:
    notifier = ScriptedNotifier(None, None)
    run = executor(timers, notifier, clock).run
    _ = run("pon un temporizador de 5 minutos")
    clock.advance(28)
    report = run("¿cuánto falta?")
    assert report.execution == Answered(
        TABLE["cuánto falta?"], "cuánto falta?", "Faltan 4 min 32 s."
    )
    assert notifier.calls[1] == ("cuánto falta?", "Faltan 4 min 32 s.")


def test_the_status_without_timers_says_there_are_none(
    timers: Timekeeper, clock: ManualClock
) -> None:
    report = executor(timers, ScriptedNotifier(None), clock).run("¿cuánto falta?")
    assert isinstance(report.execution, Answered)
    assert report.execution.answer == "No hay ningún temporizador."


def test_cancel_takes_the_newest_timer(timers: Timekeeper, clock: ManualClock) -> None:
    notifier = ScriptedNotifier(None, None, None)
    run = executor(timers, notifier, clock).run
    _ = run("pon un temporizador de 5 minutos")
    _ = run("recuérdame en 20 minutos sacar la ropa")
    report = run("cancela el temporizador")
    assert report.execution == Handled(TABLE["cancela el temporizador"], "cancelled timer 2")
    assert notifier.calls[2] == ("Orfeo", "Cancelado: recordatorio «sacar la ropa»")
    assert [t.id for t in timers.pending()] == [1]


def test_cancel_all_takes_every_timer(timers: Timekeeper, clock: ManualClock) -> None:
    notifier = ScriptedNotifier(None, None, None)
    run = executor(timers, notifier, clock).run
    _ = run("pon un temporizador de 5 minutos")
    _ = run("pon un temporizador de 5 minutos")
    report = run("cancela todos")
    assert report.execution == Handled(TABLE["cancela todos"], "cancelled timer 1, 2")
    assert notifier.calls[2] == ("Orfeo", "Cancelados 2 temporizadores")
    assert timers.pending() == ()


def test_cancel_without_timers_fails(timers: Timekeeper, clock: ManualClock) -> None:
    report = executor(timers, ScriptedNotifier(), clock).run("cancela el temporizador")
    assert isinstance(report.execution, Failed)
    assert str(report.execution.failure) == "no timer is pending"
    assert report.execution.shown == "No hay ningún temporizador pendiente."


def test_undo_cancels_the_timer_just_set(timers: Timekeeper, clock: ManualClock) -> None:
    notifier = ScriptedNotifier(None, None)
    run = executor(timers, notifier, clock).run
    session = run("pon un temporizador de 5 minutos").session
    report = run("deshaz", session)
    assert report.execution == Handled(
        TABLE["deshaz"], "undo of timer_set: cancelled timer 1", told="Temporizador cancelado"
    )
    assert notifier.calls[1] == ("Orfeo", "Deshecho: timer_set")
    assert timers.pending() == ()
    assert report.session == Session()


def test_undo_of_a_timer_that_already_rang_fails_and_is_spent(
    timers: Timekeeper, clock: ManualClock
) -> None:
    run = executor(timers, ScriptedNotifier(None), clock).run
    session = run("pon un temporizador de 5 minutos").session
    _ = timers.cancel(1)
    report = run("deshaz", session)
    assert isinstance(report.execution, Failed)
    assert str(report.execution.failure) == "timer 1 is no longer pending"
    assert report.session == Session()


def test_an_action_after_the_timer_is_what_undo_undoes(
    timers: Timekeeper, clock: ManualClock
) -> None:
    runner = ScriptedRunner(None, None)
    run = executor(timers, ScriptedNotifier(None, None), clock, runner=runner).run
    session = run("pon un temporizador de 5 minutos").session
    session = run("flota", session).session
    report = run("deshaz", session)
    assert runner.calls[1] == ("hyprctl", "dispatch", "unfloat", "1")
    assert [t.id for t in timers.pending()] == [1]
    assert report.session == Session()
