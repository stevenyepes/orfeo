"""What a plan presses without asking (D-249)."""

from collections.abc import Collection

import pytest

from orfeo.domain.controls import Control, ControlRole
from orfeo.domain.page import NO_FORM, Page, PlacedControl
from orfeo.domain.pressing import Hold, HoldRow, Verdict, plan_press, same_site

FREE = Verdict(Hold.FREE, HoldRow.NONE)
SENDS = Verdict(Hold.LAST, HoldRow.SENDS)
ALERT = Verdict(Hold.LAST, HoldRow.ALERT)
COMMITS = Verdict(Hold.ONCE, HoldRow.COMMITS)
FORM = Verdict(Hold.ONCE, HoldRow.FORM)
ELSEWHERE = Verdict(Hold.ONCE, HoldRow.ELSEWHERE)
HOST = "cine.test"


def placed(
    name: str,
    role: ControlRole = ControlRole.BUTTON,
    *,
    description: str = "",
    alert: bool = False,
    form: int | None = None,
) -> PlacedControl:
    return PlacedControl(Control(name, role, description=description, alert=alert), form=form)


def press(
    control: PlacedControl | str,
    request: str = "",
    *,
    role: ControlRole = ControlRole.BUTTON,
    host: str = HOST,
    home: str = HOST,
    guarded: Collection[int] = (),
    fields: tuple[PlacedControl, ...] = (),
    filled: tuple[str, ...] = (),
) -> Verdict:
    one = placed(control, role) if isinstance(control, str) else control
    page = Page("Cine", host, "", (*fields, one), guarded=frozenset(guarded))
    return plan_press(one, page, request=request, home=home, filled=filled)


# --- sends, deletes, pays, or an alert ----------------------------------------------------


@pytest.mark.parametrize("name", ["Enviar", "Pay now", "Alquilar", "Eli\u200bminar cuenta"])
def test_a_label_that_sends_is_held_and_ends_the_plan_though_it_was_said(name: str) -> None:
    assert press(name, name) == SENDS
    assert press(name, name, role=ControlRole.LINK) == SENDS
    assert press(placed("Seguir", description=name), "") == SENDS


def test_anything_in_an_alert_is_held_and_ends_the_plan() -> None:
    assert press(placed("Cerrar", alert=True)) == ALERT
    assert press(placed("Banco", ControlRole.ROW, alert=True)) == ALERT


def test_a_row_is_content_and_opens() -> None:
    assert press("Banco: pagar la tarjeta y aceptar", role=ControlRole.ROW) == FREE


# --- commits ------------------------------------------------------------------------------

COMMITMENTS = [
    ("Seguir", "sigue a Ana"),
    ("Seguir a Fernando", "follow him"),
    ("Seguir Fernando", "sigue a Fernando"),
    ("Follow @ana", "dale a seguir"),
    ("Dejar de seguir", "deja de seguirla"),
    ("Siguiendo", "unfollow her"),
    ("Suscribirse", "suscríbeme al canal"),
    ("Subscribe", "suscríbete"),
    ("Subscribed", "cancela mi suscripción"),
    ("Unirse", "únete a la reunión"),
    ("Join now", "quiero unirme"),
    ("Me gusta", "dale like"),
    ("Like", "dale me gusta"),
    ("like this video along with 1,234 others", "dale un me gusta al vídeo"),
    ("123 Likes. Like", "like this post"),
    ("No me gusta", "dale no me gusta"),
    ("Compartir", "comparte ese vídeo"),
    ("Share", "compártelo con Ana"),
    ("Responder", "respóndele que sí"),
    ("5 Replies. Reply", "contéstale"),
    ("Aceptar todo", "acepta las cookies"),
    ("Accept all", "acepta las cookies"),
    ("Agree and continue", "accept the terms"),
    ("Permitir", "allow it"),
    ("Allow notifications", "permite las notificaciones"),
    ("Cerrar sesión", "cierra mi sesión"),
    ("Log out", "cierra la sesión"),
    ("Sign out", "log me out"),
]


@pytest.mark.parametrize(("name", "said"), COMMITMENTS)
def test_a_label_that_commits_is_held_once_unless_the_request_says_it(name: str, said: str) -> None:
    assert press(name, "abre cine y pon naruto") == COMMITS
    assert press(name, said) == FREE


@pytest.mark.parametrize(
    "name",
    [
        "Seguir viendo",
        "Seguir leyendo",
        "Sigue escuchando",
        "Continue watching",
        "Continuar",
        "Siguiente",
        "Compartido conmigo",
        "Shared with me",
        "Share price",
        "Continuar sin aceptar",
        "Continue without accepting",
        "Don't allow",
        "View 3 more replies",
        "Hide reply",
        "Suscripciones",
        "Something like this",
        "Reproducir",
        "Rechazar todo",
        "Aceptar solo las necesarias",
        "Accept only essential cookies",
    ],
)
def test_a_label_that_only_starts_alike_or_turns_one_down_is_free(name: str) -> None:
    assert press(name) == FREE


def test_what_goes_on_does_not_hide_what_commits_beside_it() -> None:
    assert press("Seguir viendo y suscribirse") == COMMITS
    assert press("Seguir viendo y suscribirse", "suscríbeme") == FREE


@pytest.mark.parametrize("name", ["Someone Like You", "Learning to Share", "Cómo seguir una dieta"])
def test_a_link_s_title_commits_to_nothing(name: str) -> None:
    assert press(name, role=ControlRole.LINK) == FREE


