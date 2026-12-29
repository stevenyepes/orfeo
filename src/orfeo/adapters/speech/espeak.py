"""Kokoro's phonemes (D-097): espeak-ng through phonemizer, the way Kokoro was trained.

The library and its data come from the espeakng-loader wheel, not the system: the
phonemes then do not change with the distribution's espeak-ng, and nothing has to be
installed by hand.
"""

import threading
from typing import Protocol

from orfeo.application.ports import Failure
from orfeo.domain.language import Language

ESPEAK_VOICES = {Language.ES: "es", Language.EN: "en-us"}
"""Kokoro's English voices are American (`a…`) but for `b…`; its Spanish ones read
the espeak-ng `es` phonemes."""

NOT_INSTALLED = (
    "kokoro needs espeak-ng: add `--extra kokoro` to your `uv sync` (docs/getting-started.md)"
)


class _Backend(Protocol):
    def phonemize(self, text: list[str], *, strip: bool) -> list[str]: ...


class EspeakPhonemes:
    """IPA with stress marks, keeping punctuation, which Kokoro reads as pauses. One
    espeak-ng backend per language, made on first use; espeak-ng is not thread-safe,
    so one call at a time."""

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._backends: dict[Language, _Backend] = {}

    def phonemize(self, text: str, language: Language) -> str | Failure:
        with self._lock:
            try:
                backend = self._backends.get(language)
                if backend is None:
                    backend = _backend(ESPEAK_VOICES[language])
                    self._backends[language] = backend
                return " ".join(backend.phonemize([text], strip=True)).strip()
            except ImportError:
                return Failure(NOT_INSTALLED)
            except Exception as error:  # noqa: BLE001 - phonemizer and ctypes raise anything
                return Failure(f"espeak-ng: {type(error).__name__}: {error}")


def _backend(voice: str) -> _Backend:
    # Imported here: loading espeak-ng is only for a daemon whose voice is local.
    import espeakng_loader  # noqa: PLC0415  # pyright: ignore[reportMissingTypeStubs]
    from phonemizer.backend import EspeakBackend  # noqa: PLC0415  # pyright: ignore[reportMissingTypeStubs]
    from phonemizer.backend.espeak.wrapper import EspeakWrapper  # noqa: PLC0415  # pyright: ignore[reportMissingTypeStubs]

    EspeakWrapper.set_library(espeakng_loader.get_library_path())
    EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
    # "remove-flags": where espeak-ng switches language for a word, the default keeps
    # its "(en)" flag in the phonemes, letters Kokoro's vocabulary would read aloud.
    return EspeakBackend(
        voice, preserve_punctuation=True, with_stress=True, language_switch="remove-flags"
    )
