"""Dates and times as said, in Spanish and English, mixed too (D-205): one reading for
every `date` slot, whatever intent declares it.

Two steps, both pure. `read_moment` and `read_span` read words into what was said,
without a clock: a slot's value is checked by reading it, so a phrase that names no
date is no match. `moment` and `span` resolve that against `now`, which is always
passed in, in the zone the user lives in: a moment leans forward (a to-do's due time),
a span backward (the mail of a stretch of days).
"""

import calendar
import math
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import final

from orfeo.domain.errors import OrfeoError

DATE_MAX_LENGTH = 80
"""The longest phrase a date slot takes, in characters: a date and a time, said."""


class DateError(OrfeoError):
    """Words that name a date, which no date of the calendar is from `now`."""


# --- what was said -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Relative:
    """A day counted from today: "hoy" 0, "mañana" 1, "ayer" -1."""

    days: int


@dataclass(frozen=True, slots=True)
class Weekday:
    """A day of the week, Monday 0. `upcoming` when said so ("el próximo lunes",
    "next monday"): only a span tells it apart, since a moment's is always ahead."""

    weekday: int
    upcoming: bool = False


@dataclass(frozen=True, slots=True)
class OfMonth:
    """A day of a month: "el 15", "el 15 de diciembre", "December 15th 2027"."""

    day: int
    month: int | None = None
    year: int | None = None


@dataclass(frozen=True, slots=True)
class MonthEnd:
    """ "Fin de mes", "the end of the month": its last day."""


type Day = Relative | Weekday | OfMonth | MonthEnd


class Half(StrEnum):
    """Which twelve hours: "de la mañana", "am"; "de la tarde", "pm"."""

    AM = "am"
    PM = "pm"


@dataclass(frozen=True, slots=True)
class Clock:
    hour: int
    minute: int = 0
    half: Half | None = None


class Period(StrEnum):
    """A part of the day said without an hour: "esta tarde", "tomorrow morning"."""

    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"
    NIGHT = "night"


PERIOD_TIMES: Mapping[Period, time] = {
    Period.MORNING: time(9, 0),
    Period.AFTERNOON: time(15, 0),
    Period.EVENING: time(19, 0),
    Period.NIGHT: time(20, 0),
}
"""The hour a part of the day stands for: morning at nine, as a day said alone is, the
afternoon at three, the evening at seven and the night at eight."""


class Unit(StrEnum):
    MINUTES = "min"
    HOURS = "h"
    DAYS = "d"
    WEEKS = "w"


_UNIT_SPAN: Mapping[Unit, timedelta] = {
    Unit.MINUTES: timedelta(minutes=1),
    Unit.HOURS: timedelta(hours=1),
    Unit.DAYS: timedelta(days=1),
    Unit.WEEKS: timedelta(weeks=1),
}
LENGTH_LIMIT = 500
"""The most of a unit a length takes ("en 500 minutos"), as the slots it replaced."""


@dataclass(frozen=True, slots=True)
class Length:
    """A length from now: "en dos horas", "in 3 days"."""

    amount: int
    unit: Unit


@dataclass(frozen=True, slots=True)
class SaidMoment:
    """A moment as said: a day, a clock time or a part of the day, or a length from
    now, which goes with neither."""

    day: Day | None = None
    clock: Clock | None = None
    period: Period | None = None
    length: Length | None = None


class Stretch(StrEnum):
    THIS_WEEK = "this_week"
    LAST_WEEK = "last_week"
    THIS_MONTH = "this_month"
    LAST_MONTH = "last_month"


@dataclass(frozen=True, slots=True)
class Since:
    """From a day to now: "desde el lunes", "since monday"."""

    day: Day


@dataclass(frozen=True, slots=True)
class Between:
    """From a day to another, both in: "del 1 al 5 de diciembre"."""

    first: Day
    last: Day


@dataclass(frozen=True, slots=True)
class Lately:
    """The last days or weeks up to now: "los últimos 7 días", "the past 2 weeks"."""

    length: Length


type SaidSpan = Day | Stretch | Since | Between | Lately


# --- reading -------------------------------------------------------------------------------


_MONTHS: Mapping[str, int] = {
    **{
        name: n
        for n, name in enumerate(
            (
                "enero",
                "febrero",
                "marzo",
                "abril",
                "mayo",
                "junio",
                "julio",
                "agosto",
                "septiembre",
                "octubre",
                "noviembre",
                "diciembre",
            ),
            1,
        )
    },
    "setiembre": 9,
    **{
        name: n
        for n, name in enumerate(
            (
                "january",
                "february",
                "march",
                "april",
                "may",
                "june",
                "july",
                "august",
                "september",
                "october",
                "november",
                "december",
            ),
            1,
        )
    },
}
_WEEKDAYS: Mapping[str, int] = {
    **{
        name: n
        for n, name in enumerate(
            ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")
        )
    },
    **{
        name: n
        for n, name in enumerate(
            ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
        )
    },
}
_ES_UNITS = (
    "cero",
    "uno",
    "dos",
    "tres",
    "cuatro",
    "cinco",
    "seis",
    "siete",
    "ocho",
    "nueve",
    "diez",
    "once",
    "doce",
    "trece",
    "catorce",
    "quince",
    "dieciseis",
    "diecisiete",
    "dieciocho",
    "diecinueve",
    "veinte",
    "veintiuno",
    "veintidos",
    "veintitres",
    "veinticuatro",
    "veinticinco",
    "veintiseis",
    "veintisiete",
    "veintiocho",
    "veintinueve",
)
_EN_UNITS = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
_ES_TENS: Mapping[str, int] = {"treinta": 30, "cuarenta": 40, "cincuenta": 50}
_EN_TENS: Mapping[str, int] = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
_WORDS: Mapping[str, int] = {
    **{word: n for n, word in enumerate(_ES_UNITS)},
    **{word: n for n, word in enumerate(_EN_UNITS)},
    "un": 1,
    "una": 1,
    "veintiun": 21,
    "veintiuna": 21,
    **_ES_TENS,
    **_EN_TENS,
}
_EN_ORDINALS: Mapping[str, int] = {
    word: n
    for n, word in enumerate(
        (
            "first",
            "second",
            "third",
            "fourth",
            "fifth",
            "sixth",
            "seventh",
            "eighth",
            "ninth",
            "tenth",
            "eleventh",
            "twelfth",
            "thirteenth",
            "fourteenth",
            "fifteenth",
            "sixteenth",
            "seventeenth",
            "eighteenth",
            "nineteenth",
        ),
        1,
    )
}
_EN_TENTHS: Mapping[str, int] = {"twentieth": 20, "thirtieth": 30}
_ORDINAL_SUFFIX = re.compile(r"(\d{1,2})(?:st|nd|rd|th)")
_CLOCK = re.compile(r"(\d{1,2})[:.h](\d{2})")
_YEAR = re.compile(r"(?:19|20)\d\d")
_ES_UNIT_WORDS: Mapping[str, Unit] = {
    "minuto": Unit.MINUTES,
    "minutos": Unit.MINUTES,
    "hora": Unit.HOURS,
    "horas": Unit.HOURS,
    "dia": Unit.DAYS,
    "dias": Unit.DAYS,
    "semana": Unit.WEEKS,
    "semanas": Unit.WEEKS,
}
_EN_UNIT_WORDS: Mapping[str, Unit] = {
    "minute": Unit.MINUTES,
    "minutes": Unit.MINUTES,
    "hour": Unit.HOURS,
    "hours": Unit.HOURS,
    "day": Unit.DAYS,
    "days": Unit.DAYS,
    "week": Unit.WEEKS,
    "weeks": Unit.WEEKS,
}
_UNIT_WORDS: Mapping[str, Unit] = {**_ES_UNIT_WORDS, **_EN_UNIT_WORDS}
_PERIODS_ES: Mapping[str, Period] = {
    "manana": Period.MORNING,
    "madrugada": Period.MORNING,
    "tarde": Period.AFTERNOON,
    "noche": Period.NIGHT,
}
_PERIODS_EN: Mapping[str, Period] = {
    "morning": Period.MORNING,
    "afternoon": Period.AFTERNOON,
    "evening": Period.EVENING,
    "night": Period.NIGHT,
}
_LEADS = frozenset({"para", "for", "on"})
"""Words a part of a moment may open with, and mean nothing more: "para el lunes",
"on friday"."""


