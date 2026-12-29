"""`memory.db` (D-230): each plan's episode, the newest `EPISODE_LIMIT`, and the user's
answer to each choice only they can make on a site (D-249). Later kinds of memory (facts,
lessons, skills) are tables of their own, added by a migration."""

import json
import os
import sqlite3
from collections.abc import Callable, Generator, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from orfeo.application.ports import Failure
from orfeo.domain.agent import EpisodeSlot, EpisodeStep, PlanEnd, StepKind, StepOutcome
from orfeo.domain.errors import EpisodeError
from orfeo.domain.language import Language
from orfeo.domain.memory import EPISODE_LIMIT, Episode
from orfeo.domain.pressing import ChoiceKind, KeptChoice
from orfeo.domain.providers import Trust

BUSY = 2.0
"""Seconds a call waits for the other writer's transaction before giving up."""
CHOICE_LIMIT = 500
"""Choices kept, the last ones answered: far more sites than ask which profile or account."""

_MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """CREATE TABLE episodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at TEXT NOT NULL,
            lang TEXT NOT NULL,
            request TEXT NOT NULL,
            trust TEXT,
            ended TEXT NOT NULL,
            seconds REAL NOT NULL CHECK (seconds >= 0)
        ) STRICT""",
        """CREATE TABLE episode_steps (
            episode INTEGER NOT NULL REFERENCES episodes (id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('action', 'look', 'lookup')),
            name TEXT NOT NULL,
            outcome TEXT NOT NULL,
            reason TEXT,
            slots TEXT NOT NULL,
            read INTEGER,
            held INTEGER NOT NULL CHECK (held IN (0, 1)),
            PRIMARY KEY (episode, position)
        ) STRICT""",
    ),
    (
        """CREATE TABLE choices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            host TEXT NOT NULL,
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            at TEXT NOT NULL,
            UNIQUE (host, kind)
        ) STRICT""",
    ),
)
"""Each schema version's statements, in order: version N is the first N applied. A
change appends one and never edits an earlier one."""
SCHEMA_VERSION = len(_MIGRATIONS)

_EPISODE = (
    "INSERT INTO episodes (at, lang, request, trust, ended, seconds) VALUES (?, ?, ?, ?, ?, ?)"
)
_STEP = """INSERT INTO episode_steps
    (episode, position, kind, name, outcome, reason, slots, read, held)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"""
# Its steps go with each episode dropped (ON DELETE CASCADE).
_BOUND = "DELETE FROM episodes WHERE id NOT IN (SELECT id FROM episodes ORDER BY id DESC LIMIT ?)"
_EPISODES = "SELECT id, at, lang, request, trust, ended, seconds FROM episodes ORDER BY id DESC"
_STEPS = """SELECT kind, name, outcome, reason, slots, read, held FROM episode_steps
    WHERE episode = ? ORDER BY position"""
# REPLACE gives the row a new id, so an answer given again counts as the newest.
_REMEMBER = "INSERT OR REPLACE INTO choices (host, kind, name, at) VALUES (?, ?, ?, ?)"
_BOUND_CHOICES = (
    "DELETE FROM choices WHERE id NOT IN (SELECT id FROM choices ORDER BY id DESC LIMIT ?)"
)
_CHOICES = "SELECT id, host, kind, name FROM choices ORDER BY id DESC"
_CHOICE = "SELECT id, host, kind, name FROM choices WHERE host = ? AND kind = ?"
_FORGET = "DELETE FROM choices WHERE host = ? AND kind = ?"

type _Row = Sequence[object]


class _UnusableError(Exception):
    """The file or a row in it cannot be used; the message says why, never a value."""


