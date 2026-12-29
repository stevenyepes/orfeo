from collections.abc import Sequence
from dataclasses import replace
from pathlib import PurePath

from orfeo.adapters.execution.subprocess_runner import run_captured
from orfeo.application.ports import CommandRunner, Failure
from orfeo.domain.media import NowPlaying, PlayerFault, PlayerStatus

# What playerctl prints on stderr, exit 1, for each refusal it has words for.
_FAULTS = {
    "No players found": PlayerFault.NO_PLAYER,
    "No player could handle this command": PlayerFault.REFUSED,
}

# Unit separator: a title may hold tabs or "|", hardly this.
_SEP = "\x1f"
_FORMAT = _SEP.join(("{{playerName}}", "{{status}}", "{{title}}", "{{artist}}"))


class PlayerctlPlayers:
    """Media players over MPRIS, from `playerctl --all-players metadata`."""

    def __init__(self, program: str = "playerctl", timeout: float = 2.0) -> None:
        self._program: str = program
        self._timeout: float = timeout

    def players(self) -> list[NowPlaying] | Failure:
        argv = (self._program, "--all-players", "metadata", "--format", _FORMAT)
        output = run_captured(argv, self._timeout)
        if isinstance(output, Failure):
            # playerctl exits 1 with this on stderr when no player is running.
            return [] if "No players found" in output.message else output
        return [p for line in output.splitlines() if (p := _player(line))]


def _player(line: str) -> NowPlaying | None:
    match line.split(_SEP):
        case [player, status, title, artist] if player:
            try:
                state = PlayerStatus(status)
            except ValueError:
                return None
            return NowPlaying(player, state, title.strip(), artist.strip())
        case _:
            return None


class PlayerctlFaults:
    """A `CommandRunner` that tells a player's refusal from other failures (D-105).

    It runs through `runner`, and marks a failed playerctl run with the `PlayerFault`
    its stderr names, so the executor can word it for the user; anything else, and
    every other program, comes back as `runner` said it.
    """

    def __init__(self, runner: CommandRunner, program: str = "playerctl") -> None:
        self._runner: CommandRunner = runner
        self._program: str = program

    def run(self, argv: Sequence[str]) -> Failure | None:
        failure = self._runner.run(argv)
        if failure is None or not argv or PurePath(argv[0]).name != self._program:
            return failure
        fault = next((f for said, f in _FAULTS.items() if said in failure.message), None)
        return failure if fault is None else replace(failure, fault=fault)
