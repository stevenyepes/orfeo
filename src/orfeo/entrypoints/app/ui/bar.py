"""The quick bar (D-210, D-215): a small undecorated window that Hyprland floats,
centres and pins by its title (`contrib/hyprland/`). What is typed is previewed from
the templates; Enter routes it fully and shows what came of it in place; Tab
completes from the cheat sheet; Ctrl+Enter takes it to the chat; Esc closes."""

from collections.abc import Callable, Coroutine

from orfeo.entrypoints.app.bar_model import Bar
from orfeo.entrypoints.app.chat_model import Asked, Done, Listed, Listing
from orfeo.entrypoints.app.strings import Strings
from orfeo.entrypoints.app.talk import Talk, Talked
from orfeo.entrypoints.app.ui import style
from orfeo.entrypoints.app.ui.cards import (
    Actions,
    Ticking,
    caption,
    countdown,
    install_css,
    label,
    on_click,
    on_map,
    turn_widget,
)
from orfeo.entrypoints.app.ui.common import Spawn
from orfeo.entrypoints.app.ui.gtk import Adw, Gdk, GLib, Gtk
from orfeo.entrypoints.app.ui.style import keycap, section_label

TITLE = "Orfeo Bar"
"""The window's title in every language: Hyprland's rules match it."""
WIDTH = 700
PRESENCE = "bar"


