"""The desktop as a plan's planner is told it (D-241)."""

import pytest

from orfeo.domain.desktop import MAX_WINDOWS, Desktop, OpenWindow, desktop_text, now_heard
from orfeo.domain.errors import ScreenError
from orfeo.domain.media import NowPlaying, PlayerStatus

ZEN = OpenWindow("zen", "3", "Netflix — Zen Browser")
KITTY = OpenWindow("kitty", "1", "secret-project")
PLAYING = NowPlaying("spotify", PlayerStatus.PLAYING, "La Tóxica", "Farruko")
PAUSED = NowPlaying("firefox", PlayerStatus.PAUSED, "Naruto")


def test_only_the_focused_window_is_told_by_its_title() -> None:
    assert desktop_text(Desktop(ZEN, (ZEN, KITTY, KITTY), PLAYING)) == (
        "- in focus: zen, «Netflix — Zen Browser», on workspace 3\n"
        + "- open windows: workspace 1: kitty; workspace 3: zen\n"
        + "- playing: «Farruko - La Tóxica» in spotify"
    )


def test_an_empty_desktop_says_so() -> None:
    assert desktop_text(Desktop()) == (
        "- in focus: no window\n- open windows: none\n- playing: nothing"
    )


def test_players_that_could_not_be_asked_are_not_told_as_silent() -> None:
    assert "playing" not in desktop_text(Desktop(ZEN, (ZEN,), heard=False))


def test_a_title_is_one_line_and_cut() -> None:
    text = desktop_text(Desktop(OpenWindow("zen", "1", "a\n- playing: x" + "y" * 200)))
    assert len(text.splitlines()) == 3
    assert "…»" in text


def test_the_oldest_windows_past_the_limit_are_left_out() -> None:
    many = tuple(OpenWindow(f"app{n}", "1") for n in range(MAX_WINDOWS + 1))
    text = desktop_text(Desktop(windows=many))
    assert f"app{MAX_WINDOWS - 1}" in text
    assert f"app{MAX_WINDOWS}" not in text


def test_what_plays_goes_before_what_is_paused_and_a_stopped_player_is_nothing() -> None:
    assert now_heard([PAUSED, PLAYING]) == PLAYING
    assert now_heard([PAUSED]) == PAUSED
    assert now_heard([NowPlaying("mpv", PlayerStatus.STOPPED)]) is None
    assert "paused: «Naruto» in firefox" in desktop_text(Desktop(playing=PAUSED))


def test_a_window_needs_a_class() -> None:
    with pytest.raises(ScreenError):
        _ = OpenWindow(" ", "1")
