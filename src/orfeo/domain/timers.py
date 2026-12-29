"""Timers and reminders (D-085), kept by the daemon and saved across restarts (D-103).

Pure: time is always passed in, never read here, and saving is an adapter's job.
"""

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from orfeo.domain.errors import OrfeoError
from orfeo.domain.language import Language
from orfeo.domain.slots import ChoiceSlot, IntSlot, SlotSpec, SlotValue, TextSlot

MAX_LENGTH = timedelta(hours=24)
"""The longest timer: past a day, it is a calendar's job."""
MAX_TIMERS = 20
"""How many may be pending at once: enough for any kitchen, and memory stays bounded."""
MISSED_LIMIT = MAX_LENGTH
"""How late a timer that fell due while the daemon was down still rings, as missed
(D-103). Later than the longest timer it is dropped: a day on, "time's up" is noise."""

AMOUNT_SLOT = "amount"
UNIT_SLOT = "unit"
LENGTH_SLOT = "length"
"""A whole length in seconds, for what an int cannot say: "una hora", "half an hour"."""
AMOUNT2_SLOT = "amount2"
UNIT2_SLOT = "unit2"
"""A second amount of a unit, added to the first: "1 hora y 30 minutos"."""
HALF_SLOT = "half"
"""Half a `unit` more: "2 minutos y medio", "two and a half hours"; its one value is `half`."""
HALF = "half"
NOTE_SLOT = "note"
WHICH_SLOT = "which"


class TimerError(OrfeoError):
    """A timer that cannot be set: no length, too long, too many pending."""


class Unit(StrEnum):
    SECONDS = "s"
    MINUTES = "min"
    HOURS = "h"


_UNIT_SECONDS: Mapping[Unit, int] = {Unit.SECONDS: 1, Unit.MINUTES: 60, Unit.HOURS: 3600}


class Which(StrEnum):
    """What `timer_cancel` cancels: the newest pending timer, or every one."""

    LAST = "last"
    ALL = "all"


@dataclass(frozen=True, slots=True)
class Timer:
    """One pending timer; with a `note`, a reminder."""

    id: int
    length: timedelta
    due: datetime
    language: Language
    """The language it was set in, which it goes off in."""
    note: str | None = None

    def __post_init__(self) -> None:
        if self.id < 1:
            msg = f"a timer id is positive, got {self.id}"
            raise TimerError(msg)
        if problem := _length_problem(self.length):
            raise TimerError(problem)

    @property
    def reminder(self) -> bool:
        return self.note is not None

    def left(self, now: datetime) -> timedelta:
        return max(self.due - now, timedelta(0))

    def is_due(self, now: datetime) -> bool:
        return now >= self.due


@dataclass(frozen=True, slots=True)
class TimerBook:
    """Every pending timer, in the order they were set; ids are never reused."""

    timers: tuple[Timer, ...] = ()
    last_id: int = 0

    def __post_init__(self) -> None:
        ids = [t.id for t in self.timers]
        problems: list[str] = []
        if len(set(ids)) != len(ids):
            problems.append("two timers share an id")
        if ids and self.last_id < max(ids):
            problems.append(f"the last id {self.last_id} is below a timer's id {max(ids)}")
        if len(ids) > MAX_TIMERS:
            problems.append(f"{len(ids)} timers are pending, more than {MAX_TIMERS}")
        if problems:
            raise TimerError("; ".join(problems))

    def add(
        self, length: timedelta, now: datetime, language: Language, note: str | None = None
    ) -> tuple[TimerBook, Timer]:
        if len(self.timers) >= MAX_TIMERS:
            msg = f"{MAX_TIMERS} timers are already pending"
            raise TimerError(msg)
        timer = Timer(self.last_id + 1, length, now + length, language, note)
        return replace(self, timers=(*self.timers, timer), last_id=timer.id), timer

    def get(self, timer_id: int) -> Timer | None:
        return next((t for t in self.timers if t.id == timer_id), None)

    def without(self, timer_id: int) -> TimerBook:
        return replace(self, timers=tuple(t for t in self.timers if t.id != timer_id))


