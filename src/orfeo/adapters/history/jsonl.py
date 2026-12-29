"""Utterance history, misroute and pick labels as JSON Lines in XDG state (D-039, D-041)."""

import os
import tempfile
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from orfeo.domain.catalog import Layer
from orfeo.domain.dataset import Recorded
from orfeo.domain.errors import OrfeoError
from orfeo.domain.history import Entered, HistoryEntry, Misroute, Outcome, Pick
from orfeo.domain.intent import MetaKind, Risk
from orfeo.domain.items import Need, Role
from orfeo.domain.language import Language
from orfeo.domain.offers import ItemOffered, NeedsBy, OffersMade, Taken, Via
from orfeo.domain.slots import SlotValue

DEFAULT_MAX_ENTRIES = 1000


type _Value = bool | int | float | str | list[str]
"""A slot value as JSON: a multiple ref slot's ids are a list (D-178)."""


def _value(value: SlotValue) -> _Value:
    return list(value) if isinstance(value, tuple) else value


def _absent(value: object) -> bool:
    return value is None


class _EntryRecord(BaseModel):
    """One line of the file. Only the shape: invariants live in `HistoryEntry`."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    at: datetime
    text: str
    outcome: Outcome
    intent: str | None = None
    lang: Language | None = None
    slots: dict[str, _Value] = {}
    argv: list[str] | None = None
    detail: str | None = None
    meta: MetaKind | None = None
    layer: Layer = Layer.TEMPLATE
    """Absent from entries written before v0.2, which only templates resolved."""
    via: Annotated[Entered | None, Field(exclude_if=_absent)] = None
    """Typed or clicked (D-212); absent from entries said, and from those before it."""

    @classmethod
    def of(cls, entry: HistoryEntry) -> Self:
        return cls(
            at=entry.at,
            text=entry.text,
            outcome=entry.outcome,
            intent=entry.intent_id,
            lang=entry.language,
            slots={name: _value(value) for name, value in entry.slots.items()},
            argv=None if entry.argv is None else list(entry.argv),
            detail=entry.detail,
            meta=entry.meta,
            layer=entry.layer,
            via=entry.via,
        )

    def to_entry(self) -> HistoryEntry:
        return HistoryEntry(
            at=self.at,
            text=self.text,
            outcome=self.outcome,
            intent_id=self.intent,
            language=self.lang,
            slots={
                name: tuple(value) if isinstance(value, list) else value
                for name, value in self.slots.items()
            },
            argv=None if self.argv is None else tuple(self.argv),
            detail=self.detail,
            meta=self.meta,
            layer=self.layer,
            via=self.via,
        )


class JsonlHistory:
    """Append-only log, one JSON object per line, bounded to the newest `max_entries`.

    Transcripts are private: the directory is created 0700 and the file 0600.
    """

    def __init__(self, path: Path, max_entries: int = DEFAULT_MAX_ENTRIES) -> None:
        self._path: Path = path
        self._max_entries: int = max_entries

    def append(self, entry: HistoryEntry) -> None:
        existing = _append_private(self._path, _EntryRecord.of(entry).model_dump_json())
        if existing.count(b"\n") + 1 > self._max_entries:
            self._keep_newest()

    def recent(self, limit: int) -> list[HistoryEntry]:
        entries: list[HistoryEntry] = []
        for raw in reversed(_read_bytes(self._path).splitlines()):
            if len(entries) >= limit:
                break
            if (entry := _parse(raw)) is not None:
                entries.append(entry)
        return entries

    def _keep_newest(self) -> None:
        lines = [raw for raw in _read_bytes(self._path).splitlines() if raw.strip()]
        kept = b"".join(raw + b"\n" for raw in lines[-self._max_entries :])
        # mkstemp creates the file 0600, so the replacement is as private as the original.
        fd, temp = tempfile.mkstemp(dir=self._path.parent, prefix=".history-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as file:
                file.write(kept)
                file.flush()
                os.fsync(file.fileno())
            Path(temp).replace(self._path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise


class _MisrouteRecord(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    at: datetime
    entry: _EntryRecord


class JsonlMisroutes:
    """Labelled examples (D-019), one JSON object per line: `{"at": …, "entry": {…}}`.

    `entry` is the misrouted utterance in the history's own record shape. Unbounded:
    a line is only written when the user says "eso no", and every one is training data.
    Private like the history: directory 0700, file 0600.
    """

    def __init__(self, path: Path) -> None:
        self._path: Path = path

    def append(self, misroute: Misroute) -> None:
        record = _MisrouteRecord(at=misroute.at, entry=_EntryRecord.of(misroute.entry))
        _append_private(self._path, record.model_dump_json())


class _PickRecord(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    at: datetime
    chosen: _EntryRecord
    rejected: str


class _OfferRecord(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    role: Role
    intent: str
    kind: str
    position: int
    risk: Risk


class _ItemOfferedRecord(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    kind: str
    need: Need | None
    important: bool
    section: str
    roles: list[Role]
    suggested: Role | None


class _OffersMadeRecord(BaseModel):
    """An offer set (D-194): no id, label or utterance, only what the items needed and
    where that came from (D-196); a line from before the reader is the data's. `items`
    are the listing's items as numbered (D-201), none in a line from before it."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    type: Literal["offered"] = "offered"
    at: datetime
    listing: str
    lang: Language
    needs: list[tuple[Need | None, bool]]
    needs_by: NeedsBy = NeedsBy.DATA
    offers: list[_OfferRecord]
    items: list[_ItemOfferedRecord] = []

    @classmethod
    def of(cls, made: OffersMade) -> Self:
        return cls(
            at=made.at,
            listing=made.listing,
            lang=made.language,
            needs=list(made.needs),
            needs_by=made.needs_by,
            offers=[
                _OfferRecord(role=role, intent=intent, kind=kind, position=position, risk=risk)
                for role, intent, kind, position, risk in made.offers
            ],
            items=[
                _ItemOfferedRecord(
                    kind=item.kind,
                    need=item.need,
                    important=item.important,
                    section=item.section,
                    roles=list(item.roles),
                    suggested=item.suggested,
                )
                for item in made.items
            ],
        )

    def to_made(self) -> OffersMade:
        return OffersMade(
            at=self.at,
            listing=self.listing,
            language=self.lang,
            needs=tuple(self.needs),
            needs_by=self.needs_by,
            offers=tuple((o.role, o.intent, o.kind, o.position, o.risk) for o in self.offers),
            items=tuple(
                ItemOffered(
                    kind=i.kind,
                    need=i.need,
                    important=i.important,
                    section=i.section,
                    roles=tuple(i.roles),
                    suggested=i.suggested,
                )
                for i in self.items
            ),
        )


