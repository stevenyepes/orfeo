"""The app's window (D-213): the sidebar of sections with the daemon's state and the
profile at its foot, the section's page, and the changes not yet applied."""

import importlib

from orfeo.application.ports import Failure
from orfeo.entrypoints.app.desk import Changed, Desk
from orfeo.entrypoints.app.sections import FIRST, SECTIONS, Group, Section, section
from orfeo.entrypoints.app.strings import Strings
from orfeo.entrypoints.app.talk import Talk
from orfeo.entrypoints.app.ui import style
from orfeo.entrypoints.app.ui.common import PageContext, Spawn, escaped
from orfeo.entrypoints.app.ui.gtk import Adw, Gio, Gtk
from orfeo.entrypoints.app.ui.pages.soon import build_soon

PAGES = "orfeo.entrypoints.app.ui.pages"


class Shell:
    """`app` None makes a window no application holds: the tests' own."""

    def __init__(
        self, app: Adw.Application | None, desk: Desk, spawn: Spawn, talk: Talk | None = None
    ) -> None:
        self._desk: Desk = desk
        self._strings: Strings = desk.strings
        self._spawn: Spawn = spawn
        strings = self._strings
        style.install()
        self.window: Adw.ApplicationWindow = Adw.ApplicationWindow(
            application=app, title=strings.get("app.title")
        )
        self.window.add_css_class("orfeo-shell")
        self.window.set_default_size(1180, 780)
        self._toasts: Adw.ToastOverlay = Adw.ToastOverlay()
        self._context: PageContext = PageContext(
            desk, strings, spawn, self.toast, show=self.show, talk=talk
        )
        self._split: Adw.NavigationSplitView = Adw.NavigationSplitView()
        self._split.set_min_sidebar_width(232)
        self._split.set_max_sidebar_width(260)
        self._stack: Gtk.Stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._built: set[str] = set()
        self._rows: dict[Gtk.ListBoxRow, str] = {}
        self._badge: Gtk.Label = Gtk.Label(visible=False, valign=Gtk.Align.CENTER)
        """The open items held, by *Bandeja*'s row (D-216)."""
        self._listing: Gtk.ListBox = Gtk.ListBox()
        self._content_page: Adw.NavigationPage = Adw.NavigationPage(title=strings.get("app.title"))
        self._status_dot: Gtk.Widget = style.dot(None)
        self._status_line: Gtk.Label = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self._profile_button: Gtk.MenuButton = Gtk.MenuButton()
        self._profiles: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._changes: Gtk.Label = Gtk.Label(xalign=0)
        self._footer: Gtk.ActionBar = Gtk.ActionBar()
        self._apply: Gtk.Button = Gtk.Button(label=strings.get("footer.apply"))
        self._split.set_sidebar(self._sidebar())
        self._split.set_content(self._content())
        self._toasts.set_child(self._split)
        self.window.set_content(self._toasts)
        _ = desk.listen(self._changed)
        self._draw_status()
        self._draw_footer()
        self._draw_badge()
        self.show(FIRST)

    # --- the sidebar -------------------------------------------------------------

    def _sidebar(self) -> Adw.NavigationPage:
        strings = self._strings
        listing = self._listing
        listing.add_css_class("navigation-sidebar")
        listing.add_css_class("nav")
        group: Group | None = None
        for found in SECTIONS:
            if found.group is not group and found.group is Group.SETTINGS:
                listing.append(_heading(strings.get("group.settings")))
            group = found.group
            row = _section_row(found, strings, self._badge if found.id == "inbox" else None)
            self._rows[row] = found.id
            listing.append(row)
        listing.connect("row-selected", self._row_selected)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_title=False)
        header.add_css_class("flat")
        header.pack_start(_brand(strings.get("app.title")))
        view.add_top_bar(header)
        scroll = Gtk.ScrolledWindow(child=listing, vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        view.set_content(scroll)
        view.add_bottom_bar(self._foot())
        return Adw.NavigationPage(child=view, title=strings.get("app.title"))

    def _foot(self) -> Gtk.Widget:
        foot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=style.SPACE[2])
        foot.add_css_class("foot")
        line = Gtk.Box(spacing=style.SPACE[2])
        line.set_margin_start(style.SPACE[1])
        line.append(self._status_dot)
        self._status_line.add_css_class("foot-status")
        line.append(self._status_line)
        foot.append(line)
        popover = Gtk.Popover(child=self._profiles)
        self._profile_button.set_popover(popover)
        self._profile_button.set_icon_name("avatar-default-symbolic")
        self._profile_button.add_css_class("profile-pill")
        self._profile_button.set_always_show_arrow(True)
        foot.append(self._profile_button)
        return foot

    def _row_selected(self, _listing: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is not None and (found := self._rows.get(row)) is not None:
            self.show(found)
            self._split.set_show_content(True)

    def show(self, section_id: str) -> None:
        found = section(section_id)
        if found.id not in self._built:
            self._stack.add_named(self._page(found), found.id)
            self._built.add(found.id)
        self._stack.set_visible_child_name(found.id)
        self._content_page.set_title(self._strings.get(f"section.{found.id}"))
        row = next((row for row, shown in self._rows.items() if shown == found.id), None)
        if row is not None and self._listing.get_selected_row() is not row:
            self._listing.select_row(row)

    def _page(self, found: Section) -> Gtk.Widget:
        if found.module is None:
            return build_soon(self._context, found.icon)
        module = importlib.import_module(f"{PAGES}.{found.module}")
        build: object = getattr(module, "build", None)
        page = build(self._context) if callable(build) else None
        if not isinstance(page, Gtk.Widget):
            msg = f"{PAGES}.{found.module}.build makes no widget"
            raise TypeError(msg)
        return page

    # --- the content -------------------------------------------------------------

    def _content(self) -> Adw.NavigationPage:
        view = Adw.ToolbarView()
        view.add_css_class("shell-panel")
        view.set_overflow(Gtk.Overflow.HIDDEN)
        header = Adw.HeaderBar()
        header.add_css_class("flat")
        view.add_top_bar(header)
        view.set_content(self._stack)
        discard = Gtk.Button(label=self._strings.get("footer.discard"))
        discard.connect("clicked", self._discarded)
        discard.add_css_class("btn-ghost")
        self._apply.add_css_class("btn-primary")
        self._apply.connect("clicked", self._applied)
        self._footer.pack_start(self._changes)
        self._footer.pack_end(self._apply)
        self._footer.pack_end(discard)
        view.add_bottom_bar(self._footer)
        self._content_page.set_child(view)
        return self._content_page

    def _discarded(self, _button: Gtk.Button) -> None:
        self._desk.discard()

    def _applied(self, _button: Gtk.Button) -> None:
        strings = self._strings
        self._apply.set_sensitive(False)
        self._apply.set_label(strings.get("footer.applying"))

        async def applied() -> None:
            try:
                verdict = await self._desk.apply()
            finally:
                self._apply.set_sensitive(True)
                self._apply.set_label(strings.get("footer.apply"))
            if verdict.applied:
                self.toast(strings.get("apply.done"))
            elif verdict.error is not None:
                self.toast(strings.get("error.daemon", error=verdict.error))
            else:
                self.toast(strings.get("apply.refused"))

        self._spawn(applied())

    def toast(self, message: str) -> None:
        self._toasts.add_toast(Adw.Toast(title=escaped(message)))

    # --- what the desk tells -----------------------------------------------------

    def _changed(self, changed: Changed) -> None:
        if changed is Changed.STATUS:
            self._draw_status()
        elif changed in {Changed.DRAFT, Changed.VERDICT}:
            self._draw_footer()
        elif changed is Changed.INBOX:
            self._draw_badge()

    def _draw_badge(self) -> None:
        count = self._desk.inbox.count
        self._badge.set_label(str(count))
        self._badge.set_visible(count > 0)

    def _draw_status(self) -> None:
        state = self._desk.state
        self._status_line.set_label(state.line)
        self._status_line.set_tooltip_text(state.detail or None)
        for css in ("good", "bad"):
            self._status_dot.remove_css_class(css)
        self._status_dot.add_css_class("good" if state.up else "bad")
        profiles = self._desk.profiles
        self._profile_button.set_label(profiles.label(self._strings))
        self._profile_button.set_sensitive(state.up and bool(profiles.names))
        while (child := self._profiles.get_first_child()) is not None:
            self._profiles.remove(child)
        for name in profiles.names:
            button = Gtk.Button(label=name)
            button.add_css_class("flat")
            if name == profiles.active:
                button.add_css_class("accent")
            button.connect("clicked", self._profile_chosen, name)
            self._profiles.append(button)

    def _profile_chosen(self, _button: Gtk.Button, name: str) -> None:
        popover = self._profile_button.get_popover()
        if popover is not None:
            popover.popdown()

        async def switched() -> None:
            failure = await self._desk.switch_profile(name)
            if isinstance(failure, Failure):
                self.toast(self._strings.get("profile.failed", error=failure.message))

        self._spawn(switched())

    def _draw_footer(self) -> None:
        count = len(self._desk.draft)
        self._changes.set_label(self._strings.changes(count))
        self._footer.set_revealed(count > 0)


def _brand(name: str) -> Gtk.Widget:
    box = Gtk.Box(spacing=style.SPACE[2], valign=Gtk.Align.CENTER)
    box.set_margin_start(style.SPACE[1])
    box.append(style.icon_well("audio-input-microphone-symbolic", "brand"))
    box.append(style.classed(Gtk.Label(label=name), "brand-name"))
    return box


def _heading(title: str) -> Gtk.ListBoxRow:
    label = style.section_label(title)
    label.set_margin_start(style.SPACE[1])
    row = Gtk.ListBoxRow(child=label, selectable=False, activatable=False)
    row.add_css_class("nav-heading")
    return row


def _section_row(found: Section, strings: Strings, badge: Gtk.Label | None) -> Gtk.ListBoxRow:
    title = strings.get(f"section.{found.id}")
    box = Gtk.Box(spacing=style.SPACE[3])
    box.append(Gtk.Image.new_from_icon_name(found.icon))
    label = Gtk.Label(label=title, xalign=0, hexpand=True)
    box.append(label)
    if badge is not None:
        badge.add_css_class("inbox-badge")
        box.append(badge)
    if found.module is None:
        box.add_css_class("soon")
    row = Gtk.ListBoxRow(child=box)
    _pressable(row, title)
    return row


def _pressable(row: Gtk.ListBoxRow, name: str) -> None:
    """GTK gives a list box row no accessible name and no AT-SPI action; an action of a
    group of its own is shown as one, which `press_control` runs (D-256)."""
    row.update_property([Gtk.AccessibleProperty.LABEL], [name])

    def pressed(_action: Gio.SimpleAction, _value: object) -> None:
        _ = row.activate()

    press = Gio.SimpleAction.new("press", None)
    press.connect("activate", pressed)
    group = Gio.SimpleActionGroup()
    group.add_action(press)
    row.insert_action_group("row", group)
