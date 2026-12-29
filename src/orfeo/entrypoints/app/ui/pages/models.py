"""*Modelos*: per profile, one card per model layer (D-210, D-213, D-219): its icon,
name, trust and switch in the header, and a row each for its provider, model, fallbacks
and time limit, where each value comes from said as a chip beside it."""

from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.answers import text
from orfeo.entrypoints.app.desk import Changed
from orfeo.entrypoints.app.settings_model import (
    DEFAULT_PROFILE,
    LAYERS,
    Origin,
    Shown,
    Snapshot,
    fallback_entries,
    fallback_entry,
    layer_default,
    layer_fields,
    layer_path,
    place,
    shown,
    source_label,
)
from orfeo.entrypoints.app.ui.common import (
    PageContext,
    Rendered,
    escaped,
    notice_card,
    problem_rows,
    trust_badge,
)
from orfeo.entrypoints.app.ui.gtk import Adw, Gtk
from orfeo.entrypoints.app.ui.style import (
    SPACE,
    Segmented,
    card,
    card_head,
    classed,
    grid,
    grid_add,
    icon_button,
    page,
    page_head,
    rows,
    source_chip,
)

TIMEOUT_MOST = 600.0
LAYER_ICONS = {
    "slot": "system-search-symbolic",
    "agent": "chat-message-new-symbolic",
    "text": "document-edit-symbolic",
    "vision": "camera-photo-symbolic",
    "reader": "mail-unread-symbolic",
}


class ModelsPage:
    def __init__(self, context: PageContext) -> None:
        self._context: PageContext = context
        self._profile: str = DEFAULT_PROFILE
        strings = context.strings
        self.root: Gtk.ScrolledWindow
        self.root, body = page()
        head, end = page_head(strings.get("section.models"), strings.get("models.subtitle"))
        self._tabs: Segmented = Segmented(self._tab_chosen)
        end.append(self._tabs.root)
        body.append(head)
        self._notices: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[3])
        body.append(self._notices)
        self._cards: Gtk.FlowBox = grid(2, 1, SPACE[4])
        body.append(self._cards)
        self._rendered: Rendered = Rendered(
            context,
            self.draw,
            Changed.SETTINGS,
            Changed.DRAFT,
            Changed.VERDICT,
            Changed.MODELS,
        )
        self.draw()

    def draw(self) -> None:
        snapshot = self._context.desk.snapshot
        self._draw_tabs(snapshot)
        for box in (self._notices, self._cards):
            while (child := box.get_first_child()) is not None:
                box.remove(child)
        strings = self._context.strings
        if snapshot is None:
            error = self._context.desk.settings_error
            if error is not None:
                self._notices.append(
                    notice_card(strings.get("error.settings", error=error), [], error=True)
                )
            return
        verdict = self._context.desk.verdict
        placed = place(verdict.problems, list(layer_fields(self._profile)))
        if placed.banner:
            self._notices.append(
                notice_card(strings.get("apply.refused"), placed.banner, error=True)
            )
        if verdict.error is not None:
            self._notices.append(
                notice_card(strings.get("error.daemon", error=verdict.error), [], error=True)
            )
        if verdict.warnings:
            self._notices.append(
                notice_card(strings.get("apply.warnings"), verdict.warnings, error=False)
            )
        self._notices.set_visible(self._notices.get_first_child() is not None)
        for layer in LAYERS:
            grid_add(
                self._cards,
                _LayerCard(self._context, snapshot, self._profile, layer, placed.by_field).card,
            )

    def _draw_tabs(self, snapshot: Snapshot | None) -> None:
        profiles = (DEFAULT_PROFILE,) if snapshot is None else snapshot.profiles
        if self._profile not in profiles:
            self._profile = DEFAULT_PROFILE
        self._tabs.show([(name, name) for name in profiles], self._profile)

    def _tab_chosen(self, name: str) -> None:
        if name != self._profile:
            self._profile = name
            self._rendered.soon()


