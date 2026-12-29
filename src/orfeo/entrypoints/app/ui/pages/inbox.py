"""*Bandeja* (D-210, D-216, D-219): everything held for the user, by source, a card each
with the exact action and why it waits; a click sends `confirm` or `cancel` naming the
item, and its buttons wake only `APPEAR_GRACE` after the card appears. Below, a quiet list
of what was decided today. What a card says and sends is `inbox_model`'s; this only draws
it."""

from collections.abc import Callable

from orfeo.entrypoints.app.desk import Changed
from orfeo.entrypoints.app.inbox_model import Buttons, Card, DecidedCard, Filter, refusal, shown
from orfeo.entrypoints.app.ui.common import PageContext, Rendered
from orfeo.entrypoints.app.ui.gtk import GLib, Gtk
from orfeo.entrypoints.app.ui.style import (
    SPACE,
    Segmented,
    badge,
    banner,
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

_DECIDED_ICON = {
    "confirmed": "object-select-symbolic",
    "answered": "object-select-symbolic",
    "denied": "window-close-symbolic",
    "expired": "alarm-symbolic",
    "dropped": "edit-delete-symbolic",
}


class InboxPage:
    def __init__(self, context: PageContext) -> None:
        self._context: PageContext = context
        self._filter: Filter = Filter.ALL
        self._timers: dict[str, Gtk.Label] = {}
        """Each card's time label, by id, counted down once a second."""
        self._waiting: list[tuple[str, Gtk.Button]] = []
        """The buttons of cards that appeared too recently to be pressed."""
        self._busy: set[str] = set()
        strings = context.strings
        self.root: Gtk.ScrolledWindow
        self.root, column = page()
        head, end = page_head(strings.get("inbox.title"), strings.get("inbox.subtitle"))
        self._tabs: Segmented = Segmented(self._filtered)
        self._tabs.show(
            [(f.value, strings.get(f"inbox.filter.{f}")) for f in Filter], self._filter.value
        )
        end.append(self._tabs.root)
        column.append(head)
        notice, _ = banner("audio-input-microphone-symbolic", strings.get("inbox.banner"))
        column.append(notice)
        self._cards: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[3])
        column.append(self._cards)
        self._decided: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[2])
        column.append(self._decided)
        self._rendered: Rendered = Rendered(context, self.draw, Changed.INBOX)
        _ = GLib.timeout_add(250, self._tick)
        self.draw()

    def _filtered(self, name: str) -> None:
        picked = Filter(name)
        if picked is not self._filter:
            self._filter = picked
            self._rendered.soon()

    # --- drawing -------------------------------------------------------------------

    def draw(self) -> None:
        inbox = self._context.desk.inbox
        strings = self._context.strings
        while (child := self._cards.get_first_child()) is not None:
            self._cards.remove(child)
        self._timers, self._waiting = {}, []
        if inbox.error is not None:
            error = Gtk.Label(label=strings.get("error.daemon", error=inbox.error), xalign=0)
            error.add_css_class("problem")
            error.set_wrap(True)
            self._cards.append(error)
        cards = shown(inbox.cards, self._filter)
        if not cards:
            empty = card()
            empty.append(
                empty_state(
                    "mail-send-receive-symbolic",
                    strings.get("inbox.empty"),
                    strings.get("inbox.empty.body"),
                )
            )
            self._cards.append(empty)
        for held in cards:
            self._cards.append(self._card(held))
        self._draw_decided(inbox.decided)
        self._tick()

    def _card(self, held: Card) -> Gtk.Widget:
        strings = self._context.strings
        box = card(SPACE[2])
        if held.risk == "red" or held.kind in {"tool", "question"}:
            box.add_css_class("question-card")
        top = Gtk.Box(spacing=SPACE[2])
        top.append(icon_well(held.icon, "tile-icon"))
        source = classed(Gtk.Label(label=held.source_line(strings), xalign=0), "small", "muted")
        source.set_valign(Gtk.Align.CENTER)
        source.set_wrap(True)
        top.append(source)
        words, colour = held.chip(strings)
        top.append(badge(words, colour))
        top.append(Gtk.Box(hexpand=True))
        left = classed(Gtk.Label(valign=Gtk.Align.CENTER), "meta")
        top.append(left)
        self._timers[held.id] = left
        box.append(top)
        title = classed(Gtk.Label(label=held.title, xalign=0, wrap=True), "heading")
        title.set_margin_top(SPACE[1])
        box.append(title)
        if held.detail and held.buttons is not Buttons.SIGN_IN:
            detail = Gtk.Label(label=held.detail, xalign=0, wrap=True, selectable=True)
            box.append(classed(detail, "argv", "block"))
        box.append(classed(Gtk.Label(label=held.why(strings), xalign=0, wrap=True), "muted"))
        box.append(self._buttons(held))
        return box

    def _buttons(self, held: Card) -> Gtk.Box:
        strings = self._context.strings
        row = Gtk.Box(spacing=SPACE[2], halign=Gtk.Align.END)
        row.set_margin_top(SPACE[1])
        match held.buttons:
            case Buttons.SIGN_IN:
                row.set_halign(Gtk.Align.FILL)
                command = Gtk.Label(label=held.detail, selectable=True, xalign=0, hexpand=True)
                command.set_wrap(True)
                row.append(classed(command, "argv", "block"))
                copy = pill(strings.get("inbox.copy"), "tonal")
                copy.connect("clicked", self._copied, held.detail)
                row.append(copy)
                return row
            case Buttons.OPTIONS:
                no = pill(strings.get("inbox.no"), "ghost")
                row.append(no)
                for number, label in enumerate(held.options, 1):
                    option = pill(strings.get("inbox.option", n=number, label=label), "tonal")
                    self._wire(held, option, lambda c=held, n=number: self._confirm(c, n))
                    option.set_sensitive(held.pickable)
                    row.append(option)
            case Buttons.PERMIT:
                no = pill(strings.get("inbox.deny"), "ghost")
                row.append(no)
                yes = pill(strings.get("inbox.permit"), "primary")
                self._wire(held, yes, lambda c=held: self._confirm(c, None))
                row.append(yes)
            case Buttons.CONFIRM:
                no = pill(strings.get("inbox.no"), "ghost")
                row.append(no)
                yes = pill(
                    strings.get("inbox.confirm"), "danger" if held.risk == "red" else "primary"
                )
                self._wire(held, yes, lambda c=held: self._confirm(c, None))
                row.append(yes)
        no.connect("clicked", self._cancelled, held)
        return row

    def _wire(self, card: Card, button: Gtk.Button, press: Callable[[], None]) -> None:
        """A button that confirms wakes only once its card has been shown long enough."""
        button.connect("clicked", _pressed, press)
        self._waiting.append((card.id, button))

    def _draw_decided(self, decided: tuple[DecidedCard, ...]) -> None:
        """Today's decisions as a quiet list: what, and what came of it and when."""
        strings = self._context.strings
        while (child := self._decided.get_first_child()) is not None:
            self._decided.remove(child)
        self._decided.set_visible(bool(decided))
        if not decided:
            return
        label = section_label(strings.get("inbox.decided", n=len(decided)))
        label.set_margin_top(SPACE[3])
        label.set_margin_start(SPACE[2])
        self._decided.append(label)
        listed = rows()
        for one in decided:
            line = Gtk.Box(spacing=SPACE[3])
            line.set_margin_top(SPACE[1])
            line.set_margin_bottom(SPACE[1])
            icon = Gtk.Image.new_from_icon_name(
                _DECIDED_ICON.get(one.decision, "object-select-symbolic")
            )
            line.append(classed(icon, "muted"))
            line.append(Gtk.Label(label=one.title, xalign=0, hexpand=True, wrap=True))
            said = classed(Gtk.Label(label=one.line(strings), xalign=1), "meta")
            line.append(said)
            row = Gtk.ListBoxRow(child=line, activatable=False)
            if one.detail:
                row.set_tooltip_text(one.detail)
            listed.append(row)
        self._decided.append(listed)

    def _tick(self) -> bool:
        """Once in a while: the time left counted down, and buttons woken in their time.
        Only labels and sensitivity change, so a press in progress is never redrawn."""
        inbox = self._context.desk.inbox
        strings = self._context.strings
        now = inbox.now()
        by_id = {card.id: card for card in inbox.cards}
        for held_id, label in self._timers.items():
            card = by_id.get(held_id)
            left = None if card is None else inbox.left(card)
            if card is not None and card.source == "session" and not card.asked:
                label.set_label(strings.get("inbox.queued"))
            elif left is None:
                label.set_label("")
            else:
                label.set_label(strings.get("inbox.left", n=round(left)))
        for held_id, button in self._waiting:
            card = by_id.get(held_id)
            if card is None or held_id in self._busy:
                button.set_sensitive(False)
                continue
            awake = inbox.appeared.wait(held_id, now) <= 0
            usable = card.pickable if card.buttons is Buttons.OPTIONS else True
            button.set_sensitive(awake and usable)
        return GLib.SOURCE_CONTINUE

    # --- pressing ------------------------------------------------------------------

    def _confirm(self, card: Card, option: int | None) -> None:
        inbox = self._context.desk.inbox
        self._busy.add(card.id)
        self._tick()

        async def pressed() -> None:
            try:
                error = await inbox.confirm(card, option)
            finally:
                self._busy.discard(card.id)
            self._said(error)

        self._context.spawn(pressed())

    def _cancelled(self, _button: Gtk.Button, card: Card) -> None:
        inbox = self._context.desk.inbox

        async def pressed() -> None:
            self._said(await inbox.cancel(card))

        self._context.spawn(pressed())

    def _said(self, error: str | None) -> None:
        if error is not None:
            self._context.toast(refusal(error, self._context.strings))
        self._rendered.soon()

    def _copied(self, button: Gtk.Button, command: str) -> None:
        button.get_display().get_clipboard().set(command)
        self._context.toast(self._context.strings.get("inbox.copied", command=command))


def _pressed(_button: Gtk.Button, press: Callable[[], None]) -> None:
    press()


def build(context: PageContext) -> Gtk.Widget:
    return InboxPage(context).root
