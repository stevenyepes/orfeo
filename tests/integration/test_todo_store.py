"""`todos.db` (D-200): the to-dos Orfeo keeps, in SQLite, in a temporary directory."""

import sqlite3
import stat
import threading
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest

from orfeo.adapters.todos import sqlite as store_module
from orfeo.adapters.todos.sqlite import SCHEMA_VERSION, SqliteToDos
from orfeo.application.ports import Failure
from orfeo.domain.dates import Every
from orfeo.domain.language import Language
from orfeo.domain.repeats import Recurrence
from orfeo.domain.todos import Status, ToDo, ToDoLink

MADE = datetime(2026, 12, 3, 14, 20, 7, tzinfo=UTC)
DUE = datetime(2026, 12, 4, 14, 0, tzinfo=UTC)
LINK = ToDoLink("mail.thread", "mailspring", "<CAF=abc@mail.gmail.com>", "t-42")
PRIVATE = "Contrato con ACME confidencial"
ES, EN = Language.ES, Language.EN


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "orfeo" / "todos.db"


@pytest.fixture
def store(path: Path) -> SqliteToDos:
    return SqliteToDos(path)


def added(store: SqliteToDos, title: str = "comprar pan", **kwargs: object) -> ToDo:
    due = kwargs.get("due")
    link = kwargs.get("link")
    todo = store.add(
        title,
        ES,
        MADE,
        due if isinstance(due, datetime) else None,
        link if isinstance(link, ToDoLink) else None,
    )
    assert isinstance(todo, ToDo), todo
    return todo


@pytest.fixture
def raw(path: Path, store: SqliteToDos) -> Iterator[sqlite3.Connection]:
    """A connection of another process's, on a store already made."""
    assert store.pending() == ()
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        yield db


def test_a_to_do_is_kept_with_its_due_time_and_link(store: SqliteToDos) -> None:
    todo = added(store, PRIVATE, due=DUE, link=LINK)
    assert todo == ToDo(1, PRIVATE, MADE, ES, DUE, link=LINK)
    assert todo.due is not None
    assert todo.due.utcoffset() is not None
    assert store.get(1) == todo
    assert store.get(2) is None
    undated = store.add("llamar", EN, MADE + timedelta(seconds=1))
    assert undated == ToDo(2, "llamar", MADE + timedelta(seconds=1), EN)


def test_times_are_kept_to_the_second(store: SqliteToDos) -> None:
    todo = added(store, due=DUE + timedelta(microseconds=5))
    assert todo.due == DUE


def test_pending_is_soonest_due_first_then_the_undated_in_the_order_made(
    store: SqliteToDos,
) -> None:
    undated = added(store, "a")
    later = added(store, "b", due=DUE + timedelta(days=1))
    sooner = added(store, "c", due=DUE)
    assert store.pending() == (sooner, later, undated)


def test_a_done_to_do_is_kept_as_history_and_can_be_reopened(
    store: SqliteToDos, raw: sqlite3.Connection
) -> None:
    todo = added(store)
    done = store.done(todo.id, MADE + timedelta(hours=1))
    assert done == ToDo(
        1, "comprar pan", MADE, ES, status=Status.DONE, done_at=MADE + timedelta(hours=1)
    )
    assert store.pending() == ()
    assert store.done(todo.id, MADE) is None
    assert raw.execute("SELECT status FROM todos").fetchall() == [("done",)]
    assert store.reopen(todo.id) == todo
    assert store.reopen(todo.id) is None
    assert store.done(99, MADE) is None


def test_a_postponement_is_kept_and_can_be_taken_back(
    store: SqliteToDos, raw: sqlite3.Connection
) -> None:
    todo = added(store, due=DUE)
    assert store.mark_rung(todo.id) is True
    later = DUE + timedelta(days=1)
    postponed = store.postpone(todo.id, later, MADE + timedelta(hours=2))
    assert postponed == ToDo(1, "comprar pan", MADE, ES, later, rung=False, postponed=1)
    assert raw.execute(
        "SELECT todo, from_due, from_rung, to_due FROM postponements"
    ).fetchall() == [(1, "2026-12-04T14:00:00+00:00", 1, "2026-12-05T14:00:00+00:00")]
    back = store.unpostpone(todo.id)
    assert back == ToDo(1, "comprar pan", MADE, ES, DUE, rung=True)
    assert store.unpostpone(todo.id) is None
    assert raw.execute("SELECT count(*) FROM postponements").fetchone() == (0,)
    assert store.postpone(99, later, MADE) is None


