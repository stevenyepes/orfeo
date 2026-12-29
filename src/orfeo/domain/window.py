"""The focused window's fields as the slot LLM is told them (D-226, F2): so a command
that names one, or what the screen shows beside one, lands on `fill_field` with a
field of this window, and any other command on its own intent. Pure.

The names and the title are the screen's content: only a slot model within
`max_trust.screenshot` is told them."""

from dataclasses import dataclass

from orfeo.domain.controls import FIELD_ROLES, ControlRole, Seen, unfoldable
from orfeo.domain.errors import ScreenError

MAX_FIELDS = 15
"""The fields told at most, in the tree's order: a compose form has five or so."""
MAX_NAME = 60
"""A longer name is a paragraph, not a field's name."""
MAX_TITLE = 80


@dataclass(frozen=True, slots=True)
class WindowFields:
    """The focused window's title and the names of the fields a fill may type into."""

    title: str
    names: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.names or len(self.names) > MAX_FIELDS:
            raise ScreenError(f"a window is told 1 to {MAX_FIELDS} fields, not {len(self.names)}")
        if len(set(self.names)) != len(self.names):
            raise ScreenError("a field's name is told once")


def window_fields(seen: Seen) -> WindowFields | None:
    """The fields of `seen` a fill may type into, each name once: shown, enabled and
    editable, never a password field; a folded one (Gmail's recipients) too, unless its
    label sends. None when the window has none."""
    typed = (
        c.name
        for c in seen.controls
        if c.role in FIELD_ROLES and c.role is not ControlRole.PASSWORD
        if c.enabled and c.editable
    )
    folded = (c.name for c in unfoldable(seen.controls))
    names = [" ".join(name.split()) for name in (*typed, *folded)]
    unique = tuple(dict.fromkeys(n for n in names if n and len(n) <= MAX_NAME))
    if not unique:
        return None
    return WindowFields(" ".join(seen.title.split())[:MAX_TITLE], unique[:MAX_FIELDS])
