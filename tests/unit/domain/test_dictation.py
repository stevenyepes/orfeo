from datetime import timedelta

import pytest

from orfeo.domain.dictation import (
    CHAT_CLASSES,
    CONTINUE_WITHIN,
    MAX_ERASABLE,
    PASTE_CLASSES,
    Dictation,
    Edit,
    Key,
    Keystrokes,
    NothingToErase,
    PressKey,
    Typed,
    TypeText,
    dictate,
    edit_target,
    is_terminal,
    pastes_into,
    soft_returns,
    spaced_marks,
    spoken_edit,
    tidies,
    type_text,
    typed_over,
)
from tests.fakes import START


@pytest.mark.parametrize(
    ("text", "edit"),
    [
        ("Nueva línea.", Edit.NEW_LINE),
        ("nueva linea", Edit.NEW_LINE),
        ("New line.", Edit.NEW_LINE),
        ("¡Borra eso!", Edit.DELETE_THAT),
        ("Delete that.", Edit.DELETE_THAT),
        ("Scratch that", Edit.DELETE_THAT),
        ("Punto.", Edit.PERIOD),
        ("  period ", Edit.PERIOD),
        ("Envía.", Edit.SEND),
        ("enviar", Edit.SEND),
        ("¡Envíalo!", Edit.SEND),
        ("Intro.", Edit.SEND),
        ("Send.", Edit.SEND),
        ("Send it.", Edit.SEND),
        ("Envía el informe mañana.", None),
        ("Punto y coma.", None),
        ("Borra eso y escribe hola.", None),
        ("La nueva línea de metro.", None),
        ("", None),
    ],
)
def test_only_a_whole_utterance_is_an_edit(text: str, edit: Edit | None) -> None:
    assert spoken_edit(text) is edit


def say(*texts: str, gap: float = 1.0) -> list[Keystrokes]:
    """Dictate each text `gap` seconds after the last, adopting every result."""
    dictation, now, typed = Dictation(), START, list[Keystrokes]()
    for text in texts:
        keystrokes, dictation = dictate(text, dictation, now)
        typed.append(keystrokes)
        now += timedelta(seconds=gap)
    return typed


def test_consecutive_dictations_are_separated_by_a_space() -> None:
    assert say("Hola.", "¿Qué tal?") == [TypeText("Hola."), TypeText(" ¿Qué tal?")]


def test_a_dictation_after_a_pause_starts_afresh() -> None:
    gap = CONTINUE_WITHIN.total_seconds() + 1
    assert say("Hola.", "Adiós.", gap=gap) == [TypeText("Hola."), TypeText("Adiós.")]


def test_new_line_presses_return_and_the_next_line_has_no_leading_space() -> None:
    assert say("Hola.", "Nueva línea.", "Adiós.") == [
        TypeText("Hola."),
        PressKey(Key.RETURN),
        TypeText("Adiós."),
    ]


def test_send_presses_return_as_it_is_and_nothing_before_it_is_left_to_erase() -> None:
    assert say("Hola.", "Envía.", "Borra eso.", "Adiós.") == [
        TypeText("Hola."),
        PressKey(Key.RETURN, exact=True),
        NothingToErase(),
        TypeText("Adiós."),
    ]


def test_period_attaches_to_the_text_before_it() -> None:
    assert say("Hola", "Punto.", "Adiós") == [TypeText("Hola"), TypeText("."), TypeText(" Adiós")]


def test_delete_that_erases_the_last_piece_with_its_space_then_the_one_before() -> None:
    assert say("Hola.", "¿Qué tal?", "Borra eso.", "Borra eso.", "Borra eso.") == [
        TypeText("Hola."),
        TypeText(" ¿Qué tal?"),
        PressKey(Key.BACKSPACE, 10),
        PressKey(Key.BACKSPACE, 5),
        NothingToErase(),
    ]


def test_after_erasing_the_spacing_follows_what_is_left() -> None:
    assert say("Hola.", "Nueva línea.", "Malo", "Borra eso.", "Bueno") == [
        TypeText("Hola."),
        PressKey(Key.RETURN),
        TypeText("Malo"),
        PressKey(Key.BACKSPACE, 4),
        TypeText("Bueno"),
    ]


