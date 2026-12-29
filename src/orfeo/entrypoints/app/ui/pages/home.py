"""*Inicio* (D-210, D-214): a greeting, «Hablar» held as the push-to-talk key is, the
daemon's state in tiles, what waits in the bandeja, today's to-dos with a checkbox each,
and what was said lately with «Repetir»."""

from datetime import datetime

from orfeo.entrypoints.app.day_desk import HOME, DayChanged
from orfeo.entrypoints.app.home_model import (
    Said,
    Tile,
    Tone,
    date_line,
    greeting,
    said_time,
    tiles,
)
from orfeo.entrypoints.app.todos_model import ToDoRow
from orfeo.entrypoints.app.ui.common import PageContext, escaped
from orfeo.entrypoints.app.ui.gtk import Adw, Gtk
from orfeo.entrypoints.app.ui.pages.day_parts import (
    DayPage,
    HeldToTalk,
    caption,
    clear,
    heading,
    margins,
)
from orfeo.entrypoints.app.ui.style import (
    SPACE,
    badge,
    classed,
    dot,
    grid,
    grid_add,
    icon_button,
    icon_well,
    pill,
)

_TONE_DOT = {Tone.GOOD: "good", Tone.WARN: "warn", Tone.BAD: "bad"}
_TILE_ICON = {
    "mic": "audio-input-microphone-symbolic",
    "wake": "microphone-sensitivity-high-symbolic",
    "models": "system-run-symbolic",
    "voice": "audio-speakers-symbolic",
}
TILE_CHARS = 14
WIDEST = 1120
"""Inicio's widest, in px: past it the grid stops growing and the page centres."""


