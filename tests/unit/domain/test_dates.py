"""Dates and times as said, es and en (D-205): read without a clock, then resolved
against a `now` in the user's zone, a moment forward and a span back."""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from orfeo.domain.dates import (
    DateError,
    Days,
    Moment,
    SpanQuery,
    date_spans,
    moment,
    query_text,
    read_moment,
    read_span,
    span,
    trailing_date,
)

BOGOTA = ZoneInfo("America/Bogota")
NOW = datetime(2026, 12, 4, 10, 30, tzinfo=BOGOTA)
"""A Friday morning."""
NEW_YEARS_EVE = datetime(2026, 12, 31, 22, 0, tzinfo=BOGOTA)
NOVEMBER = datetime(2026, 11, 10, 8, 0, tzinfo=BOGOTA)
JANUARY = datetime(2027, 1, 5, 8, 0, tzinfo=BOGOTA)


def on(month: int, day: int, at: time | None = None, year: int = 2026) -> Moment:
    return Moment(date(year, month, day), at)


def resolved(said: str, now: datetime = NOW) -> Moment:
    read = read_moment(said)
    assert read is not None, said
    return moment(read, now)


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("hoy", on(12, 4)),
        ("today", on(12, 4)),
        ("mañana", on(12, 5)),
        ("tomorrow", on(12, 5)),
        ("pasado mañana", on(12, 6)),
        ("the day after tomorrow", on(12, 6)),
        ("el lunes", on(12, 7)),
        ("lunes", on(12, 7)),
        ("el próximo lunes", on(12, 7)),
        ("el lunes que viene", on(12, 7)),
        ("next monday", on(12, 7)),
        ("on monday", on(12, 7)),
        ("para el miércoles", on(12, 9)),
        # A weekday is the next one after today: Friday's, said on a Friday, is next week's.
        ("el viernes", on(12, 11)),
        ("friday", on(12, 11)),
        ("el 15", on(12, 15)),
        ("al 15", on(12, 15)),
        ("el día 15", on(12, 15)),
        ("el quince", on(12, 15)),
        ("the 15th", on(12, 15)),
        ("the fifteenth", on(12, 15)),
        ("15th", on(12, 15)),
        # The day of the month today is today; one gone by is next month's.
        ("el 4", on(12, 4)),
        ("el 3", on(1, 3, year=2027)),
        ("el primero", on(1, 1, year=2027)),
        ("el 15 de diciembre", on(12, 15)),
        ("15 de diciembre", on(12, 15)),
        ("December 15th", on(12, 15)),
        ("december 15", on(12, 15)),
        ("the 15th of December", on(12, 15)),
        # A date gone by this year is next year's; the 29th of February, the next leap year's.
        ("el 3 de marzo", on(3, 3, year=2027)),
        ("March 3rd", on(3, 3, year=2027)),
        ("el 29 de febrero", on(2, 29, year=2028)),
        ("el 15 de diciembre de 2027", on(12, 15, year=2027)),
        ("el 15 de diciembre a las 3", on(12, 15, time(15, 0))),
        ("15 de diciembre a las 3", on(12, 15, time(15, 0))),
        ("December 15th at 9 am", on(12, 15, time(9, 0))),
        ("en tres días", on(12, 7, time(10, 30))),
        ("in 3 days", on(12, 7, time(10, 30))),
        ("dentro de 2 semanas", on(12, 18, time(10, 30))),
        ("en 2 semanas", on(12, 18, time(10, 30))),
        ("in a week", on(12, 11, time(10, 30))),
        ("en dos horas", on(12, 4, time(12, 30))),
        ("en media hora", on(12, 4, time(11, 0))),
        ("for 2 hours", on(12, 4, time(12, 30))),
        ("fin de mes", on(12, 31)),
        ("a fin de mes", on(12, 31)),
        ("end of the month", on(12, 31)),
        ("by the end of the month", on(12, 31)),
        # A part of the day said alone is an hour: morning 9, afternoon 15, evening 19,
        # night 20; "esta", "this" and "tonight" say today.
        ("esta tarde", on(12, 4, time(15, 0))),
        ("this afternoon", on(12, 4, time(15, 0))),
        ("esta noche", on(12, 4, time(20, 0))),
        ("tonight", on(12, 4, time(20, 0))),
        ("mañana por la mañana", on(12, 5, time(9, 0))),
        ("tomorrow morning", on(12, 5, time(9, 0))),
        ("mañana en la tarde", on(12, 5, time(15, 0))),
        ("el viernes por la noche", on(12, 11, time(20, 0))),
        ("friday evening", on(12, 11, time(19, 0))),
        ("por la tarde", on(12, 4, time(15, 0))),
        ("in the morning", on(12, 5, time(9, 0))),
        # An hour without a day is the sooner of h and h+12 still to come.
        ("a las 3 y media de la tarde", on(12, 4, time(15, 30))),
        ("a las tres y media", on(12, 4, time(15, 30))),
        ("a las 15:30", on(12, 4, time(15, 30))),
        ("15:30", on(12, 4, time(15, 30))),
        ("a la una", on(12, 4, time(13, 0))),
        ("at 9", on(12, 4, time(21, 0))),
        ("at 11", on(12, 4, time(11, 0))),
        ("at 9 am", on(12, 5, time(9, 0))),
        ("at half past 3 pm", on(12, 4, time(15, 30))),
        ("at quarter past 3", on(12, 4, time(15, 15))),
        ("at quarter to 5", on(12, 4, time(16, 45))),
        ("a las 4 menos cuarto", on(12, 4, time(15, 45))),
        ("a las 3:30pm", on(12, 4, time(15, 30))),
        ("at 3:30 p.m.", on(12, 4, time(15, 30))),
        ("3 p. m.", on(12, 4, time(15, 0))),
        ("a las 9 de la noche", on(12, 4, time(21, 0))),
        ("a las nueve y veinticinco", on(12, 4, time(21, 25))),
        ("a las 11 y treinta y cinco", on(12, 4, time(11, 35))),
        ("at three thirty", on(12, 4, time(15, 30))),
        ("at 3 05", on(12, 4, time(15, 5))),
        ("at 10 o'clock", on(12, 4, time(22, 0))),
        ("al mediodía", on(12, 4, time(12, 0))),
        ("at noon", on(12, 4, time(12, 0))),
        ("a las 3 por la tarde", on(12, 4, time(15, 0))),
        # On another day, a bare 1 to 6 is the afternoon's, 7 to 11 the morning's.
        ("mañana a las 3", on(12, 5, time(15, 0))),
        ("mañana a las 9", on(12, 5, time(9, 0))),
        ("el lunes a las 3", on(12, 7, time(15, 0))),
        ("el lunes at 3", on(12, 7, time(15, 0))),
        ("a las 3 el lunes", on(12, 7, time(15, 0))),
        ("el lunes a las 3 de la mañana", on(12, 7, time(3, 0))),
        ("hoy a las 8 de la noche", on(12, 4, time(20, 0))),
    ],
)
def test_a_moment_as_said(said: str, expected: Moment) -> None:
    assert resolved(said) == expected