class _TakenRecord(BaseModel):
    """An action taken from a listing: by an offer's number, or by an item's (D-201),
    whose line has no `offer`. `position` and `suggested` are absent before D-201."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    type: Literal["taken"] = "taken"
    at: datetime
    offered_at: datetime
    offer: int | None = None
    via: Via
    role: Role
    kind: str
    position: int | None = None
    suggested: bool | None = None

    @classmethod
    def of(cls, taken: Taken) -> Self:
        return cls(
            at=taken.at,
            offered_at=taken.offered_at,
            offer=taken.offer,
            via=taken.via,
            role=taken.role,
            kind=taken.kind,
            position=taken.position,
            suggested=taken.suggested,
        )

    def to_taken(self) -> Taken:
        return Taken(
            at=self.at,
            offered_at=self.offered_at,
            offer=self.offer,
            via=self.via,
            role=self.role,
            kind=self.kind,
            position=self.position,
            suggested=self.suggested,
        )


class _LineType(BaseModel):
    """Which record a line of the picks holds: a pick (D-069) has no `type`."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True)

    type: Literal["offered", "taken"] | None = None


class JsonlPicks:
    """Labelled examples from choices (D-069), one JSON object per line:
    `{"at": …, "chosen": {…}, "rejected": "<intent>"}`, `chosen` in the history's record
    shape. Unbounded and private, like the misroutes.

    The offers made after a listing and those taken go to the same file (D-194), each
    line marked by its `type`, `offered` or `taken`. How often each was taken is read
    once, then kept up to date as offers are taken."""

    def __init__(self, path: Path) -> None:
        self._path: Path = path
        self._counts: Counter[tuple[str, Role]] | None = None

    def append(self, pick: Pick) -> None:
        chosen = _EntryRecord.of(pick.chosen)
        record = _PickRecord(at=pick.at, chosen=chosen, rejected=pick.rejected)
        _append_private(self._path, record.model_dump_json())

    def offered(self, record: OffersMade) -> None:
        _append_private(self._path, _OffersMadeRecord.of(record).model_dump_json())

    def taken(self, record: Taken) -> None:
        counts = self._taken_counts()
        _append_private(self._path, _TakenRecord.of(record).model_dump_json())
        counts[record.kind, record.role] += 1

    def counts(self) -> Mapping[tuple[str, Role], int]:
        return dict(self._taken_counts())

    def _taken_counts(self) -> Counter[tuple[str, Role]]:
        if self._counts is None:
            taken = (line for line in _picks_lines(self._path)[0] if isinstance(line, Taken))
            self._counts = Counter((line.kind, line.role) for line in taken)
        return self._counts


