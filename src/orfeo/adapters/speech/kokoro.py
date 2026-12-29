"""Kokoro-82M on onnxruntime (D-097): our own inference, as the wake word's is (D-058).

`kokoro-onnx` would be a dependency for ~100 lines, and it cannot be one: it declares
Python < 3.14 and requires the CPU `onnxruntime`, which would overwrite the
`onnxruntime-gpu` module Parakeet runs on. The model is the fp32 ONNX export of
`onnx-community/Kokoro-82M-v1.0-ONNX`: phoneme ids in, 24 kHz float samples out, with a
256-number style per voice and per length of input. The phonemes come from espeak-ng,
through a `Phonemes` adapter.
"""

import re
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel

from orfeo.adapters.speech.models import KOKORO, ModelMissingError, missing_files
from orfeo.adapters.speech.pcm import to_pcm
from orfeo.application.ports import Failure
from orfeo.domain.audio import Device
from orfeo.domain.language import Language
from orfeo.domain.voice import Sound

RATE = 24_000
MAX_TOKENS = 509
"""The model's context is 512 ids, two of them the padding at either end; and a voice
holds a style for 0 to 509 ids (510 rows), so 509 is the longest piece."""
STYLE_WIDTH = 256
WARM_IDS = 16
_SILENT_STYLE: Floats = np.zeros((1, STYLE_WIDTH), dtype=np.float32)
_VOICE_NAME = re.compile(r"[a-z]{2}_[a-z]+")
_BREAKS = frozenset(".!?;:,—… ")
"""Where a long answer may be cut into pieces the model takes one at a time, best first
in the order a phrase ends: a sentence, a clause, then a word."""

type Floats = npt.NDArray[np.float32]
type Ids = npt.NDArray[np.int64]


class Phonemes(Protocol):
    def phonemize(self, text: str, language: Language) -> str | Failure:
        """`text` as IPA phonemes with stress marks, keeping its punctuation."""
        ...


class Session(Protocol):
    """The part of `onnxruntime.InferenceSession` used here, typed."""

    def run(
        self, output_names: None, input_feed: Mapping[str, Ids | Floats]
    ) -> Sequence[object]: ...


type SessionFactory = Callable[[Path, Device], Session]


def onnx_session(path: Path, device: Device) -> Session:
    # Imported here: the daemon pays for onnxruntime only once a voice is wanted.
    import onnxruntime  # noqa: PLC0415  # pyright: ignore[reportMissingTypeStubs]

    from orfeo.adapters.speech.device import providers  # noqa: PLC0415
    from orfeo.adapters.speech.onnx_asr import prepare  # noqa: PLC0415

    prepare(device)
    return onnxruntime.InferenceSession(str(path), providers=providers(device))


def pieces(ids: Sequence[int], breaks: frozenset[int], limit: int = MAX_TOKENS) -> list[list[int]]:
    """`ids` in runs of at most `limit`, each cut after the last break id that fits, or
    at the limit when a run has none."""
    out: list[list[int]] = []
    rest = list(ids)
    while len(rest) > limit:
        cut = next((i + 1 for i in range(limit - 1, 0, -1) if rest[i] in breaks), limit)
        out.append(rest[:cut])
        rest = rest[cut:]
    if rest:
        out.append(rest)
    return out