@dataclass(frozen=True, slots=True)
class Resumed:
    """A saved book at the daemon's start (D-103): the `book` of timers still to come, the
    ones that fell due while it was down and ring now as `missed`, and the ones too late
    to ring at all."""

    book: TimerBook
    missed: tuple[Timer, ...] = ()
    dropped: tuple[Timer, ...] = ()


def resume(book: TimerBook, now: datetime) -> Resumed:
    """Sort a saved book by `now`. The book handed back keeps its `last_id`, so no id is
    ever given twice."""
    due = [t for t in book.timers if t.is_due(now)]
    return Resumed(
        replace(book, timers=tuple(t for t in book.timers if not t.is_due(now))),
        missed=tuple(t for t in due if now - t.due <= MISSED_LIMIT),
        dropped=tuple(t for t in due if now - t.due > MISSED_LIMIT),
    )


_COUNTED = (AMOUNT_SLOT, UNIT_SLOT, AMOUNT2_SLOT, UNIT2_SLOT, HALF_SLOT)


def timer_length(slots: Mapping[str, SlotValue]) -> timedelta:
    """The length a `timer_set` or `remind` match asks for: `length` seconds, or
    `amount` times `unit`, plus either half a `unit` or `amount2` times `unit2`.

    Raises `TimerError` when there is none, it is too long, or two were said: a slot LLM
    that fills both `length` and `amount` has misheard one of them (D-086), and picking
    either would run a timer nobody asked for."""
    length = slots.get(LENGTH_SLOT)
    counted = [n for n in _COUNTED if n in slots]
    if length is not None and counted:
        msg = f"two lengths were said: {LENGTH_SLOT!r} and {', '.join(map(repr, counted))}"
        raise TimerError(msg)
    if isinstance(length, str) and length.isdigit():
        span = timedelta(seconds=int(length))
    else:
        span = _counted(slots)
    if problem := _length_problem(span):
        raise TimerError(problem)
    return span


def _counted(slots: Mapping[str, SlotValue]) -> timedelta:
    first = _span(slots.get(AMOUNT_SLOT), slots.get(UNIT_SLOT))
    if first is None:
        msg = "no length was said"
        raise TimerError(msg)
    half, more = HALF_SLOT in slots, AMOUNT2_SLOT in slots or UNIT2_SLOT in slots
    if half and more:
        msg = f"two lengths were said: {HALF_SLOT!r} and {AMOUNT2_SLOT!r}"
        raise TimerError(msg)
    if half:
        if slots[HALF_SLOT] != HALF:
            msg = f"slot {HALF_SLOT!r} is not {HALF!r}"
            raise TimerError(msg)
        return first + timedelta(seconds=_UNIT_SECONDS[Unit(str(slots[UNIT_SLOT]))] / 2)
    if more:
        second = _span(slots.get(AMOUNT2_SLOT), slots.get(UNIT2_SLOT))
        if second is None:
            msg = f"slots {AMOUNT2_SLOT!r} and {UNIT2_SLOT!r} go together"
            raise TimerError(msg)
        return first + second
    return first


def _span(amount: SlotValue | None, unit: SlotValue | None) -> timedelta | None:
    if isinstance(amount, int) and isinstance(unit, str) and unit in set(Unit):
        return timedelta(seconds=amount * _UNIT_SECONDS[Unit(unit)])
    return None


_CLOCK_TIME = re.compile(
    r"""\b(?:
        a\ las | a\ la\ una | para\ las | mediod[ií]a | medianoche
        | de\ la\ (?:mañana|tarde|noche) | de\ la\ madrugada
        | o'?\ ?clock | noon | midnight | at\ (?:\d|one|two|three|four|five|six|seven
            |eight|nine|ten|eleven|twelve)
        | (?:\d|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)
            \ ?[ap]\.?\ ?m\b\.?
        | \d{1,2}:\d{2}
    )""",
    re.IGNORECASE | re.VERBOSE,
)