def tokens(text: str) -> tuple[str, ...]:
    """`text` as the words the reading compares: no case or accents, "p. m." as "pm",
    "3pm" as "3 pm", "twenty-one" as two words, punctuation dropped but a clock's
    colon ("15:30")."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    bare = "".join(c for c in decomposed if not unicodedata.combining(c))
    bare = re.sub(r"\b([ap])\s*\.\s*m\b\.?", r"\1m", bare)
    bare = re.sub(r"o\s*['\u2019]\s*clock", "oclock", bare)
    bare = re.sub(r"(\d)(am|pm)\b", r"\1 \2", bare)
    bare = re.sub(r"(\d)[:.](\d\d)(?!\d)", r"\1:\2", bare)
    return tuple(re.sub(r"[^\w:]+|(?<!\d):|:(?!\d)", " ", bare).split())


@final
class _Reader:
    """A cursor over the words; each `_read_*` either reads a whole part and moves on,
    or returns None and leaves the cursor where it was."""

    __slots__ = ("at", "words")

    def __init__(self, words: tuple[str, ...]) -> None:
        self.words: tuple[str, ...] = words
        self.at: int = 0

    def done(self) -> bool:
        return self.at >= len(self.words)

    def peek(self, ahead: int = 0) -> str | None:
        index = self.at + ahead
        return self.words[index] if index < len(self.words) else None

    def take(self, *options: str) -> str | None:
        """The next word, taken, when it is one of `options` (any word when none)."""
        word = self.peek()
        if word is not None and (not options or word in options):
            self.at += 1
            return word
        return None

    def phrase(self, *words: str) -> bool:
        """Whether the next words are `words`, taken if so."""
        if tuple(self.words[self.at : self.at + len(words)]) == words:
            self.at += len(words)
            return True
        return False

    def attempt[T](self, read: Callable[[], T | None]) -> T | None:
        start = self.at
        found = read()
        if found is None:
            self.at = start
        return found


def _number(reader: _Reader, limit: int) -> int | None:
    """A whole number from 0 to `limit`, in digits or in words of either language:
    "21", "veintiuno", "treinta y cinco", "twenty one"."""
    word = reader.peek()
    if word is None:
        return None
    if word.isdigit() and len(word) <= 3:
        reader.at += 1
        return int(word) if int(word) <= limit else None
    value = _WORDS.get(word)
    if value is None:
        return None
    reader.at += 1
    tens = word in _ES_TENS or word in _EN_TENS
    if tens:
        start = reader.at
        spanish = word in _ES_TENS
        if spanish:
            _ = reader.take("y")
        unit = reader.peek()
        units = _ES_UNITS if spanish else _EN_UNITS
        if unit is not None and unit in units[1:10]:
            reader.at += 1
            value += units.index(unit)
        else:
            reader.at = start
    return value if value <= limit else None


def _ordinal(reader: _Reader) -> int | None:
    """A day of the month as an ordinal: "15th", "1st", "first", "twenty first",
    "primero"; None for a plain number."""
    word = reader.peek()
    if word is None:
        return None
    if found := _ORDINAL_SUFFIX.fullmatch(word):
        reader.at += 1
        return int(found.group(1))
    if word in {"primero", "1ro"}:
        reader.at += 1
        return 1
    if word in _EN_ORDINALS or word in _EN_TENTHS:
        reader.at += 1
        return _EN_ORDINALS.get(word) or _EN_TENTHS[word]
    if word in {"twenty", "thirty"} and reader.peek(1) in _EN_ORDINALS:
        reader.at += 2
        return _EN_TENS[word] + _EN_ORDINALS[reader.words[reader.at - 1]]
    return None


def _month_day(reader: _Reader) -> int | None:
    """A day of the month as said after "el", "the" or a month: an ordinal or a number."""
    found = reader.attempt(lambda: _ordinal(reader))
    if found is None:
        found = reader.attempt(lambda: _number(reader, 31))
    return found if found is not None and 1 <= found <= 31 else None


def _year(reader: _Reader) -> int | None:
    word = reader.peek()
    if word is not None and _YEAR.fullmatch(word):
        reader.at += 1
        return int(word)
    return None


def _of_month(reader: _Reader, *, led: bool = False) -> OfMonth | None:
    """ "El 15", "al 15", "el 15 de diciembre de 2027", "el día 3", "15 de diciembre",
    "the 15th", "the 15th of December", "December 15th", "15th"; `led` when an article
    was read before it ("del 1 al 5")."""
    start = reader.at
    word = reader.peek()
    if word is not None and word in _MONTHS:
        # "December 15th", "december 15 2027"
        reader.at += 1
        day = _month_day(reader)
        found = None if day is None else _checked(OfMonth(day, _MONTHS[word], _year(reader)))
        if found is None:
            reader.at = start
        return found
    article = reader.take("el", "al", "the")
    led = led or article is not None or reader.peek() == "dia"
    _ = reader.take("dia")
    ordinal = reader.attempt(lambda: _ordinal(reader))
    day = ordinal if ordinal is not None else reader.attempt(lambda: _month_day(reader))
    if day is None:
        reader.at = start
        return None
    month: int | None = None
    if reader.peek() in {"de", "of"} and reader.peek(1) in _MONTHS:
        month = _MONTHS[reader.words[reader.at + 1]]
        reader.at += 2
    elif reader.peek() in _MONTHS and not led:
        month = _MONTHS[reader.words[reader.at]]
        reader.at += 1
    year: int | None = None
    if month is not None:
        mark = reader.at
        _ = reader.take("de", "del")
        year = _year(reader)
        if year is None:
            reader.at = mark
    if not led and ordinal is None and month is None:
        reader.at = start
        return None
    found = _checked(OfMonth(day, month, year))
    if found is None:
        reader.at = start
    return found


def _checked(said: OfMonth) -> OfMonth | None:
    """`said`, if some year has that day in that month: the 29th of February does."""
    if said.month is None:
        return said
    year = said.year if said.year is not None else 2024
    return said if said.day <= calendar.monthrange(year, said.month)[1] else None


def _weekday(reader: _Reader, *, led: bool = False) -> Weekday | None:
    """ "El lunes", "al lunes", "el próximo lunes", "el lunes que viene", "este lunes",
    "monday", "next monday", "this monday"."""
    start = reader.at
    if not led:
        _ = reader.take("el", "al", "este", "on", "this")
    upcoming = reader.take("proximo", "next", "coming") is not None
    word = reader.take()
    if word is None or word not in _WEEKDAYS:
        reader.at = start
        return None
    if reader.phrase("que", "viene") or reader.take("proximo") is not None:
        upcoming = True
    return Weekday(_WEEKDAYS[word], upcoming)


def _relative(reader: _Reader) -> Relative | None:
    for words, days in (
        (("pasado", "manana"), 2),
        (("the", "day", "after", "tomorrow"), 2),
        (("day", "after", "tomorrow"), 2),
        (("the", "day", "before", "yesterday"), -2),
        (("hoy",), 0),
        (("today",), 0),
        (("manana",), 1),
        (("tomorrow",), 1),
        (("ayer",), -1),
        (("yesterday",), -1),
        (("anteayer",), -2),
        (("antier",), -2),
    ):
        if reader.phrase(*words):
            return Relative(days)
    return None


def _month_end(reader: _Reader) -> MonthEnd | None:
    start = reader.at
    _ = reader.take("a", "al", "hasta", "at", "by")
    if reader.take("fin", "final", "finales") is not None:
        if reader.take("de", "del") is not None and reader.take("mes") is not None:
            return MonthEnd()
    elif reader.attempt(lambda: _the_end(reader)) is not None:
        return MonthEnd()
    reader.at = start
    return None


def _the_end(reader: _Reader) -> bool | None:
    _ = reader.take("the")
    if reader.phrase("end", "of"):
        _ = reader.take("the")
        if reader.take("month") is not None:
            return True
    return None


def _day(reader: _Reader, *, led: bool = False) -> Day | None:
    """A day, `led` when its article was read already ("del lunes")."""
    reads: tuple[Callable[[], Day | None], ...] = (
        lambda: _weekday(reader, led=True),
        lambda: _of_month(reader, led=True),
    )
    if not led:
        reads = (
            lambda: _relative(reader),
            lambda: _weekday(reader),
            lambda: _month_end(reader),
            lambda: _of_month(reader),
        )
    for read in reads:
        if (found := reader.attempt(read)) is not None:
            return found
    return None


def _half(reader: _Reader) -> Half | None:
    """ "Am", "a m", "de la mañana", "de la tarde", "in the morning", "at night"."""
    if reader.take("am") is not None or reader.phrase("a", "m"):
        return Half.AM
    if reader.take("pm") is not None or reader.phrase("p", "m"):
        return Half.PM
    start = reader.at
    if reader.phrase("de", "la") or reader.phrase("in", "the"):
        word = reader.take()
        period = None if word is None else _PERIODS_ES.get(word) or _PERIODS_EN.get(word)
        if period is not None:
            return Half.AM if period is Period.MORNING else Half.PM
    elif reader.phrase("at", "night"):
        return Half.PM
    reader.at = start
    return None


def _minutes(reader: _Reader) -> int | None:
    """What follows a Spanish hour: "y media", "y cuarto", "y 10"; negative for
    "menos cuarto", "menos 10"."""
    start = reader.at
    if reader.take("y") is not None:
        if reader.take("media") is not None:
            return 30
        if reader.take("cuarto") is not None:
            return 15
        found = _number(reader, 59)
        if found is not None:
            return found
    elif reader.take("menos") is not None:
        if reader.take("cuarto") is not None:
            return -15
        found = _number(reader, 30)
        if found is not None and found > 0:
            return -found
    reader.at = start
    return None


def _hour_minute(reader: _Reader, *, led: bool) -> tuple[int, int] | None:  # noqa: PLR0911 - one return per way an hour is said
    """An hour, with its minutes when said in the same word ("15:30") or after it
    ("tres y media", "4 menos cuarto", "three thirty"; "at 3 5" only `led` by "at" or
    "a las")."""
    word = reader.peek()
    if word is not None and (found := _CLOCK.fullmatch(word)):
        reader.at += 1
        hour, minute = int(found.group(1)), int(found.group(2))
        return (hour, minute) if hour <= 23 and minute <= 59 else None
    hour = _number(reader, 23)
    if hour is None:
        return None
    minutes = reader.attempt(lambda: _minutes(reader))
    if minutes is not None:
        if minutes >= 0:
            return hour, minutes
        return ((hour - 1) % 24, 60 + minutes) if hour > 0 else None
    if reader.take("oclock") is not None or reader.phrase("en", "punto"):
        return hour, 0
    mark = reader.at
    if reader.peek() is not None and reader.peek() not in {"am", "pm"}:
        minute = reader.attempt(lambda: _number(reader, 59))
        if minute is not None and (led or minute >= 10):
            return hour, minute
    reader.at = mark
    return hour, 0


def _clock(reader: _Reader) -> Clock | None:  # noqa: PLR0911 - one return per way a time is said
    """ "A las 3 y media de la tarde", "a la una", "a las 15:30", "para las 9", "at 9",
    "at half past 3 pm", "at quarter to 5", "at 3:30pm", "15:30", "3 pm", "al
    mediodía", "at noon"."""
    start = reader.at
    if reader.phrase("al", "mediodia") or reader.phrase("a", "mediodia"):
        return Clock(12)
    if reader.phrase("at", "noon") or reader.phrase("at", "midday"):
        return Clock(12)
    led = False
    pair: tuple[int, int] | None = None
    if reader.take("a", "para", "sobre", "hacia") is not None:
        if reader.take("la", "las") is None:
            reader.at = start
            return None
        led = True
    elif reader.take("at") is not None:
        led = True
        pair = reader.attempt(lambda: _past(reader))
    elif reader.peek() in {"la", "las"}:
        reader.at = start
        return None
    if pair is None:
        pair = _hour_minute(reader, led=led)
    if pair is None:
        reader.at = start
        return None
    hour, minute = pair
    half = reader.attempt(lambda: _half(reader))
    colon = reader.words[start] if not led else ""
    if not led and half is None and not _CLOCK.fullmatch(colon):
        reader.at = start
        return None
    if half is not None and (hour == 0 or (hour > 12 and half is Half.AM)):
        reader.at = start
        return None
    return Clock(hour, minute, half)


