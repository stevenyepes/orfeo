"""The held form (D-226, F1b): a field named first, then its value; the fields filled,
said by name; and the presses that end a form."""

from datetime import UTC, datetime, timedelta

import pytest

from orfeo.domain.controls import (
    Control,
    ControlRole,
    FieldSaid,
    Pressable,
    field_said,
    find_fields,
    find_folded,
    spoken_address,
    submits,
)
from orfeo.domain.errors import FormError
from orfeo.domain.forms import FORM_WINDOW, HeldForm, OfferedFields, filled_names_text
from orfeo.domain.language import Language

AT = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
SUBJECT = Control("Asunto", ControlRole.ENTRY, editable=True)
BODY = Control("Cuerpo del mensaje", ControlRole.TEXT, editable=True)
TO = Control("Para destinatarios", ControlRole.COMBO_BOX, editable=True)
SEARCH_BUTTON = Control("Buscar", ControlRole.BUTTON)
FIELDS = (SUBJECT, BODY, TO, SEARCH_BUTTON)


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("asunto prueba desde Orfeo", FieldSaid("asunto", "prueba desde Orfeo")),
        ("Asunto: Prueba desde Orfeo.", FieldSaid("Asunto", "Prueba desde Orfeo")),
        ("Asunto, prueba.", FieldSaid("Asunto", "prueba")),
        ("el mensaje hola, llego tarde", FieldSaid("el mensaje", "hola, llego tarde")),
        ("cuerpo del mensaje hola", FieldSaid("cuerpo del mensaje", "hola")),
        ("para ana@example.com", FieldSaid("para", "ana@example.com")),
        ("asunto ya voy...", FieldSaid("asunto", "ya voy...")),
    ],
)
def test_a_field_named_first_then_its_value(text: str, said: FieldSaid) -> None:
    assert field_said(text, Language.ES, FIELDS) == said


@pytest.mark.parametrize(
    "text",
    [
        "asunto",
        "prueba en el asunto",
        "asu prueba",
        "buscar gatos",
        "abre el navegador",
    ],
)
def test_words_that_name_no_field_first_are_none(text: str) -> None:
    assert field_said(text, Language.ES, FIELDS) is None


def test_the_longest_name_said_wins() -> None:
    message = Control("Mensaje", ControlRole.TEXT, editable=True)
    said = field_said(
        "mensaje nuevo hola", Language.ES, (message, Control("Mensaje nuevo", ControlRole.ENTRY))
    )
    assert said == FieldSaid("mensaje nuevo", "hola")


def test_a_form_is_renewed_and_keeps_each_field_filled_once() -> None:
    form = HeldForm(42, AT, Language.ES)
    later = AT + timedelta(minutes=1)
    used = form.used(AT, "Asunto").used(later, "Mensaje").used(later, "Asunto")
    assert used == HeldForm(42, later, Language.ES, ("Asunto", "Mensaje"))
    assert used.current(later + FORM_WINDOW - timedelta(seconds=1))
    assert not used.current(later + FORM_WINDOW)


def test_a_form_needs_a_process_and_each_field_once() -> None:
    with pytest.raises(FormError):
        HeldForm(0, AT, Language.ES)
    with pytest.raises(FormError):
        HeldForm(42, AT, Language.ES, ("Asunto", "Asunto"))


@pytest.mark.parametrize(
    ("filled", "language", "text"),
    [
        (("Asunto",), Language.ES, "Has rellenado «Asunto»."),
        (("Asunto", "Para", "Mensaje"), Language.ES, "Has rellenado «Asunto», «Para» y «Mensaje»."),
        (("Subject", "Body"), Language.EN, "You filled “Subject” and “Body”."),
        ((), Language.ES, "Aún no has rellenado ningún campo."),
    ],
)
def test_the_fields_filled_are_said_by_name(
    filled: tuple[str, ...], language: Language, text: str
) -> None:
    assert filled_names_text(HeldForm(42, AT, language, filled), language) == text


