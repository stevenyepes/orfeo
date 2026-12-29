"""Kokoro's phonemes from the espeak-ng the espeakng-loader wheel ships (D-097)."""

# The strings are IPA, whose letters look like ASCII ones on purpose.
# ruff: noqa: RUF001

import sys
from pathlib import Path

import pytest

from orfeo.adapters.speech.espeak import ESPEAK_VOICES, NOT_INSTALLED, EspeakPhonemes
from orfeo.adapters.speech.kokoro import KokoroVoice
from orfeo.application.ports import Failure
from orfeo.domain.audio import Device
from orfeo.domain.language import Language
from orfeo.domain.voice import Engine
from orfeo.entrypoints.bootstrap import build_local_voice


def test_spanish_keeps_its_stress_and_punctuation() -> None:
    said = EspeakPhonemes().phonemize(
        "La capital de Australia es Canberra, no Sídney.", Language.ES
    )
    assert said == "la kˌapitˈal ðe aʊstɾˈalja ˈes kambˈera, nˈo sˈidnˌeɪ."


def test_english_is_american() -> None:
    said = EspeakPhonemes().phonemize("The capital is Canberra, not Sydney.", Language.EN)
    assert said == "ðə kˈæpɪɾəl ɪz kˈænbɚɹə, nˌɑːt sˈɪdni."


def test_one_phonemizer_serves_both_languages_in_turn() -> None:
    phonemes = EspeakPhonemes()
    assert phonemes.phonemize("hola", Language.ES) == "ˈola"
    assert phonemes.phonemize("hello", Language.EN) == "həlˈoʊ"
    assert phonemes.phonemize("hola", Language.ES) == "ˈola"


def test_a_voice_espeak_lacks_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(ESPEAK_VOICES, Language.ES, "xx-nowhere")
    failure = EspeakPhonemes().phonemize("hola", Language.ES)
    assert isinstance(failure, Failure)
    assert str(failure).startswith("espeak-ng: ")
    assert "xx-nowhere" in str(failure)


def test_the_local_voice_is_kokoro_from_the_store(tmp_path: Path) -> None:
    voice = build_local_voice(Engine.KOKORO, Device.CPU, {"XDG_DATA_HOME": str(tmp_path)})
    assert isinstance(voice, KokoroVoice)
    failure = voice.load()
    assert isinstance(failure, Failure)
    assert str(tmp_path / "orfeo" / "models" / "kokoro-82m-v1.0") in str(failure)
    assert "orfeo models pull" in str(failure)


def test_without_its_extra_kokoro_says_which_to_add(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "espeakng_loader", None)
    assert EspeakPhonemes().phonemize("hola", Language.ES) == Failure(NOT_INSTALLED)
