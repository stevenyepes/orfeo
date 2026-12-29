"""What `ask_screen` shows the vision model (D-111): a PNG of the focused window, cut
from the screen by grim, else of the whole output in focus."""

import re
from dataclasses import dataclass

from orfeo.domain.errors import ScreenError

GRIM = "grim"
IMAGE_LIMIT = 16 * 1024 * 1024
"""Bytes of PNG past which a screenshot is refused rather than sent: a window on a large
screen is a few MB, and a model reads it at a few hundred pixels anyway."""
# An output's name becomes a grim argument: a leading "-" would read as an option.
_OUTPUT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*")


@dataclass(frozen=True, slots=True)
class Region:
    """A rectangle of the compositor's layout in logical pixels, as Hyprland gives a
    window's `at` and `size`, and grim's `-g` takes it."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ScreenError(f"{self.width}x{self.height} is not a region to capture")

    def __str__(self) -> str:
        return f"{self.x},{self.y} {self.width}x{self.height}"


type Target = Region | str
"""The focused window's region, or an output's name."""


def screen_target(window: Region | None, output: str | None) -> Target | None:
    """The focused window, else the output in focus: the question is about what the user
    is looking at, and a window's region keeps the rest of the screen out of the image."""
    if window is not None:
        return window
    if output is not None and _OUTPUT.fullmatch(output):
        return output
    return None


def capture_argv(target: Target, program: str = GRIM) -> tuple[str, ...]:
    """grim writing a PNG of `target` to its stdout: never a file that would outlive
    the question. `-s 1` takes logical pixels, so a HiDPI screen is not sent at twice
    the size a model reads."""
    match target:
        case Region():
            where = ("-g", str(target))
        case str() if _OUTPUT.fullmatch(target):
            where = ("-o", target)
        case str():
            raise ScreenError(f"{target!r} is not an output name")
    return (program, "-t", "png", "-s", "1", *where, "-")