class HomePage:
    def __init__(self, context: PageContext) -> None:
        self._context: PageContext = context
        strings = context.strings
        self._body: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[5])
        margins(self._body, SPACE[6])
        self._body.set_margin_top(SPACE[4])
        clamp = Adw.Clamp(child=self._body, maximum_size=WIDEST, tightening_threshold=WIDEST)
        self.root: Gtk.ScrolledWindow = Gtk.ScrolledWindow(child=clamp, vexpand=True)
        self.root.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._hello: Gtk.Label = classed(Gtk.Label(xalign=0, wrap=True), "display")
        self._date: Gtk.Label = classed(Gtk.Label(xalign=0), "muted")
        self._talk: Gtk.Button = pill(
            strings.get("home.talk"), "primary", "audio-input-microphone-symbolic"
        )
        self._talk.add_css_class("btn-large")
        self._talk.set_tooltip_text(strings.get("home.talk.hint"))
        self._top: Gtk.Box = Gtk.Box(spacing=SPACE[4])
        self._waiting: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._tiles: Gtk.FlowBox = grid(4, 2, SPACE[3])
        self._today: Gtk.Box = _column()
        self._said: Gtk.Box = _column()
        self._layout()
        self._page: DayPage = DayPage(
            context,
            self.root,
            HOME,
            self.draw,
            DayChanged.STATUS,
            DayChanged.HISTORY,
            DayChanged.TODOS,
            DayChanged.INBOX,
        )
        HeldToTalk(self._talk, self._page.day, context.spawn)
        self.draw()

    def _layout(self) -> None:
        strings = self._context.strings
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, spacing=2)
        words.append(self._hello)
        words.append(self._date)
        self._top.append(words)
        talking = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[2])
        talking.set_valign(Gtk.Align.CENTER)
        self._talk.set_halign(Gtk.Align.END)
        talking.append(self._talk)
        hint = caption(strings.get("home.talk.hint"))
        hint.set_xalign(1.0)
        hint.set_halign(Gtk.Align.END)
        talking.append(hint)
        self._top.append(talking)
        columns = Gtk.Box(spacing=SPACE[4], homogeneous=True)
        for column in (self._today, self._said):
            column.set_valign(Gtk.Align.START)
            columns.append(column)
        for part in (self._top, self._waiting, self._tiles, columns):
            self._body.append(part)

    # --- drawing -----------------------------------------------------------------

    def draw(self) -> None:
        strings = self._context.strings
        now = datetime.now().astimezone()
        self._hello.set_label(greeting(now, strings))
        self._date.set_label(date_line(now, strings))
        self._draw_waiting()
        self._draw_tiles()
        self._draw_today()
        self._draw_said(now)

    def _draw_waiting(self) -> None:
        """What waits in the bandeja, as an accented banner."""
        strings = self._context.strings
        clear(self._waiting)
        waiting = self._page.day.waiting
        if waiting.count == 0:
            return
        title = (
            strings.get("home.waiting.one")
            if waiting.count == 1
            else strings.get("home.waiting.many", n=waiting.count)
        )
        banner = Gtk.Box(spacing=SPACE[3])
        banner.add_css_class("banner-o")
        banner.append(icon_well("mail-send-receive-symbolic", "banner-icon"))
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, spacing=2)
        words.set_valign(Gtk.Align.CENTER)
        words.append(classed(Gtk.Label(label=title, xalign=0, wrap=True), "heading"))
        subtitle = strings.get("home.waiting.session") if waiting.sessions else waiting.first
        if subtitle:
            words.append(caption(subtitle))
        banner.append(words)
        go = pill(strings.get("home.waiting.open"), "primary")
        go.connect("clicked", self._open, "inbox")
        banner.append(go)
        self._waiting.append(banner)

    def _open(self, _button: Gtk.Button, section_id: str) -> None:
        if self._context.show is not None:
            self._context.show(section_id)

    def _draw_tiles(self) -> None:
        strings = self._context.strings
        while (child := self._tiles.get_first_child()) is not None:
            self._tiles.remove(child)
        day = self._page.day
        if day.status is None:
            if day.status_error is not None:
                self._tiles.append(caption(strings.get("error.daemon", error=day.status_error)))
            return
        for tile in tiles(day.status, strings):
            grid_add(self._tiles, _tile(tile, strings.get(f"home.tile.{tile.key}")))

    def _draw_today(self) -> None:
        strings = self._context.strings
        clear(self._today)
        top = Gtk.Box(spacing=SPACE[2])
        top.add_css_class("column-head")
        title = heading(strings.get("home.today"))
        title.set_hexpand(True)
        top.append(title)
        everything = pill(strings.get("home.today.all"), "ghost")
        everything.add_css_class("small")
        everything.connect("clicked", self._open, "tasks")
        top.append(everything)
        self._today.append(top)
        day = self._page.day
        if day.listing_error is not None:
            self._today.append(caption(strings.get("todos.error", error=day.listing_error)))
            return
        rows = () if day.listing is None else day.listing.today
        if not rows:
            self._today.append(_empty("object-select-symbolic", strings.get("home.today.empty")))
            return
        listing = _rows()
        for row in rows:
            listing.append(self._todo_row(row))
        self._today.append(listing)

    def _todo_row(self, todo: ToDoRow) -> Adw.ActionRow:
        row = Adw.ActionRow(title=escaped(todo.label))
        done = todo.action("done")
        check = Gtk.CheckButton(active=todo.done, valign=Gtk.Align.CENTER)
        check.add_css_class("selection-mode")
        check.set_sensitive(done is not None and not todo.done)
        if done is not None:
            check.set_tooltip_text(f"«{done.take}»")
            check.connect("toggled", self._checked, todo.n, done.take)
        row.add_prefix(check)
        if todo.due:
            row.add_suffix(badge(todo.due, "badge-warn" if todo.important else "badge-neutral"))
        if todo.repeat:
            row.add_suffix(badge(f"↻ {todo.repeat}", "badge-neutral"))
        return row

    def _checked(self, check: Gtk.CheckButton, n: int, take: str) -> None:
        if check.get_active():
            check.set_sensitive(False)
            self._context.spawn(self._page.day.press(n, take))

    def _draw_said(self, now: datetime) -> None:
        strings = self._context.strings
        clear(self._said)
        top = Gtk.Box()
        top.add_css_class("column-head")
        top.append(heading(strings.get("home.said")))
        self._said.append(top)
        day = self._page.day
        if day.said_error is not None:
            self._said.append(caption(strings.get("error.daemon", error=day.said_error)))
            return
        if not day.said:
            self._said.append(_empty("chat-message-new-symbolic", strings.get("home.said.empty")))
            return
        listing = _rows()
        for said in day.said:
            listing.append(self._said_row(said, now))
        self._said.append(listing)

    def _said_row(self, said: Said, now: datetime) -> Adw.ActionRow:
        """The time, the line, and what came of it and how it came, muted."""
        strings = self._context.strings
        row = Adw.ActionRow(title=escaped(f"«{said.text}»"))
        at = classed(Gtk.Label(label=said_time(said.at, now), xalign=0), "said-time")
        row.add_prefix(at)
        parts: list[str] = []
        if said.label is not None:
            parts.append(said.label)
        if said.via == "typed":
            parts.append(strings.get("home.said.typed"))
        elif said.via == "click":
            parts.append(strings.get("home.said.click"))
        if shown := " · ".join(part for part in parts if part):
            row.set_subtitle(escaped(shown))
        if said.repeatable:
            again = icon_button("media-playlist-repeat-symbolic", strings.get("home.repeat"))
            again.connect("clicked", self._repeated, said.at)
            row.add_suffix(again)
        return row

    def _repeated(self, _button: Gtk.Button, at: str) -> None:
        self._context.spawn(self._page.day.repeat(at))


