"""The walk of one app's accessibility tree through libatspi (D-220). Imported only
when a window's controls are read, by `AtspiControls` on its own thread: it needs the
`gui` extra, and libatspi keeps one connection per process."""

import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from itertools import count

import gi

from orfeo.application.ports import Failure
from orfeo.domain.controls import FIELD_ROLES, Bounds, Control, ControlRole, Pressable, joined
from orfeo.domain.errors import ScreenError
from orfeo.domain.page import NO_FORM, PageRead, PlacedControl, card_field, host_of
from orfeo.domain.screen import Region

gi.require_version("Atspi", "2.0")
# The typelibs are generated at run time: only pygobject-stubs describes them.
from gi.repository import Atspi, GLib  # noqa: E402  # pyright: ignore[reportMissingModuleSource]

_ROLES = {
    Atspi.Role.PUSH_BUTTON: ControlRole.BUTTON,
    Atspi.Role.BUTTON: ControlRole.BUTTON,
    Atspi.Role.TOGGLE_BUTTON: ControlRole.TOGGLE,
    Atspi.Role.CHECK_BOX: ControlRole.CHECK_BOX,
    Atspi.Role.RADIO_BUTTON: ControlRole.RADIO,
    Atspi.Role.MENU: ControlRole.MENU,
    Atspi.Role.MENU_ITEM: ControlRole.MENU_ITEM,
    Atspi.Role.CHECK_MENU_ITEM: ControlRole.MENU_ITEM,
    Atspi.Role.RADIO_MENU_ITEM: ControlRole.MENU_ITEM,
    Atspi.Role.PAGE_TAB: ControlRole.TAB,
    Atspi.Role.LINK: ControlRole.LINK,
    Atspi.Role.ENTRY: ControlRole.ENTRY,
    Atspi.Role.TEXT: ControlRole.TEXT,
    Atspi.Role.PASSWORD_TEXT: ControlRole.PASSWORD,
    Atspi.Role.COMBO_BOX: ControlRole.COMBO_BOX,
    Atspi.Role.LIST_ITEM: ControlRole.LIST_ITEM,
    Atspi.Role.SLIDER: ControlRole.SLIDER,
    Atspi.Role.TABLE_ROW: ControlRole.ROW,
    Atspi.Role.TREE_ITEM: ControlRole.ROW,
}
_STARTED: list[bool] = []
STARTUP_MS = 2000
"""How long libatspi waits for an app that is starting up, past the per-call bound."""


type Root = tuple[tuple[int, ...], Atspi.Accessible]
"""A node to walk from, with its place under the app."""


def _start(bounds: Bounds) -> None:
    if not _STARTED:
        _ = Atspi.init()
        Atspi.set_timeout(max(1, int(bounds.seconds * 1000)), STARTUP_MS)
        _STARTED.append(True)


def walk(pid: int, bounds: Bounds) -> tuple[Control, ...] | Failure:
    """The controls of `pid`'s active window, or of all its windows when none says it
    is active: shown, visible, named, of a role a person addresses. Past any bound the
    window is too large to read."""
    _start(bounds)
    try:
        app = _app(Atspi.get_desktop(0), pid)
        if app is None:
            return Failure(f"process {pid} is not on the accessibility bus")
        return controls_under(_windows(app), bounds)
    except GLib.Error as error:
        return Failure(f"the accessibility bus: {error.message}")


def controls_under(roots: Sequence[Root], bounds: Bounds) -> tuple[Control, ...] | Failure:
    """The controls under `roots` that are shown, visible, named and of a role a person
    addresses, in the tree's order; past any bound, that the window is too large."""
    found: list[Control] = []
    try:
        for node, path, alert, in_form in _within(roots, bounds):
            if (control := _control(node, path, alert=alert, in_form=in_form)) is not None:
                found.append(control)
    except _TooLargeError as error:
        return Failure(str(error))
    return tuple(found)


_LOADING_TOOLKITS = frozenset({"Gecko", "Chromium"})
"""The toolkits of a web page's window, which has no document for an instant while a
page starts to load (D-246)."""


def read_page(pid: int, title: str, bounds: Bounds) -> PageRead | Failure:
    """`walk`'s controls, each with where it sits, and the web page `pid`'s active
    window shows (D-246). `title` is the compositor's."""
    _start(bounds)
    try:
        app = _app(Atspi.get_desktop(0), pid)
        if app is None:
            return Failure(f"process {pid} is not on the accessibility bus")
        web = app.get_toolkit_name() in _LOADING_TOOLKITS
        return page_under(_windows(app), title, bounds, pid=pid, web=web)
    except GLib.Error as error:
        return Failure(f"the accessibility bus: {error.message}")