@pytest.mark.parametrize(
    ("said", "now", "expected"),
    [
        # A month and a year roll over.
        ("mañana", NEW_YEARS_EVE, on(1, 1, year=2027)),
        ("el lunes", NEW_YEARS_EVE, on(1, 4, year=2027)),
        ("a las 9", NEW_YEARS_EVE, on(1, 1, time(9, 0), year=2027)),
        ("en 3 días", NEW_YEARS_EVE, on(1, 3, time(22, 0), year=2027)),
        ("el 2", NEW_YEARS_EVE, on(1, 2, year=2027)),
        # "El 31" said in November is December's, November having 30.
        ("el 31", NOVEMBER, on(12, 31)),
        ("fin de mes", NOVEMBER, on(11, 30)),
        ("el 30 de enero", NOVEMBER, on(1, 30, year=2027)),
    ],
)
def test_a_moment_rolls_over_the_month_and_the_year(
    said: str, now: datetime, expected: Moment
) -> None:
    assert resolved(said, now) == expected


def test_a_moment_keeps_to_the_wall_clock_across_a_change_of_time() -> None:
    new_york = ZoneInfo("America/New_York")
    saturday = datetime(2026, 3, 7, 10, 0, tzinfo=new_york)
    assert resolved("mañana a las 9", saturday) == on(3, 8, time(9, 0))
    assert resolved("en 1 día", saturday) == on(3, 8, time(10, 0))


def test_an_hour_gone_by_today_said_with_today_cannot_be() -> None:
    with pytest.raises(DateError, match="already passed"):
        _ = resolved("hoy a las 9 de la mañana")
    # A part of the day is its hour: whether it has gone by is the due time's to say.
    assert resolved("esta mañana") == on(12, 4, time(9, 0))