class QuickBar:
    """`app` None makes a window no application holds: the tests' own."""

    def __init__(
        self,
        app: Adw.Application | None,
        talk: Talk,
        spawn: Spawn,
        to_chat: Callable[[str], None],
        bar: Bar | None = None,
    ) -> None:
        install_css()
        self._talk: Talk = talk
        self._spawn: Spawn = spawn
        self._to_chat: Callable[[str], None] = to_chat
        self.bar: Bar = bar or Bar(talk)
        strings = talk.strings
        self._ticking: list[Ticking] = []
        self._tick: int | None = None
        self._due: bool = False
        self.window: Gtk.Window = Gtk.Window(title=TITLE, decorated=False, resizable=False)
        self.window.add_css_class("quick-bar-window")
        if app is not None:
            self.window.set_application(app)
        self.window.set_default_size(WIDTH, -1)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class("quick-bar")
        box.set_overflow(Gtk.Overflow.HIDDEN)
        self.entry: Gtk.Entry = Gtk.Entry(placeholder_text=strings.get("bar.placeholder"))
        self.entry.add_css_class("quick-bar-entry")
        self.entry.set_icon_from_icon_name(Gtk.EntryIconPosition.PRIMARY, "system-search-symbolic")
        self.entry.connect("changed", self._typed)
        self.entry.connect("activate", self._entered)
        box.append(self.entry)
        self._body: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[2])
        self._body.add_css_class("palette-body")
        self._preview: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._body.append(self._preview)
        self._outcome: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._outcome.set_margin_start(style.SPACE[1])
        self._outcome.set_margin_end(style.SPACE[1])
        self._body.append(self._outcome)
        box.append(self._body)
        box.append(_footer(strings))
        self.window.set_child(box)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key)
        self.window.add_controller(keys)
        on_map(self.window, lambda visible: talk.shown(PRESENCE, visible=visible))
        self._actions: Actions = Actions(
            undo=lambda done: self._run(self._undo(done)),
            source=lambda url, lang: self._run(talk.open_source(url, lang)),
            pick=lambda listing, listed: self._run(self._pick(listing, listed)),
            confirm=lambda question: spawn(_quiet(talk.confirm(question))),
            choose=lambda choice, option: spawn(_quiet(talk.choose(choice, option))),
            cancel=lambda question: spawn(_quiet(talk.cancel(question))),
        )
        self.bar.listen(self._soon)
        _ = talk.listen(self._heard)
        self.draw()

    def present(self) -> None:
        self.entry.grab_focus()
        self.window.present()
        self._spawn(self._recent())

    async def _recent(self) -> None:
        await self._talk.refresh_history()
        self._soon()

    # --- keys and typing ---------------------------------------------------------

    def _key(
        self, _controller: Gtk.EventControllerKey, key: int, _code: int, state: Gdk.ModifierType
    ) -> bool:
        if key == Gdk.KEY_Escape:
            self.window.close()
            return True
        if key == Gdk.KEY_Tab:
            completed = self.bar.complete()
            if completed is not None:
                self.entry.set_text(completed)
                self.entry.set_position(-1)
            return True
        control = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if control and key in {Gdk.KEY_Return, Gdk.KEY_KP_Enter}:
            self.to_chat()
            return True
        return False

    def _typed(self, entry: Gtk.Entry) -> None:
        self._spawn(self.bar.type(entry.get_text()))

    def _entered(self, _entry: Gtk.Entry) -> None:
        self.ask()

    def ask(self) -> None:
        """Enter, or «Preguntar a Orfeo»: the line routed fully as a typed transcript."""
        said = self.entry.get_text()
        if said.strip():
            self._spawn(self.bar.enter(said))
            self.entry.set_text("")

    def to_chat(self) -> None:
        said = self.entry.get_text()
        self.window.close()
        self._to_chat(said)

    def _run(self, coroutine: Coroutine[None, None, str | None]) -> None:
        async def run() -> None:
            error = await coroutine
            if error is not None:
                self.bar.error = error
                self._soon()

        self._spawn(run())

    async def _undo(self, done: Done) -> str | None:
        return await self._talk.undo(done.lang)

    async def _pick(self, listing: Listing, listed: Listed) -> str | None:
        return await self._talk.say(listed.pick, listing.id)

    # --- drawing -----------------------------------------------------------------

    def _heard(self, changed: Talked) -> None:
        if changed in {Talked.THREAD, Talked.READY}:
            self._soon()

    def _soon(self) -> None:
        if not self._due:
            self._due = True
            _ = GLib.idle_add(self._redraw)

    def _redraw(self) -> bool:
        self._due = False
        self.draw()
        return GLib.SOURCE_REMOVE

    def draw(self) -> None:
        self._draw_preview()
        self._draw_outcome()

    def _draw_preview(self) -> None:
        strings = self._talk.strings
        box = self._preview
        while (child := box.get_first_child()) is not None:
            box.remove(child)
        typed = self.bar.typed.strip()
        if not typed:
            recents = self.bar.recents()
            if recents:
                heading = section_label(strings.get("bar.recent"))
                heading.set_margin_start(style.SPACE[2])
                heading.set_margin_top(style.SPACE[1])
                heading.set_margin_bottom(style.SPACE[1])
                box.append(heading)
            for said in recents:
                box.append(
                    self._choice(
                        said, lambda s=said: self._fill(s), "document-open-recent-symbolic"
                    )
                )
            return
        preview = self.bar.preview if self.bar.previewed == self.bar.typed else None
        if preview is not None:
            match = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[2])
            match.add_css_class("palette-match")
            row = Gtk.Box(spacing=style.SPACE[3])
            chip = label(preview.chip(strings), "risk-chip", wrap=False)
            chip.set_valign(Gtk.Align.CENTER)
            if preview.risk in {"green", "yellow", "red"}:
                chip.add_css_class(f"risk-{preview.risk}")
            shown = label(preview.label or preview.intent, "heading")
            shown.set_hexpand(True)
            row.append(shown)
            row.append(chip)
            match.append(row)
            if preview.argv:
                match.append(label(" ".join(preview.argv), "argv", "muted", selectable=True))
            box.append(match)
        elif self.bar.previewed == self.bar.typed:
            note = caption(strings.get("bar.no_match"))
            note.set_margin_start(style.SPACE[3])
            note.set_margin_top(style.SPACE[1])
            note.set_margin_bottom(style.SPACE[1])
            box.append(note)
        ask = self._choice(strings.get("bar.ask"), self.ask, "system-search-symbolic", "↵")
        ask.add_css_class("selected")
        box.append(ask)
        box.append(
            self._choice(strings.get("bar.chat"), self.to_chat, "go-next-symbolic", "Ctrl", "↵")
        )

    def _fill(self, said: str) -> None:
        self.entry.set_text(said)
        self.entry.set_position(-1)
        self.entry.grab_focus()

    def _choice(self, said: str, chosen: Callable[[], None], icon: str, *keys: str) -> Gtk.Button:
        row = Gtk.Box(spacing=style.SPACE[3])
        image = Gtk.Image.new_from_icon_name(icon)
        image.add_css_class("muted")
        row.append(image)
        text = label(said)
        text.set_hexpand(True)
        row.append(text)
        for key in keys:
            row.append(keycap(key))
        button = Gtk.Button(child=row)
        button.add_css_class("palette-row")
        button.set_focus_on_click(False)
        on_click(button, chosen)
        return button

    def _draw_outcome(self) -> None:
        box = self._outcome
        while (child := box.get_first_child()) is not None:
            box.remove(child)
        self._ticking = []
        sent = self.bar.sent
        if sent is not None and sent in self._talk.thread.turns:
            box.append(turn_widget(sent, self._talk, self._actions, self._ticking, header=False))
        if self.bar.error is not None:
            box.append(label(self.bar.error, "problem"))
        self._body.set_visible(
            self._preview.get_first_child() is not None or box.get_first_child() is not None
        )
        if self._ticking and self._tick is None:
            self._tick = GLib.timeout_add_seconds(1, self._ticked)

    def _ticked(self) -> bool:
        now = self._talk.now()
        live = [t for t in self._ticking if t.question.state is Asked.OPEN]
        for ticking in live:
            ticking.label.set_label(countdown(ticking.question, now, self._talk.strings))
        if live:
            return GLib.SOURCE_CONTINUE
        self._tick = None
        return GLib.SOURCE_REMOVE


def _footer(strings: Strings) -> Gtk.Widget:
    """The keys, as keycaps: ↵ sends, Tab completes, Ctrl+↵ to the chat, Esc closes."""
    footer = Gtk.Box(spacing=style.SPACE[2])
    footer.add_css_class("palette-footer")
    footer.set_tooltip_text(strings.get("bar.hint"))
    for keys, said in (
        (("↵",), "bar.key.send"),
        (("Tab",), "bar.key.complete"),
        (("Ctrl", "↵"), "bar.key.chat"),
        (("Esc",), "bar.key.close"),
    ):
        for key in keys:
            footer.append(keycap(key))
        words = label(strings.get(said), "meta", wrap=False)
        words.set_margin_end(style.SPACE[3])
        footer.append(words)
    return footer


async def _quiet(said: Coroutine[None, None, str | None]) -> None:
    """A question's buttons: the card shows the daemon's refusal itself."""
    _ = await said