@dataclass(slots=True)
class _Level:
    """What a node passes down to its children: `heading` is the last one among those
    already walked, `document` the outermost web document's place among those found."""

    path: tuple[int, ...] = ()
    heading: str = ""
    document: int | None = None
    dialog: str | None = None
    form: int | None = None
    """The innermost form's number among those found."""
    around: frozenset[int] = frozenset()
    """The forms outside that one, or outside the frame it is in: a card field in a
    payment provider's frame belongs to the form with the button that pays (D-249)."""
    titled: bool = False
    """`heading` was found under it, not passed down to it."""
    holds: bool = False
    """A control was found under it."""


def page_under(
    roots: Sequence[Root], title: str, bounds: Bounds, *, pid: int | None = None, web: bool = False
) -> PageRead | Failure:
    """The controls under `roots` as `controls_under` reads them, each below the nearest
    heading before it, and the host of the document shown. A second document shown
    beside it, as in a split view, is another site's: its controls are left out. A
    `web` app with no document shown is busy: its page has yet to start."""
    documents: list[Atspi.Accessible] = []
    dialogs: list[_Level] = []
    found: list[tuple[Control, _Level, bool]] = []
    levels: list[_Level] = []
    guards: list[_Level] = []
    forms = count()
    try:
        for node, path, alert, in_form in _within(roots, bounds):
            while levels and levels[-1].path != path[:-1]:
                left = levels.pop()
                if levels:
                    _hand_up(left, levels[-1])
            above = levels[-1] if levels else _Level()
            role = node.get_role()
            here = _below(above, path, node, role, forms)
            levels.append(here)
            if role == Atspi.Role.HEADING:
                if name := node.get_name().strip():
                    above.heading, above.titled = name, True
            elif role == Atspi.Role.DOCUMENT_WEB and here.document is None:
                here.document, here.heading = len(documents), ""
                documents.append(node)
            states = node.get_state_set()
            if states.contains(Atspi.StateType.MODAL):
                here.dialog, here.heading = node.get_name().strip(), ""
                if states.contains(Atspi.StateType.SHOWING):
                    dialogs.append(here)
            if _guards(node, role, states):
                guards.append(here)
            if (control := _control(node, path, alert=alert, in_form=in_form)) is not None:
                placed = _Level(path, above.heading, here.document, here.dialog, here.form)
                found.append((control, placed, _searches(node, control.role)))
                for level in levels:
                    level.holds = True
    except _TooLargeError as error:
        return Failure(str(error))
    shown = _document_shown(documents, title)
    document = None if shown is None else documents[shown]
    ours = {None, shown}
    controls = tuple(
        PlacedControl(
            control,
            at.heading,
            search,
            in_document=at.document is not None,
            in_dialog=at.dialog is not None,
            form=at.form,
        )
        for control, at, search in found
        if at.document in ours
    )
    named = [at.dialog for _, at, _ in found if at.document in ours and at.dialog]
    named += [at.dialog for at in dialogs if at.document in ours and at.dialog]
    return PageRead(
        title,
        controls,
        "" if document is None else host_of(_address(document)),
        web if document is None else document.get_state_set().contains(Atspi.StateType.BUSY),
        pid,
        named[-1] if named else "",
        modal=any(at.document in ours for at in dialogs)
        or any(at.dialog is not None and at.document in ours for _, at, _ in found),
        guarded=frozenset(
            form
            for at in guards
            if at.document in ours
            for form in (_form_key(at.form), *at.around)
        ),
    )


def _below(
    above: _Level,
    path: tuple[int, ...],
    node: Atspi.Accessible,
    role: Atspi.Role,
    forms: Iterator[int],
) -> _Level:
    """The level of `node` under `above`: a form takes the next number of `forms`."""
    here = _Level(path, above.heading, above.document, above.dialog, above.form, above.around)
    if _is_form(node, role):
        if above.form is not None:
            here.around |= {above.form}
        here.form = next(forms)
    elif role == Atspi.Role.DOCUMENT_WEB and above.document is not None:
        here.around |= {_form_key(above.form)}
    return here


def _form_key(form: int | None) -> int:
    return NO_FORM if form is None else form