def test_delete_that_never_reaches_past_a_pause() -> None:
    gap = CONTINUE_WITHIN.total_seconds() + 1
    assert say("Hola.", "Borra eso.", gap=gap) == [TypeText("Hola."), NothingToErase()]


def test_nothing_to_erase_leaves_the_dictation_as_it_was() -> None:
    dictation = Dictation()
    _, after = dictate("Borra eso", dictation, START)
    assert after == dictation


def test_erasing_counts_composed_characters() -> None:
    decomposed = "cafe\N{COMBINING ACUTE ACCENT}"
    typed = say(decomposed, "Borra eso")
    assert typed == [TypeText("café"), PressKey(Key.BACKSPACE, 4)]


def test_only_the_newest_pieces_can_be_erased() -> None:
    texts = [f"w{i}" for i in range(MAX_ERASABLE + 5)]
    erases = ["Borra eso"] * (MAX_ERASABLE + 1)
    typed = say(*texts, *erases)
    assert typed[-1] == NothingToErase()
    assert typed[-2] == PressKey(Key.BACKSPACE, 3)


def test_text_is_typed_without_surrounding_whitespace() -> None:
    assert say("  Hola. ") == [TypeText("Hola.")]


@pytest.mark.parametrize(
    ("window_class", "pastes"),
    [
        ("xfreerdp", True),
        ("org.remmina.Remmina", True),
        ("virt-manager", True),
        ("kitty", False),
        ("winboat", False),
        ("zen", False),
    ],
)
def test_dictation_pastes_only_into_remote_desktop_windows(window_class: str, pastes: bool) -> None:
    assert pastes_into(window_class, PASTE_CLASSES) is pastes


def test_dictation_pastes_into_the_classes_it_is_given() -> None:
    assert pastes_into("Kitty", frozenset({"kitty"}))
    assert not pastes_into("xfreerdp", frozenset())


def test_text_as_it_is_is_never_an_edit_and_spaces_like_a_dictation() -> None:
    keystrokes, dictation = type_text(" Borra eso. ", Dictation(), START)
    assert keystrokes == TypeText("Borra eso.")
    keystrokes, dictation = type_text("Hola.", dictation, START + timedelta(seconds=1))
    assert keystrokes == TypeText(" Hola.")
    erase, _ = dictate("Borra eso", dictation, START + timedelta(seconds=2))
    assert erase == PressKey(Key.BACKSPACE, len(" Hola."))


def test_text_as_it_is_after_a_pause_starts_afresh() -> None:
    _, dictation = type_text("Hola.", Dictation(), START)
    later = START + CONTINUE_WITHIN + timedelta(seconds=1)
    assert type_text("Adiós.", dictation, later)[0] == TypeText("Adiós.")


def test_dictation_is_tidied_only_in_the_classes_it_is_given() -> None:
    assert tidies("Thunderbird", frozenset({"thunderbird"}))
    assert not tidies("kitty", frozenset({"thunderbird"}))
    assert not tidies("thunderbird", frozenset())


# --- dictate_edit (D-092) ---------------------------------------------------------------


def test_each_piece_remembers_what_it_typed() -> None:
    _, first = dictate("Hola.", Dictation(), START)
    _, second = dictate("Adiós.", first, START)
    _, third = dictate("Nueva línea.", second, START)
    _, fourth = dictate("Punto.", third, START)
    _, fifth = type_text("Hi.", fourth, START)
    assert [p.text for p in fifth.pieces] == ["Hola.", " Adiós.", "\n", ".", " Hi."]
    assert all(p.chars == len(p.text) for p in fifth.pieces)


def test_the_edit_target_is_the_newest_piece_borra_eso_would_erase() -> None:
    _, typed = dictate("Hola.", Dictation(), START)
    _, typed = dictate("Mañana no puedo.", typed, START)
    assert edit_target(typed, START + CONTINUE_WITHIN) == Typed(
        17, spaced=True, text=" Mañana no puedo."
    )
    assert edit_target(typed, START + CONTINUE_WITHIN + timedelta(seconds=1)) is None


