"""The to-dos Orfeo keeps (D-200): `todos.db` in XDG data, through the standard library's
SQLite. The daemon and `orfeo run` both write it, so every call opens its own
connection, waits out the other's lock for a while, and changes it in one transaction.
"""

import os
import sqlite3
from collections.abc import Callable, Generator, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from orfeo.application.ports import Failure
from orfeo.domain.language import Language
from orfeo.domain.repeats import Recurrence, RepeatError, stored_recurrence
from orfeo.domain.todos import Status, ToDo, ToDoError, ToDoLink

BUSY = 2.0
"""Seconds a call waits for the other writer's transaction before giving up."""

_MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """CREATE TABLE todos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            lang TEXT NOT NULL,
            created TEXT NOT NULL,
            due TEXT,
            rung INTEGER NOT NULL DEFAULT 0 CHECK (rung IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
            done_at TEXT,
            link_kind TEXT,
            link_app TEXT,
            link_message_id TEXT,
            link_hint TEXT,
            CHECK ((link_kind IS NULL) = (link_message_id IS NULL))
        ) STRICT""",
        """CREATE TABLE postponements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            todo INTEGER NOT NULL REFERENCES todos (id) ON DELETE CASCADE,
            at TEXT NOT NULL,
            from_due TEXT,
            from_rung INTEGER NOT NULL,
            to_due TEXT NOT NULL
        ) STRICT""",
        "CREATE INDEX todos_due ON todos (status, rung, due)",
        "CREATE INDEX postponements_todo ON postponements (todo)",
    ),
    (
        # D-208: how often a to-do comes back, as `Recurrence.stored` writes it, and
        # each of its times done or missed, as history.
        "ALTER TABLE todos ADD COLUMN repeat TEXT",
        "ALTER TABLE todos ADD COLUMN stopped INTEGER NOT NULL DEFAULT 0 CHECK (stopped IN (0, 1))",
        """CREATE TABLE occurrences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            todo INTEGER NOT NULL REFERENCES todos (id) ON DELETE CASCADE,
            at TEXT NOT NULL,
            due TEXT NOT NULL,
            from_rung INTEGER NOT NULL,
            to_due TEXT NOT NULL,
            done INTEGER NOT NULL CHECK (done IN (0, 1))
        ) STRICT""",
        "CREATE INDEX occurrences_todo ON occurrences (todo)",
    ),
)
"""Each schema version's statements, in order: version N is the first N applied. A
change appends one and never edits an earlier one."""
SCHEMA_VERSION = len(_MIGRATIONS)

_COLUMNS = """id, title, lang, created, due, rung, status, done_at,
    link_kind, link_app, link_message_id, link_hint,
    (SELECT count(*) FROM postponements WHERE todo = todos.id), repeat, stopped"""
_PENDING_ORDER = "ORDER BY due IS NULL, due, created, id"

type _Row = Sequence[object]


class _UnusableError(Exception):
    """The file or a row in it cannot be used; the message says why, never a title."""