def says_clock_time(text: str, note: str | None = None) -> bool:
    """Whether `text` asks for a time of day ("a las 7", "at 7 am", "7:30") rather than a
    length (D-086). A reminder's own words are left out: "remind me in an hour that the
    meeting is at 3" is still a length."""
    if note:
        text = text.casefold().replace(note.casefold(), " ")
    return _CLOCK_TIME.search(text) is not None


def _length_problem(length: timedelta) -> str | None:
    if length < timedelta(seconds=1):
        return "a timer lasts at least 1 s"
    if length > MAX_LENGTH:
        return f"{clock_text(length)} is longer than the limit of {clock_text(MAX_LENGTH)}"
    return None


def to_cancel(timers: Iterable[Timer], which: Which) -> tuple[Timer, ...]:
    """The timers `which` names: the newest one set, or all of them."""
    pending = tuple(timers)
    if which is Which.ALL or not pending:
        return pending
    return (max(pending, key=lambda t: t.id),)


def timer_slot_problems(slots: Mapping[str, SlotSpec], *, note: bool) -> list[str]:
    """What a `timer_set` (or, with `note`, a `remind`) intent's slots break: the
    executor reads them by name, whatever manifest declares the intent."""
    problems: list[str] = []
    amount, unit, length = (slots.get(n) for n in (AMOUNT_SLOT, UNIT_SLOT, LENGTH_SLOT))
    if amount is not None and not isinstance(amount, IntSlot):
        problems.append(f"slot {AMOUNT_SLOT!r} must be an int")
    if unit is not None and (not isinstance(unit, ChoiceSlot) or not unit.allowed() <= set(Unit)):
        units = ", ".join(Unit)
        problems.append(f"slot {UNIT_SLOT!r} must be a choice of {units}")
    if (amount is None) != (unit is None):
        problems.append(f"slots {AMOUNT_SLOT!r} and {UNIT_SLOT!r} go together")
    if length is not None and (
        not isinstance(length, ChoiceSlot)
        or not all(value.isdigit() and int(value) > 0 for value in length.allowed())
    ):
        problems.append(f"slot {LENGTH_SLOT!r} must be a choice of seconds")
    amount2, unit2, half = (slots.get(n) for n in (AMOUNT2_SLOT, UNIT2_SLOT, HALF_SLOT))
    if amount2 is not None and not isinstance(amount2, IntSlot):
        problems.append(f"slot {AMOUNT2_SLOT!r} must be an int")
    if unit2 is not None and (
        not isinstance(unit2, ChoiceSlot) or not unit2.allowed() <= set(Unit)
    ):
        problems.append(f"slot {UNIT2_SLOT!r} must be a choice of {', '.join(Unit)}")
    if (amount2 is None) != (unit2 is None):
        problems.append(f"slots {AMOUNT2_SLOT!r} and {UNIT2_SLOT!r} go together")
    if half is not None and (not isinstance(half, ChoiceSlot) or half.allowed() != {HALF}):
        problems.append(f"slot {HALF_SLOT!r} must be a choice of {HALF}")
    if (amount2 is not None or half is not None) and amount is None:
        problems.append(f"slots {AMOUNT2_SLOT!r} and {HALF_SLOT!r} need {AMOUNT_SLOT!r}")
    if amount is None and length is None:
        problems.append(f"needs slots {AMOUNT_SLOT!r} and {UNIT_SLOT!r}, or {LENGTH_SLOT!r}")
    if note and not isinstance(slots.get(NOTE_SLOT), TextSlot):
        problems.append(f"needs text slot {NOTE_SLOT!r}")
    return problems


def which_slot_problems(slots: Mapping[str, SlotSpec]) -> list[str]:
    which = slots.get(WHICH_SLOT)
    if not isinstance(which, ChoiceSlot) or not which.allowed() <= set(Which):
        return [f"needs choice slot {WHICH_SLOT!r} of values {', '.join(Which)}"]
    return []


# --- what is said ------------------------------------------------------------------------


