from dataclasses import replace

import pytest

from orfeo.domain.controls import (
    Control,
    ControlRole,
    Ordinal,
    Pointed,
    Pressable,
    Seen,
    filled_detail,
    filled_text,
    find_controls,
    find_fields,
    joined,
    kept_as,
    nothing_named_text,
    nth_in_list,
    ordinal_of,
    picked_controls,
    place_in_list,
    pointed,
    pointed_text,
    press_held,
    press_question,
    press_summary,
    pressable,
    pressed_text,
    short,
    target_of,
    where,
)
from orfeo.domain.errors import ScreenError
from orfeo.domain.language import Language
from orfeo.domain.screen import Region

WINDOW = Region(200, 100, 600, 300)
SAVE = Control("Guardar", ControlRole.BUTTON, Region(10, 10, 80, 30), actions=1)
PDF = Control("Exportar PDF", ControlRole.BUTTON, Region(100, 10, 120, 30), actions=1)
PNG = Control("Exportar PNG", ControlRole.BUTTON, Region(230, 10, 120, 30), actions=1)
REMEMBER = Control("Recordar sesión", ControlRole.CHECK_BOX, Region(10, 250, 150, 30))
MENU_SAVE = Control("Guardar", ControlRole.MENU_ITEM, Region(10, 50, 80, 20), actions=1)
CONTROLS = (SAVE, PDF, PNG, REMEMBER)


def test_an_exact_name_wins_over_a_longer_one_that_holds_it() -> None:
    longer = Control("Guardar como", ControlRole.BUTTON, Region(0, 0, 10, 10))
    assert find_controls("Guardar", Language.ES, (longer, SAVE)) == (SAVE,)


def test_all_the_words_match_every_control_that_has_them_in_tree_order() -> None:
    assert find_controls("Exportar", Language.ES, CONTROLS) == (PDF, PNG)


def test_case_accents_and_punctuation_do_not_matter() -> None:
    assert find_controls("¿recordar SESION?", Language.ES, CONTROLS) == (REMEMBER,)


def test_a_prefix_matches_when_no_word_does() -> None:
    assert find_controls("record", Language.EN, CONTROLS) == (REMEMBER,)


def test_the_description_counts_for_all_words() -> None:
    gear = Control("⚙", ControlRole.BUTTON, description="Preferencias de la cuenta")
    assert find_controls("preferencias", Language.ES, (SAVE, gear)) == (gear,)


def test_nothing_matches_a_name_nobody_carries() -> None:
    assert find_controls("Imprimir", Language.ES, CONTROLS) == ()


def test_a_target_of_role_words_alone_matches_nothing() -> None:
    assert find_controls("el", Language.ES, CONTROLS) == ()


@pytest.mark.parametrize(
    ("said", "language", "words", "role"),
    [
        ("el botón de guardar", Language.ES, "guardar", ControlRole.BUTTON),
        ("la casilla de recordar", Language.ES, "recordar", ControlRole.CHECK_BOX),
        ("the Export button", Language.EN, "export", ControlRole.BUTTON),
        ("the settings menu", Language.EN, "settings", ControlRole.MENU),
        ("Guardar", Language.ES, "guardar", None),
    ],
)
def test_a_role_word_and_its_articles_are_not_part_of_the_name(
    said: str, language: Language, words: str, role: ControlRole | None
) -> None:
    target = target_of(said, language)
    assert target.words == words
    assert (role in target.roles) if role else not target.roles


def test_a_name_that_is_only_a_role_word_is_kept() -> None:
    assert target_of("el menú", Language.ES).words == "menu"


def test_a_role_word_narrows_to_controls_of_that_role() -> None:
    controls = (MENU_SAVE, SAVE)
    assert find_controls("el botón Guardar", Language.ES, controls) == (SAVE,)
    assert find_controls("Guardar", Language.ES, controls) == (MENU_SAVE, SAVE)


def test_a_role_no_match_has_is_ignored() -> None:
    assert find_controls("la pestaña Guardar", Language.ES, (SAVE,)) == (SAVE,)


def test_pointed_boxes_are_offset_by_the_window_and_one_is_labelled_by_its_name() -> None:
    assert pointed((SAVE,), WINDOW, "guardar") == Pointed("Guardar", (Region(210, 110, 80, 30),))


def test_several_are_labelled_by_what_was_said() -> None:
    shown = pointed((PDF, PNG), WINDOW, " Exportar ")
    assert shown == Pointed("Exportar", (Region(300, 110, 120, 30), Region(430, 110, 120, 30)))


