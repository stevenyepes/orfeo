"""The controls of the window in focus as a plan's planner reads them (D-246): pruned to
those that could matter, numbered, under the heading each one sits below. Pure.

Names, headings and titles are text a page or a program wrote, and the user's screen:
told as data, never logged or kept, and left out of every repr. A page's host is told,
never its address, which can carry a token."""

import re
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

from orfeo.domain.controls import FIELD_ROLES, Control, ControlRole, label_words, plain
from orfeo.domain.desktop import TITLE_SHOWN
from orfeo.domain.transcript import folded
from orfeo.domain.web import LINK_SCHEMES

MAX_CONTROLS = 60
"""The controls told at most."""
NAME_SHOWN = 60
"""Characters of a control's name, a heading or a dialog's name the model reads."""
CONTENT_WORD = 3
"""Letters a word of the request needs to keep a control past `MAX_CONTROLS`."""

_NEVER_TOLD = frozenset({ControlRole.PASSWORD, ControlRole.FOLDED})
_FILLABLE = FIELD_ROLES - _NEVER_TOLD
_HOLDS_VALUE = _FILLABLE | {ControlRole.FOLDED}
"""A field once filled may show folded: Gmail's recipients (D-226)."""

NO_FORM = -1
"""What `Page.guarded` calls the controls outside any form: some pages write a login or a
payment with no form at all. No form is ever numbered so (D-249)."""

_CARD = re.compile(
    r"\b(?:"
    + "|".join(
        (
            r"cvv2?|cvc2?|cvn|csc",
            # es
            r"(?:numero|num|nro|n|n o) de (?:la |tu |su )?tarjeta|tarjeta de (?:credito|debito)",
            r"(?:titular|nombre) (?:de|en) la tarjeta|codigo de (?:seguridad|verificacion de la)",
            r"caducidad|(?:fecha|mes|ano) de (?:vencimiento|expiracion)|vence|mm aa(?:aa)?",
            # en
            r"card ?(?:number|no|holder)|cardholder s? ?name|name on (?:the |your )?card",
            r"(?:credit|debit) card|(?:card )?(?:security|verification) (?:code|value)",
            r"expiry|expiration|exp (?:date|month|year)|expires|valid (?:thru|until)|mm yy(?:yy)?",
        )
    )
    + r")\b"
)
"""What a page calls the fields of a payment card, as whole words of the folded name."""


def card_field(name: str, description: str = "") -> bool:
    """Whether a field so named asks for a payment card's number, code or expiry."""
    return any(_CARD.search(label_words(text)) for text in (name, description))


@dataclass(frozen=True, slots=True)
class PlacedControl:
    """A control with where it sits: the nearest `heading` before it, whether it is a
    field its page declares a search box, and whether it is in the page's document and
    in a modal dialog. `form` tells the form it is in from the window's others, None outside
    any (D-249): it holds for one read only."""

    control: Control = field(repr=False)
    heading: str = field(default="", repr=False)
    search: bool = False
    in_document: bool = False
    in_dialog: bool = False
    form: int | None = None


@dataclass(frozen=True, slots=True)
class PageRead:
    """The window in focus as its tree was read, whole. `busy` while its document
    loads; `dialog` is the name of the modal dialog open."""

    title: str = field(repr=False)
    controls: tuple[PlacedControl, ...] = field(repr=False)
    host: str = field(default="", repr=False)
    busy: bool = False
    pid: int | None = None
    dialog: str = field(default="", repr=False)
    modal: bool = False
    """A modal dialog is open, though it may have no name or nothing to press."""
    guarded: frozenset[int] = frozenset()
    """What the reader saw to add to `Page.guarded` that no control here says: a password
    field with no name or scrolled out of view, a card field in a frame of the form."""


@dataclass(frozen=True, slots=True)
class Page:
    """What the planner is told of the window in focus. `left_out` counts the controls
    `MAX_CONTROLS` dropped."""

    title: str = field(repr=False)
    host: str = field(repr=False)
    dialog: str = field(repr=False)
    controls: tuple[PlacedControl, ...] = field(repr=False)
    left_out: int = 0
    pid: int | None = None
    modal: bool = False
    guarded: frozenset[int] = frozenset()
    """The forms that hold a password or a card field anywhere in the window, though it is
    never told (D-249); `NO_FORM` when one sits outside any form, for every control that
    does too."""
    unlisted: tuple[PlacedControl, ...] = field(default=(), repr=False)
    """The window's other fields, left out of `controls`: one the plan filled may be past
    `MAX_CONTROLS` by now, and its form is still the one it filled (D-249)."""

    behind: Page | None = field(default=None, repr=False)
    """The page a modal dialog with no name covers, as it is without it (D-252)."""

    def forms_of(self, names: Collection[str]) -> frozenset[int]:
        """The forms with a field called one of `names`, `NO_FORM` for one in none."""
        wanted = {plain(name) for name in names}
        return frozenset(
            form_key(placed)
            for placed in (*self.controls, *self.unlisted)
            if placed.control.role in _HOLDS_VALUE and plain(placed.control.name) in wanted
        )

    def numbered(self, n: int) -> PlacedControl | None:
        """The control `page_text` lists as `n`, if there is one."""
        return self.controls[n - 1] if 1 <= n <= len(self.controls) else None

    @property
    def fields(self) -> tuple[PlacedControl, ...]:
        """The fields a value can be put in."""
        return tuple(placed for placed in self.controls if placed.control.role in _FILLABLE)

    def fields_named(self, name: str) -> tuple[Control, ...]:
        """The fields a value can be put in now whose whole name is `name`: one picked
        from the list, never one heard, so no word of it is read as a role."""
        return tuple(
            placed.control
            for placed in self.fields
            if placed.control.enabled and placed.control.name.split() == name.split()
        )


