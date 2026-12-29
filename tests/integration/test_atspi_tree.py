"""`atspi_tree.controls_under` and `press_node` over fake accessibles shaped like real
trees: no bus. Each fake answers only the calls the walk and the press make, so a new
call fails here first."""

from dataclasses import dataclass, field
from typing import cast

import gi
import pytest

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402  # pyright: ignore[reportMissingModuleSource]

from orfeo.adapters.desktop import atspi_tree  # noqa: E402
from orfeo.adapters.desktop.atspi_tree import (  # noqa: E402
    controls_under,
    press_node,
    settled,
)
from orfeo.application.ports import Failure  # noqa: E402
from orfeo.domain.controls import Bounds, Control, ControlRole, Pressable  # noqa: E402
from orfeo.domain.screen import Region  # noqa: E402

SHOWN = frozenset({Atspi.StateType.SHOWING, Atspi.StateType.VISIBLE, Atspi.StateType.SENSITIVE})

ASKED = frozenset({Atspi.Role.ENTRY, Atspi.Role.TEXT, Atspi.Role.COMBO_BOX, Atspi.Role.LANDMARK})


@dataclass(frozen=True, slots=True)
class States:
    held: frozenset[Atspi.StateType]

    def contains(self, state: Atspi.StateType) -> bool:
        return state in self.held


@dataclass(frozen=True, slots=True)
class Extents:
    x: int
    y: int
    width: int
    height: int


@dataclass(slots=True)
class Actions:
    count: int
    done: list[int]
    takes: bool = True

    def get_n_actions(self) -> int:
        return self.count

    def do_action(self, index: int) -> bool:
        self.done.append(index)
        return self.takes


@dataclass(slots=True)
class Node:
    name: str = ""
    role: Atspi.Role = Atspi.Role.PANEL
    states: frozenset[Atspi.StateType] = SHOWN
    box: tuple[int, int, int, int] = (0, 0, 10, 10)
    actions: int | None = 1
    children: list[Node | None] = field(default_factory=list["Node | None"])
    done: list[int] = field(default_factory=list[int])
    takes: bool = True
    text: str = ""
    parent: Node | None = None
    attributes: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    address: str | None = None

    def get_name(self) -> str:
        return self.name

    def get_role(self) -> Atspi.Role:
        return self.role

    def get_state_set(self) -> States:
        return States(self.states)

    def get_extents(self, coords: Atspi.CoordType) -> Extents:
        assert coords == Atspi.CoordType.WINDOW
        return Extents(*self.box)

    def get_action_iface(self) -> Actions | None:
        return None if self.actions is None else Actions(self.actions, self.done, self.takes)

    def get_description(self) -> str:
        return ""

    def get_child_count(self) -> int:
        return len(self.children)

    def get_child_at_index(self, index: int) -> Node | None:
        return self.children[index]

    def get_parent(self) -> Node | None:
        return self.parent

    def get_attributes(self) -> dict[str, str]:
        """Each answer in turn, the last one held after."""
        assert self.role in ASKED, "attributes are asked of fields and landmarks alone"
        return self.attributes.pop(0) if len(self.attributes) > 1 else (self.attributes or [{}])[0]

    def get_document_attribute_value(self, name: str) -> str:
        assert name == "DocURL"
        assert self.address is not None, "only a document has an address"
        return self.address


def read(*roots: Node, bounds: Bounds | None = None) -> tuple[Control, ...] | Failure:
    placed = [((index,), root) for index, root in enumerate(roots)]
    return controls_under(
        cast("list[tuple[tuple[int, ...], Atspi.Accessible]]", placed), bounds or Bounds()
    )


def button(name: str, **kwargs: object) -> Node:
    return Node(name, Atspi.Role.PUSH_BUTTON, **kwargs)  # pyright: ignore[reportArgumentType]


def shown(name: str, path: tuple[int, ...], role: ControlRole = ControlRole.BUTTON) -> Control:
    return Control(name, role, Region(0, 0, 10, 10), actions=1, path=path)


def test_a_control_shown_under_a_frame_that_says_it_is_not_is_found() -> None:
    page = Node(
        "page", Atspi.Role.INTERNAL_FRAME, states=frozenset(), children=[button("Compartir")]
    )
    window = Node("Zen", Atspi.Role.FRAME, children=[button("Atrás"), page])
    assert read(window) == (shown("Atrás", (0, 0)), shown("Compartir", (0, 1, 0)))


