"""Which language a short, possibly mixed, transcript is in, by its words."""

import pytest

from orfeo.domain.language import Language, spoken_language


@pytest.mark.parametrize(
    "text",
    [
        "Inicia sesión en Cloud Code.",
        "Dime el estado del sistema chequear los logs",
        "Porque el K Rin no se pudo desbloquear al inicio de sesión",
        "revisa los logs del system",
        "¿Qué pasa con el build?",
        "arréglalo",
        "¿ok?",
        "y ahora el segundo error",
    ],
)
def test_spanish_words_or_letters_say_spanish(text: str) -> None:
    assert spoken_language(text) is Language.ES


@pytest.mark.parametrize(
    "text",
    [
        "check the logs for errors",
        "Open a session with Claude Code.",
        "what's wrong with the build",
        "I don't see it in the logs",
        "fix it",
    ],
)
def test_english_words_say_english(text: str) -> None:
    assert spoken_language(text) is Language.EN


@pytest.mark.parametrize("text", ["", "Cloud Code", "ok", "no", "journalctl 42", "check logs"])
def test_words_both_languages_share_or_neither_has_decide_nothing(text: str) -> None:
    assert spoken_language(text) is None


def test_a_tie_decides_nothing() -> None:
    assert spoken_language("los errors of build") is None
