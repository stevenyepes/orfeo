"""`atspi_tree.page_under` over the fake accessibles of `test_atspi_tree`: the heading,
the document and the dialog each control sits in (D-246). `tests/e2e/test_page.py` reads
a real browser's."""

from typing import cast

import gi
import pytest

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402  # pyright: ignore[reportMissingModuleSource]

from orfeo.adapters.desktop.atspi_tree import page_under  # noqa: E402
from orfeo.application.ports import Failure  # noqa: E402
from orfeo.domain.controls import Bounds  # noqa: E402
from orfeo.domain.page import NO_FORM, PageRead, page_of  # noqa: E402
from tests.integration.test_atspi_tree import SHOWN, Node, button  # noqa: E402

MODAL = SHOWN | {Atspi.StateType.MODAL}
BUSY = SHOWN | {Atspi.StateType.BUSY}


def heading(name: str) -> Node:
    return Node(name, Atspi.Role.HEADING)


def document(
    address: str,
    *children: Node,
    name: str = "",
    states: frozenset[Atspi.StateType] = SHOWN,
) -> Node:
    return Node(name, Atspi.Role.DOCUMENT_WEB, states, children=list(children), address=address)


def page(*roots: Node, title: str = "", web: bool = True) -> PageRead:
    found = page_or_failure(*roots, title=title, web=web)
    assert isinstance(found, PageRead)
    return found


def page_or_failure(
    *roots: Node, title: str = "", web: bool = True, bounds: Bounds | None = None
) -> PageRead | Failure:
    placed = [((index,), root) for index, root in enumerate(roots)]
    return page_under(
        cast("list[tuple[tuple[int, ...], Atspi.Accessible]]", placed),
        title,
        bounds or Bounds(),
        pid=7,
        web=web,
    )


def headings(read: PageRead) -> list[tuple[str, str]]:
    return [(placed.control.name, placed.heading) for placed in read.controls]


def test_a_control_is_under_the_last_heading_before_it_or_before_what_holds_it() -> None:
    row = Node(children=[Node(children=[button("Naruto")]), button("Dark")])
    section = Node(children=[heading("Seguir viendo"), row, button("Ver todo")])
    body = Node(
        children=[
            button("Menú"),
            heading("Cine"),
            section,
            button("Pie"),
            heading(" "),
            button("x"),
        ]
    )
    assert headings(page(body)) == [
        ("Menú", ""),
        ("Naruto", "Seguir viendo"),
        ("Dark", "Seguir viendo"),
        ("Ver todo", "Seguir viendo"),
        ("Pie", "Cine"),
        ("x", "Cine"),
    ]


def test_a_heading_in_a_wrapper_of_its_own_titles_what_comes_after() -> None:
    body = Node(
        children=[
            heading("Seguir viendo"),
            Node(children=[button("Naruto")]),
            Node(children=[Node(children=[heading("Popular")])]),
            Node(children=[button("Dark")]),
        ]
    )
    assert headings(page(body)) == [("Naruto", "Seguir viendo"), ("Dark", "Popular")]


def test_a_card_keeps_its_heading_to_itself() -> None:
    card = Node(children=[Node(children=[heading("Oferta")]), button("Ver")])
    assert headings(page(Node(children=[heading("Cine"), card, button("Pie")]))) == [
        ("Ver", "Oferta"),
        ("Pie", "Cine"),
    ]


def test_a_heading_in_a_dialog_titles_nothing_outside_it() -> None:
    dialog = Node("Aviso", Atspi.Role.DIALOG, MODAL, children=[heading("Cargando")])
    assert headings(page(Node(children=[dialog, button("Pie")]))) == [("Pie", "")]


def test_a_document_and_a_dialog_begin_under_no_heading() -> None:
    dialog = Node("Quién eres", Atspi.Role.DIALOG, MODAL, children=[button("Bruno")])
    web = document("https://x.test/", button("Inicio"), heading("Popular"), dialog, button("Dark"))
    window = Node(children=[heading("Navegador"), web])
    assert headings(page(window)) == [("Inicio", ""), ("Bruno", ""), ("Dark", "Popular")]


