"""`memory.db` (D-230): episodes kept whole, private on disk, and bounded."""

import sqlite3
import stat
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from orfeo.adapters.memory import sqlite
from orfeo.adapters.memory.sqlite import SCHEMA_VERSION, SqliteMemory
from orfeo.application.ports import Failure, MemoryStore
from orfeo.domain.agent import EpisodeSlot, EpisodeStep, PlanEnd, StepKind, StepOutcome
from orfeo.domain.language import Language
from orfeo.domain.memory import Episode
from orfeo.domain.pressing import ChoiceKind, KeptChoice
from orfeo.domain.providers import Trust
from tests.fakes import START

REQUEST = "abre la tienda y busca auriculares"
PROFILE = KeptChoice("netflix.com", ChoiceKind.PROFILE, "Marta")
ACCOUNT = KeptChoice("netflix.com", ChoiceKind.ACCOUNT, "marta@example.org")


def kept(n: int = 1, *, request: str = REQUEST) -> Episode:
    return Episode(
        at=START + timedelta(minutes=n),
        language=Language.ES,
        request=request,
        end=PlanEnd.FAILED,
        seconds=2.5,
        steps=(
            EpisodeStep(
                StepKind.ACTION,
                "web_search",
                StepOutcome.RAN,
                slots=(
                    EpisodeSlot("text", length=10),
                    EpisodeSlot("ws", 3),
                    EpisodeSlot("on", True),
                    EpisodeSlot("share", 0.5),
                    EpisodeSlot("items", ("thread-1", "thread-2")),
                    EpisodeSlot("site", "zen"),
                ),
            ),
            EpisodeStep(StepKind.LOOK, "look_screen", StepOutcome.LOOKED, read=42),
            EpisodeStep(StepKind.LOOKUP, "web_lookup", StepOutcome.REFUSED, "no [search]"),
            EpisodeStep(StepKind.ACTION, "reboot", StepOutcome.DENIED, held=True),
        ),
        trust=Trust.LAN,
    )


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_satisfies_the_port(tmp_path: Path) -> None:
    memory: MemoryStore = SqliteMemory(tmp_path / "memory.db")
    assert memory.keep(kept()) is None


def test_an_episode_round_trips_with_every_step_and_slot(tmp_path: Path) -> None:
    memory = SqliteMemory(tmp_path / "memory.db")
    bare = Episode(START, Language.EN, "play music", PlanEnd.DONE, 0.0)
    assert memory.keep(kept()) is None
    assert memory.keep(bare) is None
    assert memory.episodes() == [bare, kept()]


def test_a_plan_that_could_not_and_its_look_at_the_controls_round_trip(tmp_path: Path) -> None:
    """D-246: the database holds both beside the episodes kept before them."""
    memory = SqliteMemory(tmp_path / "memory.db")
    look = EpisodeStep(StepKind.LOOK, "look_controls", StepOutcome.LOOKED, read=120)
    gave_up = replace(kept(2), end=PlanEnd.CANNOT, steps=(look,))
    assert memory.keep(kept()) is None
    assert memory.keep(gave_up) is None
    assert memory.episodes() == [gave_up, kept()]


def test_the_file_is_private_and_its_directory_too(tmp_path: Path) -> None:
    path = tmp_path / "orfeo" / "memory.db"
    assert SqliteMemory(path).keep(kept()) is None
    assert (mode(path.parent), mode(path)) == (0o700, 0o600)