class JsonlRecords:
    """The three private logs read whole, for the dataset (D-114). Read only."""

    def __init__(self, history: Path, picks: Path, misroutes: Path) -> None:
        self._history: Path = history
        self._picks: Path = picks
        self._misroutes: Path = misroutes

    def read(self) -> Recorded:
        history, bad_history = _read_all(self._history, _entry)
        lines, bad_picks = _picks_lines(self._picks)
        misroutes, bad_misroutes = _read_all(self._misroutes, _misroute)
        return Recorded(
            history=tuple(history),
            picks=tuple(line for line in lines if isinstance(line, Pick)),
            misroutes=tuple(misroutes),
            offered=tuple(line for line in lines if isinstance(line, OffersMade)),
            taken=tuple(line for line in lines if isinstance(line, Taken)),
            unreadable=bad_history + bad_picks + bad_misroutes,
        )


def _picks_lines(path: Path) -> tuple[list[Pick | OffersMade | Taken], int]:
    return _read_all(path, _pick_line)


def _pick_line(raw: bytes) -> Pick | OffersMade | Taken:
    match _LineType.model_validate_json(raw).type:
        case "offered":
            return _OffersMadeRecord.model_validate_json(raw).to_made()
        case "taken":
            return _TakenRecord.model_validate_json(raw).to_taken()
        case None:
            return _pick(raw)


def _entry(raw: bytes) -> HistoryEntry:
    return _EntryRecord.model_validate_json(raw).to_entry()


def _pick(raw: bytes) -> Pick:
    record = _PickRecord.model_validate_json(raw)
    return Pick(at=record.at, chosen=record.chosen.to_entry(), rejected=record.rejected)


def _misroute(raw: bytes) -> Misroute:
    record = _MisrouteRecord.model_validate_json(raw)
    return Misroute(at=record.at, entry=record.entry.to_entry())


def _read_all[T](path: Path, parse: Callable[[bytes], T]) -> tuple[list[T], int]:
    """Every record in the file, oldest first, and how many lines could not be read."""
    parsed: list[T] = []
    bad = 0
    for raw in _read_bytes(path).splitlines():
        if not raw.strip():
            continue
        try:
            parsed.append(parse(raw))
        except ValidationError, OrfeoError:
            bad += 1
    return parsed, bad


def _read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


def _append_private(path: Path, record: str) -> bytes:
    """Append one line to a 0600 file in a 0700 directory; return what was there before."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    line = record + "\n"
    existing = _read_bytes(path)
    if existing and not existing.endswith(b"\n"):
        # A crash mid-write left a partial line; don't glue this record onto it.
        line = "\n" + line
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as file:
        file.write(line)
    return existing


def _parse(raw: bytes) -> HistoryEntry | None:
    """A line that is truncated, corrupt or inconsistent is skipped, never fatal."""
    try:
        return _EntryRecord.model_validate_json(raw).to_entry()
    except ValidationError, OrfeoError:
        return None