@pytest.mark.parametrize("edit", ["Nueva línea.", "Punto."])
def test_a_piece_without_words_is_no_edit_target(edit: str) -> None:
    _, typed = dictate("Hola", Dictation(), START)
    _, typed = dictate(edit, typed, START)
    assert edit_target(typed, START) is None


def test_nothing_typed_is_no_edit_target() -> None:
    assert edit_target(Dictation(), START) is None


def test_text_typed_over_a_selection_is_a_dictation_of_its_own() -> None:
    piece, dictation = typed_over("Buenos días,\nequipo.", START)
    assert piece == Typed(20, spaced=True, text="Buenos días,\nequipo.")
    assert dictation == Dictation((piece,), START)
    assert dictate("Borra eso.", dictation, START)[0] == PressKey(Key.BACKSPACE, 20)


@pytest.mark.parametrize(
    ("window_class", "terminal"),
    [("kitty", True), ("com.mitchellh.ghostty", True), ("Alacritty", True), ("firefox", False)],
)
def test_a_terminal_is_known_by_its_class_without_case(window_class: str, terminal: bool) -> None:
    assert is_terminal(window_class) is terminal


def test_a_chat_is_known_by_its_class_without_case() -> None:
    assert all(name == name.casefold() for name in CHAT_CLASSES)
    assert soft_returns("Slack", CHAT_CLASSES)
    assert soft_returns("org.telegram.desktop", CHAT_CLASSES)
    assert not soft_returns("kitty", CHAT_CLASSES)
    assert soft_returns("Beeper", {"beeper"})


# --- a space before a glued "¿" or "¡" (D-108) -------------------------------------------


@pytest.mark.parametrize(
    ("heard", "typed"),
    [
        ("Hola, ¿cómo estás?¿Qué haces?", "Hola, ¿cómo estás? ¿Qué haces?"),
        ("Luis,¿Cómo vas?", "Luis, ¿Cómo vas?"),
        ("Hola¿Cómo vas?", "Hola ¿Cómo vas?"),
        ("Vale.¡Genial!", "Vale. ¡Genial!"),
        ("Son las 3¿no?", "Son las 3 ¿no?"),
        ("Bien;¿y tú?", "Bien; ¿y tú?"),
        ("Espera…¿qué?", "Espera… ¿qué?"),
        ("(ya veremos)¿vale?", "(ya veremos) ¿vale?"),
        ("«Hola»¿quién es?", "«Hola» ¿quién es?"),
        ('Dijo "no"¿por qué?', 'Dijo "no" ¿por qué?'),
        ("¡Hola!¿Qué tal?¡Bien!", "¡Hola! ¿Qué tal? ¡Bien!"),
    ],
)
def test_a_glued_question_or_exclamation_gets_its_space(heard: str, typed: str) -> None:
    assert spaced_marks(heard) == typed


@pytest.mark.parametrize(
    "text",
    [
        "¿Qué haces?",
        "Hola, ¿qué haces?",
        "Hola,\n¿qué haces?",
        "(¿de verdad?)",
        "«¿Quién?»",
        "¿¡Cómo!?",
        "https://example.com/¿raro?",
        "www.example.com¿x",
        "estás?qué",
        "3.5 y example.com",
        "",
    ],
)
def test_text_already_spaced_a_url_or_anything_else_is_left_as_it_is(text: str) -> None:
    assert spaced_marks(text) == text


def test_dictated_and_tidied_text_is_spaced_before_it_is_counted() -> None:
    keystrokes, dictation = dictate("Hola,¿qué tal?", Dictation(), START)
    assert keystrokes == TypeText("Hola, ¿qué tal?")
    keystrokes, dictation = type_text("Bien.¡Genial!", dictation, START)
    assert keystrokes == TypeText(" Bien. ¡Genial!")
    erase, _ = dictate("Borra eso", dictation, START)
    assert erase == PressKey(Key.BACKSPACE, len(" Bien. ¡Genial!"))
