"""A turn of the conversation as widgets (D-215), for the chat and the quick bar: the
line said or typed, then a card for each thing the daemon's events said of it. Every
button calls back; nothing here talks to the daemon."""

from collections.abc import Callable
from dataclasses import dataclass

from orfeo.entrypoints.app.chat_model import (
    Asked,
    Choice,
    Done,
    Listed,
    Listing,
    Note,
    NoteKind,
    Plan,
    Question,
    Said,
    Turn,
    Via,
)
from orfeo.entrypoints.app.strings import Strings
from orfeo.entrypoints.app.talk import Reach, Talk
from orfeo.entrypoints.app.ui import style
from orfeo.entrypoints.app.ui.common import trust_badge
from orfeo.entrypoints.app.ui.gtk import Adw, GLib, Gtk


def install_css() -> None:
    """The app's stylesheet: the bar may open before the shell."""
    style.install()


@dataclass(frozen=True, slots=True)
class Actions:
    undo: Callable[[Done], None]
    source: Callable[[str, str | None], None]
    pick: Callable[[Listing, Listed], None]
    confirm: Callable[[Question], None]
    choose: Callable[[Choice, int], None]
    cancel: Callable[[Question | Choice], None]


@dataclass(slots=True)
class Ticking:
    """A question's countdown, updated each second without drawing the thread again."""

    label: Gtk.Label
    question: Question


def on_click(button: Gtk.Button, then: Callable[[], None]) -> None:
    def clicked(_button: Gtk.Button) -> None:
        then()

    button.connect("clicked", clicked)


def on_map(widget: Gtk.Widget, shown: Callable[[bool], None]) -> None:
    """`shown(True)` once the widget is on screen, `shown(False)` once it is not."""

    def mapped(_widget: Gtk.Widget) -> None:
        shown(True)  # noqa: FBT003 - the callback's one flag

    def unmapped(_widget: Gtk.Widget) -> None:
        shown(False)  # noqa: FBT003 - the callback's one flag

    widget.connect("map", mapped)
    widget.connect("unmap", unmapped)


def label(said: str, *css: str, wrap: bool = True, selectable: bool = False) -> Gtk.Label:
    widget = Gtk.Label(label=said, xalign=0, wrap=wrap, selectable=selectable)
    for name in css:
        widget.add_css_class(name)
    return widget


def caption(said: str) -> Gtk.Label:
    return label(said, "meta")


def via_line(turn: Turn, strings: Strings) -> str:
    return strings.get(
        "chat.via.line", via=strings.get(f"via.{turn.via.value}"), time=turn.at.strftime("%H:%M")
    )


def reach_name(reach: Reach, strings: Strings) -> str:  # noqa: PLR0911 - one name per kind
    match reach.kind:
        case "layer":
            layer = strings.get(f"layer.{reach.name}") if reach.name in _LAYERS else reach.name
            if reach.model:
                return strings.get("reach.model", layer=layer, model=reach.model)
            return layer
        case "plugin":
            return strings.get("reach.plugin", name=reach.name)
        case "search":
            return strings.get("reach.search")
        case "session":
            return strings.get("reach.session")
        case "look" if reach.name in {"screen", "selection", "web", "controls"}:
            return strings.get(f"reach.look.{reach.name}")
        case _:
            return reach.name


_LAYERS = frozenset({"slot", "agent", "text", "vision", "reader"})


def turn_widget(
    turn: Turn, talk: Talk, actions: Actions, ticking: list[Ticking], *, header: bool = True
) -> Gtk.Widget:
    """The user's line on the right in a tonal bubble with how and when it came, then
    Orfeo's cards on the left."""
    strings = talk.strings
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[2])
    if turn.text and turn.via is not Via.SYSTEM:
        mine = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[1])
        mine.set_halign(Gtk.Align.END)
        mine.set_margin_start(style.SPACE[6] * 3)
        line = label(turn.text, "bubble-user", selectable=True)
        line.set_halign(Gtk.Align.END)
        line.set_max_width_chars(60)
        mine.append(line)
        if header:
            meta = caption(via_line(turn, strings))
            meta.set_halign(Gtk.Align.END)
            meta.set_margin_end(style.SPACE[1])
            mine.append(meta)
        box.append(mine)
    elif header:
        box.append(caption(via_line(turn, strings)))
    column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[2])
    if header:
        column.set_margin_end(style.SPACE[6] * 2)
    for card in turn.cards:
        widget = card_widget(card, talk, actions, ticking)
        if widget is not None:
            column.append(widget)
    if column.get_first_child() is not None:
        box.append(column)
    return box


def card_widget(  # noqa: PLR0911 - one widget per card
    card: object, talk: Talk, actions: Actions, ticking: list[Ticking]
) -> Gtk.Widget | None:
    strings = talk.strings
    match card:
        case Done():
            return _done(card, strings, actions)
        case Said():
            return _said(card, talk, actions)
        case Listing():
            return _listing(card, strings, actions)
        case Question():
            return _question(card, talk, actions, ticking)
        case Choice():
            return _choice(card, talk, actions)
        case Plan():
            return _plan(card, strings)
        case Note():
            return _note(card, strings)
        case _:
            return None


