"""Phonon, Gradium's TTS (D-099), through the `ptts` runtime: a Rust extension, on the
CPU, from a checkpoint and a voice catalog pulled into the store.

A checkpoint speaks one language, fixed when it loads, so there is one `ptts.TTS` per
language, built on first use. Both paths are local, so the runtime never downloads: a
voice the catalog names but the store lacks is a failure, not a fetch.
"""

import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol

import numpy as np
import numpy.typing as npt

from orfeo.adapters.speech.models import (
    PHONON_ES_VOICES,
    PHONON_VOICES,
    ModelMissingError,
    ModelSpec,
    missing_files,
)
from orfeo.adapters.speech.pcm import to_pcm
from orfeo.application.ports import Failure
from orfeo.domain.language import Language
from orfeo.domain.voice import Sound

QUANT = "q8_0"
"""Named, not left to the runtime: from a q8 file alone it reports `f32`."""
THREADS = 4
"""Measured on the 8-core, 16-thread Ryzen 7 5700X: 4 threads say a 4.8 s sentence in
~0.32 s at a steady ~290 MB; the runtime's default (16) is slower (~0.55 s) and grows to
~820 MB over a dozen answers. The pool is the process's, sized before a model loads."""
WARM_TEXT = "Hola."


class Tts(Protocol):
    """The part of `ptts.TTS` used here."""

    @property
    def sample_rate(self) -> int: ...

    def synth(self, text: str, *, voice: str | None = None) -> npt.NDArray[np.float32]: ...


type TtsFactory = Callable[[Path, Language, Path], Tts]


def ptts_tts(model: Path, language: Language, catalog: Path) -> Tts:
    # Imported here: the daemon pays for the runtime only once a Phonon voice is wanted.
    import ptts  # noqa: PLC0415

    ptts.set_num_threads(THREADS)
    return ptts.TTS(
        str(model), device="cpu", quant=QUANT, lang=language.value, voice_catalog=str(catalog)
    )


NOT_INSTALLED = (
    "phonon needs its runtime: add `--extra phonon` to your `uv sync` (docs/getting-started.md)"
)


class PhononVoice:
    """A `Synthesizer`. Each language's checkpoint loads once, on `load` or its first
    answer, and is warmed with one short sentence. Synthesis holds a lock: one answer
    at a time per process, as the runtime's thread-safety is not documented."""

    def __init__(
        self,
        models: Mapping[Language, tuple[ModelSpec, Path]],
        catalog: Path,
        tts: TtsFactory = ptts_tts,
    ) -> None:
        self._models: Mapping[Language, tuple[ModelSpec, Path]] = models
        self._catalog: Path = catalog
        self._factory: TtsFactory = tts
        self._lock: threading.Lock = threading.Lock()
        self._loaded: dict[Language, Tts] = {}

    def load(self) -> Failure | None:
        failures = [
            str(loaded)
            for language in self._models
            if isinstance(loaded := self._load(language), Failure)
        ]
        return Failure("; ".join(failures)) if failures else None

    def synthesize(self, text: str, language: Language, voice: str) -> Sound | Failure:
        if not text.strip():
            return Failure("phonon: nothing to say")
        tts = self._load(language)
        if isinstance(tts, Failure):
            return tts
        try:
            with self._lock:
                samples = tts.synth(text, voice=voice)
                rate = tts.sample_rate
        except LookupError, FileNotFoundError:
            # Not in the catalog, or in it but not pulled.
            return self._unknown(voice)
        except Exception as error:  # noqa: BLE001 - the runtime raises its own types
            return Failure(f"phonon: {_detail(error, text)}")
        return Sound(to_pcm(np.asarray(samples, dtype=np.float32).reshape(-1)), rate)

    def _load(self, language: Language) -> Tts | Failure:
        with self._lock:
            if (loaded := self._loaded.get(language)) is not None:
                return loaded
            model = self._models.get(language)
            if model is None:
                have = ", ".join(self._models) or "none"
                return Failure(f"phonon: no model for {language} (pulled: {have})")
            spec, directory = model
            # A voice is checked when it is asked for: a missing one is not the model's.
            absent = [
                str(ModelMissingError(s, d, missing))
                for s, d, missing in (
                    (spec, directory, missing_files(spec, directory)),
                    (PHONON_VOICES, self._catalog, _catalog_missing(self._catalog)),
                )
                if missing
            ]
            if absent:
                return Failure("; ".join(absent))
            try:
                tts = self._factory(directory, language, self._catalog)
                # The first synthesis pays for the thread pool and buffers (~0.1 s): here,
                # off the first answer's path. The checkpoint's own voice needs no catalog.
                _ = tts.synth(WARM_TEXT, voice="default")
            except ImportError:
                return Failure(NOT_INSTALLED)
            except Exception as error:  # noqa: BLE001 - a model that does not load
                return Failure(f"phonon does not load: {type(error).__name__}: {error}")
            self._loaded[language] = tts
            return tts

    def _unknown(self, voice: str) -> Failure:
        voices = self._catalog / "voices"
        pulled = [n for n, i in PHONON_ES_VOICES.items() if (voices / f"{i}.safetensors").is_file()]
        return Failure(f"phonon: no voice {voice!r} (pulled: {', '.join(pulled) or 'none'})")


def _detail(error: Exception, text: str) -> str:
    # The text is never logged (it may be a reminder's own words), and a runtime error
    # may quote it: the failure is logged.
    return f"{type(error).__name__}: {str(error).replace(text, '…')}"


def _catalog_missing(catalog: Path) -> tuple[str, ...]:
    return tuple(f for f in missing_files(PHONON_VOICES, catalog) if not f.startswith("voices/"))