def test_a_control_without_a_box_is_not_pointed_at() -> None:
    boxless = Control("Ayuda", ControlRole.BUTTON)
    assert pointed((boxless,), WINDOW, "Ayuda") is None
    assert pointed((boxless, SAVE), WINDOW, "x") == Pointed("x", (Region(210, 110, 80, 30),))


def test_nothing_is_pointed_at_without_a_box() -> None:
    with pytest.raises(ScreenError):
        _ = Pointed("x", ())


@pytest.mark.parametrize(
    ("box", "es", "en"),
    [
        (Region(0, 0, 50, 20), "arriba a la izquierda", "top left"),
        (Region(275, 140, 50, 20), "en el centro", "center"),
        (Region(550, 280, 50, 20), "abajo a la derecha", "bottom right"),
        (Region(275, 0, 50, 20), "arriba", "top"),
        (Region(-40, 140, 50, 20), "a la izquierda", "left"),
        (Region(700, 500, 50, 20), "abajo a la derecha", "bottom right"),
    ],
)
def test_where_is_said_in_thirds_of_the_window(box: Region, es: str, en: str) -> None:
    window = Region(0, 0, 600, 300)
    assert where(box, window, Language.ES) == es
    assert where(box, window, Language.EN) == en


def test_one_found_is_named_with_where_it_is() -> None:
    assert pointed_text((SAVE,), WINDOW, Language.ES) == "Guardar, arriba a la izquierda."
    assert pointed_text((SAVE,), WINDOW, Language.EN) == "Guardar, top left."


def test_one_found_without_a_box_is_said_to_be_there() -> None:
    boxless = Control("Ayuda", ControlRole.BUTTON)
    assert "no sé dónde" in pointed_text((boxless,), WINDOW, Language.ES)


def test_several_found_are_numbered() -> None:
    assert pointed_text((PDF, PNG), WINDOW, Language.ES) == (
        "Hay 2: 1 Exportar PDF, 2 Exportar PNG."
    )


def test_nothing_named_repeats_what_was_said() -> None:
    assert nothing_named_text(" Imprimir ", Language.ES) == "Nada en pantalla se llama «Imprimir»."
    assert "“Print”" in nothing_named_text("Print", Language.EN)


@pytest.mark.parametrize(("name", "actions"), [(" ", 0), ("Guardar", -1)])
def test_a_control_needs_a_name_and_a_count_of_actions(name: str, actions: int) -> None:
    with pytest.raises(ScreenError):
        _ = Control(name, ControlRole.BUTTON, actions=actions)


# --- G1: pressing (D-223) --------------------------------------------------------------


def press_of(name: str, description: str = "", *, alert: bool = False) -> Pressable:
    return Pressable(42, (0, 3), name, ControlRole.BUTTON, description, "Fixture", alert=alert)


@pytest.mark.parametrize(
    "name",
    [
        "Enviar",
        "Envía",
        "enviarlo",
        "Eliminar cuenta",
        "Borrar",
        "Pagar ahora",
        "Comprar",
        "Confirmar pedido",
        "Publicar",
        "Desinstalar",
        "Descartar borrador",
        "Hacer pedido",
        "Send",
        "Submit",
        "Delete",
        "Move to trash and remove",
        "Buy now",
        "Checkout",
        "Check out",
        "Place order",
        "Publish",
        "Uninstall",
        "Discard",
        "Empty Trash",
        "Reset",
        "Alquilar",
        "Alquila por 3,99 €",
        "Alquilarla",
        "Reservar",
        "Reserva ahora",
        "Donar",
        "Haz clic para donar",
        "Rent",
        "Rent HD",
        "Book",
        "Book now",
        "Click to book",
        "Reserve a table",
        "Donate",
        "Pa\u200bgar",
        "Com\u00adprar",
        "Bu\u034fy\u00a0now",
        "\uff30\uff41\uff59",
        "eliminar_todo",
    ],
)
def test_a_press_that_sends_deletes_pays_or_the_like_is_held(name: str) -> None:
    assert press_held(press_of(name), hands_free=False)


@pytest.mark.parametrize(
    "name",
    [
        "Guardar",
        "Compartir",
        "Página siguiente",
        "Sender info",
        "Paypal",
        "Ayuda",
        "Bookmarks",
        "Facebook",
        "Notebook",
        "Comic book",
        "The Book of Boba Fett",
        "Book 2",
        "current",
        "Parent",
        "For rent",
        "Alquileres",
        "Reservas",
        "Donante",
    ],
)
def test_a_plain_press_is_not_held(name: str) -> None:
    assert not press_held(press_of(name), hands_free=False)


