import re

import pytest

from orfeo.domain.errors import ConfigError
from orfeo.domain.language import Language
from orfeo.domain.voice import (
    HUSH_TAIL_SECONDS,
    Engine,
    Sound,
    Speak,
    TtsSettings,
    Voice,
    aloud,
    hushed,
    sentences,
    speaks,
    voice_of,
)


def test_off_by_default_and_then_never_said() -> None:
    assert TtsSettings() == TtsSettings(enabled=False, when=Speak.ALWAYS)
    assert not speaks(TtsSettings(), watched=False)
    assert not speaks(TtsSettings(when=Speak.WITHOUT_UI), watched=False)


def test_always_speaks_with_or_without_a_ui() -> None:
    on = TtsSettings(enabled=True)
    assert speaks(on, watched=False)
    assert speaks(on, watched=True)


def test_without_ui_speaks_only_while_no_ui_shows_the_answer() -> None:
    on = TtsSettings(enabled=True, when=Speak.WITHOUT_UI)
    assert speaks(on, watched=False)
    assert not speaks(on, watched=True)


def test_both_default_voices_are_kokoro_s_whose_weights_are_free() -> None:
    assert dict(TtsSettings().voices) == {Language.ES: "ef_dora", Language.EN: "af_heart"}


def test_a_voice_names_its_engine_before_it_or_is_the_default_engine_s() -> None:
    assert voice_of("phonon:Nico") == Voice("Nico", Engine.PHONON)
    assert voice_of(" kokoro : ef_dora ") == Voice("ef_dora", Engine.KOKORO)
    assert voice_of("af_heart") == Voice("af_heart")
    assert str(Voice("Nico", Engine.PHONON)) == "phonon:Nico"
    assert str(Voice("af_heart")) == "af_heart"


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (" ", "needs a voice"),
        ("piper:Nico", "no engine 'piper' in 'piper:Nico' (one of kokoro, phonon)"),
        ("phonon: ", "'phonon:' names no voice after phonon:"),
    ],
)
def test_a_voice_that_cannot_be_read_says_why(text: str, problem: str) -> None:
    with pytest.raises(ValueError, match=re.escape(problem)):
        _ = voice_of(text)


def test_settings_report_every_voice_problem_including_an_engine_without_the_language() -> None:
    with pytest.raises(ConfigError) as caught:
        _ = TtsSettings(voices={Language.ES: "piper:Nico", Language.EN: "phonon:Nico"})
    assert caught.value.problems == (
        "voices.es: no engine 'piper' in 'piper:Nico' (one of kokoro, phonon)",
        "voices.en: phonon has no en model",
    )


def test_hushed_while_speaking_and_for_the_tail_after() -> None:
    assert hushed(speaking=True, ended=None, now=0.0)
    assert hushed(speaking=True, ended=1.0, now=100.0)
    assert not hushed(speaking=False, ended=None, now=5.0)
    assert hushed(speaking=False, ended=10.0, now=10.0)
    assert hushed(speaking=False, ended=10.0, now=10.0 + HUSH_TAIL_SECONDS - 0.01)
    assert not hushed(speaking=False, ended=10.0, now=10.0 + HUSH_TAIL_SECONDS)
    assert not hushed(speaking=False, ended=10.0, now=10.2, tail=0.1)


def test_a_sound_knows_its_length() -> None:
    assert Sound(bytes(48_000), 24_000).seconds == pytest.approx(1.0)
    assert Sound(b"", 24_000).seconds == 0


def test_a_sound_reports_every_problem() -> None:
    with pytest.raises(ValueError, match=r"more than 0 Hz, got 0; .* even number of bytes, got 3"):
        _ = Sound(b"abc", 0)


LONG = """# Motores de combustión

**Un motor de cuatro tiempos** convierte la energía química del combustible en
movimiento: admisión, compresión, explosión y escape, una y otra vez.

## Los tiempos

1. Admisión: entra la mezcla.
2. Compresión: el pistón sube.
"""


def test_a_short_answer_is_said_whole() -> None:
    assert aloud("Doce. Y trece.", long=False) == "Doce. Y trece."