def test_a_child_gone_while_the_window_is_read_is_skipped_and_the_rest_keep_their_place() -> None:
    page = Node(children=[None, button("Compartir")])
    assert read(Node(children=[button("Atrás"), None, page])) == (
        shown("Atrás", (0, 0)),
        shown("Compartir", (0, 2, 1)),
    )


def test_a_control_gone_before_it_is_pressed_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    app = Node(children=[Node(children=[None])])

    def nothing(_: object) -> None: ...

    def found(_desktop: object, _pid: int) -> Node:
        return app

    monkeypatch.setattr(atspi_tree, "_start", nothing)
    monkeypatch.setattr(atspi_tree, "_app", found)
    monkeypatch.setattr(Atspi, "get_desktop", nothing)
    gone = Pressable(1, (0, 0), "Guardar", ControlRole.BUTTON)
    assert atspi_tree.press(gone, Bounds()) == Failure("the window changed: the control is gone")


def test_a_control_not_shown_or_not_visible_is_left_out() -> None:
    hidden = button("Oculto", states=frozenset({Atspi.StateType.VISIBLE}))
    unseen = button("Invisible", states=frozenset({Atspi.StateType.SHOWING}))
    assert read(Node(children=[hidden, unseen, button("Guardar")])) == (shown("Guardar", (0, 2)),)


CLIPPED = (SHOWN - {Atspi.StateType.SHOWING}) | {Atspi.StateType.EDITABLE}
TYPED_IN = CLIPPED | {Atspi.StateType.FOCUSED}


def entry(name: str, states: frozenset[Atspi.StateType], **kwargs: object) -> Node:
    return Node(name, Atspi.Role.ENTRY, states, **kwargs)  # pyright: ignore[reportArgumentType]


def test_a_field_said_not_to_show_is_found_while_it_holds_the_caret() -> None:
    fields = Node(
        children=[
            entry("Títulos", TYPED_IN),
            entry("Oculto", CLIPPED),
            entry("Sin sitio", TYPED_IN, box=(-1, -1, 0, 0)),
            entry("Invisible", TYPED_IN - {Atspi.StateType.VISIBLE}),
            button("Botón", states=TYPED_IN - {Atspi.StateType.EDITABLE}),
        ]
    )
    found = read(fields)
    assert isinstance(found, tuple)
    assert [control.name for control in found] == ["Títulos"]


def test_labels_unnamed_nodes_and_boxes_without_area_are_handled() -> None:
    label = Node("Guardar", Atspi.Role.LABEL)
    unnamed = button("  ")
    flat = Node("Recordar", Atspi.Role.CHECK_BOX, box=(5, 5, 0, 0), actions=None)
    assert read(Node(children=[label, unnamed, flat])) == (
        Control("Recordar", ControlRole.CHECK_BOX, None, actions=0, path=(0, 2)),
    )


def test_a_control_in_an_alert_says_so_and_one_not_sensitive_is_disabled() -> None:
    alert = Node("¿Borrar?", Atspi.Role.ALERT, children=[Node(children=[button("Borrar")])])
    greyed = button("Guardar", states=SHOWN - {Atspi.StateType.SENSITIVE})
    found = read(Node(children=[greyed]), alert)
    assert found == (
        Control(
            "Guardar",
            ControlRole.BUTTON,
            Region(0, 0, 10, 10),
            actions=1,
            path=(0, 0),
            enabled=False,
        ),
        Control(
            "Borrar",
            ControlRole.BUTTON,
            Region(0, 0, 10, 10),
            actions=1,
            path=(1, 0, 0),
            alert=True,
        ),
    )


def test_past_a_bound_the_window_is_too_large() -> None:
    wide = Node(children=[button(f"b{n}") for n in range(5)])
    deep = Node(children=[Node(children=[Node(children=[button("x")])])])
    for root, bounds in ((wide, Bounds(nodes=3)), (deep, Bounds(depth=2))):
        failure = read(root, bounds=bounds)
        assert isinstance(failure, Failure)
        assert failure.message == "the window is too large to read"


GUARDAR = Pressable(42, (0, 1), "Guardar", ControlRole.BUTTON, window="Fixture")


def press(node: Node, control: Pressable = GUARDAR) -> Failure | None:
    return press_node(cast("list[Atspi.Accessible]", [node])[0], control)


def test_a_control_still_what_it_was_is_pressed_by_its_first_action() -> None:
    node = button("Guardar", actions=2)
    assert press(node) is None
    assert node.done == [0]