def test_with_no_form_held_it_says_so() -> None:
    assert filled_names_text(None, Language.EN) == "You aren't filling in a form."


@pytest.mark.parametrize(
    ("name", "private", "ends"),
    [
        ("Enviar", False, True),
        ("Send", False, True),
        ("Redactar", False, False),
        ("Enviar a Ana", True, False),
    ],
)
def test_a_press_that_sends_ends_the_form(name: str, *, private: bool, ends: bool) -> None:
    control = Pressable(42, (0, 1), name, ControlRole.BUTTON, private=private)
    assert submits(control) is ends


def test_a_choice_of_fields_needs_two_and_numbers_them_from_one() -> None:
    first = Pressable(7, (0, 1), "Cuerpo del mensaje", ControlRole.TEXT)
    second = Pressable(7, (0, 2), "Describe tu mensaje", ControlRole.ENTRY)
    with pytest.raises(FormError):
        _ = OfferedFields((first,), "hola", append=False, at=AT)
    offered = OfferedFields((first, second), "hola", append=False, at=AT)
    assert (offered.numbered(1), offered.numbered(2), offered.numbered(0)) == (first, second, None)
    assert "hola" not in repr(offered)


def test_a_folded_field_is_found_by_name_but_never_one_that_sends() -> None:
    to = Control("Destinatarios", ControlRole.FOLDED, actions=1)
    send = Control("Enviar", ControlRole.FOLDED, actions=1)
    button = Control("Destinatarios", ControlRole.BUTTON, actions=1)
    shown = (to, send, button)
    assert find_folded("destinatarios", Language.ES, shown) == (to,)
    assert find_folded("enviar", Language.ES, shown) == ()
    assert field_said("enviar ya", Language.ES, shown) is None
    assert field_said("destinatarios ana", Language.ES, shown) == FieldSaid("destinatarios", "ana")


@pytest.mark.parametrize(
    ("said", "language", "typed"),
    [
        ("delcampo arroba example punto com", Language.ES, "delcampo@example.com"),
        ("Del Campo arroba Example punto com", Language.ES, "delcampo@example.com"),
        (
            "juan punto perez arroba empresa punto com punto co",
            Language.ES,
            "juan.perez@empresa.com.co",
        ),
        (
            "escríbele a ana arroba example punto com mañana",
            Language.ES,
            "escríbele a ana@example.com mañana",
        ),
        ("ana arroba example.com", Language.ES, "ana@example.com"),
        ("ana at example dot com", Language.EN, "ana@example.com"),
        ("john underscore doe at mail dot org", Language.EN, "john_doe@mail.org"),
        ("nos vemos arroba la una", Language.ES, "nos vemos arroba la una"),
        ("arroba gmail punto com", Language.ES, "arroba gmail punto com"),
        ("ana arroba", Language.ES, "ana arroba"),
        ("meet at noon", Language.EN, "meet at noon"),
        ("Marta", Language.ES, "Marta"),
    ],
)
def test_a_mail_address_said_aloud_is_written_as_one(
    said: str, language: Language, typed: str
) -> None:
    assert spoken_address(said, language) == typed


def test_the_recipients_are_named_by_what_the_screen_shows_beside_them() -> None:
    to = Control("Destinatarios", ControlRole.COMBO_BOX, editable=True)
    subject = Control("Asunto", ControlRole.ENTRY, editable=True)
    assert find_fields("para", Language.ES, (to, subject)) == (to,)
    assert field_said("Para Marta", Language.ES, (to, subject)) == FieldSaid("Para", "Marta")
    english = Control("Recipients", ControlRole.COMBO_BOX, editable=True)
    assert field_said("To ana", Language.EN, (english,)) == FieldSaid("To", "ana")
    called = Control("Para", ControlRole.ENTRY, editable=True)
    assert find_fields("para", Language.ES, (to, called)) == (called,)
    folded_to = Control("Destinatarios", ControlRole.FOLDED, actions=1)
    assert find_folded("para", Language.ES, (folded_to,)) == (folded_to,)
