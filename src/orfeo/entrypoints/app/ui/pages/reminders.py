"""*Recordatorios* (D-210, D-214, D-219): the timers and reminders the daemon keeps, a
row each with when it rings, counting down while shown; «Cancelar» on the newest and
«Cancelar todos», each the phrase `timer_cancel` is said with. No intent cancels any
other one alone."""

from datetime import datetime

from orfeo.entrypoints.app.day_desk import DayChanged, Read
from orfeo.entrypoints.app.reminders_model import TimerRow, Timers, due_text, title
from orfeo.entrypoints.app.ui.common import PageContext
from orfeo.entrypoints.app.ui.gtk import GLib, Gtk
from orfeo.entrypoints.app.ui.pages.day_parts import DayPage, caption, clear
from orfeo.entrypoints.app.ui.style import (
    SPACE,
    card,
    classed,
    empty_state,
    icon_well,
    page,
    page_head,
    pill,
    rows,
    section_label,
)

TICK_SECONDS = 1


class RemindersPage:
    def __init__(self, context: PageContext) -> None:
        self._context: PageContext = context
        strings = context.strings
        self.root: Gtk.ScrolledWindow
        self.root, body = page()
        head, end = page_head(strings.get("section.reminders"))
        self._head_end: Gtk.Box = end
        body.append(head)
        self._body: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[3])
        body.append(self._body)
        body.append(caption(strings.get("timers.todos")))
        self._ticking: int | None = None
        self._shown: list[tuple[Gtk.Label, TimerRow]] = []
        self._page: DayPage = DayPage(
            context, self.root, (Read.TIMERS,), self.draw, DayChanged.TIMERS
        )
        self.root.connect("map", self._tick_on)
        self.root.connect("unmap", self._tick_off)
        self.draw()

    def _tick_on(self, _root: Gtk.Widget) -> None:
        if self._ticking is None:
            self._ticking = GLib.timeout_add_seconds(TICK_SECONDS, self._tick)

    def _tick_off(self, _root: Gtk.Widget) -> None:
        if self._ticking is not None:
            _ = GLib.source_remove(self._ticking)
            self._ticking = None

    def _tick(self) -> bool:
        """The countdowns only: the rows and their buttons stay, keyboard focus too."""
        now = datetime.now().astimezone()
        for label, timer in self._shown:
            label.set_label(due_text(timer, now, self._context.strings))
        return GLib.SOURCE_CONTINUE

    def _cancel(self, _button: Gtk.Button, phrase: str) -> None:
        self._context.spawn(self._page.day.cancel_timers(phrase))

    def draw(self) -> None:
        strings = self._context.strings
        clear(self._body)
        clear(self._head_end)
        self._shown = []
        day = self._page.day
        if day.timers_error is not None:
            error = caption(strings.get("timers.error", error=day.timers_error))
            error.add_css_class("problem")
            self._body.append(error)
        timers = day.timers
        box = card(SPACE[1])
        self._body.append(box)
        if timers is None or not timers.rows:
            box.append(
                empty_state(
                    "alarm-symbolic", strings.get("timers.empty"), strings.get("timers.empty.body")
                )
            )
            return
        label = section_label(strings.counted("timers.count", len(timers.rows)))
        label.set_margin_start(SPACE[2])
        label.set_margin_bottom(SPACE[1])
        box.append(label)
        listed = rows()
        now = datetime.now().astimezone()
        for timer in timers.rows:
            listed.append(self._row(timer, timers, now))
        box.append(listed)
        if len(timers.rows) > 1 and timers.cancel_all is not None:
            every = pill(strings.get("timers.cancel_all"), "ghost")
            every.set_tooltip_text(f"«{timers.cancel_all}»")
            every.connect("clicked", self._cancel, timers.cancel_all)
            self._head_end.append(every)

    def _row(self, timer: TimerRow, timers: Timers, now: datetime) -> Gtk.ListBoxRow:
        strings = self._context.strings
        line = Gtk.Box(spacing=SPACE[3])
        line.set_margin_top(SPACE[2])
        line.set_margin_bottom(SPACE[2])
        kind = "timers.reminder" if timer.reminder else "timers.kind.timer"
        name = "alarm-symbolic" if timer.reminder else "preferences-system-time-symbolic"
        icon = icon_well(name, "tile-icon")
        icon.set_tooltip_text(strings.get(kind))
        line.append(icon)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        words.set_valign(Gtk.Align.CENTER)
        words.append(Gtk.Label(label=title(timer, strings), xalign=0, wrap=True))
        due = classed(Gtk.Label(label=due_text(timer, now, strings), xalign=0), "meta")
        self._shown.append((due, timer))
        words.append(due)
        line.append(words)
        if timer.id == timers.last and timers.cancel_last is not None:
            cancel = pill(strings.get("timers.cancel_last"), "ghost")
            cancel.set_tooltip_text(f"«{timers.cancel_last}»")
            cancel.connect("clicked", self._cancel, timers.cancel_last)
            line.append(cancel)
        return Gtk.ListBoxRow(child=line, activatable=False)


def build(context: PageContext) -> Gtk.Widget:
    return RemindersPage(context).root