@pytest.mark.parametrize(
    "name", ["Follow Ana", "Haz clic para compartir en Facebook", "Mi cuenta: cerrar sesión"]
)
def test_a_link_that_commits_is_held(name: str) -> None:
    assert press(name, role=ControlRole.LINK) == COMMITS


@pytest.mark.parametrize(
    "name",
    [
        "Sus\u200bcribirse",
        "SUSCRI\u00adBIRSE",
        "S\u0301uscribirse",
        "Cerrar\u2003\n sesión",
        "Log_out",
        "\uff21ccept",
        "Ac\ufe0fcept",
        "Acc\u3164ept",
    ],
)
def test_no_spelling_hides_what_a_label_says(name: str) -> None:
    assert press(name) == COMMITS


def test_a_description_commits_as_the_name_does() -> None:
    assert press(placed("+", description="Seguir a Ana")) == COMMITS


@pytest.mark.parametrize(
    ("name", "request_"),
    [
        ("Seguir", "sigue viendo naruto"),
        ("Seguir", "dale a seguir viendo"),
        ("Seguir", "sigue a la siguiente página"),
        ("Seguir", "deja de seguir a Ana"),
        ("Siguiendo", "sigue a Ana"),
        ("Like", "play something like Naruto"),
        ("Like", "I'd like to watch Naruto"),
        ("Me gusta", "pon la serie que más me gusta"),
        ("Me gusta", "pon algo que me encanta"),
        ("Me gusta", "dale no me gusta"),
        ("Aceptar", "entra sin aceptar las cookies"),
        ("Accept all", "don't accept the cookies"),
        ("Aceptar todo", "no quiero aceptar nada"),
        ("Compartir", "busca cómo compartir carpetas"),
        ("Aceptar y suscribirse", "acepta las cookies"),
    ],
)
def test_a_request_that_says_something_else_leaves_it_held(name: str, request_: str) -> None:
    assert press(name, request_) == COMMITS


def test_an_answer_counts_as_said() -> None:
    assert press("Me gusta", "abre el vídeo\nme gusta") == FREE


# --- forms --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [
        ControlRole.BUTTON,
        ControlRole.TOGGLE,
        ControlRole.CHECK_BOX,
        ControlRole.RADIO,
        ControlRole.MENU_ITEM,
    ],
)
def test_what_acts_as_a_button_is_held_in_a_guarded_form_and_on_another_site(
    role: ControlRole,
) -> None:
    assert press(placed("Continuar", role, form=1), guarded={1}) == FORM
    assert press("Continuar", role=role, host="otra.test") == ELSEWHERE


@pytest.mark.parametrize(
    "role", [ControlRole.LINK, ControlRole.TAB, ControlRole.MENU, ControlRole.LIST_ITEM]
)
def test_what_goes_somewhere_is_free_in_a_form_and_on_another_site(role: ControlRole) -> None:
    link = placed("Ayuda", role, form=1)
    assert press(link, guarded={1}, host="otra.test") == FREE


def test_a_button_in_another_form_is_free() -> None:
    assert press(placed("Continuar", form=2), guarded={1, NO_FORM}) == FREE
    assert press("Continuar", guarded={1}) == FREE


def test_a_button_in_no_form_is_held_when_the_password_is_in_none() -> None:
    assert press("Continuar", guarded={NO_FORM}) == FORM


def test_a_button_in_the_form_the_plan_filled_is_held() -> None:
    subject = placed("Asunto", ControlRole.ENTRY, form=1)
    formless = placed("Asunto", ControlRole.ENTRY)
    assert press(placed("Listo", form=1), fields=(subject,), filled=("Asunto",)) == FORM
    assert press(placed("Listo", form=2), fields=(subject,), filled=("Asunto",)) == FREE
    assert press(placed("Listo", form=1), fields=(subject,)) == FREE
    assert press("Listo", fields=(formless,), filled=("Asunto",)) == FORM
    assert press("Listo", fields=(subject,), filled=("Asunto",)) == FREE


def test_what_it_commits_to_is_said_before_the_form_it_is_in() -> None:
    assert press(placed("Aceptar", form=1), guarded={1}) == COMMITS
    assert press(placed("Aceptar", form=1), "acepta", guarded={1}) == FORM


# --- another site -------------------------------------------------------------------------


def test_a_button_is_held_off_the_site_the_plan_opened() -> None:
    assert press("Continuar", host="") == ELSEWHERE
    assert press("Continuar", host="otra.test", home="") == FREE
    assert press("Continuar", host="ver.cine.test") == FREE


@pytest.mark.parametrize(
    ("host", "other", "same"),
    [
        ("netflix.com", "netflix.com", True),
        ("help.netflix.com", "netflix.com", True),
        ("notnetflix.com", "netflix.com", False),
        ("netflix.com.evil.test", "netflix.com", False),
        ("co.uk", "bank.co.uk", False),
        ("com.co", "banco.com.co", False),
        ("com", "netflix.com", False),
        ("github.io", "ana.github.io", False),
        ("127.0.0.1", "0.0.1", False),
        ("a.github.io", "b.github.io", False),
        ("", "netflix.com", False),
        ("localhost", "localhost", True),
        ("shop.bank.co.uk", "bank.co.uk", True),
    ],
)
def test_one_site_is_a_host_and_what_is_under_it_never_a_shared_suffix(
    host: str, other: str, same: bool
) -> None:
    assert same_site(host, other) is same
    assert same_site(other, host) is same