def test_the_description_an_alert_or_the_wake_word_holds_it_too() -> None:
    assert press_held(press_of("Aceptar", "Borra el archivo para siempre"), hands_free=False)
    assert press_held(press_of("Aceptar", alert=True), hands_free=False)
    assert press_held(press_of("Guardar"), hands_free=True)


def test_the_question_names_the_role_the_label_and_the_window() -> None:
    assert (
        press_question(press_of("Enviar"), Language.ES) == "¿Pulso el botón «Enviar» en «Fixture»?"
    )
    assert press_question(press_of("Send"), Language.EN) == "Press the “Send” button in “Fixture”?"
    untitled = Pressable(42, (0,), "Recordar", ControlRole.CHECK_BOX)
    assert press_question(untitled, Language.ES) == "¿Pulso la casilla «Recordar»?"


def test_the_summary_for_the_history_leaves_the_window_out() -> None:
    assert press_summary(press_of("Enviar")) == "press button 'Enviar'"


def test_a_control_seen_with_its_process_and_place_can_be_pressed() -> None:
    placed = Control("Enviar", ControlRole.BUTTON, actions=1, path=(0, 3), alert=True)
    seen = Seen(WINDOW, "Fixture", (placed,), pid=42)
    assert pressable(seen, placed) == press_of("Enviar", alert=True)
    assert pressable(Seen(WINDOW, "Fixture", (placed,)), placed) is None
    assert pressable(seen, SAVE) is None


@pytest.mark.parametrize(
    ("pid", "path", "name"), [(0, (1,), "Enviar"), (4, (), "Enviar"), (4, (1,), " ")]
)
def test_a_control_to_press_needs_a_process_a_place_and_a_name(
    pid: int, path: tuple[int, ...], name: str
) -> None:
    with pytest.raises(ScreenError):
        _ = Pressable(pid, path, name, ControlRole.BUTTON)


@pytest.mark.parametrize(
    ("said", "name"),
    [
        ("unirme", "Unirse a este canal"),
        ("en unirme", "Unirse a este canal"),
        ("suscribirme", "Suscribirse"),
        ("unirse", "Unirme"),
    ],
)
def test_an_infinitive_said_with_another_clitic_still_finds_the_control(
    said: str, name: str
) -> None:
    control = Control(name, ControlRole.BUTTON, actions=1)
    other = Control("Universo", ControlRole.LINK, actions=1)
    assert find_controls(said, Language.ES, (other, control)) == (control,)


def test_a_clitic_is_left_off_only_after_an_infinitive() -> None:
    nombre = Control("Nombre", ControlRole.ENTRY, actions=1)
    assert find_controls("nos", Language.ES, (nombre,)) == ()


# --- G1b: a place in a list (D-225) ----------------------------------------------------


@pytest.mark.parametrize(
    ("said", "language", "n"),
    [
        ("el primer correo", Language.ES, 1),
        ("la tercera", Language.ES, 3),
        ("el Último", Language.ES, -1),
        ("el penúltimo mensaje", Language.ES, -2),
        ("el número 3", Language.ES, 3),
        ("el correo 12", Language.ES, 12),
        ("el correo número dos", Language.ES, 2),
        ("el primero de la lista", Language.ES, 1),
        ("the first email", Language.EN, 1),
        ("the last one", Language.EN, -1),
        ("number 3", Language.EN, 3),
        ("the second to last row", Language.EN, -2),
    ],
)
def test_a_place_in_a_list_is_read_in_both_languages(said: str, language: Language, n: int) -> None:
    assert ordinal_of(said, language) == Ordinal(n)


@pytest.mark.parametrize(
    "said", ["Primera página", "Compartir", "Guardar 2", "el 0", "el correo de Ana"]
)
def test_anything_but_a_whole_place_is_no_place(said: str) -> None:
    assert ordinal_of(said, Language.ES) is None


def row(name: str, parent: int, y: int, index: int) -> Control:
    return Control(name, ControlRole.ROW, Region(0, y, 100, 20), actions=1, path=(0, parent, index))


# Tree order is not screen order: the rows are ordered by their boxes.
MAIL_ROWS = (row("Ana", 5, 40, 0), row("Luis", 5, 0, 1), row("Banco", 5, 20, 2))
SIDEBAR = (
    Control("Recibidos", ControlRole.LIST_ITEM, Region(0, 0, 50, 20), actions=1, path=(0, 1, 0)),
    Control("Enviados", ControlRole.LIST_ITEM, Region(0, 20, 50, 20), actions=1, path=(0, 1, 1)),
)
SCREEN = (SAVE, *SIDEBAR, *MAIL_ROWS)


