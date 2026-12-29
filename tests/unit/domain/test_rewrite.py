import pytest

from orfeo.domain.rewrite import (
    EDIT_GROWTH,
    EDIT_SLACK,
    TIDY_GROWTH,
    TIDY_SLACK,
    TRANSLATE_GROWTH,
    TRANSLATE_SLACK,
    edited,
    one_line,
    tidied,
    translated,
)


def test_one_line_joins_whitespace_and_composes() -> None:
    assert one_line("  Hola,\n  que\ttal  ") == "Hola, que tal"
    assert one_line("cafe\N{COMBINING ACUTE ACCENT}") == "café"


def test_a_tidied_dictation_is_one_line() -> None:
    assert tidied("eh hola marta", " Hola,\n Marta. ") == "Hola, Marta."


@pytest.mark.parametrize("answer", ["", "  ", "\n"])
def test_nothing_back_is_no_tidied_dictation(answer: str) -> None:
    assert tidied("hola", answer) is None


def test_far_longer_than_what_was_said_is_no_tidied_dictation() -> None:
    said = "qué hora es en tokio"
    limit = int(len(said) * TIDY_GROWTH + TIDY_SLACK)
    assert tidied(said, "x" * limit) == "x" * limit
    assert tidied(said, "x" * (limit + 1)) is None


def test_a_translation_is_one_line_and_about_as_long_as_what_was_said() -> None:
    said = "hasta mañana"
    limit = len(said) * TRANSLATE_GROWTH + TRANSLATE_SLACK
    assert translated(said, " See you\n tomorrow. ") == "See you tomorrow."
    assert translated(said, "x" * limit) == "x" * limit
    assert translated(said, "x" * (limit + 1)) is None
    assert translated(said, " ") is None


def test_a_rewrite_keeps_its_line_breaks_and_composes() -> None:
    assert edited("x", " Hola,\r\nequipo.\n") == "Hola,\nequipo."
    assert edited("x", "cafe\N{COMBINING ACUTE ACCENT}") == "café"


def test_a_rewrite_may_grow_but_not_without_end() -> None:
    said = "gracias por todo"
    limit = len(said) * EDIT_GROWTH + EDIT_SLACK
    assert edited(said, "x" * limit) == "x" * limit
    assert edited(said, "x" * (limit + 1)) is None
    assert edited(said, " \n ") is None
