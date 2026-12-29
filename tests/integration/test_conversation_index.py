import sqlite3
import stat
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from orfeo.adapters.agents.index import SqliteConversationIndex
from orfeo.application.ports import ConversationIndex, Failure
from orfeo.domain.conversation import Conversation, Kept

START = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)
INSERT = """
INSERT INTO conversations (id, title, directory, created, used, summary)
VALUES (?, ?, ?, ?, ?, ?)
"""


def kept(n: int, *, used: int | None = None, title: str | None = None) -> Kept:
    return Kept(
        Conversation(f"session-{n}", title or f"logs {n}", f"/home/user/project{n}"),
        created=START + timedelta(minutes=n),
        used=START + timedelta(hours=n if used is None else used),
        summary=f"summary {n}",
    )


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_satisfies_the_port(tmp_path: Path) -> None:
    index: ConversationIndex = SqliteConversationIndex(tmp_path / "conversations.db")
    assert index.kept() == []


def test_round_trip_keeps_every_field(tmp_path: Path) -> None:
    index = SqliteConversationIndex(tmp_path / "conversations.db")
    assert index.keep(kept(1)) is None
    assert index.kept() == [kept(1)]


def test_the_auto_mode_is_kept_and_changed_in_place(tmp_path: Path) -> None:
    index = SqliteConversationIndex(tmp_path / "conversations.db")
    one = kept(1)
    auto = replace(one, conversation=replace(one.conversation, auto=True))
    assert index.keep(auto) is None
    assert index.kept() == [auto]
    assert index.keep(one) is None
    assert index.kept() == [one]


def test_the_project_is_kept_and_none_without_one(tmp_path: Path) -> None:
    """D-169: a project runs one session, so the index knows which is whose."""
    index = SqliteConversationIndex(tmp_path / "conversations.db")
    one = kept(1)
    tests = replace(one, conversation=replace(one.conversation, project="demeteo"))
    assert index.keep(tests) is None
    assert index.keep(kept(2)) is None
    assert index.kept() == [kept(2), tests]


def test_a_file_from_before_projects_reads_none_and_takes_one(tmp_path: Path) -> None:
    path = tmp_path / "conversations.db"
    with sqlite3.connect(path) as connection:
        _ = connection.execute(
            "CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL,"
            + " directory TEXT NOT NULL, created TEXT NOT NULL, used TEXT NOT NULL,"
            + " summary TEXT NOT NULL DEFAULT '', auto INTEGER NOT NULL DEFAULT 0)"
        )
        _ = connection.execute(
            "INSERT INTO conversations VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("old", "logs", "/srv", START.isoformat(), START.isoformat(), "s", 1),
        )
    connection.close()
    index = SqliteConversationIndex(path)
    old = Conversation("old", "logs", "/srv", auto=True)
    assert index.kept() == [Kept(old, START, START, "s")]
    moved = Kept(replace(old, project="demeteo"), START, START, "s")
    assert index.keep(moved) is None
    assert index.kept() == [moved]


def test_a_file_from_before_the_mode_was_kept_reads_as_default_and_takes_it(
    tmp_path: Path,
) -> None:
    path = tmp_path / "conversations.db"
    with sqlite3.connect(path) as connection:
        _ = connection.execute(
            "CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL,"
            + " directory TEXT NOT NULL, created TEXT NOT NULL, used TEXT NOT NULL,"
            + " summary TEXT NOT NULL DEFAULT '')"
        )
        _ = connection.execute(
            "INSERT INTO conversations VALUES (?, ?, ?, ?, ?, ?)",
            ("old", "logs", "/srv", START.isoformat(), START.isoformat(), "s"),
        )
    connection.close()
    index = SqliteConversationIndex(path)
    assert index.kept() == [Kept(Conversation("old", "logs", "/srv"), START, START, "s")]
    switched = Kept(Conversation("old", "logs", "/srv", auto=True), START, START, "s")
    assert index.keep(switched) is None
    assert index.kept() == [switched]