def _column() -> Gtk.Box:
    column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[2])
    column.add_css_class("card-o")
    column.add_css_class("column")
    column.set_valign(Gtk.Align.FILL)
    return column


def _rows() -> Gtk.ListBox:
    listing = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    listing.add_css_class("rows")
    return listing


def _empty(icon: str, said: str) -> Gtk.Widget:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[2], vexpand=True)
    box.add_css_class("empty-state")
    box.set_valign(Gtk.Align.CENTER)
    image = Gtk.Image.new_from_icon_name(icon)
    image.set_pixel_size(24)
    box.append(image)
    words = caption(said)
    words.set_xalign(0.5)
    box.append(words)
    return box


def _tile(tile: Tile, title: str) -> Gtk.Widget:
    """The icon, the name and the state dot on one line; the value, and its detail."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[1])
    box.add_css_class("tile")
    top = Gtk.Box(spacing=SPACE[2])
    top.set_margin_bottom(SPACE[1])
    top.append(icon_well(_TILE_ICON.get(tile.key, "emblem-system-symbolic"), "tile-icon"))
    name = classed(_wrapped(title), "tile-title")
    name.set_hexpand(True)
    name.set_valign(Gtk.Align.CENTER)
    top.append(name)
    top.append(dot(_TONE_DOT.get(tile.tone)))
    box.append(top)
    value = classed(_wrapped(tile.value), "tile-value")
    if tile.tone is Tone.BAD:
        value.add_css_class("problem")
    box.append(value)
    if tile.detail:
        # One line, whole in its tooltip: a long one would make every tile as tall.
        detail = Gtk.Label(label=tile.detail, xalign=0, ellipsize="end", tooltip_text=tile.detail)
        detail.set_max_width_chars(TILE_CHARS)
        box.append(classed(detail, "tile-detail"))
    return box


def _wrapped(text: str) -> Gtk.Label:
    """A tile's line: wrapped, and narrow by nature, so four tiles fit a row and share
    what is left."""
    label = Gtk.Label(label=text, xalign=0, wrap=True)
    label.set_max_width_chars(TILE_CHARS)
    return label


def build(context: PageContext) -> Gtk.Widget:
    return HomePage(context).root
