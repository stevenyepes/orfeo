from datetime import UTC, datetime, timedelta, timezone

import pytest

from orfeo.domain.language import Language
from orfeo.domain.slots import ChoiceSlot, IntSlot, SlotSpec, TextSlot
from orfeo.domain.timers import (
    MAX_TIMERS,
    MISSED_LIMIT,
    Resumed,
    Timer,
    TimerBook,
    TimerError,
    Which,
    cancelled_text,
    clock_text,
    fired_text,
    missed_text,
    resume,
    says_clock_time,
    set_text,
    status_text,
    timer_length,
    timer_slot_problems,
    to_cancel,
    which_slot_problems,
)
from tests.factories import TIMER_SLOTS

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
ES, EN = Language.ES, Language.EN


def timer(
    timer_id: int = 1, minutes: float = 5, note: str | None = None, set_at: datetime = NOW
) -> Timer:
    length = timedelta(minutes=minutes)
    return Timer(timer_id, length, set_at + length, ES, note)


@pytest.mark.parametrize(
    ("slots", "seconds"),
    [
        ({"amount": 5, "unit": "min"}, 300),
        ({"amount": 90, "unit": "s"}, 90),
        ({"amount": 2, "unit": "h"}, 7200),
        ({"amount": 24, "unit": "h"}, 86400),
        ({"length": "1800"}, 1800),
        ({"amount": 1, "unit": "h", "amount2": 30, "unit2": "min"}, 5400),
        ({"amount": 2, "unit": "min", "amount2": 15, "unit2": "s"}, 135),
        ({"amount": 2, "unit": "min", "half": "half"}, 150),
        ({"amount": 1, "unit": "h", "half": "half"}, 5400),
    ],
)
def test_the_length_is_an_amount_of_a_unit_or_a_whole_length(
    slots: dict[str, int | str], seconds: int
) -> None:
    assert timer_length(slots) == timedelta(seconds=seconds)


@pytest.mark.parametrize(
    ("slots", "message"),
    [
        ({}, "no length was said"),
        ({"amount": 5}, "no length was said"),
        ({"amount": 5, "unit": "days"}, "no length was said"),
        ({"amount": 25, "unit": "h"}, "25 h is longer than the limit of 24 h"),
        ({"amount": 1441, "unit": "min"}, "longer than the limit"),
        ({"amount": 0, "unit": "s"}, "at least 1 s"),
        ({"amount": 23, "unit": "h", "amount2": 59, "unit2": "h"}, "longer than the limit"),
        ({"amount": 2, "unit": "min", "length": "900"}, "two lengths were said: 'length'"),
        ({"length": "900", "half": "half"}, "two lengths were said: 'length' and 'half'"),
        (
            {"amount": 2, "unit": "min", "half": "half", "amount2": 5, "unit2": "s"},
            "two lengths were said: 'half' and 'amount2'",
        ),
        ({"amount": 2, "unit": "min", "amount2": 5}, "'amount2' and 'unit2' go together"),
        ({"amount": 2, "unit": "min", "half": "quarter"}, "slot 'half' is not 'half'"),
        ({"half": "half"}, "no length was said"),
    ],
)
def test_a_timer_needs_a_length_of_at_most_a_day(slots: dict[str, int | str], message: str) -> None:
    with pytest.raises(TimerError, match=message):
        _ = timer_length(slots)


def test_a_timer_cannot_be_built_too_long_or_without_an_id() -> None:
    with pytest.raises(TimerError, match="longer than the limit"):
        _ = Timer(1, timedelta(hours=25), NOW, ES)
    with pytest.raises(TimerError, match="positive"):
        _ = Timer(0, timedelta(minutes=1), NOW, ES)