def _past(reader: _Reader) -> tuple[int, int] | None:
    """ "Half past 3", "quarter past 3", "quarter to 5", "ten past 3"."""
    start = reader.at
    if reader.take("half") is not None:
        minute, before = 30, False
    elif reader.take("quarter") is not None:
        minute, before = 15, False
    else:
        found = _number(reader, 30)
        if found is None:
            return None
        minute, before = found, False
    if reader.take("to") is not None:
        before = True
    elif reader.take("past") is None:
        reader.at = start
        return None
    hour = _number(reader, 23)
    if hour is None:
        reader.at = start
        return None
    if before:
        return (hour - 1) % 24, 60 - minute
    return hour, minute


def _period(reader: _Reader) -> tuple[Period, bool] | None:  # noqa: PLR0911 - one return per way a part of the day is said
    """A part of the day without an hour, and whether it says today: "esta tarde",
    "tonight", "this morning" do; "por la tarde", "in the afternoon", "at night"
    do not."""
    start = reader.at
    if reader.take("tonight") is not None:
        return Period.NIGHT, True
    if reader.take("esta") is not None:
        word = reader.take()
        if word is not None and word in _PERIODS_ES:
            return _PERIODS_ES[word], True
    elif reader.take("this") is not None:
        word = reader.take()
        if word is not None and word in _PERIODS_EN:
            return _PERIODS_EN[word], True
    elif reader.phrase("por", "la") or reader.phrase("en", "la"):
        word = reader.take()
        if word is not None and word in _PERIODS_ES:
            return _PERIODS_ES[word], False
    elif reader.phrase("in", "the"):
        word = reader.take()
        if word is not None and word in _PERIODS_EN:
            return _PERIODS_EN[word], False
    elif reader.phrase("at", "night"):
        return Period.NIGHT, False
    elif (word := reader.peek()) is not None and word in _PERIODS_EN and word != "night":
        # "Tomorrow morning", "friday evening": a part of the day after its day.
        reader.at += 1
        return _PERIODS_EN[word], False
    reader.at = start
    return None


