"""The Kokoro voice (D-097) over a fake model and phonemes in a temp store: what it
feeds the model and what it makes of the samples."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
import pytest

from orfeo.adapters.speech.kokoro import (
    MAX_TOKENS,
    RATE,
    STYLE_WIDTH,
    Floats,
    Ids,
    KokoroVoice,
    Session,
    pieces,
)
from orfeo.adapters.speech.models import KOKORO
from orfeo.adapters.speech.pcm import to_pcm
from orfeo.application.ports import Failure
from orfeo.domain.audio import Device
from orfeo.domain.language import Language
from orfeo.domain.voice import Sound

VOCAB = {
    "$": 0,
    ",": 3,
    ".": 4,
    " ": 16,
    "a": 43,
    "o": 57,
    "s": 61,
    "\u02c8": 156,
}  # the primary stress mark


def store(directory: Path, voices: Sequence[str] = ("ef_dora", "af_heart")) -> Path:
    (directory / "onnx").mkdir(parents=True)
    (directory / "voices").mkdir()
    _ = (directory / "onnx" / "model.onnx").write_bytes(b"not read by the fake session")
    tokenizer = {"version": "1.0", "model": {"type": None, "vocab": VOCAB}}
    _ = (directory / "tokenizer.json").write_text(json.dumps(tokenizer), encoding="utf-8")
    for index, voice in enumerate(("af_heart", "ef_dora", "em_alex", "em_santa")):
        if voice in voices:
            # Row n is the style for n tokens: n + index in every column, to tell apart.
            # 510 rows, as in the real voices: a style for 0 to 509 ids.
            rows = np.arange(MAX_TOKENS + 1, dtype=np.float32)[:, None] + index
            table = np.repeat(rows, STYLE_WIDTH, axis=1)
            table.tofile(directory / "voices" / f"{voice}.bin")
    return directory


class FakeSession:
    """Returns `out` for every run and keeps what it was fed; with `error`, every run
    after the warm-up raises it."""

    def __init__(self, out: Floats | None = None, error: Exception | None = None) -> None:
        self.feeds: list[Mapping[str, Ids | Floats]] = []
        self._error: Exception | None = error
        self._out: Floats = np.array([[0.5, -0.5]], dtype=np.float32) if out is None else out

    def run(self, output_names: None, input_feed: Mapping[str, Ids | Floats]) -> Sequence[object]:
        assert output_names is None
        if self._error is not None and self.feeds:
            raise self._error
        self.feeds.append(input_feed)
        return [self._out]


class Opened:
    def __init__(self, session: FakeSession) -> None:
        self.session: FakeSession = session
        self.calls: list[tuple[Path, Device]] = []

    def __call__(self, path: Path, device: Device) -> Session:
        self.calls.append((path, device))
        return self.session


class Phonemes:
    """Answers only the texts it was given; anything else fails the test."""

    def __init__(self, table: Mapping[tuple[str, Language], str | Failure]) -> None:
        self._table: Mapping[tuple[str, Language], str | Failure] = table

    def phonemize(self, text: str, language: Language) -> str | Failure:
        if (text, language) not in self._table:
            pytest.fail(f"unexpected phonemes for {text!r} in {language}")
        return self._table[text, language]


def voice(
    directory: Path, phonemes: Phonemes, session: FakeSession | None = None
) -> tuple[KokoroVoice, Opened]:
    opened = Opened(FakeSession() if session is None else session)
    return KokoroVoice(directory, phonemes, Device.CUDA, opened), opened


def test_feeds_the_padded_ids_the_voice_style_for_their_length_and_speed_one(
    tmp_path: Path,
) -> None:
    phonemes = Phonemes(
        {("Doce.", Language.ES): "d\u02c8o\u03b8e.", ("Hola", Language.ES): "\u02c8ola"}
    )
    kokoro, opened = voice(store(tmp_path), phonemes)
    sound = kokoro.synthesize("Doce.", Language.ES, "ef_dora")
    assert sound == Sound(to_pcm(np.array([0.5, -0.5], dtype=np.float32)), RATE)
    assert opened.calls == [(tmp_path / "onnx" / "model.onnx", Device.CUDA)]
    [_, feed] = opened.session.feeds
    # "d" and "θ" are not in this vocabulary: dropped, as the tokenizer drops them.
    np.testing.assert_array_equal(feed["input_ids"], [[0, 156, 57, 4, 0]])
    assert feed["input_ids"].dtype == np.int64
    # Three ids, and ef_dora is the second table: row 3, plus 1.
    np.testing.assert_array_equal(feed["style"], np.full((1, STYLE_WIDTH), 4, np.float32))
    np.testing.assert_array_equal(feed["speed"], np.ones(1, dtype=np.float32))
    _ = kokoro.synthesize("Hola", Language.ES, "ef_dora")
    assert len(opened.calls) == 1, "the model loads once"


def test_load_reads_the_model_before_any_answer(tmp_path: Path) -> None:
    kokoro, opened = voice(store(tmp_path), Phonemes({}))
    assert kokoro.load() is None
    assert kokoro.load() is None
    assert len(opened.calls) == 1
    # One run of 16 pauses in a silent style: the first CUDA run is the slow one.
    [warm] = opened.session.feeds
    np.testing.assert_array_equal(warm["input_ids"], [[0, *[16] * 16, 0]])
    np.testing.assert_array_equal(warm["style"], np.zeros((1, STYLE_WIDTH), np.float32))


def test_a_long_answer_is_said_in_pieces_cut_at_a_pause(tmp_path: Path) -> None:
    words = " ".join(["sa"] * 200) + ", " + " ".join(["so"] * 100) + "."
    kokoro, opened = voice(store(tmp_path), Phonemes({("long", Language.EN): words}))
    sound = kokoro.synthesize("long", Language.EN, "af_heart")
    assert isinstance(sound, Sound)
    lengths = [feed["input_ids"].shape[1] - 2 for feed in opened.session.feeds[1:]]
    # Cut after the space that ends the 169th "sa", the last pause within 509 ids.
    assert lengths == [507, len(words) - 507]
    assert len(sound.pcm) == 2 * 2 * len(lengths)


def test_pieces_cut_after_the_last_pause_that_fits() -> None:
    assert pieces([1, 2, 9, 3, 4, 5], frozenset({9}), limit=4) == [[1, 2, 9], [3, 4, 5]]
    assert pieces([1, 2, 3, 4, 5], frozenset({9}), limit=2) == [[1, 2], [3, 4], [5]]
    assert pieces([1, 2], frozenset(), limit=2) == [[1, 2]]
    assert pieces([], frozenset()) == []


def test_samples_become_16_bit_and_louder_is_clipped() -> None:
    samples = np.array([0.0, 1.0, -1.0, 2.0, -3.0, 0.5], dtype=np.float32)
    pcm = np.frombuffer(to_pcm(samples), dtype="<i2")
    np.testing.assert_array_equal(pcm, [0, 32767, -32767, 32767, -32767, 16384])


def test_a_missing_model_says_to_pull_it(tmp_path: Path) -> None:
    kokoro, opened = voice(tmp_path / "nothing", Phonemes({}))
    failure = kokoro.load()
    assert isinstance(failure, Failure)
    assert f"speech model {KOKORO.name} is missing" in str(failure)
    assert "orfeo models pull" in str(failure)
    assert opened.calls == []


def test_a_model_that_does_not_load_is_a_failure(tmp_path: Path) -> None:
    def broken(path: Path, device: Device) -> Session:
        raise RuntimeError(f"{path.name} on {device}: bad protobuf")

    kokoro = KokoroVoice(store(tmp_path), Phonemes({}), Device.CPU, broken)
    assert kokoro.load() == Failure(
        "kokoro does not load: RuntimeError: model.onnx on cpu: bad protobuf"
    )


def test_a_voice_not_pulled_names_the_ones_that_are(tmp_path: Path) -> None:
    kokoro, _ = voice(store(tmp_path), Phonemes({}))
    for name in ("em_alex", "../voices/ef_dora", "EF_DORA"):
        assert kokoro.synthesize("x", Language.ES, name) == Failure(
            f"kokoro: no voice {name!r} (pulled: af_heart, ef_dora)"
        )


def test_a_file_that_is_not_a_voice_is_refused(tmp_path: Path) -> None:
    directory = store(tmp_path)
    np.zeros(STYLE_WIDTH * 3, dtype=np.float32).tofile(directory / "voices" / "em_alex.bin")
    kokoro, _ = voice(directory, Phonemes({}))
    assert kokoro.synthesize("x", Language.ES, "em_alex") == Failure(
        "kokoro: em_alex.bin is not a voice"
    )


def test_phonemes_that_fail_or_say_nothing_are_failures(tmp_path: Path) -> None:
    broke = Failure("espeak-ng: no voice for es")
    phonemes = Phonemes({("x", Language.ES): broke, ("¿?", Language.ES): "θ"})
    kokoro, opened = voice(store(tmp_path), phonemes)
    assert kokoro.synthesize("x", Language.ES, "ef_dora") == broke
    assert kokoro.synthesize("¿?", Language.ES, "ef_dora") == Failure(
        "kokoro: nothing to say in '¿?'"
    )
    assert len(opened.session.feeds) == 1, "only the warm-up ran"


def test_a_model_that_raises_while_speaking_is_a_failure(tmp_path: Path) -> None:
    kokoro, _ = voice(
        store(tmp_path),
        Phonemes({("a", Language.EN): "a"}),
        FakeSession(error=RuntimeError("CUDA out of memory")),
    )
    assert kokoro.synthesize("a", Language.EN, "af_heart") == Failure(
        "kokoro: RuntimeError: CUDA out of memory"
    )
