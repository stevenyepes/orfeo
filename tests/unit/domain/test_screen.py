import pytest

from orfeo.domain.errors import ScreenError
from orfeo.domain.screen import Region, capture_argv, screen_target


def test_the_focused_window_is_captured_by_its_region() -> None:
    region = Region(10, -20, 800, 600)
    assert screen_target(region, "DP-1") == region
    assert capture_argv(region) == ("grim", "-t", "png", "-s", "1", "-g", "10,-20 800x600", "-")


def test_without_a_focused_window_the_output_in_focus_is_captured() -> None:
    assert screen_target(None, "DP-1") == "DP-1"
    assert capture_argv("DP-1") == ("grim", "-t", "png", "-s", "1", "-o", "DP-1", "-")


@pytest.mark.parametrize("output", [None, "", "-c", "a b"])
def test_nothing_known_or_an_output_that_could_be_an_option_is_no_target(
    output: str | None,
) -> None:
    assert screen_target(None, output) is None


def test_an_output_name_that_could_be_an_option_is_never_an_argument() -> None:
    with pytest.raises(ScreenError):
        _ = capture_argv("-c")


@pytest.mark.parametrize(("width", "height"), [(0, 10), (10, -1)])
def test_an_empty_region_is_refused(width: int, height: int) -> None:
    with pytest.raises(ScreenError):
        _ = Region(0, 0, width, height)