def _length(reader: _Reader) -> Length | None:
    """ "En dos horas", "dentro de 3 días", "en una semana", "en media hora", "in 20
    minutes", "in a week", "in half an hour"; "for 2 hours", "by a day", as a snooze
    is said."""
    start = reader.at
    if not (reader.take("en", "in", "for", "by") is not None or reader.phrase("dentro", "de")):
        return None
    if reader.phrase("media", "hora") or reader.phrase("half", "an", "hour"):
        return Length(30, Unit.MINUTES)
    amount = 1 if reader.take("a", "an") is not None else _number(reader, LENGTH_LIMIT)
    word = reader.take()
    if amount is None or amount < 1 or word is None or word not in _UNIT_WORDS:
        reader.at = start
        return None
    return Length(amount, _UNIT_WORDS[word])


def read_moment(text: str) -> SaidMoment | None:  # noqa: PLR0911, PLR0912 - one branch per part of a moment
    """What `text` says as a moment, or None when it is not one, every word of it read:
    a day, a time, a part of the day, in any order, each once; or a length alone."""
    reader = _Reader(tokens(text))
    day: Day | None = None
    clock: Clock | None = None
    period: Period | None = None
    length: Length | None = None
    if reader.done():
        return None
    while not reader.done():
        if (found_length := reader.attempt(lambda: _length(reader))) is not None:
            if length is not None:
                return None
            length = found_length
            continue
        _ = reader.take(*_LEADS)
        if (found_length := reader.attempt(lambda: _length(reader))) is not None:
            if length is not None:
                return None
            length = found_length
        elif (found_clock := reader.attempt(lambda: _clock(reader))) is not None:
            if clock is not None:
                return None
            clock = found_clock
        elif (found_period := reader.attempt(lambda: _period(reader))) is not None:
            if period is not None:
                return None
            period, today = found_period
            if today:
                if day is not None and day != Relative(0):
                    return None
                day = Relative(0)
        elif (found_day := reader.attempt(lambda: _day(reader))) is not None:
            if day is not None and not (day == Relative(0) and found_day == Relative(0)):
                return None
            day = found_day
        else:
            return None
    if length is not None:
        return SaidMoment(length=length) if day is clock is period is None else None
    if clock is not None and period is not None:
        half = Half.AM if period is Period.MORNING else Half.PM
        if clock.half not in {None, half}:
            return None
        if clock.hour == 0 or (clock.hour > 12 and half is Half.AM):
            return None
        clock = Clock(clock.hour, clock.minute, half)
        period = None
    return SaidMoment(day=day, clock=clock, period=period)


def _stretch(reader: _Reader) -> Stretch | None:
    for words, stretch in (
        (("esta", "semana"), Stretch.THIS_WEEK),
        (("this", "week"), Stretch.THIS_WEEK),
        (("la", "semana", "pasada"), Stretch.LAST_WEEK),
        (("la", "semana", "anterior"), Stretch.LAST_WEEK),
        (("last", "week"), Stretch.LAST_WEEK),
        (("este", "mes"), Stretch.THIS_MONTH),
        (("this", "month"), Stretch.THIS_MONTH),
        (("el", "mes", "pasado"), Stretch.LAST_MONTH),
        (("el", "mes", "anterior"), Stretch.LAST_MONTH),
        (("last", "month"), Stretch.LAST_MONTH),
    ):
        if reader.phrase(*words):
            return stretch
    return None


def _lately(reader: _Reader) -> Lately | None:
    """ "Los últimos 7 días", "las últimas 2 semanas", "la última semana", "the last 7
    days", "the past 2 weeks", "the past week"."""
    start = reader.at
    _ = reader.take("los", "las", "la", "el", "the")
    if reader.take("ultimos", "ultimas", "ultima", "ultimo", "last", "past") is None:
        reader.at = start
        return None
    amount = reader.attempt(lambda: _number(reader, LENGTH_LIMIT))
    word = reader.take()
    unit = None if word is None else _UNIT_WORDS.get(word)
    if amount is None and word in {"semana", "dia", "week", "day"}:
        amount = 1
    if unit not in {Unit.DAYS, Unit.WEEKS} or unit is None or amount is None or amount < 1:
        reader.at = start
        return None
    return Lately(Length(amount, unit))


