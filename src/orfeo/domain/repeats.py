"""Recurring to-dos (D-208): how often one comes back, kept with it, and when its next
time is. A small closed set: every N days, every N weeks on given weekdays, every N
months on a day, every year on a date; each at one hour of the day.

Pure: time is always passed in, in the zone the user lives in, and every day and hour
is that zone's. A day of the month a month lacks is that month's last day, so "cada mes
el 31" is the 30th in April and the 29th of February the 28th in a common year.
"""

import calendar
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from orfeo.domain.dates import (
    PERIOD_TIMES,
    STEP_LIMITS,
    WEEKEND,
    WORKDAYS,
    Every,
    Half,
    Period,
    SaidRepeat,
)
from orfeo.domain.errors import OrfeoError
from orfeo.domain.language import Language

DEFAULT_TIME = PERIOD_TIMES[Period.MORNING]
"""The hour of a repeat said without one: "todos los días" is every day at nine, as a
day said alone is (D-200)."""
LOOKAHEAD = timedelta(days=2 * 366 + 7)
"""How far a next time is looked for: further than any step allowed, so one is found."""


class RepeatError(OrfeoError):
    """A repeat that breaks its invariants, or a stored one that cannot be read."""


@dataclass(frozen=True, slots=True)
class Recurrence:
    """How often a to-do comes back: on the days `every` and `step` count from `start`
    (its first time, the anchor of a step over one), at `at`. Weeks fall on `weekdays`
    (Monday 0); months on `day`; years on `day` of `month`."""

    every: Every
    step: int
    at: time
    start: date
    weekdays: frozenset[int] = field(default_factory=frozenset[int])
    day: int | None = None
    month: int | None = None

    def __post_init__(self) -> None:
        if problems := self.problems():
            raise RepeatError("; ".join(problems))

    def problems(self) -> list[str]:
        problems: list[str] = []
        if not 1 <= self.step <= STEP_LIMITS[self.every]:
            problems.append(f"step must be 1 to {STEP_LIMITS[self.every]} for {self.every}")
        if self.at.tzinfo is not None or self.at.second or self.at.microsecond:
            problems.append("at: an hour and minute of the day, without a zone")
        weeks = self.every is Every.WEEKS
        if weeks and (not self.weekdays or not self.weekdays <= frozenset(range(7))):
            problems.append("weekdays: weeks fall on one or more days, Monday 0 to Sunday 6")
        if not weeks and self.weekdays:
            problems.append("weekdays: only weeks fall on weekdays")
        match self.every:
            case Every.MONTHS:
                if self.day is None or not 1 <= self.day <= 31 or self.month is not None:
                    problems.append("day: months fall on a day 1 to 31, and no month")
            case Every.YEARS:
                if (
                    self.day is None
                    or self.month is None
                    or not 1 <= self.month <= 12
                    or not 1 <= self.day <= calendar.monthrange(2024, self.month)[1]
                ):
                    problems.append("day, month: years fall on a date of the calendar")
            case Every.DAYS | Every.WEEKS:
                if self.day is not None or self.month is not None:
                    problems.append("day, month: only months and years fall on a day")
        if not problems and not self.on(self.start):
            problems.append("start: its first time must be one of its days")
        return problems

    def on(self, day: date) -> bool:
        """Whether `day` is one of its days."""
        match self.every:
            case Every.DAYS:
                return (day - self.start).days % self.step == 0
            case Every.WEEKS:
                weeks = (_monday(day) - _monday(self.start)).days // 7
                return day.weekday() in self.weekdays and weeks % self.step == 0
            case Every.MONTHS:
                months = (day.year - self.start.year) * 12 + day.month - self.start.month
                return months % self.step == 0 and day.day == _clamped(day, self.day or 1)
            case Every.YEARS:
                return day.month == self.month and day.day == _clamped(day, self.day or 1)

    def after(self, moment: datetime) -> datetime:
        """Its first time strictly after `moment`, in `moment`'s zone."""
        day = moment.date()
        for _ in range(LOOKAHEAD.days):
            if self.on(day) and (found := datetime.combine(day, self.at, moment.tzinfo)) > moment:
                return found
            day += timedelta(days=1)
        msg = "no next time within two years"  # unreachable: every step is under a year
        raise RepeatError(msg)

    def latest(self, since: datetime, until: datetime) -> datetime | None:
        """Its last time after `since` and no later than `until`, in `until`'s zone; None
        when there is none between them."""
        day = until.date()
        first = max(since.astimezone(until.tzinfo).date(), day - LOOKAHEAD)
        while day >= first:
            at = datetime.combine(day, self.at, until.tzinfo)
            if self.on(day) and since < at <= until:
                return at
            day -= timedelta(days=1)
        return None

    def stored(self) -> str:
        """It as the store keeps it: `weeks/2/0,3/-/-/08:00/2026-12-07`."""
        return "/".join(
            (
                self.every.value,
                str(self.step),
                ",".join(str(d) for d in sorted(self.weekdays)) or "-",
                "-" if self.day is None else str(self.day),
                "-" if self.month is None else str(self.month),
                f"{self.at.hour:02d}:{self.at.minute:02d}",
                self.start.isoformat(),
            )
        )