def _is_form(node: Atspi.Accessible, role: Atspi.Role) -> bool:
    """Whether `node` is a form: Gecko shows one with a name of its own as a landmark."""
    if role != Atspi.Role.LANDMARK:
        return role == Atspi.Role.FORM
    return "form" in _attributes(node).get("xml-roles", "").split()


_CARD_ROLES = frozenset({Atspi.Role.ENTRY, Atspi.Role.TEXT, Atspi.Role.COMBO_BOX})


def _guards(node: Atspi.Accessible, role: Atspi.Role, states: Atspi.StateSet) -> bool:
    """Whether `node` is a password or a card field, named or not. One scrolled out of
    view is not `SHOWING`, but it is `VISIBLE`, which one the page hides is not."""
    if role not in _CARD_ROLES and role != Atspi.Role.PASSWORD_TEXT:
        return False
    return states.contains(Atspi.StateType.VISIBLE) and (
        role == Atspi.Role.PASSWORD_TEXT or card_field(node.get_name(), node.get_description())
    )


def _hand_up(left: _Level, above: _Level) -> None:
    """A wrapper that holds a heading and no control, a `<header>`, only titles what
    comes after it; a card with both keeps its heading to itself."""
    if (
        left.titled
        and not left.holds
        and (left.document, left.dialog) == (above.document, above.dialog)
    ):
        above.heading, above.titled = left.heading, True


def _document_shown(documents: Sequence[Atspi.Accessible], title: str) -> int | None:
    """The place of the document shown, a background tab's being hidden; of several, the
    one the window is titled after, else the first with a host."""
    shown = [
        n
        for n, document in enumerate(documents)
        if document.get_state_set().contains(Atspi.StateType.SHOWING)
    ]
    if len(shown) < 2:
        return shown[0] if shown else None

    def rank(n: int) -> tuple[bool, bool]:
        name = documents[n].get_name().strip()
        return bool(name) and title.startswith(name), bool(host_of(_address(documents[n])))

    return max(shown, key=rank)


def _address(document: Atspi.Accessible) -> str:
    # Deprecated in the typelib by mistake: it shadows the C function that replaces it,
    # which Python cannot reach under any other name.
    return document.get_document_attribute_value("DocURL") or ""


def _attributes(node: Atspi.Accessible) -> dict[str, str]:
    # Gecko answers the first question about attributes a page is asked with none, and
    # only then fetches them from the page's process.
    return node.get_attributes() or node.get_attributes() or {}


_SEARCHABLE = FIELD_ROLES - {ControlRole.PASSWORD}


def _searches(node: Atspi.Accessible, role: ControlRole) -> bool:
    """Whether the page declares this field a search box."""
    if role not in _SEARCHABLE:
        return False
    attributes = _attributes(node)
    roles = attributes.get("xml-roles", "").split()
    return attributes.get("text-input-type") == "search" or "searchbox" in roles


class _TooLargeError(Exception):
    def __init__(self) -> None:
        super().__init__("the window is too large to read")


def _within(
    roots: Sequence[Root], bounds: Bounds
) -> Iterator[tuple[Atspi.Accessible, tuple[int, ...], bool, bool]]:
    """`_nodes`, until any bound is passed."""
    deadline = time.monotonic() + bounds.seconds
    for walked, (node, path, alert, in_form) in enumerate(_nodes(roots), 1):
        if walked > bounds.nodes or len(path) > bounds.depth + 1 or time.monotonic() > deadline:
            raise _TooLargeError
        yield node, path, alert, in_form


def press(control: Pressable, bounds: Bounds) -> Failure | None:
    """Run `control`'s first action, once the node at its place under its app is still
    shown, enabled, and of its name and role (D-223); else press nothing."""
    _start(bounds)
    try:
        node = _located(control)
        return node if isinstance(node, Failure) else press_node(node, control)
    except GLib.Error as error:
        return Failure(f"the accessibility bus: {error.message}")


def write(field: Pressable, text: str, bounds: Bounds, *, append: bool) -> str | Failure | None:
    """Set `field`'s text through its own `EditableText` (D-226), `text` in its place or
    after it, and read it back: the text it held before once it holds what was asked;
    None when the toolkit takes no text this way, for the caller to type it instead."""
    _start(bounds)
    try:
        node = _located(field)
        if isinstance(node, Failure):
            return node
        if (refused := _unwritable(node, field)) is not None:
            return refused
        before = _text(node)
        if node.get_editable_text_iface() is None:  # pyright: ignore[reportUnnecessaryComparison]
            return None
        wanted = joined(before, text) if append else text
        took = Atspi.EditableText.set_text_contents(node, wanted)
        return settled(lambda: _text(node), before, wanted, took=took)
    except GLib.Error as error:
        return Failure(f"the accessibility bus: {error.message}")