def _between(reader: _Reader) -> Between | None:
    """ "Del 1 al 5 de diciembre", "desde el lunes hasta el miércoles", "entre el 3 y
    el 7", "from the 1st to the 5th", "between monday and wednesday"; the month or
    year said on one end is the other's too."""
    start = reader.at
    opener = reader.take("del", "desde", "entre", "from", "between")
    if opener is None:
        return None
    led = opener == "del"
    first = _day(reader, led=led)
    joins = {"del": ("al",), "desde": ("hasta",), "entre": ("y",)}.get(opener, ("to", "and"))
    if first is None or reader.take(*joins) is None:
        reader.at = start
        return None
    if not led:
        _ = reader.take("el", "the")
    last = _day(reader, led=True)
    if last is None:
        reader.at = start
        return None
    if isinstance(first, OfMonth) and isinstance(last, OfMonth):
        whole_first = _checked(
            OfMonth(first.day, first.month or last.month, first.year or last.year)
        )
        whole_last = _checked(OfMonth(last.day, last.month or first.month, last.year or first.year))
        if whole_first is None or whole_last is None:
            reader.at = start
            return None
        first, last = whole_first, whole_last
    return Between(first, last)


def _since(reader: _Reader) -> Since | None:
    """ "Desde el lunes", "desde ayer", "since monday", "since the 1st"."""
    start = reader.at
    if reader.take("desde", "since") is None:
        return None
    day = _day(reader)
    if day is None:
        reader.at = start
        return None
    return Since(day)


def _one_day(reader: _Reader) -> Day | None:
    """A day alone: "ayer", "el lunes", "del 15", "December 15th"."""
    if reader.take("del") is not None:
        return _day(reader, led=True)
    return _day(reader)


def read_span(text: str) -> SaidSpan | None:
    """What `text` says as a span of days, or None when it is not one, every word of it
    read: a day ("ayer", "el lunes"), a week or month ("esta semana", "last month"),
    since a day, between two, or the last days up to now."""
    words = tokens(text)
    reads: tuple[Callable[[_Reader], SaidSpan | None], ...] = (
        _stretch,
        _lately,
        _between,
        _since,
        _one_day,
    )
    for read in reads:
        reader = _Reader(words)
        _ = reader.take(*_LEADS)
        found = read(reader)
        if found is not None and reader.done():
            return found
    return None


def says_date(text: str, *, span: bool, repeat: bool = False) -> bool:
    """Whether `text`, every word of it, says a moment, or with `span` a span; with
    `repeat`, how often too (D-208)."""
    if (read_span(text) if span else read_moment(text)) is not None:
        return True
    return repeat and read_repeat(text) is not None


# --- how often (D-208) ---------------------------------------------------------------------


class Every(StrEnum):
    """What a repeat counts in."""

    DAYS = "days"
    WEEKS = "weeks"
    MONTHS = "months"
    YEARS = "years"


STEP_LIMITS: Mapping[Every, int] = {
    Every.DAYS: 365,
    Every.WEEKS: 52,
    Every.MONTHS: 12,
    Every.YEARS: 1,
}
"""The most of its unit a repeat steps by: none is longer than a year, as no due time is
further away (D-200)."""
WORKDAYS = frozenset(range(5))
"""Monday to Friday: "los días laborables", "weekdays"."""
WEEKEND = frozenset({5, 6})


@dataclass(frozen=True, slots=True)
class SaidRepeat:
    """How often, as said: every `step` of `every`, on `weekdays` (weeks) or on `day`
    (months; with its month, years), at a clock time or a part of the day, or neither."""

    every: Every
    step: int = 1
    weekdays: frozenset[int] = frozenset()
    day: OfMonth | None = None
    clock: Clock | None = None
    period: Period | None = None


type _Sets = tuple[tuple[tuple[str, ...], frozenset[int]], ...]

_PLURAL_WEEKDAYS: Mapping[str, int] = {
    **{name: n for n, name in enumerate(("lunes", "martes", "miercoles", "jueves", "viernes"))},
    "sabados": 5,
    "domingos": 6,
}
_EN_PLURAL_WEEKDAYS: Mapping[str, int] = {
    f"{name}s": n
    for n, name in enumerate(
        ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    )
}
_ANY_WEEKDAY: Mapping[str, int] = {**_WEEKDAYS, **_PLURAL_WEEKDAYS, **_EN_PLURAL_WEEKDAYS}
_ONE_UNIT: Mapping[str, Every] = {
    "dia": Every.DAYS,
    "semana": Every.WEEKS,
    "mes": Every.MONTHS,
    "ano": Every.YEARS,
    "day": Every.DAYS,
    "week": Every.WEEKS,
    "month": Every.MONTHS,
    "year": Every.YEARS,
}
_MANY_UNITS: Mapping[str, Every] = {
    "dias": Every.DAYS,
    "semanas": Every.WEEKS,
    "meses": Every.MONTHS,
    "anos": Every.YEARS,
    "days": Every.DAYS,
    "weeks": Every.WEEKS,
    "months": Every.MONTHS,
    "years": Every.YEARS,
}
_ADVERBS: Mapping[str, Every] = {
    "diario": Every.DAYS,
    "diariamente": Every.DAYS,
    "everyday": Every.DAYS,
    "daily": Every.DAYS,
    "semanalmente": Every.WEEKS,
    "weekly": Every.WEEKS,
    "mensualmente": Every.MONTHS,
    "monthly": Every.MONTHS,
    "anualmente": Every.YEARS,
    "yearly": Every.YEARS,
    "annually": Every.YEARS,
}
_EVERY_PERIOD: Mapping[str, Period] = {
    "manana": Period.MORNING,
    "tarde": Period.AFTERNOON,
    "noche": Period.NIGHT,
    **_PERIODS_EN,
}
_ALL_PERIODS: Mapping[str, Period] = {
    "mananas": Period.MORNING,
    "tardes": Period.AFTERNOON,
    "noches": Period.NIGHT,
}
_SETS_ALONE: _Sets = (
    (("entre", "semana"), WORKDAYS),
    (("de", "lunes", "a", "viernes"), WORKDAYS),
    (("from", "monday", "to", "friday"), WORKDAYS),
    (("monday", "to", "friday"), WORKDAYS),
    (("monday", "through", "friday"), WORKDAYS),
    (("weekdays",), WORKDAYS),
    (("workdays",), WORKDAYS),
    (("weekends",), WEEKEND),
)
"""Sets of weekdays said with no "every" before them: "entre semana", "on weekdays"."""
_SETS_ONE: _Sets = (
    (("dia", "laborable"), WORKDAYS),
    (("dia", "habil"), WORKDAYS),
    (("dia", "de", "semana"), WORKDAYS),
    (("weekday",), WORKDAYS),
    (("workday",), WORKDAYS),
    (("working", "day"), WORKDAYS),
    (("fin", "de", "semana"), WEEKEND),
    (("weekend",), WEEKEND),
)
"""Sets of weekdays said after "cada" / "every"."""
_SETS_MANY: _Sets = (
    (("dias", "laborables"), WORKDAYS),
    (("dias", "habiles"), WORKDAYS),
    (("dias", "de", "semana"), WORKDAYS),
    (("dias", "entre", "semana"), WORKDAYS),
    (("fines", "de", "semana"), WEEKEND),
)
"""Sets of weekdays said after "todos los" / "los"."""