_STORED = re.compile(
    r"(days|weeks|months|years)/(\d{1,3})/([0-6](?:,[0-6]){0,6}|-)/(\d{1,2}|-)/(\d{1,2}|-)"
    + r"/(\d\d):(\d\d)/(\d{4}-\d\d-\d\d)"
)


def stored_recurrence(text: str) -> Recurrence:
    """A repeat as `Recurrence.stored` wrote it. Raises `RepeatError` for anything else."""
    found = _STORED.fullmatch(text)
    if found is None:
        msg = "not a repeat as the store keeps one"
        raise RepeatError(msg)
    every, step, weekdays, day, month, hour, minute, start = found.groups()
    try:
        return Recurrence(
            Every(every),
            int(step),
            time(int(hour), int(minute)),
            date.fromisoformat(start),
            frozenset(int(d) for d in weekdays.split(",")) if weekdays != "-" else frozenset(),
            None if day == "-" else int(day),
            None if month == "-" else int(month),
        )
    except ValueError as error:
        msg = f"a repeat whose hour or start is no date ({type(error).__name__})"
        raise RepeatError(msg) from error


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _clamped(day: date, wanted: int) -> int:
    """`wanted`, or the last day of `day`'s month when it has fewer."""
    return min(wanted, calendar.monthrange(day.year, day.month)[1])


# --- from what was said ------------------------------------------------------------------


def recurrence(said: SaidRepeat, now: datetime) -> tuple[Recurrence, datetime]:
    """The repeat `said` names, and its first time: the soonest of its days, from today,
    whose hour is still to come. What was left unsaid is its first time's: "cada semana"
    falls on that weekday, "cada mes" on that day of the month."""
    at = _hour(said)
    weekdays, day, month = said.weekdays, None, None
    if said.day is not None:
        day, month = said.day.day, said.day.month
    first = _first(said, at, now)
    if said.every is Every.WEEKS and not weekdays:
        weekdays = frozenset({first.weekday()})
    if said.every in {Every.MONTHS, Every.YEARS} and day is None:
        day = first.day
    if said.every is Every.YEARS and month is None:
        month = first.month
    rule = Recurrence(said.every, said.step, at, first.date(), weekdays, day, month)
    return rule, first


def _hour(said: SaidRepeat) -> time:
    """The hour it falls at: as said, a bare 1 to 6 the afternoon's and 7 to 11 the
    morning's, as on any day but today (D-200); a part of the day's hour (D-205); else
    nine."""
    clock = said.clock
    if clock is None:
        return DEFAULT_TIME if said.period is None else PERIOD_TIMES[said.period]
    hour = clock.hour
    if clock.half is Half.AM and hour == 12:
        hour = 0
    elif (clock.half is Half.PM and hour < 12) or (clock.half is None and 1 <= hour <= 6):
        hour += 12
    return time(hour, clock.minute)