def test_a_book_numbers_timers_and_never_reuses_an_id() -> None:
    book, first = TimerBook().add(timedelta(minutes=5), NOW, ES)
    book, second = book.add(timedelta(minutes=1), NOW, EN, "llamar")
    assert (first.id, first.due, first.reminder) == (1, NOW + timedelta(minutes=5), False)
    assert (second.id, second.language, second.reminder) == (2, EN, True)
    book = book.without(2)
    book, third = book.add(timedelta(seconds=10), NOW, ES)
    assert third.id == 3
    assert book.timers == (first, third)
    assert book.get(2) is None


def test_a_book_holds_a_bounded_number_of_timers() -> None:
    book = TimerBook()
    for _ in range(MAX_TIMERS):
        book, _timer = book.add(timedelta(minutes=1), NOW, ES)
    with pytest.raises(TimerError, match="already pending"):
        _ = book.add(timedelta(minutes=1), NOW, ES)


def test_a_timer_counts_down_to_zero() -> None:
    five = timer()
    assert five.left(NOW + timedelta(minutes=1)) == timedelta(minutes=4)
    assert five.left(NOW + timedelta(hours=1)) == timedelta(0)
    assert not five.is_due(NOW + timedelta(minutes=4, seconds=59))
    assert five.is_due(NOW + timedelta(minutes=5))


def test_cancel_takes_the_newest_or_every_timer() -> None:
    timers = (timer(2), timer(5, minutes=1), timer(3))
    assert to_cancel(timers, Which.LAST) == (timers[1],)
    assert to_cancel(timers, Which.ALL) == timers
    assert to_cancel((), Which.LAST) == ()


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "0 s"),
        (0.2, "1 s"),
        (45, "45 s"),
        (60, "1 min"),
        (272, "4 min 32 s"),
        (3600, "1 h"),
        (3900 + 32, "1 h 5 min"),
        (86400, "24 h"),
    ],
)
def test_a_length_reads_in_hours_minutes_and_seconds(seconds: float, text: str) -> None:
    assert clock_text(timedelta(seconds=seconds)) == text


def test_the_status_of_no_timer_one_or_several() -> None:
    later = NOW + timedelta(seconds=28)
    assert status_text((), NOW, ES) == "No hay ningún temporizador."
    assert status_text((), NOW, EN) == "No timers are running."
    assert status_text((timer(),), later, ES) == "Faltan 4 min 32 s."
    assert status_text((timer(),), later, EN) == "4 min 32 s left."
    reminder = timer(note="sacar la ropa")
    assert status_text((reminder,), later, ES) == "Faltan 4 min 32 s para «sacar la ropa»."
    assert status_text((reminder,), later, EN) == "4 min 32 s left until “sacar la ropa”."
    several = (timer(1, minutes=10), timer(2, minutes=1, note="llamar a mamá"))
    assert status_text(several, NOW, ES) == "2 temporizadores: 1 min (llamar a mamá); 10 min."


def test_a_long_list_is_cut_and_long_notes_shortened() -> None:
    note = "una nota que es bastante más larga de lo que cabe en una lista"
    timers = [timer(i, minutes=i, note=note if i == 1 else None) for i in range(1, 7)]
    text = status_text(timers, NOW, EN)
    assert text.startswith("6 timers: 1 min (una nota que es bastante más larga de l…); 2 min;")
    assert text.endswith("4 min; and 2 more.")


def test_what_setting_cancelling_and_ringing_say() -> None:
    reminder = timer(note="sacar la ropa", minutes=20)
    assert set_text(timer(), ES) == "Temporizador de 5 min"
    assert set_text(timer(), EN) == "Timer: 5 min"
    assert set_text(reminder, ES) == "Te lo recuerdo en 20 min: sacar la ropa"
    assert set_text(reminder, EN) == "I'll remind you in 20 min: sacar la ropa"
    assert fired_text(timer()) == ("Temporizador", "¡Tiempo! Pasaron 5 min.")
    english = Timer(1, timedelta(minutes=5), NOW, EN)
    assert fired_text(english) == ("Timer", "Time's up! 5 min went by.")
    assert fired_text(reminder) == ("Recordatorio", "sacar la ropa")
    assert cancelled_text((timer(),), ES) == "Cancelado: temporizador de 5 min"
    assert cancelled_text((timer(),), EN) == "Cancelled: 5 min timer"
    assert cancelled_text((reminder,), ES) == "Cancelado: recordatorio «sacar la ropa»"
    assert cancelled_text((reminder,), EN) == "Cancelled: reminder “sacar la ropa”"
    assert cancelled_text((timer(1), timer(2)), ES) == "Cancelados 2 temporizadores"
    assert cancelled_text((timer(1), timer(2)), EN) == "Cancelled 2 timers"


