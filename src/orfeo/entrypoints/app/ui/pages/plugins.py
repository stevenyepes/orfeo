"""*Plugins*: each plugin a row with how far it reaches and a switch, and the picked one's
card: its settings, where it sends data and whether the privacy policy lets it, what it
can be told, and a sign-in it needs (D-210, D-213, D-219).
A secret it declares is shown as its reference only: the app writes no plugin key."""

from orfeo.entrypoints.app.desk import Changed
from orfeo.entrypoints.app.plugins_model import (
    ENABLED,
    Kind,
    PluginInfo,
    Setting,
    config_path,
    is_on,
    new_key_problem,
    parsed,
    settings_of,
    shown_value,
    status_key,
    toggled,
)
from orfeo.entrypoints.app.settings_model import Snapshot, place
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
    badge,
    banner,
    card,
    card_head,
    classed,
    empty_state,
    icon_button,
    icon_well,
    page,
    page_head,
    pill,
    responsive,
    rows,
    section_label,
    two_columns,
)

DETAIL = 500
"""The picked plugin's card, in px."""


class PluginsPage:
    def __init__(self, context: PageContext) -> None:
        self._context: PageContext = context
        self._picked: str | None = None
        strings = context.strings
        scrolled, body = page()
        head, _ = page_head(strings.get("plugins.title"), strings.get("plugins.subtitle"))
        body.append(head)
        self._side: Gtk.Box = card(SPACE[1])
        self._side.set_valign(Gtk.Align.START)
        self._list: Gtk.ListBox = rows(pick=True)
        self._list.connect("row-selected", self._selected)
        self._detail: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[3])
        self._detail.set_valign(Gtk.Align.START)
        columns, narrow = two_columns(self._side, self._detail, DETAIL)
        body.append(columns)
        self.root: Adw.BreakpointBin = responsive(scrolled, narrow)
        self._rows: list[tuple[Gtk.ListBoxRow, str]] = []
        self._rendered: Rendered = Rendered(
            context, self.draw, Changed.PLUGINS, Changed.SETTINGS, Changed.DRAFT, Changed.VERDICT
        )
        self.draw()

    def draw(self) -> None:
        desk = self._context.desk
        strings = self._context.strings
        self._rows = []
        while (child := self._list.get_first_child()) is not None:
            self._list.remove(child)
        for box in (self._side, self._detail):
            while (child := box.get_first_child()) is not None:
                box.remove(child)
        snapshot = desk.snapshot
        if desk.plugins_error is not None:
            self._detail.append(
                notice_card(strings.get("error.daemon", error=desk.plugins_error), [], error=True)
            )
        if not desk.plugins:
            self._side.append(
                empty_state(
                    "application-x-addon-symbolic",
                    strings.get("plugins.empty"),
                    strings.get("plugins.empty.body"),
                )
            )
            return
        label = section_label(strings.counted("plugins.count", len(desk.plugins)))
        label.set_margin_start(SPACE[2])
        label.set_margin_bottom(SPACE[1])
        self._side.append(label)
        self._side.append(self._list)
        if self._picked not in {plugin.name for plugin in desk.plugins}:
            self._picked = desk.plugins[0].name
        for plugin in desk.plugins:
            row = self._row(snapshot, plugin)
            self._list.append(row)
            self._rows.append((row, plugin.name))
            if plugin.name == self._picked:
                self._list.select_row(row)
        picked = next(plugin for plugin in desk.plugins if plugin.name == self._picked)
        if snapshot is not None:
            self._show(snapshot, picked)

    def _selected(self, _listing: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        name = next((name for shown, name in self._rows if shown is row), None)
        if name is not None and name != self._picked:
            self._picked = name
            self._rendered.soon()

    def _row(self, snapshot: Snapshot | None, plugin: PluginInfo) -> Gtk.ListBoxRow:
        strings = self._context.strings
        desk = self._context.desk
        on = plugin.enabled if snapshot is None else is_on(snapshot, desk.draft, plugin)
        box = Gtk.Box(spacing=SPACE[3])
        box.set_margin_top(SPACE[2])
        box.set_margin_bottom(SPACE[2])
        well = icon_well("application-x-addon-symbolic", "tile-icon")
        well.set_valign(Gtk.Align.START)
        box.append(well)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, spacing=2)
        top = Gtk.Box(spacing=SPACE[2])
        top.append(classed(Gtk.Label(label=plugin.name, xalign=0), "heading"))
        if plugin.declared:
            top.append(trust_badge(plugin.reaches or "local", strings))
        if plugin.mcp_url is not None:
            top.append(badge("MCP", "badge-neutral"))
        texts.append(top)
        key = status_key(plugin, on=on)
        status = classed(Gtk.Label(label=strings.get(key), xalign=0, wrap=True), "small")
        status.add_css_class(
            "problem" if key in {"plugins.problems", "plugins.refused"} else "muted"
        )
        texts.append(status)
        phrases = plugin.phrases(strings.lang.value)
        if phrases:
            said = " · ".join(f"«{phrase}»" for phrase in phrases[:2])
            texts.append(classed(Gtk.Label(label=said, xalign=0, wrap=True), "meta"))
        box.append(texts)
        switch = Gtk.Switch(active=on, valign=Gtk.Align.CENTER)
        switch.set_tooltip_text(strings.get("field.enabled"))
        switch.update_property(
            [Gtk.AccessibleProperty.LABEL], [f"{plugin.name}: {strings.get('field.enabled')}"]
        )

        def toggled_now(switch: Gtk.Switch, _spec: object) -> None:
            if snapshot is not None:
                desk.set(ENABLED, toggled(snapshot, desk.draft, plugin, on=switch.get_active()))

        switch.connect("notify::active", toggled_now)
        box.append(switch)
        return Gtk.ListBoxRow(child=box)

    def _show(self, snapshot: Snapshot, plugin: PluginInfo) -> None:
        strings = self._context.strings
        verdict = self._context.desk.verdict
        if plugin.sign_in is not None:
            self._detail.append(self._sign_in(plugin.sign_in))
        settings = settings_of(snapshot, self._context.desk.draft, plugin)
        fields = [config_path(plugin.name, setting.key) for setting in settings]
        placed = place(verdict.problems, [*fields, config_path(plugin.name), ENABLED])
        refused = [
            *placed.by_field.get(config_path(plugin.name), []),
            *placed.by_field.get(ENABLED, []),
        ]
        if refused or placed.banner:
            self._detail.append(
                notice_card(strings.get("apply.refused"), [*refused, *placed.banner], error=True)
            )
        if plugin.problems:
            self._detail.append(
                notice_card(strings.get("plugins.problems"), plugin.problems, error=True)
            )
        box = card(SPACE[2])
        head, end = card_head(plugin.name, "application-x-addon-symbolic")
        if plugin.declared:
            end.append(trust_badge(plugin.reaches or "local", strings))
        box.append(head)
        where = Gtk.Label(label=strings.get("plugins.where", root=plugin.root), xalign=0)
        where.set_wrap(True)
        where.set_wrap_mode("word-char")
        where.set_selectable(True)
        box.append(classed(where, "meta"))
        self._settings(box, plugin, settings, placed.by_field)
        self._network(box, plugin)
        self._phrases(box, plugin)
        self._detail.append(box)

    def _sign_in(self, command: str) -> Gtk.Widget:
        strings = self._context.strings
        notice, end = banner(
            "dialog-warning-symbolic", strings.get("plugins.sign_in", command=command)
        )
        copy = pill(strings.get("plugins.sign_in.copy"), "tonal")

        def copied(button: Gtk.Button) -> None:
            button.get_display().get_clipboard().set(command)

        copy.connect("clicked", copied)
        end.append(copy)
        return notice

    def _settings(
        self,
        box: Gtk.Box,
        plugin: PluginInfo,
        settings: list[Setting],
        problems: dict[str, list[str]],
    ) -> None:
        strings = self._context.strings
        box.append(_section(strings.get("plugins.settings")))
        listed = rows()
        if not settings:
            none = classed(
                Gtk.Label(
                    label=strings.get("plugins.settings.none", name=plugin.name),
                    xalign=0,
                    wrap=True,
                ),
                "muted",
            )
            none.set_margin_top(SPACE[2])
            none.set_margin_bottom(SPACE[2])
            listed.append(Gtk.ListBoxRow(child=none, activatable=False))
        for setting in settings:
            listed.append(self._setting_row(plugin, setting))
            for row in problem_rows(problems.get(config_path(plugin.name, setting.key), [])):
                listed.append(row)
        listed.append(self._new_setting(plugin, [setting.key for setting in settings]))
        box.append(listed)

    def _setting_row(self, plugin: PluginInfo, setting: Setting) -> Gtk.Widget:
        strings = self._context.strings
        desk = self._context.desk
        path = config_path(plugin.name, setting.key)
        if setting.secret:
            row = Adw.ActionRow(title=escaped(f"{setting.key} · {strings.get('plugins.secret')}"))
            reference = shown_value(setting.value)
            subtitle = strings.get("plugins.secret.hint")
            if reference:
                subtitle = f"{strings.get('plugins.secret.set', reference=reference)}\n{subtitle}"
            row.set_subtitle(escaped(subtitle))
            row.set_subtitle_lines(0)
            row.add_prefix(Gtk.Image.new_from_icon_name("dialog-password-symbolic"))
            return row
        if setting.kind is Kind.BOOL:
            switch_row = Adw.SwitchRow(title=escaped(setting.key), active=setting.value is True)

            def switched(row: Adw.SwitchRow, _spec: object) -> None:
                desk.set(path, row.get_active())

            switch_row.connect("notify::active", switched)
            return switch_row
        if setting.kind is Kind.OTHER:
            other = Adw.ActionRow(
                title=escaped(setting.key), subtitle=escaped(shown_value(setting.value))
            )
            other.set_subtitle_lines(0)
            return other
        entry = Adw.EntryRow(title=escaped(setting.key), show_apply_button=True)
        entry.set_text(shown_value(setting.value))

        def applied(row: Adw.EntryRow) -> None:
            value = parsed(setting.kind, row.get_text())
            if value is None:
                row.add_css_class("error")
                return
            desk.set(path, value)

        entry.connect("apply", applied)
        return entry

    def _new_setting(self, plugin: PluginInfo, taken: list[str]) -> Gtk.Widget:
        strings = self._context.strings
        row = Adw.ActionRow(title=escaped(strings.get("plugins.add_setting")))
        key = Gtk.Entry(
            placeholder_text=strings.get("plugins.setting.key"), valign=Gtk.Align.CENTER
        )
        value = Gtk.Entry(
            placeholder_text=strings.get("plugins.setting.value"), valign=Gtk.Align.CENTER
        )
        add = icon_button("list-add-symbolic", strings.get("plugins.add_setting"))
        key.set_max_width_chars(10)
        value.set_max_width_chars(10)
        for widget in (key, value, add):
            row.add_suffix(widget)

        def added(_widget: Gtk.Widget) -> None:
            if new_key_problem(key.get_text(), taken) is not None:
                key.add_css_class("error")
                return
            self._context.desk.set(
                config_path(plugin.name, key.get_text().strip()), value.get_text()
            )

        add.connect("clicked", added)
        value.connect("activate", added)
        return row

    def _network(self, box: Gtk.Box, plugin: PluginInfo) -> None:
        strings = self._context.strings
        box.append(_section(strings.get("plugins.network")))
        listed = rows()
        box.append(listed)
        if not plugin.declared:
            listed.append(_line(strings.get("plugins.manifests_only")))
            return
        reaches = plugin.reaches or "local"
        row = Adw.ActionRow(
            title=escaped(strings.get("plugins.reaches", trust=strings.get(f"trust.{reaches}")))
        )
        row.set_subtitle(escaped(strings.get("plugins.sends", kinds=", ".join(plugin.sends))))
        row.add_suffix(trust_badge(reaches, strings))
        listed.append(row)
        if plugin.mcp_url is not None:
            listed.append(
                _line(strings.get("plugins.mcp", url=plugin.mcp_url, auth=plugin.mcp_auth or ""))
            )
        if plugin.refused:
            for line in problem_rows(plugin.refused):
                listed.append(line)
        else:
            listed.append(_line(strings.get("plugins.allowed"), "object-select-symbolic"))

    def _phrases(self, box: Gtk.Box, plugin: PluginInfo) -> None:
        strings = self._context.strings
        box.append(_section(strings.get("plugins.phrases")))
        listed = rows()
        box.append(listed)
        said = False
        for intent in plugin.intents:
            phrase = intent.phrases.get(strings.lang.value)
            if phrase is None:
                continue
            said = True
            row = Adw.ActionRow(title=escaped(f"«{phrase}»"))
            if intent.idle is not None:
                row.set_subtitle(
                    escaped(
                        strings.get("plugins.idle", reason=intent.idle)
                        if intent.idle
                        else strings.get("plugins.idle.unknown")
                    )
                )
                row.set_subtitle_lines(0)
            listed.append(row)
        if not said:
            listed.append(_line(strings.get("plugins.phrases.none")))


def _section(title: str) -> Gtk.Label:
    label = section_label(title)
    label.set_margin_top(SPACE[3])
    label.set_margin_start(SPACE[2])
    return label


def _line(text: str, icon: str | None = None) -> Gtk.ListBoxRow:
    row = Adw.ActionRow(title=escaped(text))
    row.set_title_lines(0)
    if icon is not None:
        row.add_prefix(Gtk.Image.new_from_icon_name(icon))
    row.set_activatable(False)
    return row


def build(context: PageContext) -> Gtk.Widget:
    return PluginsPage(context).root
