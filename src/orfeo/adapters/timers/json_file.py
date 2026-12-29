"""Pending timers across daemon restarts (D-103): `timers.json` in XDG state."""

import os
import tempfile
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import ClassVar, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from orfeo.application.ports import Failure
from orfeo.domain.language import Language
from orfeo.domain.timers import Timer, TimerBook, TimerError

BAD_SUFFIX = ".bad"


class _TimerRecord(BaseModel):
    """One pending timer. Only the shape: invariants live in `Timer`."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    id: int
    lang: Language
    length: float
    """Seconds: a half unit can make it fractional ("2 segundos y medio")."""
    due: AwareDatetime
    """Wall-clock time with its offset: the loop's monotonic clock means nothing after a
    restart."""
    note: str | None = None

    @classmethod
    def of(cls, timer: Timer) -> Self:
        return cls(
            id=timer.id,
            lang=timer.language,
            length=timer.length.total_seconds(),
            due=timer.due.astimezone(),
            note=timer.note,
        )

    def to_timer(self) -> Timer:
        # In the machine's zone as it is now, not as it was when saved: a missed timer
        # says the time it was due, and a DST change may lie between.
        due = self.due.astimezone()
        return Timer(self.id, timedelta(seconds=self.length), due, self.lang, self.note)


class _BookRecord(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    last_id: int
    """Kept even with no timer pending, so an id is never given twice."""
    timers: list[_TimerRecord]

    def to_book(self) -> TimerBook:
        return TimerBook(tuple(t.to_timer() for t in self.timers), self.last_id)


class JsonTimers:
    """`timers.json`, which Orfeo owns: rewritten whole, atomically, on every change.

    A reminder's words are in it, so the directory is created 0700 and the file 0600,
    and no `Failure` quotes the file. One that cannot be loaded is moved aside to
    `timers.json.bad`, kept for a look, and the daemon starts with no timers.
    """

    def __init__(self, path: Path) -> None:
        self.path: Path = path

    def load(self) -> TimerBook | Failure:
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return TimerBook()
        except OSError as error:
            return self._set_aside(_reason(error))
        try:
            return _BookRecord.model_validate_json(raw).to_book()
        except ValidationError as error:
            # Never `str(error)`: pydantic quotes the input, which may be a reminder's words.
            return self._set_aside(_shape_problems(error))
        except TimerError as error:
            return self._set_aside(str(error))

    def save(self, book: TimerBook) -> Failure | None:
        record = _BookRecord(last_id=book.last_id, timers=[_TimerRecord.of(t) for t in book.timers])
        directory = self.path.parent
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Beside the target, so the replace is a rename within one file system: a
            # reader sees the old book or the new one. mkstemp creates the file 0600; on
            # an error, closing it deletes it.
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=directory, prefix=".timers.", delete_on_close=False
            ) as temporary:
                _ = temporary.write(record.model_dump_json(indent=2) + "\n")
                temporary.flush()
                os.fsync(temporary.fileno())
                _ = Path(temporary.name).replace(self.path)
        except OSError as error:
            return Failure(f"cannot save {self.path}: {_reason(error)}")
        return None

    def _set_aside(self, reason: str) -> Failure:
        bad = self.path.with_name(self.path.name + BAD_SUFFIX)
        try:
            _ = self.path.replace(bad)
        except OSError as error:
            return Failure(f"ignoring {self.path}: {reason} (not moved aside: {_reason(error)})")
        return Failure(f"ignoring {self.path}, moved to {bad.name}: {reason}")


def _shape_problems(error: ValidationError) -> str:
    return "; ".join(_shape_problem(e["loc"], e["msg"]) for e in error.errors())


def _shape_problem(loc: Sequence[int | str], message: str) -> str:
    key = ".".join(str(part) for part in loc)
    return f"{key or '<root>'}: {message}"


def _reason(error: OSError) -> str:
    return error.strerror or str(error)