def test_an_undated_to_do_put_off_gets_a_due_time(store: SqliteToDos) -> None:
    todo = added(store)
    assert store.postpone(todo.id, DUE, MADE) == ToDo(1, "comprar pan", MADE, ES, DUE, postponed=1)
    assert store.unpostpone(todo.id) == todo


def test_a_done_to_do_cannot_be_put_off(store: SqliteToDos) -> None:
    todo = added(store, due=DUE)
    assert store.postpone(todo.id, DUE, MADE) is not None
    _ = store.done(todo.id, MADE)
    assert store.postpone(todo.id, DUE + timedelta(days=1), MADE) is None
    assert store.unpostpone(todo.id) is None


def test_removing_forgets_the_to_do_and_its_history(
    store: SqliteToDos, raw: sqlite3.Connection
) -> None:
    todo = added(store)
    _ = store.postpone(todo.id, DUE, MADE)
    assert store.remove(todo.id) is True
    assert store.remove(todo.id) is False
    assert raw.execute("SELECT count(*) FROM postponements").fetchone() == (0,)
    # An id is never given twice, even after the last one was removed.
    assert added(store).id == 2


def test_the_next_due_is_the_soonest_unrung_open_one(store: SqliteToDos) -> None:
    assert store.next_due() is None
    _ = added(store, "sin fecha")
    later = added(store, "luego", due=DUE + timedelta(hours=1))
    sooner = added(store, "pronto", due=DUE)
    assert store.next_due() == sooner
    assert store.mark_rung(sooner.id) is True
    assert store.mark_rung(sooner.id) is False
    assert store.next_due() == later
    _ = store.done(later.id, MADE)
    assert store.mark_rung(later.id) is False
    assert store.next_due() is None
    assert store.mark_rung(1) is False


def test_two_stores_on_one_file_see_each_other_s_writes(path: Path) -> None:
    daemon, run = SqliteToDos(path), SqliteToDos(path)
    first = added(daemon, "uno")
    second = added(run, "dos", due=DUE)
    assert daemon.pending() == (second, first)
    assert run.done(first.id, MADE) is not None
    assert daemon.get(first.id) == run.get(first.id)
    assert daemon.next_due() == second


def test_a_writer_waits_for_the_other_s_transaction(store: SqliteToDos, path: Path) -> None:
    assert store.pending() == ()
    with closing(sqlite3.connect(path, isolation_level=None, check_same_thread=False)) as other:
        _ = other.execute("BEGIN IMMEDIATE")
        _ = other.execute(
            "INSERT INTO todos (title, lang, created) VALUES ('ajeno', 'es', ?)",
            (MADE.isoformat(),),
        )
        timer = threading.Timer(0.3, lambda: other.execute("COMMIT"))
        timer.start()
        try:
            todo = added(store)
        finally:
            timer.join()
    assert todo.id == 2


def test_a_change_that_reads_first_waits_rather_than_fails(store: SqliteToDos, path: Path) -> None:
    # Putting off reads the to-do, then writes: begun before the other's commit, a
    # deferred transaction would read a stale snapshot and fail to write at all.
    todo = added(store, due=DUE)
    with closing(sqlite3.connect(path, isolation_level=None, check_same_thread=False)) as other:
        _ = other.execute("BEGIN IMMEDIATE")
        _ = other.execute("UPDATE todos SET rung = 1")
        timer = threading.Timer(0.3, lambda: other.execute("COMMIT"))
        timer.start()
        try:
            postponed = store.postpone(todo.id, DUE + timedelta(days=1), MADE)
        finally:
            timer.join()
    assert isinstance(postponed, ToDo), postponed
    assert store.unpostpone(todo.id) == ToDo(1, "comprar pan", MADE, ES, DUE, rung=True)


def test_a_writer_that_waits_too_long_fails_without_quoting_the_title(
    store: SqliteToDos, raw: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_module, "BUSY", 0.05)
    _ = raw.execute("BEGIN IMMEDIATE")
    try:
        failure = store.add(PRIVATE, ES, MADE)
    finally:
        _ = raw.execute("ROLLBACK")
    assert isinstance(failure, Failure)
    assert failure.message.startswith("cannot add a to-do in ")
    assert failure.message.endswith(": SQLITE_BUSY")
    assert PRIVATE not in failure.message


