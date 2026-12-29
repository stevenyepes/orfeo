"""`timers.json` (D-103): pending timers across a daemon restart, in a temporary dir."""

import json
import os
import stat
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

import pytest
from pydantic import BaseModel, ConfigDict, TypeAdapter

from orfeo.adapters.timers.json_file import JsonTimers
from orfeo.application.ports import Failure
from orfeo.domain.language import Language
from orfeo.domain.timers import Timer, TimerBook

DUE = datetime(2026, 11, 20, 14, 5, tzinfo=UTC)
NOTE = "comprar el regalo de Ana"
BOOK = TimerBook(
    (
        Timer(2, timedelta(seconds=2.5), DUE, Language.ES),
        Timer(4, timedelta(hours=1), DUE + timedelta(hours=1), Language.EN, NOTE),
    ),
    last_id=7,
)


class _Timer(BaseModel):
    """What a person reads in the file: plain JSON values, every key named."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    id: int
    lang: str
    length: float
    due: str
    note: str | None


class _Doc(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    version: int
    last_id: int
    timers: list[_Timer]


DOC: TypeAdapter[_Doc] = TypeAdapter(_Doc)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "state" / "orfeo" / "timers.json"


def test_a_saved_book_loads_back_as_it_was(path: Path) -> None:
    store = JsonTimers(path)
    assert store.save(BOOK) is None
    loaded = JsonTimers(path).load()
    assert loaded == BOOK
    assert isinstance(loaded, TimerBook)
    assert all(t.due.utcoffset() is not None for t in loaded.timers)


def test_the_file_is_json_a_person_can_read(path: Path) -> None:
    assert JsonTimers(path).save(BOOK) is None
    doc = DOC.validate_json(path.read_bytes())
    assert (doc.version, doc.last_id) == (1, 7)
    first, second = doc.timers
    assert (first.id, first.lang, first.length, first.note) == (2, "es", 2.5, None)
    assert datetime.fromisoformat(first.due) == DUE
    assert (second.note, second.length) == (NOTE, 3600.0)


def test_the_file_is_private_and_no_temporary_file_is_left(path: Path) -> None:
    assert JsonTimers(path).save(BOOK) is None
    assert JsonTimers(path).save(TimerBook(last_id=7)) is None
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert [p.name for p in path.parent.iterdir()] == ["timers.json"]
    assert JsonTimers(path).load() == TimerBook(last_id=7)


def test_a_save_that_fails_midway_leaves_the_old_book_whole(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert JsonTimers(path).save(BOOK) is None

    def no_space(_fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", no_space)
    failure = JsonTimers(path).save(TimerBook(last_id=9))
    assert failure == Failure(f"cannot save {path}: No space left on device")
    assert [p.name for p in path.parent.iterdir()] == ["timers.json"]
    assert JsonTimers(path).load() == BOOK


def test_no_file_is_an_empty_book(path: Path) -> None:
    assert JsonTimers(path).load() == TimerBook()


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b'{"last_id": 1, "timers": [', "<root>: Invalid JSON"),
        (
            json.dumps(
                {
                    "last_id": 1,
                    "timers": [
                        {
                            "id": 1,
                            "lang": "fr",
                            "length": 60.0,
                            "due": "2026-11-20T14:05:00+00:00",
                            "note": NOTE,
                        }
                    ],
                }
            ).encode(),
            "timers.0.lang: Input should be 'es' or 'en'",
        ),
        (
            json.dumps(
                {
                    "last_id": 1,
                    "timers": [
                        {
                            "id": 1,
                            "lang": "es",
                            "length": 60.0,
                            "due": "2026-11-20T14:05:00",
                            "note": NOTE,
                        }
                    ],
                }
            ).encode(),
            "timers.0.due: Input should have timezone info",
        ),
        (
            json.dumps(
                {
                    "last_id": 1,
                    "timers": [
                        {
                            "id": 3,
                            "lang": "es",
                            "length": 60.0,
                            "due": "2026-11-20T14:05:00+00:00",
                            "note": NOTE,
                        }
                    ],
                }
            ).encode(),
            "the last id 1 is below a timer's id 3",
        ),
        (b"\xff\xfe", "<root>: Invalid JSON"),
    ],
)
def test_a_book_that_cannot_be_loaded_is_moved_aside_and_never_quoted(
    path: Path, content: bytes, reason: str
) -> None:
    path.parent.mkdir(parents=True)
    _ = path.write_bytes(content)
    failure = JsonTimers(path).load()
    assert isinstance(failure, Failure)
    assert str(failure).startswith(f"ignoring {path}, moved to timers.json.bad: ")
    assert reason in str(failure)
    assert NOTE not in str(failure)
    assert not path.exists()
    assert path.with_name("timers.json.bad").read_bytes() == content
    assert JsonTimers(path).save(BOOK) is None
    assert JsonTimers(path).load() == BOOK


def test_a_book_that_cannot_be_moved_aside_says_so(path: Path) -> None:
    path.parent.mkdir(parents=True)
    _ = path.write_bytes(b"not json")
    path.parent.chmod(0o500)
    try:
        failure = JsonTimers(path).load()
    finally:
        path.parent.chmod(0o700)
    assert isinstance(failure, Failure)
    assert str(failure).startswith(f"ignoring {path}: <root>: Invalid JSON")
    assert str(failure).endswith("(not moved aside: Permission denied)")


@pytest.fixture
def madrid(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TZ", "Europe/Madrid")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("madrid")
def test_a_due_time_loads_in_the_machine_s_zone_as_it_is_now(path: Path) -> None:
    path.parent.mkdir(parents=True)
    saved = {
        "last_id": 1,
        "timers": [{"id": 1, "lang": "es", "length": 60.0, "due": "2026-11-20T14:05:00+00:00"}],
    }
    _ = path.write_text(json.dumps(saved), encoding="utf-8")
    loaded = JsonTimers(path).load()
    assert isinstance(loaded, TimerBook)
    (timer,) = loaded.timers
    assert timer.due == DUE
    assert (timer.due.hour, timer.due.utcoffset()) == (15, timedelta(hours=1))


def test_a_book_that_cannot_be_read_is_moved_aside_too(path: Path) -> None:
    path.mkdir(parents=True)
    failure = JsonTimers(path).load()
    assert failure == Failure(f"ignoring {path}, moved to timers.json.bad: Is a directory")
    assert path.with_name("timers.json.bad").is_dir()
