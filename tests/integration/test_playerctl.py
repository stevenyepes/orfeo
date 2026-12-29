"""`PlayerctlPlayers` against a stub program; never the real playerctl."""

from pathlib import Path

import pytest

from orfeo.adapters.execution.subprocess_runner import SubprocessRunner
from orfeo.adapters.media.playerctl import PlayerctlFaults, PlayerctlPlayers
from orfeo.application.ports import Failure
from orfeo.domain.media import NowPlaying, PlayerFault, PlayerStatus
from orfeo.entrypoints.bootstrap import build_runner
from tests.fakes import ScriptedRunner

US = "\x1f"


def stub(tmp_path: Path, stdout: str, status: int = 0, stderr: str = "") -> str:
    out, err = tmp_path / "out.txt", tmp_path / "err.txt"
    _ = out.write_text(stdout, encoding="utf-8")
    _ = err.write_text(stderr, encoding="utf-8")
    program = tmp_path / "playerctl"
    script = (
        "#!/bin/sh\n[ \"$1 $2 $3\" = '--all-players metadata --format' ] || exit 9\n"
        + f"cat '{out}'\ncat '{err}' >&2\nexit {status}\n"
    )
    _ = program.write_text(script, encoding="utf-8")
    program.chmod(0o755)
    return str(program)


def test_each_player_is_listed_with_its_status_and_track(tmp_path: Path) -> None:
    lines = [
        US.join(("firefox", "Paused", "Video | part 1", "")),
        US.join(("spotify", "Playing", " La Tóxica ", "Farruko")),
        US.join(("odd", "Buffering", "x", "y")),
        US.join(("", "Playing", "x", "y")),
        "garbage",
    ]
    assert PlayerctlPlayers(stub(tmp_path, "\n".join(lines) + "\n")).players() == [
        NowPlaying("firefox", PlayerStatus.PAUSED, "Video | part 1", ""),
        NowPlaying("spotify", PlayerStatus.PLAYING, "La Tóxica", "Farruko"),
    ]


def test_no_player_running_is_an_empty_list(tmp_path: Path) -> None:
    program = stub(tmp_path, "", status=1, stderr="No players found\n")
    assert PlayerctlPlayers(program).players() == []


def test_another_error_is_a_failure(tmp_path: Path) -> None:
    program = stub(tmp_path, "", status=2, stderr="Could not connect to bus\n")
    players = PlayerctlPlayers(program).players()
    assert isinstance(players, Failure)
    assert "Could not connect to bus" in players.message


def test_a_missing_program_is_a_failure(tmp_path: Path) -> None:
    players = PlayerctlPlayers(str(tmp_path / "nope")).players()
    assert players == Failure(f"{tmp_path / 'nope'}: program not found")


NO_PLAYERS = "playerctl: exit status 1: No players found"
CANNOT = "playerctl: exit status 1: No player could handle this command"


@pytest.mark.parametrize(
    ("message", "fault"),
    [(NO_PLAYERS, PlayerFault.NO_PLAYER), (CANNOT, PlayerFault.REFUSED)],
)
def test_a_player_refusal_keeps_the_raw_message_and_names_the_fault(
    message: str, fault: PlayerFault
) -> None:
    runner = ScriptedRunner(Failure(message))
    failure = PlayerctlFaults(runner).run(("playerctl", "next"))
    assert failure == Failure(message, fault)
    assert runner.calls == [("playerctl", "next")]


def test_a_path_to_playerctl_is_still_playerctl() -> None:
    failure = PlayerctlFaults(ScriptedRunner(Failure(CANNOT))).run(("/usr/bin/playerctl", "next"))
    assert failure == Failure(CANNOT, PlayerFault.REFUSED)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (("playerctl", "next"), "playerctl: exit status 1: Could not connect to bus"),
        (("playerctl", "next"), "playerctl: program not found"),
        (("hyprctl", "dispatch", "x"), f"hyprctl: exit status 1: {CANNOT}"),
    ],
)
def test_other_failures_and_programs_pass_through(argv: tuple[str, ...], message: str) -> None:
    assert PlayerctlFaults(ScriptedRunner(Failure(message))).run(argv) == Failure(message)


def test_a_run_that_worked_is_none() -> None:
    assert PlayerctlFaults(ScriptedRunner(None)).run(("playerctl", "play")) is None


def refusing_playerctl(directory: Path) -> Path:
    program = directory / "playerctl"
    _ = program.write_text(
        '#!/bin/sh\n[ "$1" = next ] || exit 9\n'
        + "echo 'No player could handle this command' >&2\nexit 1\n",
        encoding="utf-8",
    )
    program.chmod(0o755)
    return program


def test_the_real_runner_reads_playerctl_stderr(tmp_path: Path) -> None:
    program = refusing_playerctl(tmp_path)
    failure = PlayerctlFaults(SubprocessRunner()).run((str(program), "next"))
    assert failure is not None
    assert failure.fault is PlayerFault.REFUSED
    assert "No player could handle this command" in failure.message


def test_the_executor_runner_classifies_playerctl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = refusing_playerctl(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    failure = build_runner().run(("playerctl", "next"))
    assert failure is not None
    assert failure.fault is PlayerFault.REFUSED
