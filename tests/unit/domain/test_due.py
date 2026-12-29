"""When a to-do is due, as said (D-200, D-205): the `when` slot, every rule, and the
text said back."""

from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from orfeo.domain.due import (
    DueError,
    due_from,
    due_slot_problems,
    due_text,
    repeat_from,
    says_due,
    tomorrow,
)
from orfeo.domain.language import Language
from orfeo.domain.slots import DateSlot, SlotSpec, TextSlot

BOGOTA = timezone(timedelta(hours=-5))
NOW = datetime(2026, 12, 3, 14, 20, tzinfo=BOGOTA)
"""A Thursday afternoon."""
ES, EN = Language.ES, Language.EN


def at(day: int, hour: int, minute: int = 0, month: int = 12, year: int = 2026) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=BOGOTA)


def due(when: str, now: datetime = NOW) -> datetime | None:
    return due_from({"when": when}, now)


def test_nothing_said_is_no_due_time() -> None:
    assert due_from({"title": "comprar pan"}, NOW) is None
    assert not says_due({"title": "x"})
    assert says_due({"when": "mañana"})


@pytest.mark.parametrize(
    ("when", "expected"),
    [
        ("mañana", at(4, 9)),
        ("pasado mañana", at(5, 9)),
        ("el viernes", at(4, 9)),
        ("el lunes", at(7, 9)),
        # A weekday is the next one strictly after today: Thursday's is next week's.
        ("el jueves", at(10, 9)),
        ("el próximo jueves", at(10, 9)),
        ("mañana a las 9", at(4, 9)),
        ("mañana a las 21", at(4, 21)),
        ("mañana a las 0", at(4, 0)),
        # A bare hour on another day: 7-11 the morning's, 12 noon, 1-6 the afternoon's.
        ("mañana a las 7", at(4, 7)),
        ("mañana a las 11", at(4, 11)),
        ("mañana a las 12", at(4, 12)),
        ("el viernes a las 3", at(4, 15)),
        ("el viernes a las 6", at(4, 18)),
        ("mañana a las 3 de la mañana", at(4, 3)),
        ("mañana a las 8 de la noche", at(4, 20)),
        ("tomorrow at 12 am", at(4, 0)),
        ("tomorrow at 12 pm", at(4, 12)),
        ("mañana a las 15 pm", at(4, 15)),
        ("mañana a las 9 y 45", at(4, 9, 45)),
        ("mañana a las 9 y media", at(4, 9, 30)),
        ("mañana a las 9 y cuarto", at(4, 9, 15)),
        # Today, a bare 1-11 is the sooner of its two: 3 is 15:00, 2 is 14:00 already past.
        ("hoy a las 3", at(3, 15)),
        ("a las 3", at(3, 15)),
        ("a las 2 y media", at(3, 14, 30)),
        ("a las 18", at(3, 18)),
        # Without a day, an hour gone by today is tomorrow's.
        ("a las 14", at(4, 14)),
        ("a las 2", at(4, 2)),
        ("at 1 pm", at(4, 13)),
        ("a las 12", at(4, 12)),
        ("hoy a las 8 de la noche", at(3, 20)),
        ("en 20 minutos", NOW + timedelta(minutes=20)),
        ("en 2 horas", NOW + timedelta(hours=2)),
        ("en 3 días", NOW + timedelta(days=3)),
        ("en 2 semanas", NOW + timedelta(weeks=2)),
        # A part of the day said alone is a fixed hour (D-205).
        ("esta tarde", at(3, 15)),
        ("esta noche", at(3, 20)),
        ("tonight", at(3, 20)),
        ("mañana por la mañana", at(4, 9)),
        ("tomorrow evening", at(4, 19)),
        ("el 15 de diciembre a las 3", at(15, 15)),
        ("fin de mes", at(31, 9)),
    ],
)
def test_a_due_time_as_said(when: str, expected: datetime) -> None:
    assert due(when) == expected


def test_today_at_an_hour_gone_by_is_refused() -> None:
    with pytest.raises(DueError, match="already passed"):
        _ = due("hoy a las 14")
    with pytest.raises(DueError, match="already passed"):
        _ = due("hoy a las 1")
    with pytest.raises(DueError, match="already passed"):
        _ = due("esta mañana")


def test_a_due_time_more_than_a_year_away_is_refused() -> None:
    with pytest.raises(DueError, match="more than 366 days"):
        _ = due("en 53 semanas")
    assert due("en 52 semanas") == NOW + timedelta(weeks=52)
    # The next 29th of February is in 2028.
    with pytest.raises(DueError, match="more than 366 days"):
        _ = due("el 29 de febrero")


@pytest.mark.parametrize(
    ("when", "problem"),
    [
        ("hoy", "no hour was said"),
        ("el 3", "no hour was said"),
        ("pagar la luz", "names no time"),
        ("en 2 horas a las 3", "names no time"),
        ("esta semana", "names no time"),
    ],
)
def test_a_due_time_that_cannot_be_is_refused(when: str, problem: str) -> None:
    with pytest.raises(DueError, match=problem):
        _ = due(when)


