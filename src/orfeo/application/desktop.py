"""The desktop read for a plan (D-241): once before each turn, and watched for a moment
after a step that launches something, whose window comes later than the step."""

import time
from collections.abc import Callable
from dataclasses import dataclass

from orfeo.application.ports import Failure, MediaPlayers, OpenWindows
from orfeo.domain.desktop import Desktop, now_heard
from orfeo.domain.media import PlayerStatus

SETTLE_SECONDS = 5.0
"""The longest a plan waits for what a step launched to show."""
SOUND_SECONDS = 3.0
"""The longest a plan asked to play waits, after a press, for a player to play (D-254)."""
POLL_SECONDS = 0.3


def _never() -> bool:
    return False


@dataclass(frozen=True, slots=True)
class DesktopWatch:
    windows: OpenWindows
    players: MediaPlayers
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic

    def now(self) -> Desktop | None:
        """The desktop, or None when its windows cannot be read (no Hyprland)."""
        found = self.windows.open_windows()
        if isinstance(found, Failure):
            return None
        players = self.players.players()
        heard = not isinstance(players, Failure)
        return Desktop(
            focused=found.focused,
            windows=tuple(found.windows),
            playing=now_heard(players) if heard else None,
            heard=heard,
        )

    def settle(self, before: Desktop | None, stopped: Callable[[], bool] = _never) -> None:
        """Wait until the windows differ from `before` and then hold still for a poll, a
        page's title coming after its window; at most `SETTLE_SECONDS`, and no longer
        than the plan runs."""
        if before is None:
            return
        end = self.clock() + SETTLE_SECONDS
        last = _shown(before)
        while self.clock() < end and not stopped():
            self.sleep(POLL_SECONDS)
            found = self.windows.open_windows()
            if isinstance(found, Failure):
                return
            now = (found.focused, tuple(found.windows))
            if now == last and now != _shown(before):
                return
            last = now

    def settle_sound(self, stopped: Callable[[], bool] = _never) -> None:
        """Wait until a player plays; at most `SOUND_SECONDS`, and not at all when the
        players cannot be asked."""
        end = self.clock() + SOUND_SECONDS
        while self.clock() < end and not stopped():
            players = self.players.players()
            if isinstance(players, Failure):
                return
            if any(one.status is PlayerStatus.PLAYING for one in players):
                return
            self.sleep(POLL_SECONDS)


def _shown(desktop: Desktop) -> tuple[object, object]:
    return desktop.focused, desktop.windows