class SqliteMemory:
    """`memory.db`, which Orfeo owns. Requests are in it, so the directory is created
    0700 and the file 0600, and no `Failure` quotes what it holds: an SQLite error is
    named by its code, a bad row by its id."""

    def __init__(
        self, path: Path, limit: int = EPISODE_LIMIT, choice_limit: int = CHOICE_LIMIT
    ) -> None:
        self.path: Path = path
        self.limit: int = limit
        self.choice_limit: int = choice_limit

    def keep(self, episode: Episode) -> Failure | None:
        def change(db: sqlite3.Connection) -> None:
            cursor = db.execute(
                _EPISODE,
                (
                    _text(episode.at),
                    episode.language.value,
                    episode.request,
                    None if episode.trust is None else episode.trust.value,
                    episode.end.value,
                    episode.seconds,
                ),
            )
            kept = cursor.lastrowid
            for position, step in enumerate(episode.steps):
                _ = db.execute(_STEP, (kept, position, *_step_row(step)))
            _ = db.execute(_BOUND, (self.limit,))

        return self._change("keep an episode", change)

    def episodes(self) -> list[Episode] | Failure:
        """Every episode kept, the newest first."""

        def read(db: sqlite3.Connection) -> list[Episode]:
            return [_episode(db, row) for row in _all(db.execute(_EPISODES))]

        return self._read("read the episodes", read)

    def choice(self, host: str, kind: ChoiceKind) -> KeptChoice | Failure | None:
        def read(db: sqlite3.Connection) -> KeptChoice | None:
            row = _one(db.execute(_CHOICE, (host, kind.value)))
            return None if row is None else _choice(row)

        return self._read("read a choice", read)

    def remember(self, choice: KeptChoice) -> Failure | None:
        def change(db: sqlite3.Connection) -> None:
            row = (choice.host, choice.kind.value, choice.name, _text(datetime.now(UTC)))
            _ = db.execute(_REMEMBER, row)
            _ = db.execute(_BOUND_CHOICES, (self.choice_limit,))

        return self._change("keep a choice", change)

    def choices(self) -> tuple[KeptChoice, ...] | Failure:
        """Every answer kept, the last one given first."""

        def read(db: sqlite3.Connection) -> tuple[KeptChoice, ...]:
            return tuple(_choice(row) for row in _all(db.execute(_CHOICES)))

        return self._read("read the choices", read)

    def forget(self, choice: KeptChoice) -> Failure | None:
        def change(db: sqlite3.Connection) -> None:
            _ = db.execute(_FORGET, (choice.host, choice.kind.value))

        return self._change("forget a choice", change)

    def _change[T](self, what: str, change: Callable[[sqlite3.Connection], T]) -> T | Failure:
        def run(db: sqlite3.Connection) -> T:
            with _transaction(db):
                return change(db)

        return self._read(what, run)

    def _read[T](self, what: str, read: Callable[[sqlite3.Connection], T]) -> T | Failure:
        try:
            with closing(self._connect()) as db:
                return read(db)
        except sqlite3.Error as error:
            return Failure(f"cannot {what} in {self.path}: {_sqlite_reason(error)}")
        except OSError as error:
            return Failure(
                f"cannot {what} in {self.path}: {error.strerror or type(error).__name__}"
            )
        except _UnusableError as error:
            return Failure(f"cannot {what} in {self.path}: {error}")

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Created here, 0600, before SQLite creates it with the umask's mode; its -wal
        # and -shm files take the database's mode.
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        db = sqlite3.connect(self.path, timeout=BUSY, isolation_level=None)
        try:
            _ = db.execute("PRAGMA journal_mode = WAL")
            _ = db.execute("PRAGMA foreign_keys = ON")
            _migrate(db)
        except BaseException:
            db.close()
            raise
        return db


@contextmanager
def _transaction(db: sqlite3.Connection) -> Generator[None]:
    # IMMEDIATE takes the write lock at the start, so a second writer waits for it
    # (busy timeout) instead of failing halfway on an upgrade from a read lock.
    _ = db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        _ = db.execute("ROLLBACK")
        raise
    _ = db.execute("COMMIT")


def _version(db: sqlite3.Connection) -> int:
    match _one(db.execute("PRAGMA user_version")):
        case (int(version),):
            return version
        case _:
            msg = "its schema version is unreadable"
            raise _UnusableError(msg)


def _migrate(db: sqlite3.Connection) -> None:
    """Bring the schema up to `SCHEMA_VERSION`, each step once though two processes
    open it together: the version is read again under the write lock."""
    if _version(db) == SCHEMA_VERSION:
        return
    with _transaction(db):
        version = _version(db)
        if version > SCHEMA_VERSION:
            msg = f"written by a newer Orfeo (schema {version}; this one knows {SCHEMA_VERSION})"
            raise _UnusableError(msg)
        for statements in _MIGRATIONS[version:]:
            for statement in statements:
                _ = db.execute(statement)
        # A pragma takes no parameter; the value is this module's own int.
        _ = db.execute(f"PRAGMA user_version = {SCHEMA_VERSION:d}")