class _LayerCard:
    """One layer's card for one profile: where each value comes from, and the daemon's
    problems under the field they concern."""

    def __init__(
        self,
        context: PageContext,
        snapshot: Snapshot,
        profile: str,
        layer: str,
        problems: dict[str, list[str]],
    ) -> None:
        self._context: PageContext = context
        self._snapshot: Snapshot = snapshot
        self._profile: str = profile
        self._layer: str = layer
        self._problems: dict[str, list[str]] = problems
        strings = context.strings
        self.card: Gtk.Box = card(SPACE[2])
        self.card.set_valign(Gtk.Align.FILL)
        head, end = card_head(strings.get(f"layer.{layer}"), LAYER_ICONS.get(layer))
        self.card.append(head)
        about = classed(
            Gtk.Label(label=strings.get(f"layer.{layer}.about"), xalign=0, wrap=True),
            "small",
            "muted",
        )
        self.card.append(about)
        provider = self._shown("provider")
        name = text(provider.value)
        known = snapshot.providers().get(name or "")
        if known is not None:
            end.append(trust_badge(known.trust, strings))
        end.append(self._enabled_switch())
        self._rows: Gtk.ListBox = rows()
        self._rows.set_margin_top(SPACE[1])
        self.card.append(self._rows)
        for row in problem_rows(problems.get(layer_path(profile, layer), [])):
            self._rows.append(row)
        self._provider_row(provider)
        self._model_row(name)
        self._fallback_row()
        self._timeout_row()

    def _shown(self, key: str) -> Shown:
        return shown(self._snapshot, self._context.desk.draft, self._profile, self._layer, key)

    def _label(self, item: Shown) -> str:
        return source_label(item, self._profile, self._context.strings, self._snapshot.fragment)

    def _problems_of(self, key: str) -> None:
        for row in problem_rows(
            self._problems.get(layer_path(self._profile, self._layer, key), [])
        ):
            self._rows.append(row)

    def _reset_button(self, item: Shown) -> Gtk.Button | None:
        """Back to the value below: a pending change dropped, or the app's own value
        taken out of its fragment."""
        desk = self._context.desk
        pending = item.path in desk.draft.changes
        if not pending and not self._snapshot.app_holds(item.path):
            return None
        button = icon_button("edit-undo-symbolic", self._context.strings.get("action.reset"))

        def reset(_button: Gtk.Button) -> None:
            if pending:
                desk.drop(item.path)
            else:
                desk.clear(item.path)

        button.connect("clicked", reset)
        return button

    def _enabled_switch(self) -> Gtk.Switch:
        item = self._shown("enabled")
        value = (
            item.value if isinstance(item.value, bool) else layer_default(self._layer, "enabled")
        )
        switch = Gtk.Switch(active=value is True, valign=Gtk.Align.CENTER)
        switch.set_tooltip_text(
            f"{self._context.strings.get('field.enabled')} · {self._label(item)}"
        )

        def toggled(switch: Gtk.Switch, _spec: object) -> None:
            self._context.desk.set(item.path, switch.get_active())

        switch.connect("notify::active", toggled)
        return switch

    def _provider_row(self, item: Shown) -> None:
        strings = self._context.strings
        names = sorted(self._snapshot.providers())
        current = text(item.value)
        choices = names if current in names else [strings.get("field.unset"), *names]
        row = Adw.ComboRow(title=escaped(strings.get("field.provider")))
        row.add_suffix(source_chip(self._label(item)))
        row.set_model(Gtk.StringList.new(choices))
        row.set_selected(choices.index(current) if current in choices else 0)
        if (button := self._reset_button(item)) is not None:
            row.add_suffix(button)

        def chosen(row: Adw.ComboRow, _spec: object) -> None:
            index = row.get_selected()
            picked = choices[index] if 0 <= index < len(choices) else None
            if picked in names and picked != current:
                self._context.desk.set(item.path, picked)

        row.connect("notify::selected", chosen)
        self._rows.append(row)
        self._problems_of("provider")

    def _model_row(self, provider: str | None) -> None:
        strings = self._context.strings
        item = self._shown("model")
        row = Adw.EntryRow(title=escaped(strings.get("field.model")))
        row.set_text(text(item.value) or "")
        row.set_show_apply_button(True)
        if provider is not None and provider in self._snapshot.providers():
            row.add_suffix(self._models_button(provider, row))
        row.add_suffix(source_chip(self._label(item)))
        if (button := self._reset_button(item)) is not None:
            row.add_suffix(button)

        def applied(row: Adw.EntryRow) -> None:
            model = row.get_text().strip()
            if model:
                self._context.desk.set(item.path, model)

        row.connect("apply", applied)
        self._rows.append(row)
        self._problems_of("model")

    def _models_button(self, provider: str, row: Adw.EntryRow) -> Gtk.MenuButton:
        return _ModelsMenu(self._context, provider, row).button

    def _fallback_row(self) -> None:
        strings = self._context.strings
        item = self._shown("fallback")
        entries = fallback_entries(item.value)
        row = Adw.ActionRow(title=escaped(strings.get("field.fallback")))
        row.add_suffix(source_chip(self._label(item)))
        chips = Adw.WrapBox(child_spacing=SPACE[1], line_spacing=SPACE[1])
        chips.set_valign(Gtk.Align.CENTER)
        for entry in entries:
            chips.append(self._chip(item, entries, entry))
        chips.append(self._add_fallback(item, entries))
        row.add_suffix(chips)
        if (button := self._reset_button(item)) is not None:
            row.add_suffix(button)
        self._rows.append(row)
        self._problems_of("fallback")

    def _chip(self, item: Shown, entries: list[str], entry: str) -> Gtk.Widget:
        box = classed(Gtk.Box(spacing=2, valign=Gtk.Align.CENTER), "chip")
        box.append(classed(Gtk.Label(label=entry), "small"))
        remove = icon_button(
            "window-close-symbolic",
            self._context.strings.get("action.remove_fallback", entry=entry),
        )
        remaining: list[Json] = [other for other in entries if other != entry]

        def removed(_button: Gtk.Button) -> None:
            self._context.desk.set(item.path, remaining)

        remove.connect("clicked", removed)
        box.append(remove)
        return box

    def _add_fallback(self, item: Shown, entries: list[str]) -> Gtk.MenuButton:
        strings = self._context.strings
        button = _icon_menu("list-add-symbolic", strings.get("action.add_fallback"))
        popover = Gtk.Popover()
        box = Gtk.Box(spacing=6)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(6)
        box.set_margin_end(6)
        entry = Gtk.Entry(placeholder_text=strings.get("fallback.hint"))
        add = Gtk.Button(
            icon_name="list-add-symbolic", tooltip_text=strings.get("action.add_fallback")
        )
        add.add_css_class("btn-round")
        add.add_css_class("btn-primary")
        box.append(entry)
        box.append(add)
        popover.set_child(box)
        button.set_popover(popover)

        def added(_widget: Gtk.Widget) -> None:
            provider, _, model = entry.get_text().partition(":")
            new = fallback_entry(provider, model)
            if new is None:
                entry.add_css_class("error")
                return
            popover.popdown()
            self._context.desk.set(item.path, [*entries, new])

        add.connect("clicked", added)
        entry.connect("activate", added)
        return button

    def _timeout_row(self) -> None:
        strings = self._context.strings
        item = self._shown("timeout_seconds")
        value = item.value
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            default = layer_default(self._layer, "timeout_seconds")
            value = default if isinstance(default, float) else 1.0
        row = Adw.SpinRow.new_with_range(0.5, TIMEOUT_MOST, 0.5)
        row.set_title(escaped(strings.get("field.timeout_seconds")))
        row.add_suffix(source_chip(self._label(item)))
        row.set_digits(1)
        row.set_value(float(value))
        if (button := self._reset_button(item)) is not None:
            row.add_suffix(button)
        shown_value = float(value)

        def changed(row: Adw.SpinRow, _spec: object) -> None:
            new = row.get_value()
            if new != shown_value or item.origin is Origin.UNSET:
                self._context.desk.set(item.path, new)

        row.connect("notify::value", changed)
        self._rows.append(row)
        self._problems_of("timeout_seconds")


