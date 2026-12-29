"""*Recordatorios* without a widget (D-214): the timers and reminders the daemon keeps
(D-085), from the `timers` request, and the phrases that cancel them. No intent cancels
one timer by its id, so only the newest can be cancelled alone, and all of them."""

from dataclasses import dataclass
from datetime import datetime

from orfeo.application.ports import Failure
from orfeo.entrypoints.app.answers import Answer, items, table, text
from orfeo.entrypoints.app.strings import Strings

_MINUTE, _HOUR = 60, 3600


@dataclass(frozen=True, slots=True)
class TimerRow:
    id: int
    reminder: bool
    note: str | None
    due: datetime | None
    seconds: int
    """How long it was set for."""


@dataclass(frozen=True, slots=True)
class Timers:
    rows: tuple[TimerRow, ...]
    last: int | None
    """The one «cancela el temporizador» cancels: the newest."""
    cancel_last: str | None
    cancel_all: str | None


def timers_of(answer: Answer | Failure) -> Timers | Failure:
    if isinstance(answer, Failure):
        return answer
    if answer.get("ok") is not True:
        return Failure(text(answer.get("error")) or "the daemon refused the request")
    cancel = table(answer.get("cancel"))
    last = answer.get("last")
    return Timers(
        rows=tuple(row for raw in items(answer.get("timers")) if (row := _row(raw)) is not None),
        last=last if isinstance(last, int) and not isinstance(last, bool) else None,
        cancel_last=text(cancel.get("last")),
        cancel_all=text(cancel.get("all")),
    )


def _row(raw: object) -> TimerRow | None:
    found = table(raw)
    timer_id, seconds = found.get("id"), found.get("seconds")
    if not isinstance(timer_id, int) or isinstance(timer_id, bool):
        return None
    due_text = text(found.get("due"))
    try:
        due = None if due_text is None else datetime.fromisoformat(due_text)
    except ValueError:
        due = None
    return TimerRow(
        id=timer_id,
        reminder=found.get("kind") == "reminder",
        note=text(found.get("note")),
        due=due,
        seconds=seconds if isinstance(seconds, int) and not isinstance(seconds, bool) else 0,
    )


def length_text(seconds: int, strings: Strings) -> str:
    """ "1 h 05 min", "5 min", "40 s"."""
    if seconds >= _HOUR:
        return strings.get("timers.hours", h=seconds // _HOUR, m=f"{seconds % _HOUR // 60:02d}")
    if seconds >= _MINUTE:
        return strings.get("timers.minutes", m=seconds // _MINUTE)
    return strings.get("timers.seconds", s=max(0, seconds))


def left(row: TimerRow, now: datetime) -> int:
    """Seconds until it goes off, counted from the daemon's own due time."""
    if row.due is None:
        return 0
    return max(0, round((row.due - now).total_seconds()))


def title(row: TimerRow, strings: Strings) -> str:
    if row.reminder and row.note:
        return row.note
    return strings.get("timers.timer", length=length_text(row.seconds, strings))


def due_text(row: TimerRow, now: datetime, strings: Strings) -> str:
    """ "Suena a las 9:05 · en 5 min"."""
    if row.due is None:
        return ""
    at = row.due.astimezone(now.tzinfo)
    return strings.get(
        "timers.due",
        at=f"{at.hour}:{at.minute:02d}",
        left=length_text(left(row, now), strings),
    )