class SqliteToDos:
    """`todos.db`, which Orfeo owns. Titles are in it, so the directory is created 0700
    and the file 0600, and no `Failure` quotes one: an SQLite error is named by its
    code. Done and postponed to-dos are kept, with each postponement, as history, and a
    to-do that repeats with each of its times done or missed (D-208)."""

    def __init__(self, path: Path) -> None:
        self.path: Path = path

    def add(  # noqa: PLR0913 - a to-do's parts, and when it was made
        self,
        title: str,
        language: Language,
        created: datetime,
        due: datetime | None = None,
        link: ToDoLink | None = None,
        *,
        repeat: Recurrence | None = None,
    ) -> ToDo | Failure:
        try:
            _ = ToDo(1, title, created, language, due, link=link, repeat=repeat)
        except ToDoError as error:
            return Failure(f"to-do not added: {error}")

        def change(db: sqlite3.Connection) -> ToDo:
            cursor = db.execute(
                """INSERT INTO todos (title, lang, created, due,
                    link_kind, link_app, link_message_id, link_hint, repeat)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    title,
                    language.value,
                    _text(created),
                    _maybe_text(due),
                    *(
                        (None, None, None, None)
                        if link is None
                        else (link.kind, link.app, link.message_id, link.hint)
                    ),
                    None if repeat is None else repeat.stored(),
                ),
            )
            added = _get(db, _rowid(cursor))
            if added is None:
                msg = "the new to-do is not there"
                raise _UnusableError(msg)
            return added

        return self._change("add a to-do", change)

    def done(self, todo_id: int, at: datetime) -> ToDo | Failure | None:
        def change(db: sqlite3.Connection) -> ToDo | None:
            cursor = db.execute(
                "UPDATE todos SET status = 'done', done_at = ? WHERE id = ? AND status = 'open'",
                (_text(at), todo_id),
            )
            return _get(db, todo_id) if cursor.rowcount else None

        return self._change(f"mark to-do {todo_id} done", change)

    def reopen(self, todo_id: int) -> ToDo | Failure | None:
        def change(db: sqlite3.Connection) -> ToDo | None:
            cursor = db.execute(
                """UPDATE todos SET status = 'open', done_at = NULL, stopped = 0
                WHERE id = ? AND status = 'done'""",
                (todo_id,),
            )
            return _get(db, todo_id) if cursor.rowcount else None

        return self._change(f"reopen to-do {todo_id}", change)

    def postpone(self, todo_id: int, due: datetime, at: datetime) -> ToDo | Failure | None:
        if due.utcoffset() is None or at.utcoffset() is None:
            return Failure(f"to-do {todo_id} not put off: its times must be timezone-aware")

        def change(db: sqlite3.Connection) -> ToDo | None:
            before = _one(
                db.execute(
                    "SELECT due, rung FROM todos WHERE id = ? AND status = 'open'", (todo_id,)
                )
            )
            if before is None:
                return None
            _ = db.execute(
                """INSERT INTO postponements (todo, at, from_due, from_rung, to_due)
                VALUES (?, ?, ?, ?, ?)""",
                (todo_id, _text(at), *before, _text(due)),
            )
            _ = db.execute("UPDATE todos SET due = ?, rung = 0 WHERE id = ?", (_text(due), todo_id))
            return _get(db, todo_id)

        return self._change(f"put off to-do {todo_id}", change)

    def advance(self, todo_id: int, due: datetime, at: datetime) -> ToDo | Failure | None:
        if due.utcoffset() is None or at.utcoffset() is None:
            return Failure(f"to-do {todo_id} not done: its times must be timezone-aware")

        def change(db: sqlite3.Connection) -> ToDo | None:
            before = _one(
                db.execute(
                    """SELECT due, rung FROM todos
                    WHERE id = ? AND status = 'open' AND repeat IS NOT NULL""",
                    (todo_id,),
                )
            )
            if before is None:
                return None
            _ = db.execute(
                """INSERT INTO occurrences (todo, at, due, from_rung, to_due, done)
                VALUES (?, ?, ?, ?, ?, 1)""",
                (todo_id, _text(at), *before, _text(due)),
            )
            _ = db.execute("UPDATE todos SET due = ?, rung = 0 WHERE id = ?", (_text(due), todo_id))
            return _get(db, todo_id)

        return self._change(f"mark this time of to-do {todo_id} done", change)

    def unadvance(self, todo_id: int) -> ToDo | Failure | None:
        def change(db: sqlite3.Connection) -> ToDo | None:
            last = _one(
                db.execute(
                    """SELECT occurrences.id, occurrences.due, from_rung, done FROM occurrences
                JOIN todos ON todos.id = occurrences.todo
                WHERE todo = ? AND status = 'open'
                ORDER BY occurrences.id DESC LIMIT 1""",
                    (todo_id,),
                )
            )
            if last is None:
                return None
            occurrence, due, rung, done = last
            if done != 1:
                return None
            _ = db.execute("UPDATE todos SET due = ?, rung = ? WHERE id = ?", (due, rung, todo_id))
            _ = db.execute("DELETE FROM occurrences WHERE id = ?", (occurrence,))
            return _get(db, todo_id)

        return self._change(f"take back this time of to-do {todo_id} done", change)

    def stop(self, todo_id: int, at: datetime) -> ToDo | Failure | None:
        def change(db: sqlite3.Connection) -> ToDo | None:
            cursor = db.execute(
                """UPDATE todos SET status = 'done', done_at = ?, stopped = 1
                WHERE id = ? AND status = 'open' AND repeat IS NOT NULL""",
                (_text(at), todo_id),
            )
            return _get(db, todo_id) if cursor.rowcount else None

        return self._change(f"stop to-do {todo_id} repeating", change)

    def repeating(self) -> tuple[ToDo, ...] | Failure:
        def read(db: sqlite3.Connection) -> tuple[ToDo, ...]:
            cursor = db.execute(
                f"""SELECT {_COLUMNS} FROM todos
                WHERE status = 'open' AND rung = 1 AND repeat IS NOT NULL
                ORDER BY due, id"""  # noqa: S608
            )
            return tuple(_todo(row) for row in _all(cursor))

        return self._read("read the to-dos that repeat", read)

    def roll(
        self, todo_id: int, since: datetime, due: datetime, at: datetime
    ) -> ToDo | Failure | None:
        def change(db: sqlite3.Connection) -> ToDo | None:
            before = _one(
                db.execute(
                    """SELECT rung FROM todos
                    WHERE id = ? AND status = 'open' AND repeat IS NOT NULL AND due = ?""",
                    (todo_id, _text(since)),
                )
            )
            if before is None:
                return None
            _ = db.execute(
                """INSERT INTO occurrences (todo, at, due, from_rung, to_due, done)
                VALUES (?, ?, ?, ?, ?, 0)""",
                (todo_id, _text(at), _text(since), *before, _text(due)),
            )
            _ = db.execute("UPDATE todos SET due = ?, rung = 1 WHERE id = ?", (_text(due), todo_id))
            return _get(db, todo_id)

        return self._change(f"move to-do {todo_id} to its next time", change)

    def unpostpone(self, todo_id: int) -> ToDo | Failure | None:
        def change(db: sqlite3.Connection) -> ToDo | None:
            last = _one(
                db.execute(
                    """SELECT postponements.id, from_due, from_rung FROM postponements
                JOIN todos ON todos.id = postponements.todo
                WHERE todo = ? AND status = 'open'
                ORDER BY postponements.id DESC LIMIT 1""",
                    (todo_id,),
                )
            )
            if last is None:
                return None
            postponement, due, rung = last
            _ = db.execute("UPDATE todos SET due = ?, rung = ? WHERE id = ?", (due, rung, todo_id))
            _ = db.execute("DELETE FROM postponements WHERE id = ?", (postponement,))
            return _get(db, todo_id)

        return self._change(f"take back putting off to-do {todo_id}", change)

    def remove(self, todo_id: int) -> bool | Failure:
        def change(db: sqlite3.Connection) -> bool:
            return db.execute("DELETE FROM todos WHERE id = ?", (todo_id,)).rowcount > 0

        return self._change(f"remove to-do {todo_id}", change)

    def mark_rung(self, todo_id: int) -> bool | Failure:
        def change(db: sqlite3.Connection) -> bool:
            cursor = db.execute(
                """UPDATE todos SET rung = 1
                WHERE id = ? AND status = 'open' AND rung = 0 AND due IS NOT NULL""",
                (todo_id,),
            )
            return cursor.rowcount > 0

        return self._change(f"mark to-do {todo_id} rung", change)

    def get(self, todo_id: int) -> ToDo | Failure | None:
        return self._read(f"read to-do {todo_id}", lambda db: _get(db, todo_id))

    def pending(self) -> tuple[ToDo, ...] | Failure:
        def read(db: sqlite3.Connection) -> tuple[ToDo, ...]:
            cursor = db.execute(
                f"SELECT {_COLUMNS} FROM todos WHERE status = 'open' {_PENDING_ORDER}"  # noqa: S608
            )
            return tuple(_todo(row) for row in _all(cursor))

        return self._read("read the to-dos", read)

    def next_due(self) -> ToDo | Failure | None:
        def read(db: sqlite3.Connection) -> ToDo | None:
            row = _one(
                db.execute(
                    f"""SELECT {_COLUMNS} FROM todos
                    WHERE status = 'open' AND rung = 0 AND due IS NOT NULL
                    ORDER BY due, id LIMIT 1"""  # noqa: S608
                )
            )
            return None if row is None else _todo(row)

        return self._read("read the next to-do due", read)

    def _change[T](self, what: str, change: Callable[[sqlite3.Connection], T]) -> T | Failure:
        """`change` in one transaction, taken at once so two writers queue up."""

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


def _get(db: sqlite3.Connection, todo_id: int) -> ToDo | None:
    row = _one(db.execute(f"SELECT {_COLUMNS} FROM todos WHERE id = ?", (todo_id,)))  # noqa: S608
    return None if row is None else _todo(row)


def _rowid(cursor: sqlite3.Cursor) -> int:
    rowid = cursor.lastrowid
    if rowid is None:
        msg = "the new to-do has no id"
        raise _UnusableError(msg)
    return rowid


def _one(cursor: sqlite3.Cursor) -> _Row | None:
    row: _Row | None = cursor.fetchone()  # pyright: ignore[reportAny]
    return row


def _all(cursor: sqlite3.Cursor) -> list[_Row]:
    rows: list[_Row] = cursor.fetchall()
    return rows


def _todo(row: _Row) -> ToDo:
    match tuple(row):
        case (
            int(todo_id),
            str(title),
            str(lang),
            str(created),
            str() | None as due,
            int(rung),
            str(status),
            str() | None as done_at,
            str() | None as kind,
            str() | None as app,
            str() | None as message_id,
            str() | None as hint,
            int(postponed),
            str() | None as repeat,
            int(stopped),
        ):
            pass
        case _:
            msg = "a to-do's row is not of the schema's form"
            raise _UnusableError(msg)
    try:
        return ToDo(
            todo_id,
            title,
            _time(created),
            Language(lang),
            None if due is None else _time(due),
            rung=bool(rung),
            link=None
            if kind is None or message_id is None
            else ToDoLink(kind, app or "", message_id, hint or ""),
            status=Status(status),
            done_at=None if done_at is None else _time(done_at),
            postponed=postponed,
            repeat=None if repeat is None else stored_recurrence(repeat),
            stopped=bool(stopped),
        )
    except ValueError as error:
        # Never `str(error)`: it may quote a column, though not the title.
        msg = f"to-do {todo_id} holds a value of the wrong form ({type(error).__name__})"
        raise _UnusableError(msg) from error
    except (ToDoError, RepeatError) as error:
        msg = f"to-do {todo_id} is not one: {error}"
        raise _UnusableError(msg) from error


def _text(at: datetime) -> str:
    """UTC, to the second, one width: the text sorts as the time does."""
    return at.astimezone(UTC).isoformat(timespec="seconds")


def _maybe_text(at: datetime | None) -> str | None:
    return None if at is None else _text(at)


def _time(text: str) -> datetime:
    # In the machine's zone as it is now: a due time is said in local hours.
    return datetime.fromisoformat(text).astimezone()


def _sqlite_reason(error: sqlite3.Error) -> str:
    """An SQLite error by its code: its message can quote a value bound to a statement."""
    name: str | None = error.sqlite_errorname
    return name or type(error).__name__