SETTLE_SECONDS = 0.5
"""How long a field that took its text is given to show it: Zen shows Gmail's subject
about 20 ms after `set_text_contents` returns (D-226)."""
SETTLE_STEP = 0.02


def settled(  # noqa: PLR0913 - the clock and the pause are passed in for the tests
    read: Callable[[], str],
    before: str,
    wanted: str,
    *,
    took: bool,
    seconds: float = SETTLE_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], None] = time.sleep,
) -> str | Failure | None:
    """What a write came to, by `read`ing the field back: the text it held `before`
    once it shows what was `wanted`; None when it took nothing, for the caller to type
    it. A field that took the text is read again until it shows a change: typed again
    meanwhile, the text would be there twice."""
    now = read()
    deadline = clock() + seconds
    while took and now == before != wanted and clock() < deadline:
        pause(SETTLE_STEP)
        now = read()
    if now == wanted:
        return before
    if not took:
        return None
    if now == before:
        return Failure("the field took the text but never showed it")
    return Failure("the field changed its text to something else than was asked")


def focus(field: Pressable, bounds: Bounds, *, select: bool) -> str | Failure:
    """Give `field` the keyboard focus, its text selected when `select`, else the caret
    at its end (D-226); the text it held. GTK 4 grabs no focus this way: it takes text
    through `write` instead."""
    _start(bounds)
    try:
        node = _located(field)
        if isinstance(node, Failure):
            return node
        if (refused := _unwritable(node, field)) is not None:
            return refused
        component = node.get_component_iface()
        # libatspi returns NULL for an element without the interface; the stubs say
        # it never does.
        if component is None or not component.grab_focus():  # pyright: ignore[reportUnnecessaryComparison]
            return Failure("the field did not take the keyboard focus")
        before = _text(node)
        if node.get_text_iface() is not None:  # pyright: ignore[reportUnnecessaryComparison]
            if select and before:
                _ = Atspi.Text.add_selection(node, 0, len(before))
            elif not select:
                _ = Atspi.Text.set_caret_offset(node, len(before))
        return before
    except GLib.Error as error:
        return Failure(f"the accessibility bus: {error.message}")


def _located(control: Pressable) -> Atspi.Accessible | Failure:
    """The node at `control`'s place under its app, as it is now."""
    node = _app(Atspi.get_desktop(0), control.pid)
    if node is None:
        return Failure(f"process {control.pid} is no longer on the accessibility bus")
    for index in control.path:
        if not 0 <= index < node.get_child_count():
            return Failure("the window changed: the control is gone")
        node = _child(node, index)
        if node is None:
            return Failure("the window changed: the control is gone")
    return node


def _unwritable(node: Atspi.Accessible, field: Pressable) -> Failure | None:
    """Why `node` is not `field` to type into any more: gone, disabled or read only."""
    now = _control(node, field.path, alert=field.alert)
    if now is None or now.name != field.name or now.role is not field.role:
        return Failure("the window changed: the field is gone")
    if now.role is ControlRole.PASSWORD:
        return Failure("a password field is never filled by voice")
    if not now.enabled or not now.editable:
        return Failure("the field cannot be edited now")
    return None


def _text(node: Atspi.Accessible) -> str:
    """The node's whole text; empty when it has none."""
    if node.get_text_iface() is None:  # pyright: ignore[reportUnnecessaryComparison]
        return ""
    return Atspi.Text.get_text(node, 0, Atspi.Text.get_character_count(node))


def press_node(node: Atspi.Accessible, control: Pressable) -> Failure | None:
    """Run `node`'s first action if it is still `control`, shown and enabled."""
    now = _control(
        node, control.path, alert=control.alert, in_form=control.role is ControlRole.FOLDED
    )
    if now is None or now.name != control.name or now.role is not control.role:
        return Failure("the window changed: the control is gone")
    if not now.enabled:
        return Failure("the control is disabled now")
    if now.actions == 0:
        return Failure("the control has no action to run")
    if not node.get_action_iface().do_action(0):
        return Failure("the control did not take the action")
    return None