def _weekday_list(reader: _Reader, names: Mapping[str, int]) -> frozenset[int] | None:
    """ "Lunes y jueves", "lunes, miércoles y viernes", "monday and thursday"."""
    found: set[int] = set()
    while (word := reader.peek()) is not None and word in names:
        reader.at += 1
        found.add(names[word])
        if reader.peek() in {"y", "e", "and"} and reader.peek(1) in names:
            reader.at += 1
    return frozenset(found) or None


def _set_of(reader: _Reader, sets: _Sets) -> frozenset[int] | None:
    for words, days in sets:
        if reader.phrase(*words):
            return days
    return None


def _after_every(reader: _Reader) -> SaidRepeat | None:  # noqa: PLR0911 - one return per way "every" goes on
    """What follows "cada" / "every": "día", "dos semanas", "other week", "martes y
    jueves", "día laborable", "mañana", "25 de diciembre", "día 5", "5th"."""
    if (day := reader.attempt(lambda: _of_month(reader))) is not None:
        return SaidRepeat(Every.MONTHS if day.month is None else Every.YEARS, day=day)
    if (days := _set_of(reader, _SETS_ONE)) is not None:
        return SaidRepeat(Every.WEEKS, weekdays=days)
    step = 2 if reader.take("other") is not None else None
    if step is None and (many := reader.attempt(lambda: _many(reader))) is not None:
        return many
    word = reader.take()
    if word is None:
        return None
    if word in _ONE_UNIT:
        return SaidRepeat(_ONE_UNIT[word], step or 1)
    if word in _EVERY_PERIOD and step is None:
        return SaidRepeat(Every.DAYS, period=_EVERY_PERIOD[word])
    if word in _WEEKDAYS:
        reader.at -= 1
        weekdays = _weekday_list(reader, _WEEKDAYS)
        return None if weekdays is None else SaidRepeat(Every.WEEKS, step or 1, weekdays)
    return None


def _many(reader: _Reader) -> SaidRepeat | None:
    """ "Dos semanas", "3 days": a step and its unit."""
    step = _number(reader, 999)
    word = reader.take()
    if step is None or word is None or word not in _MANY_UNITS:
        return None
    return SaidRepeat(_MANY_UNITS[word], step)


def _after_all(reader: _Reader) -> SaidRepeat | None:
    """What follows "todos los" / "todas las": "días", "días laborables", "meses",
    "martes", "mañanas"."""
    if (days := _set_of(reader, _SETS_MANY)) is not None:
        return SaidRepeat(Every.WEEKS, weekdays=days)
    if (weekdays := _weekday_list(reader, _PLURAL_WEEKDAYS)) is not None:
        return SaidRepeat(Every.WEEKS, weekdays=weekdays)
    word = reader.take()
    if word is not None and word in _MANY_UNITS:
        return SaidRepeat(_MANY_UNITS[word])
    if word is not None and word in _ALL_PERIODS:
        return SaidRepeat(Every.DAYS, period=_ALL_PERIODS[word])
    return None


def _how_often(reader: _Reader) -> SaidRepeat | None:  # noqa: PLR0911 - one return per way a repeat opens
    """The words that make it a repeat: "cada martes", "todos los días", "los días
    laborables", "entre semana", "a diario", "de cada mes", "every other week",
    "mondays", "on weekdays", "daily"."""
    if (days := _set_of(reader, _SETS_ALONE)) is not None:
        return SaidRepeat(Every.WEEKS, weekdays=days)
    if reader.phrase("a", "diario"):
        return SaidRepeat(Every.DAYS)
    if reader.phrase("dia", "por", "medio") or reader.phrase("un", "dia", "si", "y", "otro", "no"):
        return SaidRepeat(Every.DAYS, 2)
    if (word := reader.peek()) is not None and word in _ADVERBS:
        reader.at += 1
        return SaidRepeat(_ADVERBS[word])
    if (weekdays := _weekday_list(reader, _EN_PLURAL_WEEKDAYS)) is not None:
        return SaidRepeat(Every.WEEKS, weekdays=weekdays)
    _ = reader.take("de", "del", "of")
    if reader.take("cada", "every", "each") is not None:
        return _after_every(reader)
    if reader.phrase("todos", "los") or reader.phrase("todas", "las"):
        return _after_all(reader)
    if reader.take("los", "las") is not None:
        if (days := _set_of(reader, _SETS_MANY)) is not None:
            return SaidRepeat(Every.WEEKS, weekdays=days)
        weekdays = _weekday_list(reader, _PLURAL_WEEKDAYS)
        return None if weekdays is None else SaidRepeat(Every.WEEKS, weekdays=weekdays)
    return None


def _weekday_set(reader: _Reader) -> frozenset[int] | None:
    """The weekdays a repeat of weeks falls on, said apart: "el lunes", "los martes y
    jueves", "on monday"."""
    _ = reader.take("el", "los", "las", "on")
    return _weekday_list(reader, _ANY_WEEKDAY)


@final
class _RepeatParts:
    """The parts of a repeat read so far, each once."""

    __slots__ = ("clock", "core", "day", "period", "weekdays")

    def __init__(self) -> None:
        self.core: SaidRepeat | None = None
        self.clock: Clock | None = None
        self.period: Period | None = None
        self.day: OfMonth | None = None
        self.weekdays: frozenset[int] | None = None

    def read(self, reader: _Reader) -> bool:  # noqa: PLR0911 - one return per part
        """Whether a part not read yet was read at the cursor."""
        if self.core is None and (core := reader.attempt(lambda: _how_often(reader))) is not None:
            self.core = core
            return True
        if self.clock is None and (clock := reader.attempt(lambda: _clock(reader))) is not None:
            self.clock = clock
            return True
        if self.period is None and (found := reader.attempt(lambda: _period(reader))) is not None:
            period, today = found
            if today:
                return False
            self.period = period
            return True
        if self.day is None and (day := reader.attempt(lambda: _of_month(reader))) is not None:
            self.day = day
            return True
        if self.weekdays is None and (days := reader.attempt(lambda: _weekday_set(reader))):
            self.weekdays = days
            return True
        return False

    def repeat(self) -> SaidRepeat | None:  # noqa: PLR0911 - one return per part that cannot go with the rest
        """The repeat the parts say together, None when they say none or clash."""
        core = self.core
        if core is None or not 1 <= core.step <= STEP_LIMITS[core.every]:
            return None
        weekdays, day, period, clock = core.weekdays, core.day, core.period, self.clock
        if self.weekdays is not None:
            if core.every is not Every.WEEKS or weekdays:
                return None
            weekdays = self.weekdays
        if self.day is not None:
            if day is not None:
                return None
            day = self.day
        if day is not None and (
            day.year is not None
            or core.every not in {Every.MONTHS, Every.YEARS}
            or (core.every is Every.MONTHS) != (day.month is None)
        ):
            return None
        if self.period is not None:
            if period is not None:
                return None
            period = self.period
        if clock is not None and period is not None:
            half = Half.AM if period is Period.MORNING else Half.PM
            if clock.half not in {None, half} or clock.hour == 0 or clock.hour > 12:
                return None
            clock, period = Clock(clock.hour, clock.minute, half), None
        return SaidRepeat(core.every, core.step, weekdays, day, clock, period)


