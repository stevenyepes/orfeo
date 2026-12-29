"""*Chat* (D-210, D-215): today's thread, voice and typed turns alike, a composer whose
line is a typed `transcript`, the screenshot and selection a question may take along,
each saying first how far it goes, and a side panel of what left this conversation."""

from collections.abc import Coroutine

from orfeo.entrypoints.app.chat_model import Asked, Choice, Done, Listed, Listing, Question
from orfeo.entrypoints.app.day_desk import day_of
from orfeo.entrypoints.app.strings import Strings
from orfeo.entrypoints.app.talk import Attach, Talk, Talked, bound_text
from orfeo.entrypoints.app.ui import style
from orfeo.entrypoints.app.ui.cards import (
    Actions,
    Ticking,
    caption,
    countdown,
    install_css,
    label,
    on_map,
    reach_name,
    turn_widget,
    via_line,
)
from orfeo.entrypoints.app.ui.common import PageContext, trust_badge
from orfeo.entrypoints.app.ui.gtk import Adw, GLib, Gtk
from orfeo.entrypoints.app.ui.pages.day_parts import DayPage, HeldToTalk

PRESENCE = "chat"
CLAMP = 820
"""The thread's and the composer's widest, in px: a line longer than that is hard to
read."""


class ChatPage:
    def __init__(self, context: PageContext, talk: Talk) -> None:
        install_css()
        self._context: PageContext = context
        self._talk: Talk = talk
        self._strings: Strings = context.strings
        strings = self._strings
        self._ticking: list[Ticking] = []
        self._due: bool = False
        self._sinking: bool = False
        self._tick: int | None = None
        self._attach: Attach | None = None
        self._toggles: dict[Attach, Gtk.ToggleButton] = {}
        self._bound: Gtk.Label = caption("")
        self.entry: Gtk.Entry = Gtk.Entry(
            hexpand=True, placeholder_text=strings.get("chat.placeholder")
        )
        self._send: Gtk.Button = Gtk.Button(
            icon_name="go-up-symbolic", tooltip_text=strings.get("chat.send")
        )
        self._mic: Gtk.Button = Gtk.Button(
            icon_name="audio-input-microphone-symbolic", tooltip_text=strings.get("chat.talk")
        )
        self.root: Gtk.Box = Gtk.Box()
        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self._banner: Adw.Banner = Adw.Banner(title=strings.get("chat.down"))
        main.append(self._banner)
        self._thread: Gtk.Box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[5]
        )
        self._thread.add_css_class("thread")
        clamp = Adw.Clamp(child=self._thread, maximum_size=CLAMP, tightening_threshold=CLAMP)
        self._scroll: Gtk.ScrolledWindow = Gtk.ScrolledWindow(child=clamp, vexpand=True)
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroll.get_vadjustment().connect("changed", self._to_bottom)
        main.append(self._scroll)
        main.append(
            Adw.Clamp(child=self._composer(), maximum_size=CLAMP, tightening_threshold=CLAMP)
        )
        self.root.append(main)
        self._ledger: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for side in ("top", "bottom", "start", "end"):
            self._ledger.set_property(f"margin-{side}", style.SPACE[4])
        ledger_scroll = Gtk.ScrolledWindow(child=self._ledger)
        ledger_scroll.add_css_class("ledger")
        ledger_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        ledger_scroll.set_size_request(300, -1)
        self.root.append(ledger_scroll)
        DayPage(context, self.root, (), _nothing)
        HeldToTalk(self._mic, day_of(context.desk), context.spawn)
        self._watched: Gtk.Stack | None = None
        on_map(self.root, self._mapped)
        _ = talk.listen(self._changed)
        self._actions: Actions = Actions(
            undo=self._undo,
            source=self._source,
            pick=self._pick,
            confirm=self._confirm,
            choose=self._choose,
            cancel=self._cancel,
        )
        self.draw()
        if (draft := talk.take_draft()) is not None:
            self.entry.set_text(draft)

    def _mapped(self, _visible: bool) -> None:  # noqa: FBT001 - on_map's flag
        """On screen only while mapped and the section shown: a stack keeps the page it
        leaves mapped through its transition."""
        stack = self.root.get_parent()
        if isinstance(stack, Gtk.Stack) and self._watched is None:
            self._watched = stack
            stack.connect("notify::visible-child", self._switched)
        self._present()

    def _switched(self, _stack: Gtk.Stack, _spec: object) -> None:
        self._present()

    def _present(self) -> None:
        shown = self._watched is None or self._watched.get_visible_child() is self.root
        self._talk.shown(PRESENCE, visible=self.root.get_mapped() and shown)

    # --- the composer ------------------------------------------------------------

    def _composer(self) -> Gtk.Widget:
        """What a question may take along, how far it would go, and the pill: the line,
        and a round button that holds to talk, or sends once there is something to."""
        strings = self._strings
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[2])
        for side in ("bottom", "start", "end"):
            box.set_property(f"margin-{side}", style.SPACE[4])
        box.set_margin_top(style.SPACE[2])
        self._bound.set_wrap(True)
        self._bound.set_margin_start(style.SPACE[3])
        box.append(self._bound)
        pill = Gtk.Box(spacing=style.SPACE[1])
        pill.add_css_class("composer")
        icons = {
            Attach.SCREEN: "camera-photo-symbolic",
            Attach.SELECTION: "edit-select-all-symbolic",
        }
        for kind in Attach:
            toggle = Gtk.ToggleButton(valign=Gtk.Align.CENTER)
            content = Adw.ButtonContent(
                icon_name=icons[kind], label=strings.get(f"chat.attach.{kind.value}")
            )
            toggle.set_child(content)
            toggle.set_tooltip_text(strings.get(f"chat.attach.{kind.value}.tip"))
            toggle.add_css_class("btn-ghost")
            toggle.add_css_class("small")
            toggle.connect("toggled", self._toggled, kind)
            self._toggles[kind] = toggle
            pill.append(toggle)
        self.entry.set_margin_start(style.SPACE[1])
        self.entry.connect("activate", self._sent)
        self.entry.connect("changed", self._typed)
        pill.append(self.entry)
        for button, kind in ((self._send, "btn-primary"), (self._mic, "btn-tonal")):
            button.add_css_class("btn-round")
            button.add_css_class(kind)
            button.set_valign(Gtk.Align.CENTER)
            button.update_property(
                [Gtk.AccessibleProperty.LABEL], [button.get_tooltip_text() or ""]
            )
            pill.append(button)
        self._send.connect("clicked", self._sent)
        self._typed(self.entry)
        box.append(pill)
        return box

    def _typed(self, _entry: Gtk.Entry) -> None:
        ready = bool(self.entry.get_text().strip()) or self._attach is not None
        self._send.set_visible(ready)
        self._mic.set_visible(not ready)

    def _toggled(self, toggle: Gtk.ToggleButton, kind: Attach) -> None:
        if toggle.get_active():
            self._attach = kind
            for other, button in self._toggles.items():
                if other is not kind and button.get_active():
                    button.set_active(False)
        elif self._attach is kind:
            self._attach = None
        self._draw_bound()
        self._typed(self.entry)

    def _draw_bound(self) -> None:
        if self._attach is None:
            self._bound.set_label("")
            return
        self._bound.set_label(bound_text(self._talk.bound(self._attach), self._strings))

    def _sent(self, _widget: Gtk.Widget) -> None:
        said = self.entry.get_text()
        attach = self._attach
        if not said.strip() and attach is None:
            return
        self.entry.set_text("")

        async def sent() -> None:
            error = await self._talk.send(said, attach)
            if error is not None:
                self.entry.set_text(said)
                self._context.toast(error)
            elif attach is not None:
                self._toggles[attach].set_active(False)

        self._context.spawn(sent())

    # --- the cards' buttons ------------------------------------------------------

    def _run(self, error_of: Coroutine[None, None, str | None]) -> None:
        async def run() -> None:
            error = await error_of
            if error is not None:
                self._context.toast(error)

        self._context.spawn(run())

    def _undo(self, done: Done) -> None:
        self._run(self._talk.undo(done.lang))

    def _source(self, url: str, lang: str | None) -> None:
        self._run(self._talk.open_source(url, lang))

    def _pick(self, listing: Listing, listed: Listed) -> None:
        self._run(self._talk.say(listed.pick, listing.id))

    def _confirm(self, question: Question) -> None:
        self._context.spawn(_quiet(self._talk.confirm(question)))

    def _choose(self, choice: Choice, option: int) -> None:
        self._context.spawn(_quiet(self._talk.choose(choice, option)))

    def _cancel(self, question: Question | Choice) -> None:
        self._context.spawn(_quiet(self._talk.cancel(question)))

    # --- drawing -----------------------------------------------------------------

    def _changed(self, changed: Talked) -> None:
        if changed is Talked.DRAFT:
            self.entry.set_text(self._talk.take_draft() or self.entry.get_text())
            self.entry.grab_focus()
            self.entry.set_position(-1)
        elif changed in {Talked.THREAD, Talked.READY} and not self._due:
            self._due = True
            _ = GLib.idle_add(self._redraw)

    def _redraw(self) -> bool:
        self._due = False
        self.draw()
        return GLib.SOURCE_REMOVE

    def draw(self) -> None:
        talk = self._talk
        strings = self._strings
        self._banner.set_revealed(talk.ready and not talk.connected)
        while (child := self._thread.get_first_child()) is not None:
            self._thread.remove(child)
        self._ticking = []
        today = style.section_label(strings.get("chat.today"))
        today.set_halign(Gtk.Align.CENTER)
        self._thread.append(today)
        if not talk.thread.turns:
            empty = caption(strings.get("chat.empty"))
            empty.set_halign(Gtk.Align.CENTER)
            empty.add_css_class("empty-state")
            self._thread.append(empty)
        for turn in talk.thread.turns:
            self._thread.append(turn_widget(turn, talk, self._actions, self._ticking))
        self._draw_ledger()
        self._draw_bound()
        if self._ticking and self._tick is None:
            self._tick = GLib.timeout_add_seconds(1, self._ticked)

    def _ticked(self) -> bool:
        now = self._talk.now()
        live = [t for t in self._ticking if t.question.state is Asked.OPEN]
        for ticking in live:
            ticking.label.set_label(countdown(ticking.question, now, self._strings))
        if live:
            return GLib.SOURCE_CONTINUE
        self._tick = None
        return GLib.SOURCE_REMOVE

    def _to_bottom(self, _adjustment: Gtk.Adjustment) -> None:
        # Not here: "changed" comes from inside the viewport's allocation, where a new
        # value is kept but the content is not moved to it, so the newest card would
        # sit below the fold while the adjustment reads as at the bottom.
        if not self._sinking:
            self._sinking = True
            _ = GLib.idle_add(self._at_bottom)

    def _at_bottom(self) -> bool:
        self._sinking = False
        adjustment = self._scroll.get_vadjustment()
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        return GLib.SOURCE_REMOVE

    def _draw_ledger(self) -> None:
        strings = self._strings
        box = self._ledger
        while (child := box.get_first_child()) is not None:
            box.remove(child)
        title = label(strings.get("chat.ledger.title"), "heading")
        box.append(title)
        about = caption(strings.get("chat.ledger.about"))
        about.set_margin_top(style.SPACE[1])
        about.set_margin_bottom(style.SPACE[3])
        box.append(about)
        reached, stayed = self._talk.ledger()
        if not reached:
            box.append(caption(strings.get("chat.ledger.empty")))
        for ledgered in reached:
            entry = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[1])
            entry.add_css_class("ledger-row")
            entry.append(caption(via_line(ledgered.turn, strings)))
            for reach in ledgered.reaches:
                row = Gtk.Box(spacing=style.SPACE[2])
                row.append(_grow(label(reach_name(reach, strings), "small")))
                row.append(trust_badge(reach.trust, strings))
                entry.append(row)
            box.append(entry)
        if stayed:
            left = caption(strings.counted("chat.ledger.stayed", stayed))
            left.set_margin_top(style.SPACE[3])
            box.append(left)


def _grow(widget: Gtk.Label) -> Gtk.Label:
    widget.set_hexpand(True)
    return widget


def _nothing() -> None:
    """The chat draws itself from the conversation; the day desk only says its notices."""


async def _quiet(said: Coroutine[None, None, str | None]) -> None:
    """A question's buttons: the card shows the daemon's refusal itself."""
    _ = await said


def build(context: PageContext) -> Gtk.Widget:
    if context.talk is None:
        msg = "the chat page needs the conversation"
        raise TypeError(msg)
    page = ChatPage(context, context.talk)
    return page.root
