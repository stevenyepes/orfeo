"""What every page is given, and the few widgets they share."""

from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass

from orfeo.entrypoints.app.desk import Changed, Desk
from orfeo.entrypoints.app.strings import Strings
from orfeo.entrypoints.app.talk import Talk
from orfeo.entrypoints.app.ui.gtk import Adw, GLib, Gtk

type Spawn = Callable[[Coroutine[None, None, None]], None]


@dataclass(frozen=True, slots=True)
class PageContext:
    desk: Desk
    strings: Strings
    spawn: Spawn
    """Run a coroutine on the window's event loop."""
    toast: Callable[[str], None]
    show: Callable[[str], None] | None = None
    """Open another section by its id (D-214)."""
    talk: Talk | None = None
    """The conversation, for the chat (D-215)."""


class Rendered:
    """A page drawn again from the desk after a change, once per turn of the main loop
    however many changes came: a field's own signal never redraws it from inside."""

    def __init__(self, context: PageContext, draw: Callable[[], None], *on: Changed) -> None:
        self._draw: Callable[[], None] = draw
        self._on: frozenset[Changed] = frozenset(on)
        self._due: bool = False
        _ = context.desk.listen(self._changed)

    def _changed(self, changed: Changed) -> None:
        if changed in self._on:
            self.soon()

    def soon(self) -> None:
        if not self._due:
            self._due = True
            _ = GLib.idle_add(self._now)

    def _now(self) -> bool:
        self._due = False
        self._draw()
        return GLib.SOURCE_REMOVE


def trust_badge(trust: str | None, strings: Strings) -> Gtk.Label:
    known = trust in {"local", "lan", "cloud"}
    label = Gtk.Label(label=strings.get(f"trust.{trust}") if known else "?")
    label.add_css_class("trust-badge")
    if known:
        label.add_css_class(f"trust-{trust}")
    label.set_valign(Gtk.Align.CENTER)
    return label


def problem_rows(problems: Sequence[str]) -> list[Adw.ActionRow]:
    """Each problem as the daemon worded it, in a row of its own, in the error colour."""
    rows: list[Adw.ActionRow] = []
    for problem in problems:
        row = Adw.ActionRow(title=GLib.markup_escape_text(problem))
        row.set_title_lines(0)
        row.add_css_class("problem")
        row.add_prefix(Gtk.Image.new_from_icon_name("dialog-error-symbolic"))
        rows.append(row)
    return rows


def notice_card(title: str, lines: Sequence[str], *, error: bool) -> Gtk.Widget:
    """A notice above a page's cards: what happened, then each line as written."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.add_css_class("card-o")
    box.add_css_class("padded")
    if error:
        box.add_css_class("question-card")
    head = Gtk.Box(spacing=8)
    icon = Gtk.Image.new_from_icon_name(
        "dialog-error-symbolic" if error else "dialog-information-symbolic"
    )
    icon.add_css_class("problem" if error else "muted")
    head.append(icon)
    words = Gtk.Label(label=title, xalign=0, wrap=True, hexpand=True)
    words.add_css_class("heading")
    head.append(words)
    box.append(head)
    for line in lines:
        said = Gtk.Label(label=line, xalign=0, wrap=True, selectable=True)
        said.add_css_class("problem" if error else "muted")
        said.set_margin_start(24)
        box.append(said)
    return box


def escaped(text: str) -> str:
    """A row's title and subtitle are markup: what the daemon says is shown as written."""
    return GLib.markup_escape_text(text)
