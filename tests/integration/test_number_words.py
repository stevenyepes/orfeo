"""Number words from unicode-rbnf, in both languages (D-100)."""

import pytest

from orfeo.adapters.matching.number_words import RbnfNumberWords
from orfeo.domain.transcript import says_number

WORDS = RbnfNumberWords()


@pytest.mark.parametrize(
    ("value", "spelled"),
    [
        (4, {"cuatro", "cuarta", "cuarto", "four", "fourth"}),
        (1, {"uno", "un", "una", "primera", "primer", "one", "first", "a", "an"}),
        (25, {"veinticinco", "twenty-five", "twenty-fifth"}),
        (100, {"cien", "one hundred", "a hundred"}),
        (720, {"setecientos veinte", "seven hundred twenty", "seven hundred and twenty"}),
    ],
)
def test_cardinals_and_ordinals_in_both_languages(value: int, spelled: set[str]) -> None:
    assert spelled <= WORDS.spellings(value)


@pytest.mark.parametrize(
    ("heard", "value"),
    [
        ("pon el volumen al veinticinco por ciento", 25),
        ("set the volume to twenty five percent", 25),
        ("ve a la cuarta pestaña", 4),
        ("pon un temporizador de una hora", 1),
        ("set a timer for an hour", 1),
        ("no molestar durante setecientos veinte minutos", 720),
    ],
)
def test_a_spoken_number_is_said(heard: str, value: int) -> None:
    assert says_number(heard, value, WORDS.spellings(value))


def test_a_number_not_spoken_is_not_said() -> None:
    assert not says_number("ve a la pestaña de youtube", 4, WORDS.spellings(4))
    assert not says_number("pon el volumen a la mitad", 50, WORDS.spellings(50))