def _step_row(step: EpisodeStep) -> tuple[object, ...]:
    slots = [
        {"name": slot.name, "value": slot.value}
        if slot.length is None
        else {"name": slot.name, "length": slot.length}
        for slot in step.slots
    ]
    return (
        step.kind.value,
        step.name,
        step.outcome.value,
        step.reason,
        json.dumps(slots, ensure_ascii=False),
        step.read,
        int(step.held),
    )


def _episode(db: sqlite3.Connection, row: _Row) -> Episode:
    match tuple(row):
        case (int(id_), str(at), str(lang), str(request), str() | None as trust, str(end), seconds):
            pass
        case _:
            msg = f"episode {row[0]!r}: a column has the wrong type"
            raise _UnusableError(msg)
    if not isinstance(seconds, int | float):
        msg = f"episode {id_}: its length is not a number"
        raise _UnusableError(msg)
    try:
        steps = tuple(_step(each) for each in _all(db.execute(_STEPS, (id_,))))
        return Episode(
            at=datetime.fromisoformat(at),
            language=Language(lang),
            request=request,
            end=PlanEnd(end),
            seconds=float(seconds),
            steps=steps,
            trust=None if trust is None else Trust(trust),
        )
    except (ValueError, EpisodeError, json.JSONDecodeError) as error:
        msg = f"episode {id_}: {type(error).__name__}"
        raise _UnusableError(msg) from error


def _step(row: _Row) -> EpisodeStep:
    match tuple(row):
        case (
            str(kind),
            str(name),
            str(outcome),
            str() | None as reason,
            str(slots),
            int() | None as read,
            int(held),
        ):
            return EpisodeStep(
                StepKind(kind),
                name,
                StepOutcome(outcome),
                reason,
                _slots(slots),
                read,
                held=held != 0,
            )
        case _:
            msg = "a step's column has the wrong type"
            raise ValueError(msg)


def _choice(row: _Row) -> KeptChoice:
    match tuple(row):
        case (int(id_), str(host), str(kind), str(name)):
            pass
        case _:
            msg = f"choice {row[0]!r}: a column has the wrong type"
            raise _UnusableError(msg)
    if kind not in ChoiceKind:
        msg = f"choice {id_}: of no kind this Orfeo knows"
        raise _UnusableError(msg)
    return KeptChoice(host, ChoiceKind(kind), name)


def _slots(text: str) -> tuple[EpisodeSlot, ...]:
    loaded: object = json.loads(text)  # pyright: ignore[reportAny]
    return tuple(_slot(each) for each in _listed(loaded, "a step's slots are not a list"))


def _slot(each: object) -> EpisodeSlot:
    match each:
        case {"name": str(name), "length": int(length)}:
            return EpisodeSlot(name, length=length)
        case {"name": str(name), "value": bool() | int() | float() | str() as value}:
            return EpisodeSlot(name, value)
        case {"name": str(name), "value": object() as value}:
            items = _listed(value, "a slot's value is of no slot type")
            texts = tuple(each for each in items if isinstance(each, str))
            if len(texts) != len(items):
                msg = "a slot's list holds other than text"
                raise ValueError(msg)
            return EpisodeSlot(name, texts)
        case _:
            msg = "a slot is neither a value nor a length"
            raise ValueError(msg)


def _listed(value: object, problem: str) -> list[object]:
    if not isinstance(value, list):
        raise ValueError(problem)
    items: list[object] = [*value]
    return items


def _one(cursor: sqlite3.Cursor) -> _Row | None:
    row: _Row | None = cursor.fetchone()  # pyright: ignore[reportAny]
    return row


def _all(cursor: sqlite3.Cursor) -> list[_Row]:
    rows: list[_Row] = cursor.fetchall()
    return rows


def _text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _sqlite_reason(error: sqlite3.Error) -> str:
    """An SQLite error by its code: its message can quote a value bound to a statement."""
    name: str | None = error.sqlite_errorname
    return name or type(error).__name__