def test_timer_slots_are_checked_by_name() -> None:
    assert timer_slot_problems(TIMER_SLOTS, note=False) == []
    assert timer_slot_problems({**TIMER_SLOTS, "note": TextSlot(name="note")}, note=True) == []
    bad: dict[str, SlotSpec] = {
        "amount": ChoiceSlot(name="amount", values={"cinco": "5"}),
        "unit": ChoiceSlot(name="unit", values={"días": "d"}),
        "length": ChoiceSlot(name="length", values={"un rato": "rato"}),
    }
    assert timer_slot_problems(bad, note=True) == [
        "slot 'amount' must be an int",
        "slot 'unit' must be a choice of s, min, h",
        "slot 'length' must be a choice of seconds",
        "needs text slot 'note'",
    ]
    assert timer_slot_problems({}, note=False) == ["needs slots 'amount' and 'unit', or 'length'"]
    alone = {"amount": IntSlot(name="amount", minimum=1, maximum=5)}
    assert timer_slot_problems(alone, note=False) == ["slots 'amount' and 'unit' go together"]


@pytest.mark.parametrize(
    "text",
    [
        "pon una alarma a las 7",
        "avísame a la una",
        "despiértame mañana a las siete de la mañana",
        "pon una alarma para las 8 y media",
        "avísame al mediodía",
        "set an alarm for 7 am",
        "wake me up at 6:30",
        "set an alarm for seven a.m.",
        "remind me at noon to eat",
        "set a timer until 5 o'clock",
        "set an alarm at seven",
        "alarm for 7PM",
    ],
)
def test_a_time_of_day_is_not_a_length(text: str) -> None:
    assert says_clock_time(text)


@pytest.mark.parametrize(
    ("text", "note"),
    [
        ("pon un temporizador de 7 minutos", None),
        ("pon una alarma en 7 horas", None),
        ("set a timer for 1 hour and 30 minutes", None),
        ("set an alarm in 2 hours", None),
        ("remind me in 10 minutes that the meeting is at 3", "that the meeting is at 3"),
        ("recuérdame en una hora llamar a las niñas", "llamar a las niñas"),
        ("remind me in an hour to email Sam", "to email Sam"),
    ],
)
def test_a_length_is_not_a_time_of_day(text: str, note: str | None) -> None:
    assert not says_clock_time(text, note)


def test_compound_length_slots_are_checked_by_name() -> None:
    minutes = ChoiceSlot(name="unit2", values={"minutos": "min"})
    half = ChoiceSlot(name="half", values={"y medio": "half"})
    amount2 = IntSlot(name="amount2", minimum=1, maximum=59)
    good = {**TIMER_SLOTS, "amount2": amount2, "unit2": minutes, "half": half}
    assert timer_slot_problems(good, note=False) == []
    bad: dict[str, SlotSpec] = {
        "length": TIMER_SLOTS["length"],
        "amount2": minutes,
        "unit2": ChoiceSlot(name="unit2", values={"días": "d"}),
        "half": ChoiceSlot(name="half", values={"y cuarto": "quarter"}),
    }
    assert timer_slot_problems(bad, note=False) == [
        "slot 'amount2' must be an int",
        "slot 'unit2' must be a choice of s, min, h",
        "slot 'half' must be a choice of half",
        "slots 'amount2' and 'half' need 'amount'",
    ]
    alone = {**TIMER_SLOTS, "amount2": amount2}
    assert timer_slot_problems(alone, note=False) == ["slots 'amount2' and 'unit2' go together"]