def test_the_pages_controls_are_told_from_the_browsers_and_its_host_read() -> None:
    web = document("https://www.netflix.com/browse?token=s3cret", Node(children=[button("Dark")]))
    read = page(Node(children=[button("Atrás"), web]), title="Netflix")
    assert [(p.control.name, p.in_document) for p in read.controls] == [
        ("Atrás", False),
        ("Dark", True),
    ]
    assert (read.host, read.title, read.pid, read.busy) == ("netflix.com", "Netflix", 7, False)


def test_a_background_tabs_document_is_not_the_page_shown() -> None:
    hidden = document("https://a.test/", states=SHOWN - {Atspi.StateType.SHOWING})
    assert page(Node(children=[hidden, document("https://b.test/")])).host == "b.test"


def test_a_frame_inside_the_page_is_part_of_it_and_never_its_host() -> None:
    frame = document("https://ads.test/", button("Anuncio"), states=BUSY)
    read = page(Node(children=[document("https://b.test/", frame, button("Dark"))]))
    assert (read.host, read.busy) == ("b.test", False)
    assert all(placed.in_document for placed in read.controls)
    assert len(read.controls) == 2


@pytest.mark.parametrize(
    ("title", "host", "kept"),
    [
        ("Banco — Zen", "banco.test", ["Atrás", "Pagar"]),
        ("Otra cosa", "cine.test", ["Atrás", "Dark"]),
    ],
)
def test_of_two_documents_shown_the_one_the_window_is_titled_after_is_read_alone(
    title: str, host: str, kept: list[str]
) -> None:
    beside = document("moz-extension://x/", button("Notas"), name="Notas")
    cine = document("https://cine.test/", button("Dark"), name="Cine")
    dialog = Node("Pago", Atspi.Role.DIALOG, MODAL, children=[button("Pagar")])
    banco = document("https://banco.test/", dialog, name="Banco")
    unnamed = document("https://ads.test/", button("Anuncio"))
    read = page(Node(children=[button("Atrás"), beside, cine, banco, unnamed]), title=title)
    assert read.host == host
    assert [placed.control.name for placed in read.controls] == kept
    assert read.dialog == ("Pago" if host == "banco.test" else "")


def test_a_modal_dialog_marks_what_is_in_it_and_gives_its_name() -> None:
    dialog = Node("Quién eres", Atspi.Role.DIALOG, MODAL, children=[Node(children=[button("A")])])
    read = page(Node(children=[document("https://b.test/", button("Dark"), dialog)]))
    assert read.dialog == "Quién eres"
    assert [(p.control.name, p.in_dialog) for p in read.controls] == [("Dark", False), ("A", True)]


def test_a_dialog_closed_but_still_in_the_page_is_not_open() -> None:
    closed = Node("Quién eres", Atspi.Role.DIALOG, frozenset({Atspi.StateType.MODAL}))
    assert page(Node(children=[document("https://b.test/", closed)])).dialog == ""


def test_a_dialog_open_with_nothing_to_press_is_named() -> None:
    waiting = Node("Cargando", Atspi.Role.DIALOG, MODAL)
    read = page(Node(children=[document("https://b.test/", waiting)]))
    assert (read.dialog, read.modal) == ("Cargando", True)
    unnamed = Node("", Atspi.Role.DIALOG, MODAL)
    assert page(Node(children=[document("https://b.test/", unnamed)])).modal


def test_a_page_with_no_dialog_open_says_so() -> None:
    assert not page(Node(children=[document("https://b.test/", button("Dark"))])).modal


def test_a_dialog_whose_own_box_is_not_shown_is_open_by_what_it_shows() -> None:
    dialog = Node(
        "Cookies",
        Atspi.Role.DIALOG,
        frozenset({Atspi.StateType.MODAL}),
        children=[button("Rechazar")],
    )
    assert page(Node(children=[document("https://b.test/", dialog)])).dialog == "Cookies"


def test_a_page_is_busy_while_it_loads_and_before_it_has_a_document() -> None:
    assert page(Node(children=[document("https://b.test/", states=BUSY)])).busy
    assert page(Node(children=[button("Atrás")])).busy
    assert not page(Node(children=[button("Guardar")]), web=False).busy