def _app(desktop: Atspi.Accessible, pid: int) -> Atspi.Accessible | None:
    for _, app in _children(desktop):
        if app.get_process_id() == pid:
            return app
    return None


FOLDED_CHARS = 40
"""The longest label a folded field is read from: a field's name, not a paragraph."""
_PLAIN = frozenset({Atspi.Role.SECTION, Atspi.Role.PARAGRAPH, Atspi.Role.STATIC})


def _folded(node: Atspi.Accessible) -> str | None:
    """The label of a field a web form shows folded (D-226): a plain leaf with a short
    text, whose plain parent takes the focus, as Gmail's "Destinatarios" once left. A
    button's or a link's own text is never one: its parent is the button."""
    if node.get_role() not in _PLAIN or node.get_child_count():
        return None
    parent = node.get_parent()
    if (
        parent is None
        or parent.get_role() not in _PLAIN
        or not parent.get_state_set().contains(Atspi.StateType.FOCUSABLE)
    ):
        return None
    text = _text(node).strip()
    if not text or len(text) > FOLDED_CHARS or "\ufffc" in text:
        return None
    return text


def _child(node: Atspi.Accessible, index: int) -> Atspi.Accessible | None:
    """libatspi returns NULL for a child gone since it was counted, as while a page
    redraws; the stubs say it never does."""
    return node.get_child_at_index(index)


def _children(node: Atspi.Accessible) -> list[tuple[int, Atspi.Accessible]]:
    """`node`'s children with their index, a gap where one is gone."""
    found = ((index, _child(node, index)) for index in range(node.get_child_count()))
    return [(index, child) for index, child in found if child is not None]


def _windows(app: Atspi.Accessible) -> list[Root]:
    windows = [((index,), window) for index, window in _children(app)]
    active = [w for w in windows if w[1].get_state_set().contains(Atspi.StateType.ACTIVE)]
    return active or windows


def _nodes(
    roots: Sequence[Root],
) -> Iterator[tuple[Atspi.Accessible, tuple[int, ...], bool, bool]]:
    """Every node under `roots`, depth first, with its place under the app and whether
    it sits in an alert, and in a form. A node not `SHOWING` is walked too: Firefox's
    web content is shown under frames that say they are not."""
    stack = [(root, path, False, False) for path, root in reversed(roots)]
    while stack:
        node, path, alert, in_form = stack.pop()
        role = node.get_role()
        alert = alert or role == Atspi.Role.ALERT
        in_form = in_form or role == Atspi.Role.FORM
        yield node, path, alert, in_form
        stack.extend(
            (child, (*path, index), alert, in_form) for index, child in reversed(_children(node))
        )


def _control(
    node: Atspi.Accessible, path: tuple[int, ...], *, alert: bool, in_form: bool = False
) -> Control | None:
    states = node.get_state_set()
    editable = states.contains(Atspi.StateType.EDITABLE)
    role = _ROLES.get(node.get_role())
    name = node.get_name().strip()
    # A web page's editable region is a section or a paragraph to AT-SPI: named and
    # focusable, it is a field a person names (Gmail's message body).
    if role is None and editable and states.contains(Atspi.StateType.FOCUSABLE):
        role = ControlRole.TEXT
    elif role is None and in_form and not editable and not name:
        label = _folded(node)
        role, name = (None, name) if label is None else (ControlRole.FOLDED, label)
    if role is None or not name:
        return None
    if not states.contains(Atspi.StateType.VISIBLE):
        return None
    extents = node.get_extents(Atspi.CoordType.WINDOW)
    try:
        box = Region(extents.x, extents.y, extents.width, extents.height)
    except ScreenError:
        box = None
    # Zen says a field its page clips (`clip-path`) is not showing, seen or not: the one
    # that holds the caret, with a place on screen, is (Netflix's search box, D-248).
    typed_in = editable and box is not None and states.contains(Atspi.StateType.FOCUSED)
    if not (states.contains(Atspi.StateType.SHOWING) or typed_in):
        return None
    action = node.get_action_iface()
    # libatspi returns NULL for an element without the Action interface; the stubs
    # say it never does.
    actions = 0 if action is None else action.get_n_actions()  # pyright: ignore[reportUnnecessaryComparison]
    return Control(
        name,
        role,
        box,
        node.get_description().strip(),
        max(0, actions),
        path,
        alert=alert,
        enabled=states.contains(Atspi.StateType.SENSITIVE),
        editable=editable,
    )
