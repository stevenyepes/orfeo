from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.history.jsonl import JsonlHistory
from orfeo.domain.history import HistoryEntry, Outcome
from orfeo.entrypoints import cli

RAN = HistoryEntry(
    at=datetime(2026, 11, 18, 9, 0, tzinfo=UTC),
    text="mueve esto al workspace 3",
    outcome=Outcome.RAN,
    intent_id="window_move_ws",
    slots={"ws": 3},
    argv=("hyprctl", "dispatch", "movetoworkspace", "3"),
)
UNMATCHED = HistoryEntry(
    at=datetime(2026, 11, 18, 9, 1, tzinfo=UTC), text="abre la puerta", outcome=Outcome.NO_MATCH
)
REFUSED = HistoryEntry(
    at=datetime(2026, 11, 18, 9, 2, tzinfo=UTC),
    text="apaga el equipo",
    outcome=Outcome.REFUSED,
    intent_id="power_off",
    detail="needs voice confirmation",
)


def local(entry: HistoryEntry) -> str:
    return entry.at.astimezone().strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return tmp_path / "orfeo" / "history.jsonl"


def test_history_prints_newest_first_with_details(state: Path) -> None:
    log = JsonlHistory(state)
    for entry in (RAN, UNMATCHED, REFUSED):
        log.append(entry)
    result = CliRunner().invoke(cli.app, ["history"])
    assert result.exit_code == 0
    assert result.stdout.splitlines() == [
        f"{local(REFUSED)}  refused   power_off  apaga el equipo",
        "    needs voice confirmation",
        f"{local(UNMATCHED)}  no_match  -  abre la puerta",
        f"{local(RAN)}  ran       window_move_ws  mueve esto al workspace 3",
        "    argv ['hyprctl', 'dispatch', 'movetoworkspace', '3']",
    ]


def test_history_limit(state: Path) -> None:
    log = JsonlHistory(state)
    for entry in (RAN, UNMATCHED):
        log.append(entry)
    result = CliRunner().invoke(cli.app, ["history", "-n", "1"])
    assert result.stdout.splitlines() == [f"{local(UNMATCHED)}  no_match  -  abre la puerta"]


def test_empty_history_is_friendly(state: Path) -> None:
    result = CliRunner().invoke(cli.app, ["history"])
    assert (result.exit_code, result.stdout) == (0, "No history yet: nothing has been heard.\n")
    assert not state.exists()


def test_unreadable_history_exits_one(state: Path) -> None:
    state.mkdir(parents=True)
    result = CliRunner().invoke(cli.app, ["history"])
    assert result.exit_code == 1
    assert result.stderr.startswith("cannot read history: ")


@pytest.mark.parametrize(
    ("args", "phrase"),
    [([], "mueve al workspace 5"), (["--lang", "en"], "move to workspace 5")],
)
def test_help_lists_example_phrases(args: list[str], phrase: str) -> None:
    result = CliRunner().invoke(cli.app, ["help", *args])
    assert result.exit_code == 0
    rows = [line.split(maxsplit=1) for line in result.stdout.splitlines()]
    assert ["window_move_ws", phrase] in rows


def test_help_with_a_bad_catalog_exits_one(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text("id: [unclosed\n", encoding="utf-8")
    result = CliRunner().invoke(cli.app, ["help", "--plugin", str(tmp_path)])
    assert result.exit_code == 1
    assert "unreadable" in result.stderr