def test_a_field_is_a_search_box_when_the_page_declares_it() -> None:
    def field(name: str, *attributes: dict[str, str], role: Atspi.Role = Atspi.Role.ENTRY) -> Node:
        return Node(name, role, attributes=list(attributes))

    read = page(
        Node(
            children=[
                field("Correo", {"tag": "input"}),
                field("Buscar", {"text-input-type": "search"}),
                field("Filtro", {"xml-roles": "textbox searchbox"}),
                field("Tienda", {"text-input-type": "search"}, role=Atspi.Role.COMBO_BOX),
                field("Tarde", {}, {"text-input-type": "search"}),
                field("Nada"),
                Node("Clave", Atspi.Role.PASSWORD_TEXT),
            ]
        )
    )
    assert [placed.control.name for placed in read.controls if placed.search] == [
        "Buscar",
        "Filtro",
        "Tienda",
        "Tarde",
    ]


def test_past_a_bound_the_page_is_too_large() -> None:
    wide = Node(children=[button(f"b{n}") for n in range(5)])
    assert page_or_failure(wide, bounds=Bounds(nodes=3)) == Failure(
        "the window is too large to read"
    )


def form(*children: Node) -> Node:
    return Node("", Atspi.Role.FORM, children=list(children))


def password(name: str = "", states: frozenset[Atspi.StateType] = SHOWN) -> Node:
    return Node(name, Atspi.Role.PASSWORD_TEXT, states)


def forms(read: PageRead) -> dict[str, int | None]:
    return {placed.control.name: placed.form for placed in read.controls}


def test_a_control_is_in_the_innermost_form_around_it() -> None:
    inner = form(button("Dentro"))
    body = Node(children=[button("Fuera"), form(Node(children=[button("A")]), inner), button("B")])
    placed = forms(page(Node(children=[body, form(button("C"))])))
    assert placed["Fuera"] is None
    assert placed["B"] is None
    assert len({placed["A"], placed["Dentro"], placed["C"]} - {None}) == 3


def test_a_form_with_a_name_is_a_landmark_to_gecko() -> None:
    def landmark(role: str, *children: Node) -> Node:
        return Node(
            "Entrar",
            Atspi.Role.LANDMARK,
            children=list(children),
            attributes=[{}, {"xml-roles": role}],
        )

    login = landmark("form", password(), button("A"))
    read = page(Node(children=[login, landmark("navigation", button("B"))]))
    assert read.guarded == {forms(read)["A"]}
    assert forms(read)["B"] is None


def test_a_password_guards_its_form_with_no_name_or_out_of_view_unless_hidden() -> None:
    below = SHOWN - {Atspi.StateType.SHOWING}
    read = page(
        Node(
            children=[
                form(password(), button("A")),
                form(password("Clave", below), button("B")),
                form(password("Clave", frozenset()), button("C")),
                form(Node("CVV", Atspi.Role.ENTRY, below), button("D")),
                form(Node("Correo", Atspi.Role.ENTRY), button("E")),
            ]
        )
    )
    assert read.guarded == {forms(read)[name] for name in "ABD"}
    assert page_of(read, "").guarded == read.guarded


def test_a_password_in_no_form_guards_what_is_in_none() -> None:
    assert page(Node(children=[password(), form(button("A"))])).guarded == {NO_FORM}


def test_a_card_field_in_a_frame_guards_the_form_or_the_page_around_it() -> None:
    def frame() -> Node:
        return document("https://pay.test/", form(Node("CVC", Atspi.Role.ENTRY)))

    read = page(document("https://b.test/", form(frame(), button("Seguir")), button("Fuera")))
    assert forms(read)["Seguir"] in read.guarded
    assert NO_FORM not in read.guarded
    bare = page(document("https://b.test/", frame(), form(button("Seguir"))))
    assert NO_FORM in bare.guarded
    assert forms(bare)["Seguir"] not in bare.guarded


def test_a_password_beside_the_page_shown_guards_nothing() -> None:
    beside = document("https://a.test/", password(), name="Otra")
    read = page(Node(children=[beside, document("https://b.test/", name="Cine")]), title="Cine")
    assert read.guarded == frozenset()