def _first(said: SaidRepeat, at: time, now: datetime) -> datetime:
    """The soonest of the days `said` names, any day where it names none."""
    weekdays = said.weekdays
    day = None if said.day is None else said.day.day
    month = None if said.day is None else said.day.month
    on = now.date()
    for _ in range(LOOKAHEAD.days):
        fits = (
            (not weekdays or on.weekday() in weekdays)
            and (day is None or on.day == _clamped(on, day))
            and (month is None or on.month == month)
        )
        if fits and (found := datetime.combine(on, at, now.tzinfo)) > now:
            return found
        on += timedelta(days=1)
    msg = "no first time within two years"  # unreachable: every day said comes in a year
    raise RepeatError(msg)


# --- what is said ------------------------------------------------------------------------

_DAYS_ES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_PLURAL_ES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos")
_DAYS_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS_ES = (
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
)
_MONTHS_EN = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_UNITS: Mapping[tuple[Every, Language], tuple[str, str]] = {
    (Every.DAYS, Language.ES): ("día", "días"),
    (Every.WEEKS, Language.ES): ("semana", "semanas"),
    (Every.MONTHS, Language.ES): ("mes", "meses"),
    (Every.YEARS, Language.ES): ("año", "años"),
    (Every.DAYS, Language.EN): ("day", "days"),
    (Every.WEEKS, Language.EN): ("week", "weeks"),
    (Every.MONTHS, Language.EN): ("month", "months"),
    (Every.YEARS, Language.EN): ("year", "years"),
}


def repeat_text(rule: Recurrence, language: Language, *, hour: bool = True) -> str:
    """How often, as said back: "cada martes a las 8:00", "los días laborables",
    "cada 2 semanas, los lunes", "every month on the 5th at 9:00"; without the hour
    with `hour` false, as a list shows it beside the due time."""
    said = _how_often_es(rule) if language is Language.ES else _how_often_en(rule)
    if not hour:
        return said
    clock = f"{rule.at.hour}:{rule.at.minute:02d}"
    if language is Language.ES:
        return f"{said} {'a la' if rule.at.hour == 1 else 'a las'} {clock}"
    return f"{said} at {clock}"


def _how_often_es(rule: Recurrence) -> str:
    one, many = _UNITS[rule.every, Language.ES]
    every = f"cada {one}" if rule.step == 1 else f"cada {rule.step} {many}"
    match rule.every:
        case Every.DAYS:
            return "todos los días" if rule.step == 1 else every
        case Every.WEEKS:
            days = _weekdays_es(rule.weekdays, single=rule.step == 1)
            return days if rule.step == 1 else f"{every}, {days}"
        case Every.MONTHS:
            return f"{every} el {rule.day}"
        case Every.YEARS:
            return f"{every} el {rule.day} de {_MONTHS_ES[(rule.month or 1) - 1]}"


def _weekdays_es(weekdays: frozenset[int], *, single: bool) -> str:
    if weekdays == WORKDAYS:
        return "los días laborables"
    if weekdays == WEEKEND:
        return "los fines de semana"
    if len(weekdays) == 1 and single:
        return f"cada {_DAYS_ES[next(iter(weekdays))]}"
    return "los " + _joined([_PLURAL_ES[d] for d in sorted(weekdays)], "y")


def _how_often_en(rule: Recurrence) -> str:
    one, many = _UNITS[rule.every, Language.EN]
    every = f"every {one}" if rule.step == 1 else f"every {rule.step} {many}"
    match rule.every:
        case Every.DAYS:
            return every
        case Every.WEEKS:
            if rule.weekdays == WORKDAYS:
                days = "every weekday"
            elif rule.weekdays == WEEKEND:
                days = "every weekend"
            else:
                days = "every " + _joined([_DAYS_EN[d] for d in sorted(rule.weekdays)], "and")
            return days if rule.step == 1 else f"{every}, {days.removeprefix('every ')}"
        case Every.MONTHS:
            return f"{every} on the {_ordinal(rule.day or 1)}"
        case Every.YEARS:
            month = _MONTHS_EN[(rule.month or 1) - 1]
            return f"{every} on {month} {_ordinal(rule.day or 1)}"


def _joined(words: list[str], conjunction: str) -> str:
    if len(words) == 1:
        return words[0]
    return f"{', '.join(words[:-1])} {conjunction} {words[-1]}"


def _ordinal(day: int) -> str:
    if 10 < day % 100 < 14:
        return f"{day}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"
