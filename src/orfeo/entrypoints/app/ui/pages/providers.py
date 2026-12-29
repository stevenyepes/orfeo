"""*Proveedores*: the providers and where each is used, a card each, and beside them a
new one tried and saved (D-210, D-213, D-219), its test's models as chips. A key typed
here goes to the keyring through the daemon at once, and the
field is emptied before the request leaves; only its reference is kept."""

from orfeo.application.ports import Failure
from orfeo.entrypoints.app.desk import Changed, Tested, Verdict
from orfeo.entrypoints.app.providers_model import (
    DEFAULT_URLS,
    KINDS,
    TRUSTS,
    NewProvider,
    allowance_text,
    forced_trust,
    uses,
    uses_text,
)
from orfeo.entrypoints.app.settings_model import place
from orfeo.entrypoints.app.ui.common import (
    PageContext,
    Rendered,
    escaped,
    trust_badge,
)
from orfeo.entrypoints.app.ui.gtk import Adw, Gtk
from orfeo.entrypoints.app.ui.style import (
    SPACE,
    Segmented,
    badge,
    card,
    card_head,
    classed,
    empty_state,
    page,
    page_head,
    pill,
    responsive,
    rows,
    two_columns,
)

FORM_FIELDS = ("kind", "base_url", "trust", "api_key")
FORM_WIDTH = 440
MODEL_CHIPS = 8
_KIND_ICON = {"ollama": "computer-symbolic", "openai": "network-server-symbolic"}


class ProvidersPage:
    def __init__(self, context: PageContext) -> None:
        self._context: PageContext = context
        strings = context.strings
        scrolled, body = page()
        head, _ = page_head(strings.get("providers.title"), strings.get("providers.subtitle"))
        body.append(head)
        self._listed: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[3])
        self._listed.set_valign(Gtk.Align.START)
        self._form: NewProviderForm = NewProviderForm(context)
        self._form.card.set_valign(Gtk.Align.START)
        columns, narrow = two_columns(self._listed, self._form.card, FORM_WIDTH)
        body.append(columns)
        self.root: Adw.BreakpointBin = responsive(scrolled, narrow)
        self._rendered: Rendered = Rendered(
            context, self.draw, Changed.SETTINGS, Changed.DRAFT, Changed.VERDICT
        )
        self.draw()

    def draw(self) -> None:
        while (child := self._listed.get_first_child()) is not None:
            self._listed.remove(child)
        strings = self._context.strings
        desk = self._context.desk
        snapshot = desk.snapshot
        if snapshot is None:
            error = desk.settings_error
            if error is not None:
                problem = classed(
                    Gtk.Label(label=strings.get("error.settings", error=error), xalign=0),
                    "problem",
                )
                problem.set_wrap(True)
                self._listed.append(problem)
            return
        providers = snapshot.providers()
        if not providers:
            empty = card()
            empty.append(empty_state("network-server-symbolic", strings.get("providers.empty")))
            self._listed.append(empty)
        for name, provider in sorted(providers.items()):
            box = card(SPACE[1])
            icon = _KIND_ICON.get(provider.kind, "network-server-symbolic")
            if provider.trust == "cloud":
                icon = "weather-overcast-symbolic"
            head, end = card_head(name, icon)
            end.append(trust_badge(provider.trust, strings))
            box.append(head)
            kind = strings.get(f"kind.{provider.kind}") if provider.kind in KINDS else "?"
            line = Gtk.Box(spacing=SPACE[2])
            line.set_margin_top(SPACE[1])
            line.append(badge(kind, "badge-neutral"))
            url = classed(Gtk.Label(label=provider.base_url, xalign=0, hexpand=True), "mono")
            url.set_ellipsize("end")
            url.set_selectable(True)
            line.append(url)
            box.append(line)
            where = uses_text(uses(snapshot, desk.draft, name), strings)
            box.append(classed(Gtk.Label(label=where, xalign=0, wrap=True), "small", "muted"))
            self._listed.append(box)