def test_the_file_is_private_and_in_wal_mode(
    store: SqliteToDos, path: Path, raw: sqlite3.Connection
) -> None:
    # Another connection open keeps the write-ahead log, which the last one deletes.
    assert raw.execute("SELECT count(*) FROM todos").fetchone() == (0,)
    _ = added(store)
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    wal = path.with_name(path.name + "-wal")
    assert stat.S_IMODE(wal.stat().st_mode) == 0o600
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert db.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)


def test_an_empty_file_is_given_the_schema(path: Path) -> None:
    path.parent.mkdir(mode=0o700)
    path.touch(mode=0o600)
    store = SqliteToDos(path)
    assert added(store).id == 1


def test_a_file_from_a_newer_orfeo_is_left_alone(path: Path) -> None:
    path.parent.mkdir(mode=0o700)
    with closing(sqlite3.connect(path)) as db:
        _ = db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    failure = SqliteToDos(path).pending()
    assert isinstance(failure, Failure)
    assert failure.message.endswith(
        f"written by a newer Orfeo (schema {SCHEMA_VERSION + 1}; this one knows {SCHEMA_VERSION})"
    )
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == []


def test_a_row_edited_by_hand_fails_without_quoting_its_title(
    store: SqliteToDos, raw: sqlite3.Connection
) -> None:
    _ = added(store, PRIVATE)
    _ = raw.execute("UPDATE todos SET lang = 'fr'")
    failure = store.pending()
    assert failure == Failure(
        f"cannot read the to-dos in {store.path}: to-do 1 holds a value of the wrong form"
        + " (ValueError)"
    )
    _ = raw.execute("UPDATE todos SET lang = 'es', title = ?", ("Contrato\nfirmado",))
    failure = store.get(1)
    assert failure == Failure(
        f"cannot read to-do 1 in {store.path}: to-do 1 is not one: title: must be one line"
        + " without control characters"
    )


def test_a_bad_title_is_never_added_nor_quoted(store: SqliteToDos) -> None:
    failure = store.add(PRIVATE + "\n" + "x" * 200, ES, MADE)
    assert failure == Failure(
        "to-do not added: title: longer than 120 characters; title: must be one line without"
        + " control characters"
    )
    assert store.pending() == ()


def test_naive_times_are_refused(store: SqliteToDos) -> None:
    naive = datetime(2026, 12, 4, 9, 0)
    assert store.add("x", ES, naive) == Failure("to-do not added: created: must be timezone-aware")
    todo = added(store)
    assert store.postpone(todo.id, naive, MADE) == Failure(
        "to-do 1 not put off: its times must be timezone-aware"
    )


def test_a_file_it_cannot_open_says_why(store: SqliteToDos, path: Path) -> None:
    _ = added(store)
    path.chmod(0o400)
    path.with_name(path.name + "-wal").unlink(missing_ok=True)
    try:
        failure = store.done(1, MADE)
    finally:
        path.chmod(0o600)
    assert failure == Failure(f"cannot mark to-do 1 done in {path}: Permission denied")


def test_a_directory_it_cannot_make_says_why(tmp_path: Path) -> None:
    blocker = tmp_path / "orfeo"
    blocker.write_text("not a directory")
    failure = SqliteToDos(blocker / "todos.db").pending()
    assert failure == Failure(f"cannot read the to-dos in {blocker / 'todos.db'}: File exists")


# --- to-dos that repeat (D-208) -----------------------------------------------------------

WEEKLY = Recurrence(Every.WEEKS, 1, time(9), date(2026, 12, 4), frozenset({4}))
"""Every Friday at nine, from Friday 4 December 2026."""
NEXT = DUE + timedelta(weeks=1)


def test_a_to_do_that_repeats_is_kept_with_how_often(store: SqliteToDos) -> None:
    todo = store.add("sacar la basura", ES, MADE, DUE, repeat=WEEKLY)
    assert todo == ToDo(1, "sacar la basura", MADE, ES, DUE, repeat=WEEKLY)
    assert store.pending() == (todo,)
    assert store.add("x", ES, MADE, repeat=WEEKLY) == Failure(
        "to-do not added: repeat: a to-do that comes back is always due"
    )