def test_cancel_needs_a_which_slot() -> None:
    which = ChoiceSlot(name="which", values={"el temporizador": "last", "todos": "all"})
    assert which_slot_problems({"which": which}) == []
    assert which_slot_problems({}) == ["needs choice slot 'which' of values last, all"]
    wrong = ChoiceSlot(name="which", values={"el primero": "first"})
    assert which_slot_problems({"which": wrong}) == [
        "needs choice slot 'which' of values last, all"
    ]


# --- across a restart (D-103) -------------------------------------------------------------


def test_a_book_keeps_its_ids_unique_and_below_its_last_id() -> None:
    with pytest.raises(TimerError) as raised:
        _ = TimerBook((timer(3), timer(3)), last_id=2)
    assert str(raised.value) == ("two timers share an id; the last id 2 is below a timer's id 3")
    many = tuple(timer(i) for i in range(1, MAX_TIMERS + 2))
    with pytest.raises(TimerError, match="more than 20"):
        _ = TimerBook(many, last_id=MAX_TIMERS + 1)


def test_resuming_sorts_a_saved_book_into_pending_missed_and_dropped() -> None:
    later = timer(4, minutes=30)
    missed = timer(2, minutes=5, note="sacar la ropa")
    gone = timer(1, minutes=5, set_at=NOW - MISSED_LIMIT - timedelta(minutes=6))
    book = TimerBook((gone, missed, later), last_id=7)
    resumed = resume(book, NOW + timedelta(minutes=10))
    assert resumed == Resumed(TimerBook((later,), last_id=7), missed=(missed,), dropped=(gone,))
    assert resumed.book.add(timedelta(minutes=1), NOW, ES)[1].id == 8


def test_a_timer_due_just_a_day_ago_still_rings_as_missed() -> None:
    due = timer(1)
    resumed = resume(TimerBook((due,), last_id=1), due.due + MISSED_LIMIT)
    assert (resumed.missed, resumed.dropped) == ((due,), ())


MADRID = timezone(timedelta(hours=1))


def test_a_missed_timer_says_when_it_was_due_in_its_language() -> None:
    due = datetime(2026, 11, 20, 14, 5, tzinfo=MADRID)
    now = due + timedelta(hours=2)
    five = timedelta(minutes=5)
    es = Timer(1, five, due, ES)
    en = Timer(2, five, due, EN, "call mom")
    assert missed_text(es, now) == (
        "Temporizador perdido",
        "Temporizador de 5 min: era a las 14:05, con Orfeo apagado.",
    )
    assert missed_text(Timer(3, five, due, EN), now) == (
        "Missed timer",
        "5 min timer: due at 14:05, while Orfeo was off.",
    )
    assert missed_text(Timer(4, five, due, ES, "sacar la ropa"), now) == (
        "Recordatorio perdido",
        "sacar la ropa (era a las 14:05)",
    )
    assert missed_text(en, now) == ("Missed reminder", "call mom (due at 14:05)")


def test_a_timer_missed_yesterday_says_so_in_the_zone_it_was_due_in() -> None:
    due = datetime(2026, 11, 19, 1, 30, tzinfo=MADRID)
    now = datetime(2026, 11, 19, 23, 10, tzinfo=UTC)
    five = timedelta(minutes=5)
    assert missed_text(Timer(1, five, due, ES, "x"), now)[1] == "x (era ayer a la 01:30)"
    assert missed_text(Timer(1, five, due, EN, "x"), now)[1] == "x (due yesterday at 01:30)"
    same_day = datetime(2026, 11, 19, 22, 50, tzinfo=UTC)
    assert missed_text(Timer(1, five, due, EN, "x"), same_day)[1] == "x (due at 01:30)"