def clock_text(span: timedelta) -> str:
    """ "1 h 5 min", "4 min 32 s", "45 s": the same in both languages. Rounded up to the
    second, and seconds dropped past an hour, where they no longer matter."""
    total = math.ceil(span.total_seconds())
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    parts = [f"{hours} h"] if hours else []
    if minutes:
        parts.append(f"{minutes} min")
    if seconds and not hours:
        parts.append(f"{seconds} s")
    return " ".join(parts) or "0 s"


_NOTE_SHOWN = 40
"""Characters of a reminder's note in a list of several."""


def _short(note: str) -> str:
    return note if len(note) <= _NOTE_SHOWN else note[: _NOTE_SHOWN - 1].rstrip() + "…"


def _quoted(note: str, language: Language) -> str:
    return f"«{note}»" if language is Language.ES else f"“{note}”"


def set_text(timer: Timer, language: Language) -> str:
    length = clock_text(timer.length)
    if timer.note is None:
        return f"Temporizador de {length}" if language is Language.ES else f"Timer: {length}"
    if language is Language.ES:
        return f"Te lo recuerdo en {length}: {timer.note}"
    return f"I'll remind you in {length}: {timer.note}"


def fired_text(timer: Timer) -> tuple[str, str]:
    """The title and the text of a timer going off, in the language it was set in."""
    es = timer.language is Language.ES
    if timer.note is not None:
        return ("Recordatorio" if es else "Reminder"), timer.note
    length = clock_text(timer.length)
    if es:
        return "Temporizador", f"¡Tiempo! Pasaron {length}."
    return "Timer", f"Time's up! {length} went by."


def missed_text(timer: Timer, now: datetime) -> tuple[str, str]:
    """The title and the text of a timer that fell due while the daemon was down (D-103):
    when it was due, at most a day ago, in the time zone `timer.due` is in."""
    es = timer.language is Language.ES
    due = timer.due
    yesterday = due.date() != now.astimezone(due.tzinfo).date()
    if es:
        at = f"{'a la' if due.hour == 1 else 'a las'} {due:%H:%M}"
        when = f"ayer {at}" if yesterday else at
    else:
        when = f"yesterday at {due:%H:%M}" if yesterday else f"at {due:%H:%M}"
    if timer.note is not None:
        if es:
            return "Recordatorio perdido", f"{timer.note} (era {when})"
        return "Missed reminder", f"{timer.note} (due {when})"
    length = clock_text(timer.length)
    if es:
        return "Temporizador perdido", f"Temporizador de {length}: era {when}, con Orfeo apagado."
    return "Missed timer", f"{length} timer: due {when}, while Orfeo was off."


def cancelled_text(timers: tuple[Timer, ...], language: Language) -> str:
    es = language is Language.ES
    if len(timers) == 1:
        (timer,) = timers
        if timer.note is not None:
            note = _quoted(_short(timer.note), language)
            return f"Cancelado: recordatorio {note}" if es else f"Cancelled: reminder {note}"
        length = clock_text(timer.length)
        return f"Cancelado: temporizador de {length}" if es else f"Cancelled: {length} timer"
    count = len(timers)
    return f"Cancelados {count} temporizadores" if es else f"Cancelled {count} timers"


def status_text(timers: Iterable[Timer], now: datetime, language: Language) -> str:
    """How long each pending timer has left, soonest first, in a sentence or two."""
    pending = sorted(timers, key=lambda t: t.due)
    es = language is Language.ES
    if not pending:
        return "No hay ningún temporizador." if es else "No timers are running."
    if len(pending) == 1:
        (timer,) = pending
        left = clock_text(timer.left(now))
        if timer.note is None:
            return f"Faltan {left}." if es else f"{left} left."
        note = _quoted(_short(timer.note), language)
        return f"Faltan {left} para {note}." if es else f"{left} left until {note}."
    shown = [
        clock_text(t.left(now)) + ("" if t.note is None else f" ({_short(t.note)})")
        for t in pending[:4]
    ]
    more = len(pending) - len(shown)
    if more:
        shown.append(f"y {more} más" if es else f"and {more} more")
    noun = "temporizadores" if es else "timers"
    return f"{len(pending)} {noun}: {'; '.join(shown)}."
