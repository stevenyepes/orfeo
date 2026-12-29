"""The desktop read for a plan, and the wait for what a step launched (D-241)."""

from dataclasses import replace

from orfeo.application.desktop import (
    POLL_SECONDS,
    SETTLE_SECONDS,
    SOUND_SECONDS,
    DesktopWatch,
)
from orfeo.application.ports import Failure, WindowsNow
from orfeo.domain.desktop import Desktop, OpenWindow
from orfeo.domain.media import NowPlaying, PlayerStatus

KITTY = OpenWindow("kitty", "1", "~")
BLANK = OpenWindow("zen", "1", "New tab")
LOADED = OpenWindow("zen", "1", "Netflix")
BEFORE = Desktop(KITTY, (KITTY,))
SONG = NowPlaying("spotify", PlayerStatus.PLAYING, "Song")


def showing(window: OpenWindow | None) -> WindowsNow:
    return WindowsNow(window, () if window is None else (window,))


class Windows:
    """Each reading in turn; the last one stays."""

    def __init__(self, *readings: WindowsNow | Failure) -> None:
        self._readings: list[WindowsNow | Failure] = list(readings)

    def open_windows(self) -> WindowsNow | Failure:
        return self._readings.pop(0) if len(self._readings) > 1 else self._readings[0]


class Players:
    def __init__(self, found: list[NowPlaying] | Failure) -> None:
        self._found: list[NowPlaying] | Failure = found

    def players(self) -> list[NowPlaying] | Failure:
        return self._found


class Time:
    def __init__(self) -> None:
        self.now: float = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def read(self) -> float:
        return self.now


def watch(
    *readings: WindowsNow | Failure, players: list[NowPlaying] | Failure | None = None
) -> tuple[DesktopWatch, Time]:
    time = Time()
    heard = Players([] if players is None else players)
    return DesktopWatch(Windows(*readings), heard, time.sleep, time.read), time


def test_the_desktop_is_its_windows_and_what_plays() -> None:
    seen, _ = watch(showing(KITTY), players=[SONG])
    assert seen.now() == Desktop(KITTY, (KITTY,), SONG)


def test_players_not_answering_leave_the_windows() -> None:
    seen, _ = watch(showing(KITTY), players=Failure("no playerctl"))
    assert seen.now() == Desktop(KITTY, (KITTY,), heard=False)


def test_without_windows_there_is_no_desktop() -> None:
    seen, _ = watch(Failure("no hyprctl"))
    assert seen.now() is None


def test_a_launch_is_waited_for_until_its_page_holds_still() -> None:
    seen, time = watch(showing(KITTY), showing(BLANK), showing(LOADED), showing(LOADED))
    seen.settle(BEFORE)
    assert time.now == 4 * POLL_SECONDS


def test_a_launch_that_never_shows_is_waited_for_no_longer_than_the_limit() -> None:
    seen, time = watch(showing(KITTY))
    seen.settle(BEFORE)
    assert SETTLE_SECONDS <= time.now < SETTLE_SECONDS + 2 * POLL_SECONDS


def test_a_stopped_plan_waits_for_nothing() -> None:
    seen, time = watch(showing(KITTY))
    seen.settle(BEFORE, lambda: True)
    assert time.now == 0


def test_nothing_is_waited_for_when_the_desktop_was_not_read() -> None:
    seen, time = watch(showing(KITTY))
    seen.settle(None)
    assert time.now == 0


# --- a player waited for (D-254) ----------------------------------------------------------


class Starting(Players):
    """Nothing plays for `silent` readings."""

    def __init__(self, silent: int) -> None:
        super().__init__([SONG])
        self.silent: int = silent

    def players(self) -> list[NowPlaying] | Failure:
        self.silent -= 1
        return [replace(SONG, status=PlayerStatus.PAUSED)] if self.silent >= 0 else [SONG]


def listened(players: Players) -> float:
    time = Time()
    DesktopWatch(Windows(showing(KITTY)), players, time.sleep, time.read).settle_sound()
    return round(time.now, 3)


def test_a_player_is_waited_for_until_it_plays() -> None:
    assert listened(Players([SONG])) == 0
    assert listened(Starting(2)) == round(2 * POLL_SECONDS, 3)


def test_a_player_that_never_plays_is_waited_for_three_seconds() -> None:
    assert SOUND_SECONDS <= listened(Players([])) < SOUND_SECONDS + POLL_SECONDS + 0.01


def test_players_that_cannot_be_asked_are_not_waited_for() -> None:
    assert listened(Players(Failure("no playerctl"))) == 0