def form_key(placed: PlacedControl) -> int:
    """The form `placed` is in as `Page.guarded` knows it."""
    return NO_FORM if placed.form is None else placed.form


def _guards(control: Control) -> bool:
    return control.role is ControlRole.PASSWORD or (
        control.role in _HOLDS_VALUE and card_field(control.name, control.description)
    )


def page_of(read: PageRead, request: str) -> Page:
    """`read` as the planner is told it. An open dialog's controls stand alone, else the
    document's, without the browser's own; a password or a folded field is never told.
    Past `MAX_CONTROLS`, those that share a word with `request` stay before the others."""
    behind = None
    if read.modal and not read.dialog:
        rest = tuple(placed for placed in read.controls if not placed.in_dialog)
        behind = page_of(replace(read, controls=rest, modal=False), request)
    # The scope is chosen before the passwords go: a dialog that holds only one still
    # covers what is behind it.
    inside = tuple(placed for placed in read.controls if placed.in_dialog)
    modal = read.modal or bool(inside)
    scope = (
        inside
        if modal
        else tuple(placed for placed in read.controls if placed.in_document) or read.controls
    )
    told = [placed for placed in scope if placed.control.role not in _NEVER_TOLD]
    wanted = _content_words(request)
    ranked = sorted(
        range(len(told)), key=lambda n: wanted.isdisjoint(_content_words(told[n].control.name))
    )
    kept = tuple(told[n] for n in sorted(ranked[:MAX_CONTROLS]))
    left_out = len(told) - len(kept)
    places = {id(placed) for placed in kept}
    return Page(
        read.title,
        read.host,
        read.dialog,
        kept,
        left_out,
        read.pid,
        modal,
        read.guarded | {form_key(placed) for placed in read.controls if _guards(placed.control)},
        tuple(
            placed
            for placed in read.controls
            if placed.control.role in _HOLDS_VALUE and id(placed) not in places
        ),
        behind,
    )


def results_shown(read: PageRead, before: Page, typed: str) -> bool:
    """Whether `read` lists a result of the search `typed` started on `before`: a control
    the page did not list, no field, that shares a word with it (D-252)."""
    wanted = frozenset(folded(typed).split())
    listed = {placed.control.name for placed in before.controls}
    return any(
        placed.control.role not in _HOLDS_VALUE
        and placed.control.name not in listed
        and not wanted.isdisjoint(folded(placed.control.name).split())
        for placed in read.controls
    )


def _content_words(text: str) -> frozenset[str]:
    return frozenset(word for word in folded(text).split() if len(word) >= CONTENT_WORD)


def page_text(page: Page) -> str:
    """`page` as the planner reads it: the window, the dialog open in it, then a line
    for each control, numbered from 1, under its heading."""
    title = f"«{name_shown(page.title, TITLE_SHOWN)}»"
    host = _host_shown(page.host)
    lines = [f"The window in focus: {f'{host}, ' if host else ''}{title}."]
    if page.dialog or page.modal or any(placed.in_dialog for placed in page.controls):
        name = name_shown(page.dialog)
        lines.append(f"A dialog is open in it: «{name}»." if name else "A dialog is open in it.")
    lines.append("Its controls:" if page.controls else "Its controls: none.")
    heading = ""
    for n, placed in enumerate(page.controls, 1):
        under = name_shown(placed.heading)
        if under != heading:
            lines.append(f"under «{under}»:" if under else "under no heading:")
            heading = under
        lines.append(f"{n}. {_control_text(placed)}")
    if page.left_out:
        lines.append(f"Not shown: {page.left_out} more.")
    return "\n".join(lines)


def role_shown(role: ControlRole) -> str:
    """A role as the planner reads it: an entry and a text area are both a field."""
    return "field" if role in {ControlRole.ENTRY, ControlRole.TEXT} else role.value


def _control_text(placed: PlacedControl) -> str:
    control = placed.control
    return (
        f"{role_shown(control.role)} «{name_shown(control.name)}»"
        + (" (search)" if placed.search else "")
        + ("" if control.enabled else " (disabled)")
    )


def name_shown(text: str, limit: int = NAME_SHOWN) -> str:
    """`text` on one line, cut, with nothing that could close its quotes or hide or
    reorder what follows."""
    flat = plain(text)
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _host_shown(host: str) -> str:
    """`host` cut at its start: its end says whose it is."""
    flat = plain(host)
    return flat if len(flat) <= NAME_SHOWN else "…" + flat[1 - NAME_SHOWN :]


def host_of(url: str) -> str:
    """The host of a web page's address, without "www.", port, user, path or query; ""
    for any other address (`about:`, `file:`) or one that cannot be read."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
    except ValueError:
        return ""
    # A browser ends the host at a backslash, `urlsplit` does not.
    if parts.scheme not in LINK_SCHEMES or not all(c.isalnum() or c in ".-_:" for c in host):
        return ""
    if "\\" in parts.netloc:
        return ""
    bare = host.removeprefix("www.")
    return bare if "." in bare else host
