"""What *Inicio*, *Tareas* and *Recordatorios* share (D-214): a page drawn again from
the day desk, the reads asked for whenever it is shown, and its notices as toasts."""

from collections.abc import Callable, Iterable

from orfeo.entrypoints.app.day_desk import DayChanged, DayDesk, Read, day_of
from orfeo.entrypoints.app.ui.common import PageContext, Spawn
from orfeo.entrypoints.app.ui.gtk import GLib, Gtk
from orfeo.entrypoints.app.ui.style import section_label


class DayPage:
    """A page over the day desk: `draw` once per turn of the main loop after a change it
    listens to, and its `reads` asked for each time `root` is shown."""

    def __init__(
        self,
        context: PageContext,
        root: Gtk.Widget,
        reads: Iterable[Read],
        draw: Callable[[], None],
        *on: DayChanged,
    ) -> None:
        self.context: PageContext = context
        self.day: DayDesk = day_of(context.desk)
        self._reads: tuple[Read, ...] = tuple(reads)
        self._draw: Callable[[], None] = draw
        self._on: frozenset[DayChanged] = frozenset(on)
        self._due: bool = False
        self._root: Gtk.Widget = root
        _ = self.day.listen(self._changed)
        root.connect("map", self._shown)

    def _shown(self, _root: Gtk.Widget) -> None:
        self.context.spawn(self.day.want(self._reads))

    def _changed(self, changed: DayChanged) -> None:
        if changed is DayChanged.NOTICE:
            # Every day page hears it; the one on screen says it.
            if self.day.notice and self._root.get_mapped():
                self.context.toast(self.day.notice)
        elif changed in self._on:
            self.soon()

    def soon(self) -> None:
        if not self._due:
            self._due = True
            _ = GLib.idle_add(self._now)

    def _now(self) -> bool:
        self._due = False
        self._draw()
        return GLib.SOURCE_REMOVE


class HeldToTalk:
    """A button held as the push-to-talk key is (D-214): pressed, a command press;
    released or cancelled, its end."""

    def __init__(self, button: Gtk.Widget, day: DayDesk, spawn: Spawn) -> None:
        self._day: DayDesk = day
        self._spawn: Spawn = spawn
        self._talking: bool = False
        held = Gtk.GestureClick()
        # Before the button's own gesture claims the press, so the release is seen too.
        held.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        held.connect("pressed", self._pressed)
        held.connect("released", self._released)
        held.connect("cancel", self._cancelled)
        button.add_controller(held)

    def _pressed(self, _gesture: Gtk.GestureClick, _n: int, _x: float, _y: float) -> None:
        self._talking = True
        self._spawn(self._day.talk(down=True))

    def _released(self, _gesture: Gtk.GestureClick, _n: int, _x: float, _y: float) -> None:
        self._let_go()

    def _cancelled(self, _gesture: Gtk.GestureClick, _sequence: object) -> None:
        self._let_go()

    def _let_go(self) -> None:
        if self._talking:
            self._talking = False
            self._spawn(self._day.talk(down=False))


def clear(box: Gtk.Box) -> None:
    while (child := box.get_first_child()) is not None:
        box.remove(child)


def heading(text: str) -> Gtk.Label:
    """A section's name (`section-label`)."""
    return section_label(text)


def caption(text: str, *, dim: bool = True) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0)
    label.add_css_class("small")
    if dim:
        label.add_css_class("muted")
    label.set_wrap(True)
    return label


def margins(widget: Gtk.Widget, size: int) -> None:
    for side in ("top", "bottom", "start", "end"):
        widget.set_property(f"margin-{side}", size)