@pytest.mark.parametrize(
    "said",
    [
        "",
        "3",
        "15",
        "la tres",
        "pagar la luz",
        "abril",
        "next",
        "las 3",
        "a las 0 de la tarde",
        "a las 15 de la mañana",
        "a las 25",
        "el 30 de febrero",
        "el 32",
        "esta semana",
        "en 2 horas a las 3",
        "mañana el lunes",
        "a las 3 a las 4",
        "en 0 días",
        "en 501 días",
        "el lunes pagar la luz",
    ],
)
def test_words_that_name_no_moment_are_none(said: str) -> None:
    assert read_moment(said) is None


def days(first: date, last: date) -> Days:
    return Days(first, last)


def dec(day: int, year: int = 2026) -> date:
    return date(year, 12, day)


def nov(day: int) -> date:
    return date(2026, 11, day)


@pytest.mark.parametrize(
    ("said", "now", "expected"),
    [
        ("hoy", NOW, days(dec(4), dec(4))),
        ("ayer", NOW, days(dec(3), dec(3))),
        ("yesterday", NOW, days(dec(3), dec(3))),
        ("anteayer", NOW, days(dec(2), dec(2))),
        # A weekday is this week's or the last one; today's is today.
        ("el lunes", NOW, days(nov(30), nov(30))),
        ("monday", NOW, days(nov(30), nov(30))),
        ("el viernes", NOW, days(dec(4), dec(4))),
        ("el sábado", NOW, days(nov(28), nov(28))),
        ("el próximo lunes", NOW, days(dec(7), dec(7))),
        ("esta semana", NOW, days(nov(30), dec(4))),
        ("this week", NOW, days(nov(30), dec(4))),
        ("la semana pasada", NOW, days(nov(23), nov(29))),
        ("last week", NOW, days(nov(23), nov(29))),
        ("este mes", NOW, days(dec(1), dec(4))),
        ("el mes pasado", NOW, days(nov(1), nov(30))),
        ("last month", NOW, days(nov(1), nov(30))),
        ("desde el lunes", NOW, days(nov(30), dec(4))),
        ("since monday", NOW, days(nov(30), dec(4))),
        ("desde ayer", NOW, days(dec(3), dec(4))),
        ("since the 1st", NOW, days(dec(1), dec(4))),
        ("del 1 al 5 de diciembre", NOW, days(dec(1), dec(5))),
        ("del 28 de noviembre al 2 de diciembre", NOW, days(nov(28), dec(2))),
        ("from the 1st to the 5th of November", NOW, days(nov(1), nov(5))),
        ("between monday and wednesday", NOW, days(nov(30), dec(2))),
        ("desde el lunes hasta el miércoles", NOW, days(nov(30), dec(2))),
        ("del lunes al miércoles", NOW, days(nov(30), dec(2))),
        ("entre el 3 y el 7 de noviembre", NOW, days(nov(3), nov(7))),
        ("los últimos 7 días", NOW, days(nov(28), dec(4))),
        ("the last 7 days", NOW, days(nov(28), dec(4))),
        ("the past 2 weeks", NOW, days(nov(21), dec(4))),
        ("la última semana", NOW, days(nov(28), dec(4))),
        # A date to come this year is last year's; "el 15" to come this month, last month's.
        ("el 15 de diciembre", NOW, days(dec(15, 2025), dec(15, 2025))),
        ("el 28 de noviembre", NOW, days(nov(28), nov(28))),
        ("del 15", NOW, days(nov(15), nov(15))),
        ("el 20", JANUARY, days(dec(20), dec(20))),
        ("el mes pasado", JANUARY, days(dec(1), dec(31))),
        ("la semana pasada", JANUARY, days(dec(28), date(2027, 1, 3))),
        ("el 31", NOVEMBER, days(date(2026, 10, 31), date(2026, 10, 31))),
    ],
)
def test_a_span_as_said(said: str, now: datetime, expected: Days) -> None:
    read = read_span(said)
    assert read is not None, said
    assert span(read, now) == expected


@pytest.mark.parametrize(
    "said",
    ["", "a las 3", "mañana a las 3", "pagar la luz", "del 5 al", "desde", "los últimos horas"],
)
def test_words_that_name_no_span_are_none(said: str) -> None:
    assert read_span(said) is None


HOURS = SpanQuery(since='since:"{hours} hours ago"', before=' before:"{hours} hours ago"')


def written(query: SpanQuery, said: str, now: datetime = NOW) -> str:
    read = read_span(said)
    assert read is not None
    return query_text(query, span(read, now), now)


