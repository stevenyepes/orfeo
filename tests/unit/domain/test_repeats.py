"""Recurring to-dos (D-208): how often, read from the words in es and en, resolved to a
rule and its first time against a `now` in the user's zone, and each next time."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from orfeo.domain.dates import (
    WORKDAYS,
    Clock,
    Every,
    Half,
    OfMonth,
    Period,
    SaidRepeat,
    read_repeat,
)
from orfeo.domain.language import Language
from orfeo.domain.repeats import (
    Recurrence,
    RepeatError,
    recurrence,
    repeat_text,
    stored_recurrence,
)

BOGOTA = ZoneInfo("America/Bogota")
NOW = datetime(2026, 12, 7, 10, 30, tzinfo=BOGOTA)
"""A Monday morning."""


def at(month: int, day: int, hour: int, minute: int = 0, year: int = 2026) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=BOGOTA)


@pytest.mark.parametrize(
    ("said", "repeat"),
    [
        ("cada martes a las 8", SaidRepeat(Every.WEEKS, weekdays=frozenset({1}), clock=Clock(8))),
        ("todos los martes", SaidRepeat(Every.WEEKS, weekdays=frozenset({1}))),
        ("los sábados y domingos", SaidRepeat(Every.WEEKS, weekdays=frozenset({5, 6}))),
        ("cada lunes y jueves", SaidRepeat(Every.WEEKS, weekdays=frozenset({0, 3}))),
        ("todos los días", SaidRepeat(Every.DAYS)),
        ("a diario", SaidRepeat(Every.DAYS)),
        ("cada 3 días", SaidRepeat(Every.DAYS, 3)),
        ("cada dos semanas", SaidRepeat(Every.WEEKS, 2)),
        ("cada dos semanas los lunes", SaidRepeat(Every.WEEKS, 2, frozenset({0}))),
        ("los días laborables", SaidRepeat(Every.WEEKS, weekdays=WORKDAYS)),
        ("entre semana a las 7", SaidRepeat(Every.WEEKS, weekdays=WORKDAYS, clock=Clock(7))),
        ("de lunes a viernes", SaidRepeat(Every.WEEKS, weekdays=WORKDAYS)),
        ("los fines de semana", SaidRepeat(Every.WEEKS, weekdays=frozenset({5, 6}))),
        ("cada mes el 5", SaidRepeat(Every.MONTHS, day=OfMonth(5))),
        ("el 5 de cada mes", SaidRepeat(Every.MONTHS, day=OfMonth(5))),
        ("cada día 5", SaidRepeat(Every.MONTHS, day=OfMonth(5))),
        ("cada 3 meses", SaidRepeat(Every.MONTHS, 3)),
        ("cada año el 25 de diciembre", SaidRepeat(Every.YEARS, day=OfMonth(25, 12))),
        ("cada 25 de diciembre", SaidRepeat(Every.YEARS, day=OfMonth(25, 12))),
        ("todas las mañanas", SaidRepeat(Every.DAYS, period=Period.MORNING)),
        ("cada noche a las 10", SaidRepeat(Every.DAYS, clock=Clock(10, half=Half.PM))),
        ("todos los días por la tarde", SaidRepeat(Every.DAYS, period=Period.AFTERNOON)),
        ("every day", SaidRepeat(Every.DAYS)),
        ("daily at 9", SaidRepeat(Every.DAYS, clock=Clock(9))),
        ("every other day", SaidRepeat(Every.DAYS, 2)),
        ("every monday at 9", SaidRepeat(Every.WEEKS, weekdays=frozenset({0}), clock=Clock(9))),
        ("mondays and thursdays", SaidRepeat(Every.WEEKS, weekdays=frozenset({0, 3}))),
        ("on weekdays", SaidRepeat(Every.WEEKS, weekdays=WORKDAYS)),
        (
            "every weekday at 8am",
            SaidRepeat(Every.WEEKS, weekdays=WORKDAYS, clock=Clock(8, half=Half.AM)),
        ),
        ("every two weeks on monday", SaidRepeat(Every.WEEKS, 2, frozenset({0}))),
        ("every month on the 5th", SaidRepeat(Every.MONTHS, day=OfMonth(5))),
        ("on the 5th of every month", SaidRepeat(Every.MONTHS, day=OfMonth(5))),
        ("every year on december 25th", SaidRepeat(Every.YEARS, day=OfMonth(25, 12))),
        ("every morning at 7", SaidRepeat(Every.DAYS, clock=Clock(7, half=Half.AM))),
        ("weekly", SaidRepeat(Every.WEEKS)),
    ],
)
def test_how_often_is_read_from_the_words(said: str, repeat: SaidRepeat) -> None:
    assert read_repeat(said) == repeat


@pytest.mark.parametrize(
    "said",
    [
        "el lunes",
        "mañana a las 8",
        "cada",
        "cada dos años",
        "cada 400 días",
        "cada mes el 25 de diciembre",
        "cada semana el 5",
        "cada día el lunes",
        "todos los días esta tarde",
        "cada martes a las 8 a las 9",
        "cada lunes el martes",
        "every month on december 5th",
        "cada año el 5 de mayo de 2027",
        "comprar pan cada martes",
    ],
)
def test_words_that_say_no_repeat_are_none(said: str) -> None:
    assert read_repeat(said) is None


def first(said: str, now: datetime = NOW) -> tuple[Recurrence, datetime]:
    read = read_repeat(said)
    assert read is not None, said
    return recurrence(read, now)


@pytest.mark.parametrize(
    ("said", "due"),
    [
        ("cada martes a las 8", at(12, 8, 8)),
        ("cada lunes a las 11", at(12, 7, 11)),
        ("cada lunes a las 9", at(12, 14, 9)),
        ("todos los días", at(12, 8, 9)),
        ("todos los días a las 3", at(12, 7, 15)),
        ("todas las noches", at(12, 7, 20)),
        ("cada mes el 5", at(1, 5, 9, year=2027)),
        ("cada mes el 31", at(12, 31, 9)),
        ("cada año el 3 de marzo", at(3, 3, 9, year=2027)),
        ("los días laborables a las 7", at(12, 8, 7)),
        ("los fines de semana", at(12, 12, 9)),
        ("every monday at 9 pm", at(12, 7, 21)),
    ],
)
def test_the_first_time_is_the_soonest_of_its_days_still_to_come(said: str, due: datetime) -> None:
    _, found = first(said)
    assert found == due


def test_what_is_left_unsaid_is_the_first_times() -> None:
    weekly, due = first("cada semana")
    assert due == at(12, 8, 9)
    assert weekly.weekdays == frozenset({1})
    monthly, due = first("cada mes a las 11")
    assert due == at(12, 7, 11)
    assert monthly.day == 7
    yearly, _ = first("cada año")
    assert (yearly.day, yearly.month) == (8, 12)


def test_each_next_time_comes_after_the_one_before() -> None:
    weekly, due = first("cada martes y jueves a las 8")
    times = [due]
    for _ in range(3):
        times.append(weekly.after(times[-1]))
    assert times == [at(12, 8, 8), at(12, 10, 8), at(12, 15, 8), at(12, 17, 8)]


def test_a_step_counts_from_the_first_time() -> None:
    fortnight, due = first("cada dos semanas el miércoles a las 18")
    assert due == at(12, 9, 18)
    assert fortnight.after(due) == at(12, 23, 18)
    assert fortnight.after(at(12, 16, 19)) == at(12, 23, 18)
    days, due = first("cada 3 días")
    assert days.after(due) == due + timedelta(days=3)


def test_a_day_a_month_lacks_is_its_last() -> None:
    rent, due = first("cada mes el 31")
    after = [due]
    for _ in range(3):
        after.append(rent.after(after[-1]))
    assert [d.date() for d in after] == [
        date(2026, 12, 31),
        date(2027, 1, 31),
        date(2027, 2, 28),
        date(2027, 3, 31),
    ]
    leap = Recurrence(Every.YEARS, 1, time(9), date(2028, 2, 29), day=29, month=2)
    assert leap.after(at(3, 1, 9, year=2028)).date() == date(2029, 2, 28)


def test_the_latest_time_missed_is_found_between_two_moments() -> None:
    daily, due = first("todos los días a las 8")
    assert daily.latest(due, at(12, 11, 7)) == at(12, 10, 8)
    assert daily.latest(due, due + timedelta(hours=1)) is None
    assert daily.latest(due, at(12, 9, 8)) == at(12, 9, 8)


def test_a_repeat_is_stored_and_read_back() -> None:
    rules = [
        first(said)[0]
        for said in (
            "cada dos semanas lunes y jueves a las 18:30",
            "cada mes el 5",
            "cada año el 1 de mayo",
        )
    ]
    for rule in rules:
        assert stored_recurrence(rule.stored()) == rule
    assert rules[0].stored() == "weeks/2/0,3/-/-/18:30/2026-12-07"


@pytest.mark.parametrize(
    "stored",
    [
        "weeks/1/-/-/-/08:00/2026-12-08",
        "fortnights/1/1/-/-/08:00/2026-12-08",
        "weeks/1/1/-/-/25:00/2026-12-08",
        "weeks/1/0/-/-/08:00/2026-12-08",
        "months/13/5/-/-/08:00/2026-12-05",
        "years/1/-/31/2/08:00/2027-02-28",
        "days/1/-/-/-/08:00/2026-13-01",
        "days/1/-/-/-/08:00/2026-12-08; DROP TABLE todos",
    ],
)
def test_a_stored_repeat_that_breaks_its_rules_is_refused(stored: str) -> None:
    with pytest.raises(RepeatError):
        _ = stored_recurrence(stored)


@pytest.mark.parametrize(
    ("said", "es", "en"),
    [
        ("cada martes a las 8", "cada martes a las 8:00", "every Tuesday at 8:00"),
        ("todos los días a la 1 pm", "todos los días a las 13:00", "every day at 13:00"),
        (
            "cada lunes y jueves",
            "los lunes y jueves a las 9:00",
            "every Monday and Thursday at 9:00",
        ),
        ("los días laborables", "los días laborables a las 9:00", "every weekday at 9:00"),
        (
            "cada dos semanas el sábado",
            "cada 2 semanas, los sábados a las 9:00",
            "every 2 weeks, Saturday at 9:00",
        ),
        ("cada mes el 5", "cada mes el 5 a las 9:00", "every month on the 5th at 9:00"),
        (
            "cada año el 1 de mayo",
            "cada año el 1 de mayo a las 9:00",
            "every year on May 1st at 9:00",
        ),
        ("cada 3 días a la 1", "cada 3 días a las 13:00", "every 3 days at 13:00"),
    ],
)
def test_how_often_is_said_back(said: str, es: str, en: str) -> None:
    rule, _ = first(said)
    assert repeat_text(rule, Language.ES) == es
    assert repeat_text(rule, Language.EN) == en


def test_a_list_says_how_often_without_the_hour() -> None:
    rule, _ = first("cada martes a las 8")
    assert repeat_text(rule, Language.ES, hour=False) == "cada martes"
