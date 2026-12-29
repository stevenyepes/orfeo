"""*Tareas* (D-210, D-214, D-219): the to-dos as the daemon lists them, in its sections
and numbered as a voice says them, each section a card of rows with when it is due and
how it repeats as chips; a pill field that keeps what is typed as a to-do, a date at
its end its due time, with «Deshacer» for a minute; and beside them a card for the
picked to-do whose buttons send the phrases the daemon built for it."""

from orfeo.entrypoints.app.day_desk import DayChanged, Read
from orfeo.entrypoints.app.todos_model import (
    Segment,
    ToDoListing,
    ToDoRow,
    button_label,
    detail,
    voice_hint,
)
from orfeo.entrypoints.app.ui.common import PageContext
from orfeo.entrypoints.app.ui.gtk import Adw, GLib, Gtk
from orfeo.entrypoints.app.ui.pages.day_parts import DayPage, caption, clear
from orfeo.entrypoints.app.ui.style import (
    SPACE,
    WIDEST,
    Segmented,
    badge,
    card,
    classed,
    composer,
    empty_state,
    pill,
    responsive,
    rows,
    section_label,
    still_row,
    two_columns,
)

PANE = 340
"""The picked to-do's card, in px."""
_DUE_CHIP = {"over": "badge-warn", "today": "badge-today"}


