"""The Phonon voice (D-099) over a fake runtime in a temp store: what it loads, what it
is asked to say, and what it makes of the samples."""

from pathlib import Path

import numpy as np
import numpy.typing as npt
import pytest

from orfeo.adapters.speech.models import PHONON_ES, PHONON_ES_VOICES, PHONON_VOICES
from orfeo.adapters.speech.pcm import to_pcm
from orfeo.adapters.speech.phonon import WARM_TEXT, PhononVoice, Tts
from orfeo.application.ports import Failure
from orfeo.domain.audio import Device
from orfeo.domain.language import Language
from orfeo.domain.voice import Engine, Sound
from orfeo.entrypoints.bootstrap import build_local_voice

SAMPLES = np.array([0.5, -0.5, 2.0], dtype=np.float32)
TEXT = "Tienes una reunión a las cinco."

type Result = npt.NDArray[np.float32] | Exception


class FakeTts:
    """Gives each scripted result in turn; a synthesis too many fails the test."""

    def __init__(self, *results: Result) -> None:
        self._results: list[Result] = list(results)
        self.calls: list[tuple[str, str | None]] = []

    @property
    def sample_rate(self) -> int:
        return 24_000

    def synth(self, text: str, *, voice: str | None = None) -> npt.NDArray[np.float32]:
        if not self._results:
            pytest.fail(f"unexpected synthesis of {text!r}")
        self.calls.append((text, voice))
        result = self._results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class Built:
    """Hands out runtimes in turn and keeps what each was built from; one build too
    many fails the test. An exception is raised instead of built."""

    def __init__(self, *made: FakeTts | Exception) -> None:
        self._made: list[FakeTts | Exception] = list(made)
        self.calls: list[tuple[Path, Language, Path]] = []

    def __call__(self, model: Path, language: Language, catalog: Path) -> Tts:
        if not self._made:
            pytest.fail("unexpected runtime build")
        self.calls.append((model, language, catalog))
        made = self._made.pop(0)
        if isinstance(made, Exception):
            raise made
        return made


def store(root: Path, voices: tuple[str, ...] = ("Nico", "Lalo")) -> tuple[Path, Path]:
    model, catalog = root / PHONON_ES.name, root / PHONON_VOICES.name
    for name in PHONON_ES.files:
        (model / name).parent.mkdir(parents=True, exist_ok=True)
        _ = (model / name).write_bytes(b"not read by the fake runtime")
    (catalog / "voices").mkdir(parents=True)
    _ = (catalog / "voices.jsonl").write_text("{}\n", encoding="utf-8")
    for voice in voices:
        _ = (catalog / "voices" / f"{PHONON_ES_VOICES[voice]}.safetensors").write_bytes(b"x")
    return model, catalog


def phonon(root: Path, built: Built) -> PhononVoice:
    model, catalog = store(root)
    return PhononVoice({Language.ES: (PHONON_ES, model)}, catalog, built)


def test_loads_the_language_s_checkpoint_once_warm_then_says_with_the_voice(
    tmp_path: Path,
) -> None:
    tts = FakeTts(SAMPLES, SAMPLES)
    built = Built(tts)
    voice = phonon(tmp_path, built)
    assert voice.load() is None
    assert voice.synthesize(TEXT, Language.ES, "Nico") == Sound(to_pcm(SAMPLES), 24_000)
    assert voice.load() is None
    model, catalog = tmp_path / PHONON_ES.name, tmp_path / PHONON_VOICES.name
    assert built.calls == [(model, Language.ES, catalog)]
    assert tts.calls == [(WARM_TEXT, "default"), (TEXT, "Nico")]


def test_a_store_without_the_model_or_the_catalog_says_to_pull_both(tmp_path: Path) -> None:
    voice = PhononVoice({Language.ES: (PHONON_ES, tmp_path / "m")}, tmp_path / "c", Built())
    failure = voice.synthesize(TEXT, Language.ES, "Nico")
    assert isinstance(failure, Failure)
    assert f"phonon-40m-es is missing {', '.join(PHONON_ES.files)} in {tmp_path / 'm'}" in str(
        failure
    )
    assert f"phonon-voices is missing voices.jsonl in {tmp_path / 'c'}" in str(failure)


def test_a_language_without_a_checkpoint_is_a_failure(tmp_path: Path) -> None:
    voice = phonon(tmp_path, Built())
    assert voice.synthesize("Hello.", Language.EN, "Nico") == Failure(
        "phonon: no model for en (pulled: es)"
    )


def test_nothing_to_say_builds_nothing(tmp_path: Path) -> None:
    assert phonon(tmp_path, Built()).synthesize(" ", Language.ES, "Nico") == Failure(
        "phonon: nothing to say"
    )


@pytest.mark.parametrize(
    "error",
    [
        LookupError("no voice 'Zoey' is registered; this model has default"),
        FileNotFoundError("voices/NbpkqMVS3CJeq2j8.safetensors"),
    ],
)
def test_a_voice_not_pulled_names_the_ones_that_are(tmp_path: Path, error: Exception) -> None:
    voice = phonon(tmp_path, Built(FakeTts(SAMPLES, error)))
    assert voice.synthesize(TEXT, Language.ES, "Zoey") == Failure(
        "phonon: no voice 'Zoey' (pulled: Nico, Lalo)"
    )


def test_a_runtime_error_is_a_failure_that_never_quotes_the_text(tmp_path: Path) -> None:
    voice = phonon(tmp_path, Built(FakeTts(SAMPLES, RuntimeError(f"cannot say {TEXT!r}"))))
    assert voice.synthesize(TEXT, Language.ES, "Nico") == Failure(
        "phonon: RuntimeError: cannot say '…'"
    )


def test_a_checkpoint_that_does_not_load_is_tried_again(tmp_path: Path) -> None:
    tts = FakeTts(SAMPLES, SAMPLES)
    voice = phonon(tmp_path, Built(ValueError("bad gguf"), tts))
    assert voice.load() == Failure("phonon does not load: ValueError: bad gguf")
    assert voice.synthesize(TEXT, Language.ES, "Nico") == Sound(to_pcm(SAMPLES), 24_000)


def test_the_local_phonon_voice_is_from_the_store(tmp_path: Path) -> None:
    voice = build_local_voice(Engine.PHONON, Device.CPU, {"XDG_DATA_HOME": str(tmp_path)})
    assert isinstance(voice, PhononVoice)
    failure = voice.load()
    assert isinstance(failure, Failure)
    assert str(tmp_path / "orfeo" / "models" / "phonon-40m-es") in str(failure)
    assert "orfeo models pull" in str(failure)