def test_times_come_back_aware_in_utc(tmp_path: Path) -> None:
    madrid = timezone(timedelta(hours=1))
    one = Kept(
        Conversation("s", "logs", "/srv"),
        created=datetime(2026, 11, 24, 10, 0, tzinfo=madrid),
        used=datetime(2026, 11, 24, 10, 30, 0, 250000, tzinfo=madrid),
    )
    index = SqliteConversationIndex(tmp_path / "conversations.db")
    assert index.keep(one) is None
    match index.kept():
        case [back]:
            assert back.created == datetime(2026, 11, 24, 9, 0, tzinfo=UTC)
            assert back.created.tzinfo is UTC
            assert back.used == one.used
            assert back.summary == ""
        case other:
            raise AssertionError(other)


def test_most_recently_used_first(tmp_path: Path) -> None:
    index = SqliteConversationIndex(tmp_path / "conversations.db")
    for n, used in ((1, 5), (2, 9), (3, 1)):
        assert index.keep(kept(n, used=used)) is None
    assert index.kept() == [kept(2, used=9), kept(1, used=5), kept(3, used=1)]


def test_keep_replaces_by_conversation_id(tmp_path: Path) -> None:
    index = SqliteConversationIndex(tmp_path / "conversations.db")
    assert index.keep(kept(1)) is None
    assert index.keep(kept(2)) is None
    newer = kept(1, used=7, title="renamed")
    assert index.keep(newer) is None
    assert index.kept() == [newer, kept(2)]


def test_missing_directory_and_file_are_created_private(tmp_path: Path) -> None:
    path = tmp_path / "state" / "orfeo" / "conversations.db"
    index = SqliteConversationIndex(path)
    assert index.kept() == []
    assert mode(path.parent) == 0o700
    assert mode(path) == 0o600
    assert index.keep(kept(1)) is None
    assert SqliteConversationIndex(path).kept() == [kept(1)]


def test_corrupt_database_is_a_failure(tmp_path: Path) -> None:
    path = tmp_path / "conversations.db"
    _ = path.write_bytes(b"not a database, just some bytes " * 64)
    index = SqliteConversationIndex(path)
    assert isinstance(index.kept(), Failure)
    assert isinstance(index.keep(kept(1)), Failure)


def test_unopenable_path_is_a_failure(tmp_path: Path) -> None:
    path = tmp_path / "conversations.db"
    path.mkdir()
    index = SqliteConversationIndex(path)
    assert isinstance(index.kept(), Failure)
    assert isinstance(index.keep(kept(1)), Failure)


def test_a_row_the_domain_rejects_is_a_failure_naming_its_id(tmp_path: Path) -> None:
    path = tmp_path / "conversations.db"
    index = SqliteConversationIndex(path)
    assert index.keep(kept(1)) is None
    with sqlite3.connect(path) as connection:
        _ = connection.execute(
            INSERT,
            ("broken-id", "secret title", "relative/dir", START.isoformat(), START.isoformat(), ""),
        )
    connection.close()
    result = index.kept()
    assert isinstance(result, Failure)
    assert "broken-id" in result.message
    assert "secret title" not in result.message


def test_a_naive_or_unparseable_time_is_a_failure_naming_its_id(tmp_path: Path) -> None:
    path = tmp_path / "conversations.db"
    index = SqliteConversationIndex(path)
    assert index.kept() == []
    with sqlite3.connect(path) as connection:
        _ = connection.executemany(
            INSERT,
            [
                ("naive", "t", "/srv", "2026-11-24T09:00:00", START.isoformat(), ""),
                ("garbled", "t", "/srv", START.isoformat(), "yesterday", ""),
            ],
        )
    connection.close()
    result = index.kept()
    assert isinstance(result, Failure)
    assert "'naive'" in result.message
    assert "'garbled'" in result.message


def test_a_column_of_the_wrong_type_is_a_failure(tmp_path: Path) -> None:
    path = tmp_path / "conversations.db"
    index = SqliteConversationIndex(path)
    assert index.kept() == []
    with sqlite3.connect(path) as connection:
        _ = connection.execute(
            INSERT,
            ("blob", b"bytes", "/srv", START.isoformat(), START.isoformat(), ""),
        )
    connection.close()
    result = index.kept()
    assert isinstance(result, Failure)
    assert "'blob'" in result.message