def test_a_long_answer_is_said_whole_without_its_headings() -> None:
    """D-098: every paragraph and list item, in order; the headings are not."""
    assert aloud(LONG, long=True) == (
        "Un motor de cuatro tiempos convierte la energía química del combustible en"
        + " movimiento: admisión, compresión, explosión y escape, una y otra vez."
        + " Admisión: entra la mezcla. Compresión: el pistón sube."
    )


def test_a_long_answer_is_not_cut_to_the_osd() -> None:
    said = aloud("Una frase corta. " * 30, long=True)
    assert said == ("Una frase corta. " * 30).strip()


def test_each_list_item_ends_as_a_sentence_so_the_voice_pauses() -> None:
    assert aloud("Hay dos:\n\n- **uno**\n- dos\n\nY nada más", long=True) == (
        "Hay dos: uno. dos. Y nada más."
    )


def test_code_tables_and_a_formula_alone_on_its_line_are_not_said() -> None:
    answer = (
        "Antes.\n\n```python\nprint(1)\n\nprint(2)\n```\n\n`6CO₂ + 6H₂O → C₆H₁₂O₆`"
        + "\n\n| a | b |\n|---|---|\n\nUsa `git rebase` con cuidado."
    )
    assert aloud(answer, long=True) == "Antes. Usa git rebase con cuidado."


def test_subscript_and_superscript_digits_are_read_as_digits() -> None:
    assert aloud("Necesitan dióxido de carbono (CO₂) y m³ de agua.", long=True) == (
        "Necesitan dióxido de carbono (CO2) y m3 de agua."
    )


def test_a_long_answer_without_prose_says_nothing() -> None:
    assert aloud("# Título\n\n```\ncode\n```\n\n| a | b |", long=True) == ""


# --- sentence by sentence (D-102) ---------------------------------------------------


def test_an_answer_is_said_a_sentence_at_a_time() -> None:
    assert sentences(
        "La fotosíntesis convierte la luz en azúcar. ¿Por qué les importa tanto? ¡Porque"
        + " sin ella no habría oxígeno! The leaves do it… Every single day of the year."
    ) == (
        "La fotosíntesis convierte la luz en azúcar.",
        "¿Por qué les importa tanto?",
        "¡Porque sin ella no habría oxígeno!",
        "The leaves do it… Every single day of the year.",
    )


def test_a_short_answer_is_one_piece_and_spaces_none() -> None:
    assert sentences("Doce.") == ("Doce.",)
    assert sentences("Son las tres. Y diez.") == ("Son las tres. Y diez.",)
    assert sentences(" \n ") == ()


def test_a_short_sentence_joins_the_next_or_last_the_one_before() -> None:
    assert sentences(
        "Sí. La capital es Canberra, no Sídney. Sídney es la ciudad más grande. Eso es."
    ) == (
        "Sí. La capital es Canberra, no Sídney.",
        "Sídney es la ciudad más grande. Eso es.",
    )


@pytest.mark.parametrize(
    "text",
    [
        "El Dr. García mide 3.5 metros de alto, lo dijo el Sr. Pérez en EE. UU. ayer.",
        "Usa una fruta, p. ej. una manzana, o e.g. Una pera, etc. y algo más de lo normal.",
        "J. R. R. Tolkien escribió El Señor de los Anillos hace mucho tiempo atrás.",
        "Espera... no sé si lo que dices es verdad, 3.14 no es exactamente pi.",
    ],
)
def test_no_piece_ends_at_an_abbreviation_an_initial_or_inside_a_number(text: str) -> None:
    assert sentences(text) == (text,)


def test_a_new_sentence_may_open_with_a_quote_a_digit_or_follow_one() -> None:
    assert sentences(
        'Ella dijo: "Ya llegamos a la ciudad." «Bienvenidos», respondieron todos.'
        + " 2026 fue un año largo para todos."
    ) == (
        'Ella dijo: "Ya llegamos a la ciudad."',
        "«Bienvenidos», respondieron todos.",
        "2026 fue un año largo para todos.",
    )
