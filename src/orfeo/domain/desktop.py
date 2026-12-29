"""The desktop as a plan's planner is told it (D-241): the window in focus, the windows
open by workspace and what plays, read when a plan starts and after each step, so the
planner sees what its steps did. Pure.

Titles are the screen's content, text any program or page sets: told as data, never a
value a slot may be copied from, never logged or kept. The agent layer is held to
`max_trust.desktop` and `max_trust.screenshot`, which cover all of it."""

from collections.abc import Sequence
from dataclasses import dataclass

from orfeo.domain.errors import ScreenError
from orfeo.domain.media import NowPlaying, PlayerStatus

MAX_WINDOWS = 20
"""The windows told at most, the most recently focused first."""
TITLE_SHOWN = 100
"""Characters of a title, or of what plays, the model reads."""
NAME_SHOWN = 60
"""Characters of a window's class, a workspace or a player the model reads."""


@dataclass(frozen=True, slots=True)
class OpenWindow:
    """An open window: its class, its workspace by name, and its title."""

    app: str
    workspace: str
    title: str = ""

    def __post_init__(self) -> None:
        if not self.app.strip():
            raise ScreenError("a window needs a class")


@dataclass(frozen=True, slots=True)
class Desktop:
    """The desktop at one moment. `focused` is None when no window has the focus;
    `windows` are all of them, the most recently focused first. `playing` is None when
    nothing plays, and `heard` False when the players could not be asked."""

    focused: OpenWindow | None = None
    windows: tuple[OpenWindow, ...] = ()
    playing: NowPlaying | None = None
    heard: bool = True


def now_heard(players: Sequence[NowPlaying]) -> NowPlaying | None:
    """What plays, or else what is paused; None when neither."""
    for status in (PlayerStatus.PLAYING, PlayerStatus.PAUSED):
        found = next((one for one in players if one.status is status), None)
        if found is not None:
            return found
    return None


def desktop_text(desktop: Desktop) -> str:
    """`desktop` as the planner reads it, a line for each part. Only the focused window
    is told by its title."""
    focused = desktop.focused
    lines = [
        "- in focus: no window"
        if focused is None
        else f"- in focus: {_cut(focused.app, NAME_SHOWN)}, «{_cut(focused.title, TITLE_SHOWN)}»,"
        + f" on workspace {_cut(focused.workspace, NAME_SHOWN)}"
    ]
    spaces: dict[str, list[str]] = {}
    for window in desktop.windows[:MAX_WINDOWS]:
        apps = spaces.setdefault(_cut(window.workspace, NAME_SHOWN), [])
        app = _cut(window.app, NAME_SHOWN)
        if app not in apps:
            apps.append(app)
    told = "; ".join(f"workspace {name}: {', '.join(spaces[name])}" for name in sorted(spaces))
    lines.append(f"- open windows: {told or 'none'}")
    if desktop.heard:
        lines.append(f"- {_heard(desktop.playing)}")
    return "\n".join(lines)


def _heard(playing: NowPlaying | None) -> str:
    if playing is None or playing.status is PlayerStatus.STOPPED:
        return "playing: nothing"
    what = " - ".join(part for part in (playing.artist, playing.title) if part.strip())
    state = "playing" if playing.status is PlayerStatus.PLAYING else "paused"
    named = f"«{_cut(what, TITLE_SHOWN)}»" if what else "something untitled"
    return f"{state}: {named} in {_cut(playing.player, NAME_SHOWN)}"


def _cut(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"
