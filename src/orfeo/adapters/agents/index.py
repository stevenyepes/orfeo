"""The voice sessions Orfeo has opened (D-137), kept in a SQLite file in XDG state."""

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from orfeo.application.ports import Failure
from orfeo.domain.conversation import Conversation, ConversationError, Kept

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    directory TEXT NOT NULL,
    created TEXT NOT NULL,
    used TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    auto INTEGER NOT NULL DEFAULT 0,
    project TEXT
)
"""

# A file made before the mode was kept (D-167) has no `auto` column: every session in it
# ran in the default mode, which the column's default says.
_COLUMNS = "PRAGMA table_info(conversations)"
_ADD_AUTO = "ALTER TABLE conversations ADD COLUMN auto INTEGER NOT NULL DEFAULT 0"
# Nor, before D-169, a `project`: each session there is kept as one without a project.
_ADD_PROJECT = "ALTER TABLE conversations ADD COLUMN project TEXT"

_UPSERT = """
INSERT INTO conversations (id, title, directory, created, used, summary, auto, project)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (id) DO UPDATE SET
    title = excluded.title,
    directory = excluded.directory,
    created = excluded.created,
    used = excluded.used,
    summary = excluded.summary,
    auto = excluded.auto,
    project = excluded.project
"""

_SELECT = "SELECT id, title, directory, created, used, summary, auto, project FROM conversations"

type _Row = tuple[object, object, object, object, object, object, object, object]


@dataclass(frozen=True, slots=True)
class SqliteConversationIndex:
    """`conversations.db`, which Orfeo owns. A title and summary say what a session was
    about, so the directory is created 0700 and the file 0600, and no `Failure` quotes
    either. A connection per call: the daemon calls from worker threads."""

    path: Path

    def kept(self) -> list[Kept] | Failure:
        try:
            with closing(self._connect()) as connection:
                rows: list[_Row] = connection.execute(_SELECT).fetchall()
        except (OSError, sqlite3.Error) as error:
            return Failure(f"cannot read {self.path}: {_reason(error)}")
        records: list[Kept] = []
        problems: list[str] = []
        for row in rows:
            match _kept(row):
                case Kept() as one:
                    records.append(one)
                case str() as problem:
                    problems.append(problem)
        if problems:
            return Failure(f"bad rows in {self.path}: {'; '.join(problems)}")
        # Sorted here, not by SQL: ISO text orders by time only when every offset and
        # precision match, and a row written elsewhere need not.
        return sorted(records, key=lambda one: one.used, reverse=True)

    def keep(self, kept: Kept) -> Failure | None:
        conversation = kept.conversation
        values = (
            conversation.id,
            conversation.title,
            conversation.directory,
            _text(kept.created),
            _text(kept.used),
            kept.summary,
            int(conversation.auto),
            conversation.project,
        )
        try:
            with closing(self._connect()) as connection, connection:
                _ = connection.execute(_UPSERT, values)
        except (OSError, sqlite3.Error) as error:
            return Failure(f"cannot save to {self.path}: {_reason(error)}")
        return None

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Created before sqlite opens it, which would leave it to the umask.
        os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600))
        connection = sqlite3.connect(self.path)
        try:
            with connection:
                _ = connection.execute(_SCHEMA)
                info: list[tuple[object, ...]] = connection.execute(_COLUMNS).fetchall()
                columns = {row[1] for row in info}
                if "auto" not in columns:
                    _ = connection.execute(_ADD_AUTO)
                if "project" not in columns:
                    _ = connection.execute(_ADD_PROJECT)
        except BaseException:
            connection.close()
            raise
        return connection


def _kept(row: _Row) -> Kept | str:
    match row:
        case (
            str(id_),
            str(title),
            str(directory),
            str(created),
            str(used),
            str(summary),
            int(auto),
            str() | None as project,
        ):
            pass
        case _:
            return f"id {row[0]!r}: a column is not text"
    try:
        conversation = Conversation(id_, title, directory, auto=auto != 0, project=project)
    except ConversationError as error:
        return f"id {id_!r}: {error}"
    times: list[datetime] = []
    for name, value in (("created", created), ("used", used)):
        try:
            moment = datetime.fromisoformat(value)
        except ValueError:
            return f"id {id_!r}: {name} is not an ISO 8601 time"
        if moment.tzinfo is None:
            return f"id {id_!r}: {name} has no time zone"
        times.append(moment.astimezone(UTC))
    return Kept(conversation, times[0], times[1], summary)


def _text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _reason(error: OSError | sqlite3.Error) -> str:
    if isinstance(error, OSError):
        return error.strerror or str(error)
    return str(error)