def test_a_place_picks_in_the_longest_list_top_to_bottom() -> None:
    assert nth_in_list(Ordinal(1), SCREEN) == MAIL_ROWS[1]
    assert nth_in_list(Ordinal(-1), SCREEN) == MAIL_ROWS[0]
    assert nth_in_list(Ordinal(4), SCREEN) == 3
    assert nth_in_list(Ordinal(1), (SAVE,)) == 0
    assert place_in_list(MAIL_ROWS[2], SCREEN) == (2, 3)
    assert place_in_list(SAVE, SCREEN) is None


def test_a_control_named_exactly_wins_over_a_place_and_a_missing_list_is_told() -> None:
    page = Control("3", ControlRole.LINK, actions=1, path=(0, 9))
    assert picked_controls("el 3", Language.ES, (page, *MAIL_ROWS)) == (page,)
    assert picked_controls("el segundo", Language.ES, SCREEN) == (MAIL_ROWS[2],)
    assert picked_controls("el quinto", Language.ES, SCREEN) == 3
    assert picked_controls("el quinto", Language.ES, (SAVE,)) == 0
    assert picked_controls("Guardar", Language.ES, SCREEN) == (SAVE,)


def test_a_row_is_said_and_kept_by_its_place_never_its_text() -> None:
    seen = Seen(WINDOW, "Gmail", SCREEN, pid=42)
    mail = pressable(seen, MAIL_ROWS[2])
    assert mail is not None
    assert (kept_as(mail), pressed_text(mail, Language.ES)) == ("row 2 of 3", "Pulsé el 2 de 3.")
    assert "Banco" not in press_summary(mail)
    assert press_question(mail, Language.ES) == "¿Pulso el 2 de 3, «Banco»?"


def test_a_list_item_is_named_unless_picked_by_its_place() -> None:
    seen = Seen(WINDOW, "Gmail", SCREEN, pid=42)
    named = pressable(seen, SIDEBAR[1])
    placed = pressable(seen, SIDEBAR[1], by_place=True)
    assert named is not None
    assert placed is not None
    assert kept_as(named) == "list item 'Enviados'"
    assert kept_as(placed) == "list item 2 of 2"


def test_a_rows_text_never_holds_the_press_but_the_wake_word_does() -> None:
    bill = Pressable(42, (0, 5, 2), "Banco: pagar la tarjeta", ControlRole.ROW, private=True)
    assert not press_held(bill, hands_free=False)
    assert press_held(bill, hands_free=True)


def test_a_long_name_is_cut_at_a_word() -> None:
    line = "no leída, Alertas y Notificaciones, 16:11, ¡Listo! Todo salió bien con tu pago"
    assert short(line) == "no leída, Alertas y Notificaciones, 16:11, ¡Listo! Todo…"
    assert short("Guardar") == "Guardar"


# --- Fields of a form (D-226) ---------------------------------------------------------


def test_a_field_is_found_among_fields_never_a_button_of_its_name() -> None:
    subject = Control("Asunto", ControlRole.TEXT, editable=True)
    heading = Control("Asunto", ControlRole.BUTTON, actions=1)
    body = Control("Cuerpo del mensaje", ControlRole.TEXT, editable=True)
    hidden = Control("Contraseña", ControlRole.PASSWORD, editable=True)
    controls = (heading, subject, body, hidden)
    assert find_fields("el asunto", Language.ES, controls) == (subject,)
    assert find_fields("mensaje", Language.ES, controls) == (body,)
    assert find_fields("el campo de contraseña", Language.ES, controls) == (hidden,)
    english = Control("Message body", ControlRole.TEXT, editable=True)
    assert find_fields("the body field", Language.EN, (english,)) == (english,)
    assert find_fields("guardar", Language.ES, controls) == ()


def test_appended_text_gets_one_space_between() -> None:
    assert joined("", "Hola") == "Hola"
    assert joined("Hola", "Ana") == "Hola Ana"
    assert joined("Hola ", "Ana") == "Hola Ana"
    assert joined("Hola\n", "Ana") == "Hola\nAna"


def test_a_filled_field_is_said_by_its_name_in_each_language() -> None:
    field = Pressable(7, (0, 1), "Subject", ControlRole.TEXT)
    assert filled_text(field, Language.EN, appended=False) == "Filled “Subject”."
    assert filled_text(field, Language.EN, appended=True) == "Added to “Subject”."
    assert filled_detail(field, appended=True) == "appended to text 'Subject'"


def test_a_held_press_is_asked_with_nothing_hidden_in_its_label() -> None:
    disguised = replace(press_of("Gua\u202erdar\u200b» y nada más"), window="Fix\u202eture")

    assert (
        press_question(disguised, Language.ES)
        == '¿Pulso el botón «Guardar" y nada más» en «Fixture»?'
    )