@pytest.mark.parametrize(
    ("query", "said", "expected"),
    [
        # Since the first day began, rounded up; before the day after the last, rounded down.
        (HOURS, "ayer", 'since:"35 hours ago" before:"10 hours ago"'),
        (HOURS, "hoy", 'since:"11 hours ago"'),
        (HOURS, "esta semana", 'since:"107 hours ago"'),
        (HOURS, "desde el lunes", 'since:"107 hours ago"'),
        (HOURS, "del 1 al 5 de diciembre", 'since:"83 hours ago"'),
        (HOURS, "la semana pasada", 'since:"275 hours ago" before:"106 hours ago"'),
        (
            SpanQuery(since="since {days}d", before=" until {days}d"),
            "la semana pasada",
            "since 12d until 4d",
        ),
        (
            SpanQuery(since="after:{date}", before=" before:{date}"),
            "del 1 al 2 de diciembre",
            "after:2026-12-01 before:2026-12-03",
        ),
        (SpanQuery(since="after:{date}"), "ayer", "after:2026-12-03"),
    ],
)
def test_a_span_is_written_from_its_dates_alone(query: SpanQuery, said: str, expected: str) -> None:
    assert written(query, said) == expected


def test_a_span_to_come_is_written_as_nothing() -> None:
    with pytest.raises(DateError, match="not begun"):
        _ = written(HOURS, "mañana")


def test_every_problem_with_a_span_query_is_reported() -> None:
    assert HOURS.problems() == []
    assert SpanQuery(since="since:{words}", before="{x}" + "y" * 200).problems() == [
        "query.since: {words} is none of date, days, hours",
        "query.before: {x} is none of date, days, hours",
        "query.before: more than 200 characters",
    ]
    assert SpanQuery(since="in:inbox").problems() == [
        "query.since: says no {hours}, {days} or {date}"
    ]


@pytest.mark.parametrize(
    ("text", "first"),
    [
        (
            "recuérdame pagar la luz el 15 de diciembre a las 9",
            "el 15 de diciembre a las 9",
        ),
        ("pon la tres para el viernes", "para el viernes"),
        ("recuérdame mañana a las 3 llamar a Ana", "mañana a las 3"),
        ("los correos desde el lunes", "desde el lunes"),
    ],
)
def test_the_longest_date_said_is_found_first(text: str, first: str) -> None:
    start, end = date_spans(text)[0]
    assert text[start:end] == first


@pytest.mark.parametrize("text", ["mueve esto al workspace 3", "abre firefox", "pon la tres"])
def test_a_phrase_without_a_date_has_none(text: str) -> None:
    assert date_spans(text) == []


@pytest.mark.parametrize(
    ("typed", "split"),
    [
        ("pagar la luz el 15", ("pagar la luz", "el 15")),
        ("llamar a Ana mañana a las 3", ("llamar a Ana", "mañana a las 3")),
        ("revisar el informe para el lunes.", ("revisar el informe", "para el lunes")),
        ("call Ana tomorrow at 9", ("call Ana", "tomorrow at 9")),
        # The title before it ends in a word that binds it: the date is the title's.
        ("ver la película del viernes", None),
        ("leer el capítulo de mañana", None),
        ("mañana", None),
        ("comprar pan", None),
        ("leer el capítulo 15", None),
    ],
)
def test_a_typed_to_do_gives_up_only_the_date_that_ends_it(
    typed: str, split: tuple[str, str] | None
) -> None:
    assert trailing_date(typed) == split


@pytest.mark.parametrize(
    ("typed", "split"),
    [
        ("sacar la basura cada martes", ("sacar la basura", "cada martes")),
        (
            "regar las plantas todos los días a las 7",
            ("regar las plantas", "todos los días a las 7"),
        ),
        ("pagar el arriendo el 5 de cada mes", ("pagar el arriendo", "el 5 de cada mes")),
        ("pagar la luz el 15", ("pagar la luz", "el 15")),
    ],
)
def test_a_typed_to_do_may_end_in_how_often(typed: str, split: tuple[str, str] | None) -> None:
    assert trailing_date(typed, repeat=True) == split
    # Where no repeat is taken, "cada" binds the weekday to the title.
    assert trailing_date("sacar la basura cada martes") is None


def test_a_repeat_said_is_found_as_a_date() -> None:
    text = "recuérdame sacar la basura cada martes a las 8"
    start, end = date_spans(text)[0]
    assert text[start:end] == "cada martes a las 8"