def _card(*css: str) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[2])
    box.add_css_class("turn-card")
    for name in css:
        box.add_css_class(name)
    return box


def _done(done: Done, strings: Strings, actions: Actions) -> Gtk.Widget:
    """A compact row, not a card: what was done, and «Deshacer» while it can be."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[1])
    row = Gtk.Box(spacing=style.SPACE[2])
    row.add_css_class("action-row")
    undone = done.outcome == "undone"
    icon = "edit-undo-symbolic" if undone else "object-select-symbolic"
    well = style.icon_well(icon, "state-icon")
    if undone:
        well.add_css_class("neutral")
    row.append(well)
    fallback = {"undone": "chat.undone", "confirmed": "chat.confirmed"}.get(
        done.outcome, "chat.done"
    )
    title = done.label or strings.get(fallback)
    if done.item:
        title = f"{title} → «{done.item}»"
    row.append(_grow(label(title)))
    if done.undo:
        undo = style.pill(strings.get("chat.undo"), "ghost")
        on_click(undo, lambda: actions.undo(done))
        row.append(undo)
    box.append(row)
    if done.argv and not undone:
        argv = label(" ".join(done.argv), "argv", "muted", selectable=True)
        argv.set_margin_start(30)
        box.append(argv)
    return box


def _grow(widget: Gtk.Label) -> Gtk.Label:
    widget.set_hexpand(True)
    return widget


def answerer_line(said: Said, talk: Talk) -> tuple[str, str | None]:
    """ "Respondió …" and the trust to badge beside it."""
    strings = talk.strings
    who = talk.answerer(said)
    name = strings.get("chat.answer.orfeo") if who is None else reach_name(who, strings)
    trust = said.trust if who is None else (who.trust or said.trust)
    return strings.get("chat.answer.by", who=name), trust


def _said(said: Said, talk: Talk, actions: Actions) -> Gtk.Widget:
    """An answer bubble: who answered and how far that is, the answer, its sources as
    link chips."""
    strings = talk.strings
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[2])
    card.add_css_class("bubble")
    card.set_halign(Gtk.Align.START)
    head = Gtk.Box(spacing=style.SPACE[2])
    line, trust = answerer_line(said, talk)
    head.append(_grow(caption(line)))
    if trust is not None:
        head.append(trust_badge(trust, strings))
    card.append(head)
    answer = label(said.answer, selectable=True)
    answer.set_max_width_chars(72)
    card.append(answer)
    if said.sources:
        chips = Adw.WrapBox(child_spacing=style.SPACE[1], line_spacing=style.SPACE[1])
        chips.set_margin_top(style.SPACE[1])
        for source in said.sources:
            button = Gtk.Button(css_classes=["link-chip"])
            button.set_child(
                Adw.ButtonContent(
                    icon_name="insert-link-symbolic", label=source.title or source.url
                )
            )
            button.set_tooltip_text(source.url)
            on_click(button, lambda url=source.url: actions.source(url, said.lang))
            chips.append(button)
        card.append(chips)
    return card


def _listing(listing: Listing, strings: Strings, actions: Actions) -> Gtk.Widget:
    card = _card()
    section: str | None = None
    for listed in listing.items:
        if listed.section != section and (title := listing.sections.get(listed.section)):
            heading = style.section_label(title)
            heading.set_margin_top(style.SPACE[1])
            card.append(heading)
        section = listed.section
        button = Gtk.Button()
        button.add_css_class("flat")
        button.add_css_class("listing-row")
        row = Gtk.Box(spacing=style.SPACE[3])
        number = label(str(listed.n), "number", wrap=False)
        number.set_xalign(0.5)
        number.set_valign(Gtk.Align.CENTER)
        row.append(number)
        row.append(_grow(label(listed.label)))
        if listed.due:
            row.append(style.badge(listed.due, "badge-neutral"))
        button.set_child(row)
        button.set_sensitive(bool(listed.pick))
        on_click(button, lambda item=listed: actions.pick(listing, item))
        card.append(button)
    card.append(caption(strings.get("chat.listing.hint")))
    return card


def _question(
    question: Question, talk: Talk, actions: Actions, ticking: list[Ticking]
) -> Gtk.Widget:
    """A red action held for «confirmo»: what it is, the exact argv, the seconds left,
    and «No» / «Confirmo»."""
    strings = talk.strings
    card = _card("question-card")
    head = Gtk.Box(spacing=style.SPACE[2])
    icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
    icon.add_css_class("question-icon")
    head.append(icon)
    head.append(_grow(label(question.ask or strings.get("chat.question.ask"), "heading")))
    head.append(style.badge(strings.get("bar.risk.red"), "risk-red"))
    card.append(head)
    if question.label:
        card.append(label(question.label))
    if question.detail:
        card.append(label(question.detail, "muted"))
    if question.argv:
        card.append(label(" ".join(question.argv), "argv", selectable=True))
    if question.state is not Asked.OPEN:
        card.append(caption(strings.get(f"chat.question.{question.state.value}")))
        return card
    row = Gtk.Box(spacing=style.SPACE[2])
    row.set_margin_top(style.SPACE[1])
    left = caption(countdown(question, talk.now(), strings))
    ticking.append(Ticking(left, question))
    row.append(_grow(left))
    no = style.pill(strings.get("chat.question.no"), "ghost")
    on_click(no, lambda: actions.cancel(question))
    row.append(no)
    yes = style.pill(strings.get("chat.question.confirm"), "danger")
    on_click(yes, lambda: actions.confirm(question))
    waking(yes, question.wake(talk.now()))
    row.append(yes)
    card.append(row)
    if question.error:
        card.append(label(question.error, "problem"))
    return card


def _choice(choice: Choice, talk: Talk, actions: Actions) -> Gtk.Widget:
    """Two readings, a button each that sends its number (D-216), and «No»."""
    strings = talk.strings
    card = _card()
    card.append(label(strings.get("chat.choice.ask"), "heading"))
    row = Adw.WrapBox(child_spacing=style.SPACE[2], line_spacing=style.SPACE[2])
    if choice.state is not Asked.OPEN:
        # The options as they were offered, no longer to be pressed.
        for n, said in enumerate(choice.options, 1):
            option = style.pill(strings.get("inbox.option", n=n, label=said), "tonal")
            option.set_sensitive(False)
            row.append(option)
        card.append(row)
        card.append(caption(choice.outcome(strings)))
        return card
    wait = choice.wake(talk.now())
    for n, said in enumerate(choice.options, 1):
        option = style.pill(strings.get("inbox.option", n=n, label=said), "tonal")
        on_click(option, lambda n=n: actions.choose(choice, n))
        waking(option, wait)
        row.append(option)
    no = style.pill(strings.get("chat.question.no"), "ghost")
    on_click(no, lambda: actions.cancel(choice))
    row.append(no)
    card.append(row)
    if choice.error:
        card.append(label(choice.error, "problem"))
    return card


def waking(button: Gtk.Button, wait: float) -> None:
    """A button that confirms wakes only once its card has shown `APPEAR_GRACE`, so a
    double click that opened the window cannot press it (D-210)."""
    if wait <= 0:
        return
    button.set_sensitive(False)

    def woken() -> bool:
        button.set_sensitive(True)
        return GLib.SOURCE_REMOVE

    _ = GLib.timeout_add(max(1, round(wait * 1000)), woken)


def countdown(question: Question, now: float, strings: Strings) -> str:
    """The seconds a red question is still held; at none, that its time is up (the
    daemon says so once asked anything)."""
    left = question.seconds_left(now)
    return (
        strings.get("chat.question.left", n=left) if left else strings.get("chat.question.expired")
    )


def _plan(plan: Plan, strings: Strings) -> Gtk.Widget:
    card = _card()
    cannot = plan.reason == "cannot"
    title = "chat.plan.cannot" if cannot else "chat.plan.title"
    card.append(style.section_label(strings.get(title)))
    for step in plan.steps:
        if step.kind == "look":
            said = strings.get("chat.plan.look", n=step.index + 1, target=step.target or "")
        else:
            said = strings.get("chat.plan.step", n=step.index + 1, label=step.label or step.outcome)
        card.append(label(said))
    if cannot and plan.say:
        card.append(label(plan.say))
    return card


def note_text(note: Note, strings: Strings) -> str:  # noqa: PLR0911 - one sentence per kind
    match note.kind:
        case NoteKind.FAILED:
            return note.text or strings.get("chat.note.failed")
        case NoteKind.NO_MATCH if note.text:
            return strings.get("chat.note.no_match", text=note.text)
        case NoteKind.NO_MATCH:
            return strings.get("chat.note.no_match.bare")
        case NoteKind.TIMER if note.text:
            return strings.get("chat.note.timer", text=note.text)
        case NoteKind.TIMER:
            return strings.get("chat.note.timer.bare")
        case NoteKind.PENDING if note.text:
            return strings.get("chat.note.pending", label=note.text)
        case NoteKind.PENDING:
            return strings.get("chat.note.pending.bare")
        case NoteKind.UNSENT:
            return strings.get("chat.note.unsent", error=note.text or "")
        case _:
            return strings.get(f"chat.note.{note.kind.value}")


def _note(note: Note, strings: Strings) -> Gtk.Widget:
    failed = note.kind in {NoteKind.FAILED, NoteKind.UNSENT}
    row = Gtk.Box(spacing=style.SPACE[2])
    icon = Gtk.Image.new_from_icon_name(
        "dialog-error-symbolic" if failed else "dialog-information-symbolic"
    )
    icon.add_css_class("problem" if failed else "muted")
    icon.set_valign(Gtk.Align.START)
    row.append(icon)
    row.append(_grow(label(note_text(note, strings), "problem" if failed else "muted")))
    return row