class _ModelsMenu:
    """The provider's models, asked for when the menu opens and kept until refreshed."""

    def __init__(self, context: PageContext, provider: str, row: Adw.EntryRow) -> None:
        self._context: PageContext = context
        self._provider: str = provider
        self._row: Adw.EntryRow = row
        self.button: Gtk.MenuButton = _icon_menu(
            "view-list-symbolic", context.strings.get("action.pick_model")
        )
        self._popover: Gtk.Popover = Gtk.Popover()
        self._box: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for side in ("top", "bottom", "start", "end"):
            self._box.set_property(f"margin-{side}", 6)
        self._popover.set_child(self._box)
        self.button.set_popover(self._popover)
        self._popover.connect("show", self._opened)

    def _opened(self, _popover: Gtk.Popover) -> None:
        if self._provider in self._context.desk.models:
            self._fill()
        else:
            self._ask(again=False)

    def _ask(self, *, again: bool) -> None:
        desk = self._context.desk

        async def asked() -> None:
            _ = await desk.provider_models(self._provider, again=again)
            self._fill()

        if again:
            _ = desk.models.pop(self._provider, None)
        self._fill()
        self._context.spawn(asked())

    def _refresh(self, _button: Gtk.Button) -> None:
        self._ask(again=True)

    def _fill(self) -> None:
        strings = self._context.strings
        while (child := self._box.get_first_child()) is not None:
            self._box.remove(child)
        found = self._context.desk.models.get(self._provider)
        if found is None:
            self._box.append(Gtk.Label(label=strings.get("models.loading")))
        elif isinstance(found, Failure):
            label = Gtk.Label(label=strings.get("models.failed", error=found.message))
            label.set_wrap(True)
            label.set_max_width_chars(40)
            label.add_css_class("problem")
            self._box.append(label)
        elif not found:
            self._box.append(Gtk.Label(label=strings.get("models.none")))
        else:
            listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            for model in found:
                listing.append(_model_choice(model, self._row, self._popover))
            scrolled = Gtk.ScrolledWindow(child=listing)
            scrolled.set_propagate_natural_height(True)
            scrolled.set_max_content_height(320)
            scrolled.set_min_content_width(260)
            self._box.append(scrolled)
        refresh = Gtk.Button(label=strings.get("action.refresh_models"))
        refresh.add_css_class("btn-ghost")
        refresh.connect("clicked", self._refresh)
        self._box.append(refresh)


def _model_choice(model: str, row: Adw.EntryRow, popover: Gtk.Popover) -> Gtk.Widget:
    button = Gtk.Button(label=model)
    button.add_css_class("flat")

    def picked(_button: Gtk.Button) -> None:
        row.set_text(model)
        popover.popdown()
        row.emit("apply")

    button.connect("clicked", picked)
    return button


def _icon_menu(icon: str, tip: str) -> Gtk.MenuButton:
    """An icon-only menu button, ghost like `icon_button`, named by its tooltip."""
    button = Gtk.MenuButton(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER)
    button.add_css_class("icon-menu")
    button.update_property([Gtk.AccessibleProperty.LABEL], [tip])
    return button


def build(context: PageContext) -> Gtk.Widget:
    return ModelsPage(context).root