def read_repeat(text: str) -> SaidRepeat | None:
    """How often `text` says something comes back, or None when it says no repeat,
    every word of it read: "cada martes a las 8", "todos los días", "cada mes el 5",
    "los días laborables", "cada dos semanas", "every monday at 9", "every other day",
    "on the 5th of every month"."""
    reader = _Reader(tokens(text))
    parts = _RepeatParts()
    while not reader.done():
        if parts.read(reader):
            continue
        mark = reader.at
        if reader.take(*_LEADS) is None or not parts.read(reader):
            reader.at = mark
            return None
    return parts.repeat()


# --- resolving -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Moment:
    """A day, and the time on it when one was said or follows from what was."""

    day: date
    at: time | None = None


@dataclass(frozen=True, slots=True)
class Days:
    """The days from `first` to `last`, both in, in the user's zone."""

    first: date
    last: date


def moment(said: SaidMoment, now: datetime) -> Moment:
    """When `said` is, from `now`, leaning forward: a weekday is the next one after
    today, a date gone by this year is next year's, "el 15" gone by this month is next
    month's. An hour from 1 to 11 with no part of the day, said with no day or today,
    is the sooner of h and h+12 to come, tomorrow's too when no day was said; on
    another day 7 to 11 is the morning, 12 noon and 1 to 6 the afternoon (D-200).

    Raises `DateError` for an hour already gone today, said with today."""
    today = now.date()
    if said.length is not None:
        due = now + said.length.amount * _UNIT_SPAN[said.length.unit]
        return Moment(due.date(), due.timetz().replace(tzinfo=None))
    if said.clock is None:
        if said.day is None:
            if said.period is None:
                msg = "nothing was said of when"
                raise DateError(msg)
            return _soonest([PERIOD_TIMES[said.period]], now, tomorrow_too=True)
        on = _ahead(said.day, today)
        return Moment(on, None if said.period is None else PERIOD_TIMES[said.period])
    clock = said.clock
    if said.day is None or said.day == Relative(0):
        hours = (
            [clock.hour, clock.hour + 12]
            if clock.half is None and 1 <= clock.hour <= 11
            else [_twelve(clock.hour, clock.half)]
        )
        times = [time(hour, clock.minute) for hour in hours]
        return _soonest(times, now, tomorrow_too=said.day is None)
    hour = _twelve(clock.hour, clock.half) if clock.half is not None else _another_day(clock.hour)
    return Moment(_ahead(said.day, today), time(hour, clock.minute))


def _soonest(times: list[time], now: datetime, *, tomorrow_too: bool) -> Moment:
    today = now.date()
    days = [today, today + timedelta(days=1)] if tomorrow_too else [today]
    upcoming = sorted(
        (day, at) for day in days for at in times if datetime.combine(day, at, now.tzinfo) > now
    )
    if not upcoming:
        msg = "that time has already passed"
        raise DateError(msg)
    day, at = upcoming[0]
    return Moment(day, at)


def _twelve(hour: int, half: Half | None) -> int:
    """`hour` in the twelve hours `half` names; as said when it names none, or past 12."""
    if half is None or hour > 12:
        return hour
    if half is Half.AM:
        return 0 if hour == 12 else hour
    return 12 if hour == 12 else hour + 12


def _another_day(hour: int) -> int:
    """A bare hour on another day: 7 to 11 the morning's, 12 noon, 1 to 6 the
    afternoon's, as people make appointments; 0 and 13 to 23 as said."""
    return hour + 12 if 1 <= hour <= 6 else hour


def _ahead(day: Day, today: date) -> date:
    """`day`, on or after today: a weekday strictly after, as D-200 has it ("el viernes"
    said on a Friday is next week's)."""
    match day:
        case Relative(days=days):
            return today + timedelta(days=days)
        case Weekday(weekday=weekday):
            return today + timedelta(days=(weekday - today.weekday()) % 7 or 7)
        case MonthEnd():
            return _month_last(today.year, today.month)
        case OfMonth(day=d, month=None, year=None):
            return _next_month_day(d, today)
        case OfMonth(day=d, month=int(month), year=None):
            return _next_year_day(d, month, today)
        case OfMonth(day=d, month=month, year=int(year)):
            return _exact(year, month or today.month, d)
        case OfMonth():
            msg = "a year was said without a month"
            raise DateError(msg)


def _behind(day: Day, today: date) -> date:
    """`day`, on or before today, but one said as upcoming: a weekday is this week's
    or the last one, today's itself; "el 15" this month's or last month's."""
    match day:
        case Weekday(weekday=weekday, upcoming=True):
            return today + timedelta(days=(weekday - today.weekday()) % 7 or 7)
        case Weekday(weekday=weekday):
            return today - timedelta(days=(today.weekday() - weekday) % 7)
        case OfMonth(day=d, month=None, year=None):
            for back in range(12):
                year, month = _months_back(today, back)
                if d <= calendar.monthrange(year, month)[1] and date(year, month, d) <= today:
                    return date(year, month, d)
            msg = f"no month has a day {d}"
            raise DateError(msg)
        case OfMonth(day=d, month=int(month), year=None):
            for year in range(today.year, today.year - 8, -1):
                if d <= calendar.monthrange(year, month)[1] and date(year, month, d) <= today:
                    return date(year, month, d)
            msg = f"no {d}/{month} in the last years"
            raise DateError(msg)
        case _:
            return _ahead(day, today)


def _months_back(today: date, back: int) -> tuple[int, int]:
    index = today.year * 12 + today.month - 1 - back
    return index // 12, index % 12 + 1