class NewProviderForm:
    def __init__(self, context: PageContext) -> None:
        self._context: PageContext = context
        strings = context.strings
        self.card: Gtk.Box = card(SPACE[3])
        head, _ = card_head(strings.get("providers.new"), "list-add-symbolic")
        self.card.append(head)
        self._kind: Segmented = Segmented(self._kind_chosen)
        self._kind.show([(kind, strings.get(f"kind.{kind}")) for kind in KINDS], KINDS[0])
        self.card.append(self._kind.root)
        fields = rows()
        self._name: Adw.EntryRow = Adw.EntryRow(title=escaped(strings.get("providers.name")))
        fields.append(self._name)
        self._url: Adw.EntryRow = Adw.EntryRow(title=escaped(strings.get("providers.url")))
        self._url.set_text(DEFAULT_URLS[KINDS[0]])
        fields.append(self._url)
        self._key: Adw.PasswordEntryRow = Adw.PasswordEntryRow(
            title=escaped(strings.get("providers.key"))
        )
        fields.append(self._key)
        self.card.append(fields)
        hint = classed(
            Gtk.Label(label=strings.get("providers.key.hint"), xalign=0, wrap=True),
            "small",
            "muted",
        )
        hint.set_margin_start(SPACE[2])
        self.card.append(hint)
        trust = classed(Gtk.Label(label=strings.get("providers.trust"), xalign=0), "section-label")
        trust.set_margin_top(SPACE[2])
        self.card.append(trust)
        self._trusts: dict[str, Gtk.ToggleButton] = {}
        self.card.append(self._trust_row())
        self._reference: str | None = None
        """The key's reference once it is in the keyring, for the provider saved."""
        self._result: Gtk.Box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[2])
        self._result.add_css_class("card-section")
        self._result.set_visible(False)
        self.card.append(self._result)
        self._test: Gtk.Button = pill(strings.get("providers.test"), "tonal")
        self._save: Gtk.Button = pill(strings.get("providers.save"), "primary")
        cancel = pill(strings.get("providers.cancel"), "ghost")
        buttons = Gtk.Box(spacing=SPACE[2], halign=Gtk.Align.END)
        buttons.set_margin_top(SPACE[2])
        for button in (cancel, self._test, self._save):
            buttons.append(button)
        self.card.append(buttons)
        self._test.connect("clicked", self._tested)
        self._save.connect("clicked", self._saved)
        cancel.connect("clicked", self._cancelled)

    def _trust_row(self) -> Gtk.Widget:
        strings = self._context.strings
        box = Gtk.Box(spacing=SPACE[2], homogeneous=True)
        first: Gtk.ToggleButton | None = None
        for trust in TRUSTS:
            words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[1])
            top = Gtk.Box(spacing=SPACE[2])
            top.append(classed(Gtk.Label(label=strings.get(f"trust.{trust}.title")), "heading"))
            words.append(top)
            body = Gtk.Label(label=strings.get(f"trust.{trust}.body"), xalign=0, wrap=True)
            body.set_valign(Gtk.Align.START)
            body.set_width_chars(6)
            body.set_max_width_chars(14)
            words.append(classed(body, "small", "muted"))
            top.set_halign(Gtk.Align.START)
            button = Gtk.ToggleButton(child=words)
            button.add_css_class("trust-card")
            button.add_css_class(f"trust-card-{trust}")
            if first is None:
                first = button
                button.set_active(True)
            else:
                button.set_group(first)
            self._trusts[trust] = button
            box.append(button)
        return box

    def provider(self) -> NewProvider:
        trust = next(
            (name for name, button in self._trusts.items() if button.get_active()), "local"
        )
        return NewProvider(
            self._kind.active or KINDS[0],
            self._name.get_text().strip(),
            self._url.get_text().strip(),
            trust,
            self._reference,
        )

    def _kind_chosen(self, kind: str) -> None:
        if self._url.get_text().strip() in DEFAULT_URLS.values() or not self._url.get_text():
            self._url.set_text(DEFAULT_URLS[kind])
        anthropic = forced_trust(kind, "local") == "cloud"
        if anthropic:
            self._trusts["cloud"].set_active(True)
        for trust, button in self._trusts.items():
            button.set_sensitive(not anthropic or trust == "cloud")
        self._trusts["cloud"].set_tooltip_text(
            self._context.strings.get("providers.anthropic_cloud") if anthropic else None
        )

    def _taken_key(self) -> str | None:
        """The typed key, emptied out of its field before it goes anywhere."""
        key = self._key.get_text()
        self._key.set_text("")
        return key or None

    def _tested(self, _button: Gtk.Button) -> None:
        key = self._taken_key()
        provider = self.provider()
        self._show([self._context.strings.get("providers.testing")], error=False)

        async def tested() -> None:
            nonlocal provider
            if key is not None:
                kept = await self._context.desk.keep_key(provider, key)
                if isinstance(kept, Failure):
                    self._show([kept.message], error=True)
                    return
                provider = kept
                self._reference = kept.reference
            self._show_tested(await self._context.desk.test_provider(provider))

        self._context.spawn(tested())

    def _saved(self, _button: Gtk.Button) -> None:
        key = self._taken_key()
        provider = self.provider()

        async def saved() -> None:
            nonlocal provider
            if key is not None:
                kept = await self._context.desk.keep_key(provider, key)
                if isinstance(kept, Failure):
                    self._show([kept.message], error=True)
                    return
                provider = kept
                self._reference = kept.reference
            verdict = await self._context.desk.save_provider(provider)
            self._show_saved(provider, verdict)

        self._context.spawn(saved())

    def _cancelled(self, _button: Gtk.Button) -> None:
        self._reset()

    def _reset(self) -> None:
        self._name.set_text("")
        self._key.set_text("")
        self._reference = None
        self._kind.show(
            [(kind, self._context.strings.get(f"kind.{kind}")) for kind in KINDS], KINDS[0]
        )
        self._kind_chosen(KINDS[0])
        self._url.set_text(DEFAULT_URLS[KINDS[0]])
        self._trusts["local"].set_active(True)
        self._result.set_visible(False)

    def _show_tested(self, tested: Tested) -> None:
        strings = self._context.strings
        lines: list[str] = []
        if tested.provider.reference is not None:
            lines.append(strings.get("providers.key.stored", reference=tested.provider.reference))
        if isinstance(tested.models, Failure):
            self._show([*lines, tested.models.message, *tested.problems], error=True)
            return
        allowed: list[str] = []
        if tested.allowance is not None:
            allowed.extend(allowance_text(tested.allowance, strings))
            for refusals in tested.allowance.refused.values():
                allowed.extend(refusals)
        self._show(lines, error=False)
        count = classed(
            Gtk.Label(label=strings.counted("providers.test.count", len(tested.models)), xalign=0),
            "heading",
        )
        self._result.append(count)
        chips = Adw.WrapBox(child_spacing=SPACE[1], line_spacing=SPACE[1])
        for model in tested.models[:MODEL_CHIPS]:
            chips.append(badge(model, "badge-neutral"))
        if len(tested.models) > MODEL_CHIPS:
            chips.append(badge(f"+{len(tested.models) - MODEL_CHIPS}", "badge-neutral"))
        self._result.append(chips)
        for line in allowed:
            self._result.append(classed(Gtk.Label(label=line, xalign=0, wrap=True), "small"))
        self._result.set_visible(True)

    def _show_saved(self, provider: NewProvider, verdict: Verdict) -> None:
        if verdict.applied:
            self._context.toast(self._context.strings.get("providers.saved"))
            self._reset()
            return
        fields = [f"{provider.path()}.{key}" for key in FORM_FIELDS] + [provider.path()]
        placed = place(verdict.problems, fields)
        lines = [problem for found in placed.by_field.values() for problem in found]
        lines.extend(placed.banner)
        if verdict.error is not None:
            lines.append(verdict.error)
        self._show(lines, error=True)

    def _show(self, lines: list[str], *, error: bool) -> None:
        while (child := self._result.get_first_child()) is not None:
            self._result.remove(child)
        for line in lines:
            label = Gtk.Label(label=line, xalign=0, wrap=True)
            label.add_css_class("problem" if error else "small")
            self._result.append(label)
        self._result.set_visible(bool(lines))


def build(context: PageContext) -> Gtk.Widget:
    return ProvidersPage(context).root