def test_a_control_that_changed_is_not_pressed() -> None:
    for node, why in (
        (button("Enviar"), "the window changed: the control is gone"),
        (Node("Guardar", Atspi.Role.LINK), "the window changed: the control is gone"),
        (
            button("Guardar", states=frozenset({Atspi.StateType.VISIBLE})),
            "the window changed: the control is gone",
        ),
        (
            button("Guardar", states=SHOWN - {Atspi.StateType.SENSITIVE}),
            "the control is disabled now",
        ),
        (button("Guardar", actions=0), "the control has no action to run"),
        (button("Guardar", takes=False), "the control did not take the action"),
    ):
        failure = press(node)
        assert isinstance(failure, Failure), node
        assert failure.message == why
        assert node.done == ([0] if not node.takes else [])


class Field:
    """A field read back: what it shows on each read, the last one held after."""

    def __init__(self, *shown: str) -> None:
        self.shown: list[str] = list(shown)
        self.reads: int = 0

    def read(self) -> str:
        self.reads += 1
        return self.shown.pop(0) if len(self.shown) > 1 else self.shown[0]


class Clock:
    def __init__(self) -> None:
        self.now: float = 0.0

    def time(self) -> float:
        return self.now

    def pause(self, seconds: float) -> None:
        self.now += seconds


def settle(field: Field, before: str, wanted: str, *, took: bool) -> str | Failure | None:
    clock = Clock()
    return settled(field.read, before, wanted, took=took, clock=clock.time, pause=clock.pause)


def test_a_field_that_shows_its_text_late_is_read_again_not_typed_into() -> None:
    late = Field("", "", "test de prueba")
    assert settle(late, "", "test de prueba", took=True) == ""
    assert late.reads == 3


def test_a_field_that_took_the_text_and_never_shows_it_is_a_failure_not_typed() -> None:
    stuck = Field("")
    failure = settle(stuck, "", "hola", took=True)
    assert isinstance(failure, Failure)
    assert failure.message == "the field took the text but never showed it"
    assert stuck.reads > 2


def test_a_field_that_took_no_text_is_left_to_be_typed_without_waiting() -> None:
    untouched = Field("")
    assert settle(untouched, "", "hola", took=False) is None
    assert untouched.reads == 1


def test_a_field_that_shows_something_else_is_a_failure() -> None:
    failure = settle(Field("holahola"), "", "hola", took=True)
    assert isinstance(failure, Failure)
    assert failure.message == "the field changed its text to something else than was asked"


def test_text_already_there_is_written_at_once() -> None:
    same = Field("hola")
    assert settle(same, "hola", "hola", took=True) == "hola"
    assert same.reads == 1


def text_of(node: object) -> str:
    return cast("Node", node).text


def parented(node: Node) -> Node:
    for child in filter(None, node.children):
        child.parent = node
        _ = parented(child)
    return node


def section(text: str = "", *children: Node, focusable: bool = False) -> Node:
    states = SHOWN | {Atspi.StateType.FOCUSABLE} if focusable else SHOWN
    return Node("", Atspi.Role.SECTION, states=states, text=text, children=list(children))


def test_a_short_text_a_form_shows_in_place_of_a_field_is_a_folded_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(atspi_tree, "_text", text_of)
    recipients = section("", section("Destinatarios"), focusable=True)
    inside_a_button = button(
        "", states=SHOWN | {Atspi.StateType.FOCUSABLE}, children=[section("Enviar")]
    )
    plain = section("", section("Destinatarios"))
    long = section("", section("x" * (atspi_tree.FOLDED_CHARS + 1)), focusable=True)
    form = Node("", Atspi.Role.FORM, children=[recipients, inside_a_button, plain, long])
    outside = section("", section("Fuera"), focusable=True)
    found = read(parented(Node(children=[form, outside])))
    assert found == (
        Control(
            "Destinatarios", ControlRole.FOLDED, Region(0, 0, 10, 10), actions=1, path=(0, 0, 0, 0)
        ),
    )


def test_a_folded_field_is_pressed_only_while_it_is_still_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(atspi_tree, "_text", text_of)
    label = section("Destinatarios")
    _ = parented(section("", label, focusable=True))
    folded = Pressable(42, (0, 0), "Destinatarios", ControlRole.FOLDED, window="Gmail")
    assert press(label, folded) is None
    assert label.done == [0]
    label.text = "Para"
    assert isinstance(press(label, folded), Failure)