@pytest.mark.parametrize(
    ("when", "expected"),
    [
        ("el viernes", at(4, 15, 30)),
        ("el 15", at(15, 15, 30)),
        ("mañana", at(4, 15, 30)),
        ("on friday", at(4, 15, 30)),
        ("the 15th", at(15, 15, 30)),
        ("tomorrow", at(4, 15, 30)),
        # "Hoy" alone names no hour, but a kept one still to come today is enough.
        ("hoy", at(3, 15, 30)),
        ("today", at(3, 15, 30)),
        # An hour said always wins over the kept one.
        ("el 15 a las 5", at(15, 17)),
        ("on the 15th at 8 am", at(15, 8)),
        ("esta noche", at(3, 20)),
        ("en 2 horas", NOW + timedelta(hours=2)),
    ],
)
def test_a_day_said_alone_keeps_the_hour_kept(when: str, expected: datetime) -> None:
    assert due_from({"when": when}, NOW, time(15, 30)) == expected


@pytest.mark.parametrize("when", ["hoy", "today"])
def test_today_at_a_kept_hour_gone_by_is_refused(when: str) -> None:
    with pytest.raises(DueError, match="already passed"):
        _ = due_from({"when": when}, NOW, time(8, 0))


def test_tomorrow_is_nine_in_the_morning_in_the_zone_now_is_in() -> None:
    assert tomorrow(NOW) == at(4, 9)
    lima = datetime(2026, 12, 3, 23, 30, tzinfo=ZoneInfo("America/Lima"))
    assert tomorrow(lima) == datetime(2026, 12, 4, 9, 0, tzinfo=ZoneInfo("America/Lima"))


def test_tomorrow_keeps_the_hour_it_is_given() -> None:
    assert tomorrow(NOW, time(15, 0)) == at(4, 15)


def test_the_due_slot_as_the_executor_reads_it_has_no_problem() -> None:
    assert due_slot_problems({"when": DateSlot(name="when")}) == []
    assert due_slot_problems({}) == []


@pytest.mark.parametrize(
    "slot",
    [TextSlot(name="when"), DateSlot(name="when", span=True)],
)
def test_a_due_slot_must_be_a_date_of_a_moment(slot: SlotSpec) -> None:
    slots: Mapping[str, SlotSpec] = {"when": slot}
    assert due_slot_problems(slots) == ["slot 'when' must be a date of a moment, not a span"]


@pytest.mark.parametrize(
    ("when", "es", "en"),
    [
        (at(3, 18), "hoy a las 18:00", "today at 18:00"),
        (at(4, 9), "mañana a las 9:00", "tomorrow at 9:00"),
        (at(4, 13, 5), "mañana a las 13:05", "tomorrow at 13:05"),
        (at(4, 1, 30), "mañana a la 1:30", "tomorrow at 1:30"),
        (at(2, 9), "ayer a las 9:00", "yesterday at 9:00"),
        (at(5, 15), "el sábado 5 a las 15:00", "on Saturday the 5th at 15:00"),
        (at(9, 9), "el miércoles 9 a las 9:00", "on Wednesday the 9th at 9:00"),
        (at(11, 9), "el 11 de diciembre a las 9:00", "on December 11th at 9:00"),
        (at(22, 9), "el 22 de diciembre a las 9:00", "on December 22nd at 9:00"),
        (
            at(1, 9, month=1, year=2027),
            "el 1 de enero de 2027 a las 9:00",
            "on January 1st 2027 at 9:00",
        ),
        (
            at(23, 9, month=1, year=2027),
            "el 23 de enero de 2027 a las 9:00",
            "on January 23rd 2027 at 9:00",
        ),
        (
            at(13, 9, month=1, year=2027),
            "el 13 de enero de 2027 a las 9:00",
            "on January 13th 2027 at 9:00",
        ),
    ],
)
def test_a_due_time_said_back(when: datetime, es: str, en: str) -> None:
    assert due_text(when, NOW, ES) == es
    assert due_text(when, NOW, EN) == en


def test_a_due_time_is_said_in_the_zone_now_is_in() -> None:
    assert due_text(at(4, 9).astimezone(UTC), NOW, ES) == "mañana a las 9:00"


def test_only_a_new_to_do_s_due_slot_may_say_how_often() -> None:
    slots: Mapping[str, SlotSpec] = {"when": DateSlot(name="when", repeat=True)}
    assert due_slot_problems(slots, repeat=True) == []
    assert due_slot_problems(slots) == ["slot 'when': only a new to-do repeats"]


def test_how_often_said_is_read_with_its_first_time() -> None:
    now = datetime(2026, 12, 7, 10, 30, tzinfo=ZoneInfo("America/Bogota"))
    found = repeat_from({"when": "cada martes a las 8"}, now)
    assert found is not None
    rule, first = found
    assert first == datetime(2026, 12, 8, 8, 0, tzinfo=ZoneInfo("America/Bogota"))
    assert rule.weekdays == frozenset({1})
    assert repeat_from({"when": "mañana a las 8"}, now) is None
    assert repeat_from({}, now) is None