class TasksPage:
    def __init__(self, context: PageContext) -> None:
        self._context: PageContext = context
        strings = context.strings
        self._segment: Segment = Segment.PENDING
        self._picked: int | None = None
        self._lists: list[Gtk.ListBox] = []
        self._rows: dict[Gtk.ListBoxRow, int] = {}
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[3])
        for side in ("bottom", "start", "end"):
            body.set_property(f"margin-{side}", SPACE[6])
        body.set_margin_top(SPACE[4])
        clamp = Adw.Clamp(child=body, maximum_size=WIDEST, tightening_threshold=WIDEST)
        self._segments: Segmented = Segmented(self._segmented)
        field, entry, add = composer(
            strings.get("todos.add.title"), "list-add-symbolic", strings.get("todos.add.button")
        )
        self._entry: Gtk.Entry = entry
        self._entry.connect("activate", self._added)
        add.connect("clicked", self._added)
        body.append(self._top())
        body.append(field)
        self._undo: Gtk.Revealer = Gtk.Revealer()
        undo_line = Gtk.Box(spacing=SPACE[2])
        undo_line.set_margin_start(SPACE[3])
        self._undo_label: Gtk.Label = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self._undo_label.add_css_class("small")
        undo_line.append(self._undo_label)
        undo = pill(strings.get("todos.undo"), "ghost")
        undo.connect("clicked", self._taken_back)
        undo_line.append(undo)
        self._undo.set_child(undo_line)
        body.append(self._undo)
        self._notes: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[1])
        body.append(self._notes)
        self._groups: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[4])
        self._hint: Gtk.Label = caption("")
        self._hint.set_margin_start(SPACE[1])
        listed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[3])
        listed.append(self._groups)
        listed.append(self._hint)
        side = Gtk.ScrolledWindow(child=listed, vexpand=True)
        side.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._pane: Gtk.Box = card(SPACE[3])
        self._pane.set_valign(Gtk.Align.START)
        pane = Gtk.ScrolledWindow(child=self._pane, vexpand=True)
        pane.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        columns, narrow = two_columns(side, pane, PANE)
        columns.set_vexpand(True)
        body.append(columns)
        self.root: Adw.BreakpointBin = responsive(clamp, narrow)
        self._page: DayPage = DayPage(
            context, self.root, (Read.TODOS,), self.draw, DayChanged.TODOS, DayChanged.UNDO
        )
        self.draw()

    def _top(self) -> Gtk.Widget:
        """Pendientes / Recurrentes (D-201's tabs), and why done ones are not listed."""
        strings = self._context.strings
        top = Gtk.Box(spacing=SPACE[3])
        self._segments.show(
            [(s.value, strings.get(f"todos.segment.{s.value}")) for s in Segment],
            self._segment.value,
        )
        top.append(self._segments.root)
        note = caption(strings.get("todos.done_note"))
        note.set_hexpand(True)
        note.set_valign(Gtk.Align.CENTER)
        top.append(note)
        return top

    # --- what the user does ------------------------------------------------------

    def _segmented(self, name: str) -> None:
        segment = Segment(name)
        if segment is not self._segment:
            self._segment = segment
            self._page.soon()

    def _added(self, _widget: Gtk.Widget) -> None:
        entry = self._entry
        title = entry.get_text().strip()
        if not title:
            return

        async def added() -> None:
            refused = await self._page.day.add(title)
            if refused is None:
                entry.set_text("")
                self._arm_undo()
            else:
                self._context.toast(self._context.strings.get("error.daemon", error=refused))

        self._context.spawn(added())

    def _arm_undo(self) -> None:
        undo = self._page.day.undoable()
        if undo is None:
            return
        seconds = max(1, round(undo.until - self._page.day.clock()))
        _ = GLib.timeout_add_seconds(seconds, self._undo_over)
        self._page.soon()

    def _undo_over(self) -> bool:
        self._page.soon()
        return GLib.SOURCE_REMOVE

    def _taken_back(self, _button: Gtk.Button) -> None:
        self._context.spawn(self._page.day.take_back())

    def _selected(self, listing: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        n = None if row is None else self._rows.get(row)
        if n is None:
            return
        # One pick across the sections' lists.
        for other in self._lists:
            if other is not listing:
                other.unselect_all()
        if n != self._picked:
            self._picked = n
            self._draw_pane()

    def _checked(self, check: Gtk.CheckButton, n: int, take: str) -> None:
        if check.get_active():
            check.set_sensitive(False)
            self._context.spawn(self._page.day.press(n, take))

    def _pressed(self, _button: Gtk.Button, n: int, take: str) -> None:
        self._context.spawn(self._page.day.press(n, take))

    def _moved(self, _widget: Gtk.Widget, entry: Gtk.Entry, n: int, pick: str) -> None:
        line = entry.get_text().strip()
        if line:
            entry.set_text("")
            self._context.spawn(self._page.day.pick_and_say(n, pick, line))

    # --- drawing -----------------------------------------------------------------

    def draw(self) -> None:
        strings = self._context.strings
        day = self._page.day
        undo = day.undoable()
        self._undo.set_reveal_child(undo is not None)
        if undo is not None:
            self._undo_label.set_label(strings.get("todos.added", title=undo.title))
        clear(self._notes)
        clear(self._groups)
        self._rows = {}
        self._lists = []
        listing = day.listing
        if day.listing_error is not None:
            error = caption(strings.get("todos.error", error=day.listing_error))
            error.add_css_class("problem")
            self._notes.append(error)
        if listing is None:
            self._hint.set_label("")
            self._draw_pane()
            return
        if not listing.kept or day.stale:
            self._notes.append(caption(strings.get("todos.unkept")))
        if listing.more:
            more = strings.get("todos.more", shown=len(listing.rows), count=listing.count)
            self._notes.append(caption(more))
        self._notes.set_visible(self._notes.get_first_child() is not None)
        self._draw_groups(listing)
        self._hint.set_label(voice_hint(listing.shown(self._segment), strings) or "")
        self._draw_pane()

    def _draw_groups(self, listing: ToDoListing) -> None:
        strings = self._context.strings
        groups = listing.groups(self._segment)
        if not groups:
            empty = "todos.empty" if self._segment is Segment.PENDING else "todos.empty.recurring"
            box = card()
            box.append(empty_state("object-select-symbolic", strings.get(empty)))
            self._groups.append(box)
            return
        for group in groups:
            box = card(SPACE[1])
            head = section_label(group.label)
            head.set_margin_start(SPACE[2])
            head.set_margin_bottom(SPACE[1])
            if group.key == "over":
                head.add_css_class("problem")
            box.append(head)
            listed = rows(pick=True)
            listed.connect("row-selected", self._selected)
            self._lists.append(listed)
            for todo in group.rows:
                row = self._row(todo)
                self._rows[row] = todo.n
                listed.append(row)
                if todo.n == self._picked:
                    listed.select_row(row)
            box.append(listed)
            self._groups.append(box)

    def _row(self, todo: ToDoRow) -> Gtk.ListBoxRow:
        strings = self._context.strings
        box = Gtk.Box(spacing=SPACE[3])
        box.set_margin_top(SPACE[2])
        box.set_margin_bottom(SPACE[2])
        done = todo.action("done")
        check = Gtk.CheckButton(active=todo.done, valign=Gtk.Align.CENTER)
        check.add_css_class("selection-mode")
        check.set_sensitive(done is not None and not todo.done)
        if done is not None:
            check.set_tooltip_text(f"«{done.take}»")
            check.connect("toggled", self._checked, todo.n, done.take)
        box.append(check)
        number = classed(Gtk.Label(label=str(todo.n)), "number")
        number.set_valign(Gtk.Align.CENTER)
        box.append(number)
        title = Gtk.Label(label=todo.label, xalign=0, wrap=True, hexpand=True)
        if todo.done:
            title.add_css_class("muted")
        box.append(title)
        chips = Gtk.Box(spacing=SPACE[1], valign=Gtk.Align.CENTER)
        if todo.from_mail:
            mail = Gtk.Image.new_from_icon_name("mail-unread-symbolic")
            mail.add_css_class("muted")
            mail.set_tooltip_text(strings.get("todos.detail.mail"))
            chips.append(mail)
        if todo.due:
            chips.append(badge(todo.due, _DUE_CHIP.get(todo.section, "badge-neutral")))
        if todo.repeat:
            chips.append(badge(f"↻ {todo.repeat}", "badge-neutral"))
        box.append(chips)
        return Gtk.ListBoxRow(child=box)

    def _draw_pane(self) -> None:
        strings = self._context.strings
        clear(self._pane)
        listing = self._page.day.listing
        todo = None if listing is None or self._picked is None else listing.row(self._picked)
        if listing is None or todo is None:
            self._picked = None
            self._pane.append(empty_state("checkbox-checked-symbolic", strings.get("todos.pick")))
            return
        shown = detail(todo, listing, strings)
        title = classed(Gtk.Label(label=shown.title, xalign=0, wrap=True), "title-3")
        self._pane.append(title)
        facts = rows()
        for what, value in shown.lines:
            line = Gtk.Box(spacing=SPACE[3])
            line.set_margin_top(SPACE[2])
            line.set_margin_bottom(SPACE[2])
            line.append(classed(Gtk.Label(label=what, xalign=0, hexpand=True), "muted"))
            line.append(Gtk.Label(label=value, xalign=1, wrap=True))
            facts.append(still_row(line))
        self._pane.append(facts)
        buttons = Adw.WrapBox(child_spacing=SPACE[2], line_spacing=SPACE[2])
        for action in shown.buttons:
            kind = "primary" if action.suggested else "tonal"
            button = pill(button_label(action, todo, strings), kind)
            button.set_tooltip_text(f"«{action.take}»")
            button.connect("clicked", self._pressed, todo.n, action.take)
            buttons.append(button)
        self._pane.append(buttons)
        if todo.pick is not None and todo.action("later") is not None:
            move = section_label(strings.get("todos.move"))
            move.set_margin_top(SPACE[2])
            self._pane.append(move)
            field, entry, said = composer(
                strings.get("todos.move.title"), "go-up-symbolic", strings.get("todos.move")
            )
            entry.connect("activate", self._moved, entry, todo.n, todo.pick)
            said.connect("clicked", self._moved, entry, todo.n, todo.pick)
            self._pane.append(field)
        if shown.voice:
            phrases = " · ".join(f"«{take}»" for take in shown.voice)
            self._pane.append(caption(strings.get("todos.voice", phrases=phrases)))
        if shown.stop_said:
            self._pane.append(caption(strings.get("todos.stop_said")))


def build(context: PageContext) -> Gtk.Widget:
    return TasksPage(context).root