def test_one_time_done_moves_it_on_and_is_kept_as_history(
    store: SqliteToDos, raw: sqlite3.Connection
) -> None:
    todo = store.add("sacar la basura", ES, MADE, DUE, repeat=WEEKLY)
    assert isinstance(todo, ToDo)
    assert store.mark_rung(todo.id) is True
    moved = store.advance(todo.id, NEXT, MADE + timedelta(days=1))
    assert moved == replace(todo, due=NEXT)
    assert raw.execute("SELECT todo, due, from_rung, to_due, done FROM occurrences").fetchall() == [
        (1, "2026-12-04T14:00:00+00:00", 1, "2026-12-11T14:00:00+00:00", 1)
    ]
    assert store.unadvance(todo.id) == replace(todo, rung=True)
    assert store.unadvance(todo.id) is None
    assert raw.execute("SELECT count(*) FROM occurrences").fetchone() == (0,)


def test_only_an_open_to_do_that_repeats_is_moved_on(store: SqliteToDos) -> None:
    once = added(store, due=DUE)
    assert store.advance(once.id, NEXT, MADE) is None
    assert store.stop(once.id, MADE) is None
    assert store.advance(99, NEXT, MADE) is None
    assert store.advance(once.id, NEXT.replace(tzinfo=None), MADE) == Failure(
        "to-do 1 not done: its times must be timezone-aware"
    )


def test_stopping_closes_it_and_reopening_takes_that_back(store: SqliteToDos) -> None:
    todo = store.add("regar", ES, MADE, DUE, repeat=WEEKLY)
    assert isinstance(todo, ToDo)
    stopped = store.stop(todo.id, MADE + timedelta(hours=1))
    assert stopped == replace(
        todo, status=Status.DONE, done_at=MADE + timedelta(hours=1), stopped=True
    )
    assert store.pending() == ()
    assert store.stop(todo.id, MADE) is None
    assert store.advance(todo.id, NEXT, MADE) is None
    assert store.reopen(todo.id) == todo


def test_a_missed_time_rolls_it_on_once_and_rung(
    store: SqliteToDos, raw: sqlite3.Connection
) -> None:
    todo = store.add("regar", ES, MADE, DUE, repeat=WEEKLY)
    assert isinstance(todo, ToDo)
    assert store.repeating() == ()
    assert store.mark_rung(todo.id) is True
    rung = replace(todo, rung=True)
    assert store.repeating() == (rung,)
    rolled = store.roll(todo.id, DUE, NEXT, NEXT + timedelta(minutes=1))
    assert rolled == replace(rung, due=NEXT)
    assert store.roll(todo.id, DUE, NEXT, NEXT) is None
    assert raw.execute("SELECT due, from_rung, to_due, done FROM occurrences").fetchall() == [
        ("2026-12-04T14:00:00+00:00", 1, "2026-12-11T14:00:00+00:00", 0)
    ]
    assert store.unadvance(todo.id) is None


def test_a_file_of_the_first_schema_is_brought_up_to_date(path: Path) -> None:
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        for statement in store_module._MIGRATIONS[0]:  # pyright: ignore[reportPrivateUsage]
            _ = db.execute(statement)
        _ = db.execute("PRAGMA user_version = 1")
        _ = db.execute(
            "INSERT INTO todos (title, lang, created, due) VALUES (?, ?, ?, ?)",
            ("comprar pan", "es", "2026-12-03T14:20:07+00:00", "2026-12-04T14:00:00+00:00"),
        )
    store = SqliteToDos(path)
    assert store.pending() == (ToDo(1, "comprar pan", MADE, ES, DUE),)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
    assert SCHEMA_VERSION == 2


def test_a_stored_repeat_edited_by_hand_fails_without_quoting_its_title(
    store: SqliteToDos, raw: sqlite3.Connection
) -> None:
    _ = store.add(PRIVATE, ES, MADE, DUE, repeat=WEEKLY)
    _ = raw.execute("UPDATE todos SET repeat = 'weeks/1/-/-/-/09:00/2026-12-04'")
    failure = store.pending()
    assert isinstance(failure, Failure)
    assert PRIVATE not in failure.message
    assert failure.message.startswith(f"cannot read the to-dos in {store.path}: to-do 1 is not one")
