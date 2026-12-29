"""When a to-do is due, as said: "mañana a las nueve", "el viernes a las 3", "en dos
horas", "el 15 de diciembre" (D-200, D-205). One `date` slot by name, `when`, as a
timer's slots are (D-085), so a plugin's phrasing cannot leave out what the executor
reads.

Pure: `now` is always passed in, in the zone the user lives in, and every day and hour
is that zone's.
"""

from collections.abc import Mapping
from datetime import datetime, time, timedelta

from orfeo.domain.dates import DateError, moment, read_moment, read_repeat
from orfeo.domain.errors import OrfeoError
from orfeo.domain.language import Language
from orfeo.domain.repeats import Recurrence, recurrence
from orfeo.domain.slots import DateSlot, SlotSpec, SlotValue

WHEN_SLOT = "when"
"""The moment a to-do is due or put off to, as said: a `date` slot (D-205)."""
DUE_SLOTS = frozenset({WHEN_SLOT})

FURTHEST = timedelta(days=366)
"""The furthest a due time may be: a year on is a calendar's job."""
DEFAULT_TIME = time(9, 0)
"""The hour of a day said without one: "mañana" is tomorrow at nine."""


class DueError(OrfeoError):
    """A due time that cannot be: already past, too far, or today without an hour."""


def says_due(slots: Mapping[str, SlotValue]) -> bool:
    """Whether a match said when."""
    return WHEN_SLOT in slots


def due_from(
    slots: Mapping[str, SlotValue], now: datetime, keep: time | None = None
) -> datetime | None:
    """The time the `when` slot of a match names, None when none was said. A day said
    without an hour is at `keep`, the hour of the to-do being put off, so "muévelo al
    viernes" moves only its day; else, or for a new to-do, at 9:00 (D-200).

    Raises `DueError` when it is already past, more than `FURTHEST` away, or today
    with no hour said or kept ("hoy" alone)."""
    said = slots.get(WHEN_SLOT)
    if said is None:
        return None
    read = read_moment(said) if isinstance(said, str) else None
    if read is None:
        msg = f"slot {WHEN_SLOT!r} names no time: {said!r}"
        raise DueError(msg)
    try:
        when = moment(read, now)
    except DateError as error:
        raise DueError(str(error)) from error
    at = when.at or keep
    if at is None and when.day == now.date():
        msg = "no hour was said"
        raise DueError(msg)
    due = datetime.combine(when.day, at or DEFAULT_TIME, now.tzinfo)
    if due <= now:
        msg = "that time has already passed"
        raise DueError(msg)
    if due - now > FURTHEST:
        msg = f"it is more than {FURTHEST.days} days away"
        raise DueError(msg)
    return due


def repeat_from(
    slots: Mapping[str, SlotValue], now: datetime
) -> tuple[Recurrence, datetime] | None:
    """How often the `when` slot of a match says a to-do comes back, and its first time
    (D-208); None when it says no repeat, a moment or nothing."""
    said = slots.get(WHEN_SLOT)
    read = read_repeat(said) if isinstance(said, str) else None
    return None if read is None else recurrence(read, now)


def tomorrow(now: datetime, keep: time | None = None) -> datetime:
    """Tomorrow, at the hour `keep` of a to-do put off without a time, else at nine."""
    return datetime.combine(now.date() + timedelta(days=1), keep or DEFAULT_TIME, now.tzinfo)


def due_slot_problems(slots: Mapping[str, SlotSpec], *, repeat: bool = False) -> list[str]:
    """What an intent's due slot breaks, optional: the executor reads it by name,
    whatever manifest declares the intent. Only where `repeat` may it say how often
    (D-208): a new to-do's."""
    spec = slots.get(WHEN_SLOT)
    if spec is not None and (not isinstance(spec, DateSlot) or spec.span):
        return [f"slot {WHEN_SLOT!r} must be a date of a moment, not a span"]
    if isinstance(spec, DateSlot) and spec.repeat and not repeat:
        return [f"slot {WHEN_SLOT!r}: only a new to-do repeats"]
    return []


# --- what is said ------------------------------------------------------------------------

_DAYS_ES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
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


def due_text(due: datetime, now: datetime, language: Language) -> str:
    """When `due` is, as said back: "mañana a las 9:00", "el viernes 5 a las 15:00",
    "yesterday at 9:00", in the zone `now` is in."""
    due = due.astimezone(now.tzinfo)
    clock = f"{due.hour}:{due.minute:02d}"
    if language is Language.ES:
        return f"{_day_es(due, now)} {'a la' if due.hour == 1 else 'a las'} {clock}"
    return f"{_day_en(due, now)} at {clock}"


def _day_es(due: datetime, now: datetime) -> str:
    days = (due.date() - now.date()).days
    if near := {0: "hoy", 1: "mañana", -1: "ayer"}.get(days):
        return near
    if 1 < days < 7:
        return f"el {_DAYS_ES[due.weekday()]} {due.day}"
    year = f" de {due.year}" if due.year != now.year else ""
    return f"el {due.day} de {_MONTHS_ES[due.month - 1]}{year}"


def _day_en(due: datetime, now: datetime) -> str:
    days = (due.date() - now.date()).days
    if near := {0: "today", 1: "tomorrow", -1: "yesterday"}.get(days):
        return near
    if 1 < days < 7:
        return f"on {_DAYS_EN[due.weekday()]} the {_ordinal(due.day)}"
    year = f" {due.year}" if due.year != now.year else ""
    return f"on {_MONTHS_EN[due.month - 1]} {_ordinal(due.day)}{year}"


def _ordinal(day: int) -> str:
    if 10 < day % 100 < 14:
        return f"{day}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"