class KokoroVoice:
    """A `Synthesizer`. The model loads once, on `load` or the first answer, from
    whichever thread gets there first; each voice is read from the store on first use.
    A voice not in the store is a failure naming the ones that are."""

    def __init__(
        self,
        directory: Path,
        phonemes: Phonemes,
        device: Device,
        session: SessionFactory = onnx_session,
    ) -> None:
        self._directory: Path = directory
        self._phonemes: Phonemes = phonemes
        self._device: Device = device
        self._session_factory: SessionFactory = session
        self._lock: threading.Lock = threading.Lock()
        self._loaded: tuple[Session, Mapping[str, int]] | None = None
        self._styles: dict[str, Floats] = {}

    def load(self) -> Failure | None:
        loaded = self._load()
        return loaded if isinstance(loaded, Failure) else None

    def synthesize(self, text: str, language: Language, voice: str) -> Sound | Failure:
        loaded = self._load()
        if isinstance(loaded, Failure):
            return loaded
        session, vocab = loaded
        styles = self._style(voice)
        if isinstance(styles, Failure):
            return styles
        phonemes = self._phonemes.phonemize(text, language)
        if isinstance(phonemes, Failure):
            return phonemes
        ids = [vocab[p] for p in phonemes.strip() if p in vocab]
        if not ids:
            return Failure(f"kokoro: nothing to say in {text!r}")
        breaks = frozenset(vocab[p] for p in _BREAKS if p in vocab)
        audio: list[Floats] = []
        try:
            for piece in pieces(ids, breaks):
                out = session.run(None, _feed(piece, styles[len(piece) : len(piece) + 1, 0]))[0]
                audio.append(np.asarray(out, dtype=np.float32).reshape(-1))
        except Exception as error:  # noqa: BLE001 - onnxruntime raises its own types
            return Failure(f"kokoro: {type(error).__name__}: {error}")
        return Sound(to_pcm(np.concatenate(audio)), RATE)

    def _load(self) -> tuple[Session, Mapping[str, int]] | Failure:
        with self._lock:
            if self._loaded is not None:
                return self._loaded
            try:
                directory = self._directory
                # A voice is checked when it is asked for: a missing one is not the model's.
                missing = [
                    f for f in missing_files(KOKORO, directory) if not f.startswith("voices/")
                ]
                if missing:
                    raise ModelMissingError(KOKORO, directory, missing)
                vocab = _vocab(directory / "tokenizer.json")
                session = self._session_factory(directory / "onnx" / "model.onnx", self._device)
                # The first run on CUDA takes ~1.7 s (kernels, cuDNN's choices), later
                # ones ~80 ms: pay it here, off the first answer's path.
                _ = session.run(None, _feed([vocab.get(" ", 0)] * WARM_IDS, _SILENT_STYLE))
            except ModelMissingError as error:
                return Failure(str(error))
            except Exception as error:  # noqa: BLE001 - a model that does not load
                return Failure(f"kokoro does not load: {type(error).__name__}: {error}")
            self._loaded = session, vocab
            return self._loaded

    def _style(self, voice: str) -> Floats | Failure:
        with self._lock:
            if (styles := self._styles.get(voice)) is not None:
                return styles
            path = self._directory / "voices" / f"{voice}.bin"
            if not _VOICE_NAME.fullmatch(voice) or not path.is_file():
                known = sorted(p.stem for p in (self._directory / "voices").glob("*.bin"))
                return Failure(f"kokoro: no voice {voice!r} (pulled: {', '.join(known)})")
            table = np.fromfile(path, dtype=np.float32)
            if table.size % STYLE_WIDTH or table.size // STYLE_WIDTH <= MAX_TOKENS:
                return Failure(f"kokoro: {path.name} is not a voice")
            styles = table.reshape(-1, 1, STYLE_WIDTH)
            self._styles[voice] = styles
            return styles


class _Vocab(BaseModel):
    vocab: dict[str, int]


class _Tokenizer(BaseModel):
    """The shape of the part of `tokenizer.json` read here; the rest is ignored."""

    model: _Vocab


def _feed(ids: Sequence[int], style: Floats) -> dict[str, Ids | Floats]:
    return {
        "input_ids": np.array([[0, *ids, 0]], dtype=np.int64),
        "style": style,
        "speed": np.ones(1, dtype=np.float32),
    }


def _vocab(path: Path) -> Mapping[str, int]:
    """The phoneme ids of the model's tokenizer: one character each."""
    return _Tokenizer.model_validate_json(path.read_bytes()).model.vocab