def test_only_the_newest_episodes_are_kept_with_their_steps(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    memory = SqliteMemory(path, limit=3)
    for n in range(5):
        assert memory.keep(kept(n, request=f"plan {n}")) is None
    episodes = memory.episodes()
    assert not isinstance(episodes, Failure)
    assert [one.request for one in episodes] == ["plan 4", "plan 3", "plan 2"]
    with closing(sqlite3.connect(path)) as db, db:
        steps: list[tuple[int]] = db.execute("SELECT count(*) FROM episode_steps").fetchall()
    assert steps == [(3 * len(kept().steps),)]


def test_a_file_it_cannot_write_is_a_failure_that_quotes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    path.mkdir()
    failure = SqliteMemory(path).keep(kept())
    assert isinstance(failure, Failure)
    assert str(failure).startswith(f"cannot keep an episode in {path}: ")
    assert REQUEST not in str(failure)


def test_a_newer_schema_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    with closing(sqlite3.connect(path)) as db, db:
        _ = db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    failure = SqliteMemory(path).keep(kept())
    assert isinstance(failure, Failure)
    assert "written by a newer Orfeo" in str(failure)


def test_a_bad_row_is_named_by_its_id_never_its_request(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    memory = SqliteMemory(path)
    assert memory.keep(kept()) is None
    with closing(sqlite3.connect(path)) as db, db:
        _ = db.execute('UPDATE episode_steps SET slots = \'[{"name": "x"}]\'')
    failure = memory.episodes()
    assert isinstance(failure, Failure)
    assert "episode 1: ValueError" in str(failure)
    assert REQUEST not in str(failure)


def test_a_slot_of_no_slot_type_is_a_bad_row(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    memory = SqliteMemory(path)
    assert memory.keep(kept()) is None
    for slots in (
        '{"name": "x"}',
        '[{"name": "x", "value": null}]',
        '[{"name": "x", "value": [1]}]',
    ):
        with closing(sqlite3.connect(path)) as db, db:
            _ = db.execute("UPDATE episode_steps SET slots = ?", (slots,))
        assert isinstance(memory.episodes(), Failure)


def test_a_choice_is_kept_per_host_and_kind_and_the_last_answer_wins(tmp_path: Path) -> None:
    """D-249."""
    path = tmp_path / "memory.db"
    memory = SqliteMemory(path)
    assert memory.choice("netflix.com", ChoiceKind.PROFILE) is None
    other = replace(PROFILE, host="hbomax.com")
    changed = replace(PROFILE, name="Leo")
    for choice in (PROFILE, ACCOUNT, other, changed):
        assert memory.remember(choice) is None
    again = SqliteMemory(path)
    assert again.choice("netflix.com", ChoiceKind.PROFILE) == changed
    assert again.choice("netflix.com", ChoiceKind.ADDRESS) is None
    assert again.choices() == (changed, other, ACCOUNT)


def test_forgetting_drops_that_host_and_kind_whatever_the_name(tmp_path: Path) -> None:
    memory = SqliteMemory(tmp_path / "memory.db")
    other = replace(PROFILE, host="hbomax.com")
    for choice in (PROFILE, ACCOUNT, other):
        assert memory.remember(choice) is None
    assert memory.forget(replace(PROFILE, name="Leo")) is None
    assert memory.choices() == (other, ACCOUNT)
    assert memory.forget(PROFILE) is None


def test_only_the_choices_last_answered_are_kept(tmp_path: Path) -> None:
    memory = SqliteMemory(tmp_path / "memory.db", choice_limit=2)
    first, second, third = (replace(PROFILE, host=f"{n}.example") for n in range(3))
    for choice in (first, second, first, third):
        assert memory.remember(choice) is None
    assert memory.choices() == (third, first)


def test_a_database_from_before_the_choices_keeps_its_episodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "memory.db"
    with monkeypatch.context() as before:
        before.setattr(sqlite, "_MIGRATIONS", sqlite._MIGRATIONS[:1])  # pyright: ignore[reportPrivateUsage]
        before.setattr(sqlite, "SCHEMA_VERSION", 1)
        assert SqliteMemory(path).keep(kept()) is None
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchall() == [(1,)]
    memory = SqliteMemory(path)
    assert memory.remember(PROFILE) is None
    assert memory.episodes() == [kept()]
    assert memory.choices() == (PROFILE,)


def test_a_bad_choice_is_named_by_its_id_never_its_host_or_name(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    memory = SqliteMemory(path)
    assert memory.remember(PROFILE) is None
    with closing(sqlite3.connect(path)) as db, db:
        _ = db.execute("UPDATE choices SET kind = 'secret'")
    failure = memory.choices()
    assert isinstance(failure, Failure)
    assert str(failure).endswith("choice 1: of no kind this Orfeo knows")


def test_a_choice_it_cannot_reach_is_a_failure_that_quotes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    path.mkdir()
    memory = SqliteMemory(path)
    for failure in (
        memory.choice(PROFILE.host, PROFILE.kind),
        memory.choices(),
        memory.remember(PROFILE),
        memory.forget(PROFILE),
    ):
        assert isinstance(failure, Failure)
        assert PROFILE.host not in str(failure)
        assert PROFILE.name not in str(failure)