def _month_last(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _exact(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError as error:
        msg = f"{year}-{month:02d} has no day {day}"
        raise DateError(msg) from error


def _next_month_day(day: int, today: date) -> date:
    """The next `day` of a month on or after today: "el 31" said in November is
    December's."""
    for ahead in range(13):
        index = today.year * 12 + today.month - 1 + ahead
        year, month = index // 12, index % 12 + 1
        if day <= calendar.monthrange(year, month)[1] and date(year, month, day) >= today:
            return date(year, month, day)
    msg = f"no month has a day {day}"
    raise DateError(msg)


def _next_year_day(day: int, month: int, today: date) -> date:
    """The `day` of `month` on or after today: gone by this year, next year's; the 29th
    of February, the next year that has one."""
    for year in range(today.year, today.year + 9):
        if day <= calendar.monthrange(year, month)[1] and date(year, month, day) >= today:
            return date(year, month, day)
    msg = f"no {day}/{month} in the next years"
    raise DateError(msg)


def span(said: SaidSpan, now: datetime) -> Days:
    """The days `said` covers, from `now`, leaning back: "el lunes" is this week's or the
    last one, "el 15 de diciembre" this year's or last year's, a stretch up to today.

    Raises `DateError` when its first day comes after its last."""
    today = now.date()
    monday = today - timedelta(days=today.weekday())
    match said:
        case Stretch.THIS_WEEK:
            days = Days(monday, today)
        case Stretch.LAST_WEEK:
            days = Days(monday - timedelta(weeks=1), monday - timedelta(days=1))
        case Stretch.THIS_MONTH:
            days = Days(today.replace(day=1), today)
        case Stretch.LAST_MONTH:
            last = today.replace(day=1) - timedelta(days=1)
            days = Days(last.replace(day=1), last)
        case Since(day=day):
            days = Days(_behind(day, today), today)
        case Lately(length=length):
            back = length.amount * _UNIT_SPAN[length.unit]
            days = Days(today - back + timedelta(days=1), today)
        case Between(first=first, last=last):
            start = _behind(first, today)
            days = Days(start, _onward(last, start, today))
        case _:
            one = _behind(said, today)
            days = Days(one, one)
    if days.first > days.last:
        msg = "the span ends before it begins"
        raise DateError(msg)
    return days


def _onward(day: Day, start: date, today: date) -> date:
    """A range's last day, on or after its first: "del lunes al miércoles" said on a
    Tuesday is last Monday to the Wednesday after it."""
    match day:
        case Weekday(weekday=weekday):
            return start + timedelta(days=(weekday - start.weekday()) % 7)
        case OfMonth(month=None, year=None):
            return _next_month_day(day.day, start)
        case OfMonth(day=d, month=int(month), year=None):
            return _next_year_day(d, month, start)
        case Relative(days=days):
            return today + timedelta(days=days)
        case _:
            return _ahead(day, start)


# --- finding a date in what was said -------------------------------------------------------


_WORD = re.compile(r"\S+")
_EDGES = " \t\n.,;:!?¡¿…\"'«»“”"
_LONGEST = 12
"""The most words a date is said in: "el próximo lunes a las tres y media de la tarde"."""


def date_spans(text: str) -> list[tuple[int, int]]:
    """Where in `text` a date is said, as character spans, word aligned: every run of
    words that reads as a moment, a span or a repeat (D-208), the longest first, then
    from the end."""
    words = [(m.start(), m.end()) for m in _WORD.finditer(text)]
    found: list[tuple[int, int]] = []
    for first in range(len(words)):
        for last in range(first, min(len(words), first + _LONGEST)):
            start, end = words[first][0], words[last][1]
            phrase = text[start:end].strip(_EDGES)
            if phrase and (
                read_moment(phrase) is not None
                or read_span(phrase) is not None
                or read_repeat(phrase) is not None
            ):
                found.append((start, end))
    return sorted(found, key=lambda s: (-(s[1] - s[0]), -s[0]))


_BINDING = frozenset(
    {
        "a",
        "al",
        "de",
        "del",
        "el",
        "la",
        "las",
        "los",
        "en",
        "por",
        "con",
        "y",
        "o",
        "que",
        "the",
        "of",
        "to",
        "at",
        "in",
        "for",
        "on",
        "and",
        "or",
        "an",
        "cada",
        "every",
        "each",
    }
)
"""Words a title does not end in: what follows them is part of it ("ver la película del
viernes"), or a repeat not read ("cada tres martes")."""


def trailing_date(text: str, *, repeat: bool = False) -> tuple[str, str] | None:
    """`text` as a title and the moment said at its end ("pagar la luz el 15" →
    "pagar la luz", "el 15"), or with `repeat` how often (D-208), the longest that
    reads; None when no moment ends it, it is all a moment, or the title before it ends
    in a word that binds it, which makes the date part of the title."""
    words = [(m.start(), m.end()) for m in _WORD.finditer(text)]
    for first in range(1, len(words)):
        start = words[first][0]
        phrase = text[start:].strip(_EDGES)
        if not phrase or not says_date(phrase, span=False, repeat=repeat):
            continue
        title = text[:start].strip(_EDGES)
        last = tokens(title)
        if not last or last[-1] in _BINDING:
            return None
        return title, phrase
    return None


# --- a span as a tool's query ----------------------------------------------------------


_QUERY_FIELD = re.compile(r"\{([^{}]*)\}")
QUERY_FIELDS = frozenset({"hours", "days", "date"})
"""What a span's query may say of each end, all from its dates, none from its words:
how many whole hours or days ago it is, or the day as `2026-12-04`."""
QUERY_LIMIT = 200


@dataclass(frozen=True, slots=True, kw_only=True)
class SpanQuery:
    """How a span is written as a tool's argument (D-205): `since`, with its first day's
    start, and `before`, added when the span ends before now, with the start of the day
    after its last. Each says `{hours}`, `{days}` or `{date}` of that end: never the
    words said, so nothing spoken reaches the tool's own syntax."""

    since: str
    before: str = ""

    def problems(self) -> list[str]:
        problems: list[str] = []
        for where, form in (("since", self.since), ("before", self.before)):
            fields = [str(found.group(1)) for found in _QUERY_FIELD.finditer(form)]
            if where == "since" and not fields:
                problems.append("query.since: says no {hours}, {days} or {date}")
            problems.extend(
                f"query.{where}: {{{name}}} is none of {', '.join(sorted(QUERY_FIELDS))}"
                for name in fields
                if name not in QUERY_FIELDS
            )
            if len(form) > QUERY_LIMIT:
                problems.append(f"query.{where}: more than {QUERY_LIMIT} characters")
        return problems


def query_text(query: SpanQuery, days: Days, now: datetime) -> str:
    """`days` written as `query` says, measured from `now`: the hours and days since its
    start rounded up, so its first day is all in; those since its end rounded down, so
    its last day is all in too.

    Raises `DateError` for a span that begins after now: nothing has come in yet."""
    start = datetime.combine(days.first, time(0, 0), now.tzinfo)
    end = datetime.combine(days.last + timedelta(days=1), time(0, 0), now.tzinfo)
    if start > now:
        msg = "that span has not begun yet"
        raise DateError(msg)
    since = _filled(query.since, start, now, up=True)
    if end >= now or not query.before:
        return since
    return since + _filled(query.before, end, now, up=False)


def _filled(form: str, at: datetime, now: datetime, *, up: bool) -> str:
    seconds = (now - at).total_seconds()
    hours, days = seconds / 3600, seconds / 86400
    values = {
        "hours": str(math.ceil(hours) if up else math.floor(hours)),
        "days": str(math.ceil(days) if up else math.floor(days)),
        "date": at.date().isoformat(),
    }
    return _QUERY_FIELD.sub(lambda found: values[str(found.group(1))], form)
