"""A page that only asks whose profile or account to use (D-251)."""

import pytest

from orfeo.domain.controls import Control, ControlRole
from orfeo.domain.page import Page, PlacedControl
from orfeo.domain.picker import Picker, named_in, picker
from orfeo.domain.pressing import ChoiceKind

WHO = "¿Quién está viendo ahora?"
REQUEST = "abre Cineteca y busca Luna Llena"


def placed(
    name: str,
    heading: str = WHO,
    role: ControlRole = ControlRole.BUTTON,
    *,
    enabled: bool = True,
) -> PlacedControl:
    return PlacedControl(Control(name, role, enabled=enabled), heading)


def page(*controls: PlacedControl, left_out: int = 0) -> Page:
    return Page("Cineteca", "cineteca.example", "", controls, left_out)


LOGO = placed("Cineteca", "", ControlRole.LINK)
OLGA, YO = placed("Olga"), placed("Yo")
ADD, MANAGE = placed("Agregar perfil"), placed("Administrar perfiles")


def test_the_names_before_the_control_that_adds_one_are_the_choice() -> None:
    found = picker(page(LOGO, OLGA, YO, ADD, MANAGE), REQUEST)
    assert found == Picker(ChoiceKind.PROFILE, (2, 3))


@pytest.mark.parametrize(
    ("heading", "adds", "kind"),
    [
        ("Who's watching?", "Add Profile", ChoiceKind.PROFILE),
        ("Who\u2019s watching?", "Manage Profiles", ChoiceKind.PROFILE),
        ("Elige tu perfil", "Añadir perfil", ChoiceKind.PROFILE),
        ("Choose a profile", "New profile", ChoiceKind.PROFILE),
        ("Selecciona una cuenta", "Usar otra cuenta", ChoiceKind.ACCOUNT),
        ("Choose an account", "Use another account", ChoiceKind.ACCOUNT),
    ],
)
def test_the_heading_says_what_is_picked(heading: str, adds: str, kind: ChoiceKind) -> None:
    found = picker(page(*(placed(n, heading) for n in ("Olga", "Yo", adds))), REQUEST)
    assert found == Picker(kind, (1, 2))


@pytest.mark.parametrize(
    "shown",
    [
        page(OLGA, YO),
        page(OLGA, ADD),
        page(OLGA, OLGA, ADD),
        page(OLGA, placed("Yo", enabled=False), ADD),
        page(OLGA, placed("Ayuda", role=ControlRole.LINK), ADD),
        page(OLGA, placed("Yo", "Tendencias"), placed("Agregar perfil", "Tendencias")),
        page(*(placed(f"Perfil {n}") for n in range(6)), ADD),
        page(placed("Buscar", "", ControlRole.ENTRY), OLGA, YO, ADD),
        page(OLGA, YO, ADD, left_out=1),
        page(*(placed(n, "Choose an account type") for n in ("Uno", "Dos", "Add account"))),
        page(*(placed(n, "El que está viendo ahora") for n in ("Uno", "Dos", "Agregar perfil"))),
        page(),
    ],
    ids=[
        "nothing adds one",
        "one name",
        "a name twice",
        "a disabled one",
        "another role",
        "another heading",
        "more than can be asked",
        "a field to fill",
        "controls left out",
        "an account type",
        "another question",
        "empty",
    ],
)
def test_any_other_page_is_left_to_the_model(shown: Page) -> None:
    assert picker(shown, REQUEST) is None


@pytest.mark.parametrize(
    "request_",
    ["qué perfiles hay aquí", "agrega un perfil", "delete my profile", "manage accounts"],
)
def test_a_request_about_the_profiles_is_left_to_the_model(request_: str) -> None:
    assert picker(page(OLGA, YO, ADD), request_) is None


def test_a_short_name_is_never_read_in_a_request() -> None:
    assert named_in("entra como Olga", "Olga")
    assert not named_in("abre Netflix y me pones Naruto", "Me")
    assert not named_in("entra como Olga", "Marta")
