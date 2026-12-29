import pytest

from orfeo.domain.controls import Control, ControlRole, Seen
from orfeo.domain.errors import ScreenError
from orfeo.domain.screen import Region
from orfeo.domain.window import MAX_FIELDS, MAX_NAME, WindowFields, window_fields

WINDOW = Region(0, 0, 800, 600)


def field(
    name: str, role: ControlRole = ControlRole.ENTRY, *, enabled: bool = True, editable: bool = True
) -> Control:
    return Control(name, role, enabled=enabled, editable=editable)


def test_the_fields_told_are_those_a_fill_may_type_into_each_once() -> None:
    controls = (
        field("Asunto"),
        field("Cuerpo  del mensaje", ControlRole.TEXT),
        field("Contraseña", ControlRole.PASSWORD),
        field("Apagado", enabled=False),
        field("Solo lectura", editable=False),
        Control("Enviar", ControlRole.BUTTON, actions=1),
        Control("Destinatarios", ControlRole.FOLDED, actions=1),
        Control("Enviar ya", ControlRole.FOLDED, actions=1),
        field("Asunto"),
        field("x" * (MAX_NAME + 1)),
    )
    seen = Seen(WINDOW, "  Redactar -\n Gmail ", controls)
    assert window_fields(seen) == WindowFields(
        "Redactar - Gmail", ("Asunto", "Cuerpo del mensaje", "Destinatarios")
    )


def test_a_window_without_fields_tells_nothing_and_many_are_cut() -> None:
    assert window_fields(Seen(WINDOW, "Kitty", (Control("OK", ControlRole.BUTTON),))) is None
    many = tuple(field(f"Campo {n}") for n in range(MAX_FIELDS + 3))
    told = window_fields(Seen(WINDOW, "Form", many))
    assert told is not None
    assert len(told.names) == MAX_FIELDS


def test_a_window_is_told_one_to_fifteen_names_each_once() -> None:
    for names in ((), ("A", "A"), tuple(str(n) for n in range(MAX_FIELDS + 1))):
        with pytest.raises(ScreenError):
            _ = WindowFields("x", names)
