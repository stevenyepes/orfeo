"""Parakeet TDT (speech to text) and Silero (voice activity) over onnx-asr (D-052)."""

import functools
import threading
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

import numpy as np
import numpy.typing as npt
import onnx_asr
import onnxruntime  # pyright: ignore[reportMissingTypeStubs]
from onnx_asr.adapters import TextResultsAsrAdapter
from onnx_asr.vad import BaseVad

from orfeo.adapters.speech.device import providers
from orfeo.adapters.speech.models import PARAKEET, SILERO, require
from orfeo.application.ports import Failure
from orfeo.domain.audio import SAMPLE_RATE, SAMPLE_WIDTH, Device, Span

type Samples = npt.NDArray[np.float32]

WARM_UP_SECONDS = 0.5


def to_samples(pcm: bytes) -> Samples:
    """s16le PCM to float32 in [-1, 1). A trailing odd byte, half a sample, is dropped."""
    whole = len(pcm) - len(pcm) % SAMPLE_WIDTH
    return np.frombuffer(pcm[:whole], dtype="<i2").astype(np.float32) / np.float32(32768)


def to_spans(segments: Iterable[tuple[int, int]], length: int) -> list[Span]:
    """Silero's sample ranges as `Span`s, clipped to the clip; empty ranges are dropped."""
    spans: list[Span] = []
    for start, end in segments:
        first, last = max(start, 0), min(end, length)
        if first < last:
            spans.append(Span(first, last))
    return spans


@functools.cache
def prepare(device: Device) -> None:
    # Errors only: at the default level the CUDA provider warns about Memcpy nodes on
    # every load, which is how Parakeet's graph is meant to run.
    onnxruntime.set_default_logger_severity(3)  # pyright: ignore[reportUnknownMemberType]
    if device is Device.CUDA:
        # onnxruntime-gpu finds the pip CUDA and cuDNN libraries only once preloaded.
        onnxruntime.preload_dlls()  # pyright: ignore[reportUnknownMemberType]


class _Lazy[T]:
    """Loads once, on first use, from whichever thread gets there first."""

    def __init__(self, load: Callable[[], T]) -> None:
        self._load: Callable[[], T] = load
        self._value: T | None = None
        self._lock: threading.Lock = threading.Lock()

    def get(self) -> T:
        with self._lock:
            if self._value is None:
                self._value = self._load()
            return self._value


class ParakeetTranscriber:
    """A `Transcriber`. Construction only checks the files; the model loads on first use
    or in `warm_up`, and never downloads."""

    def __init__(self, directory: Path, device: Device = Device.CUDA) -> None:
        require(PARAKEET, directory)
        self._model: _Lazy[TextResultsAsrAdapter] = _Lazy(lambda: self._load(directory, device))

    @staticmethod
    def _load(directory: Path, device: Device) -> TextResultsAsrAdapter:
        prepare(device)
        return onnx_asr.load_model(  # pyright: ignore[reportUnknownMemberType]
            "nemo-parakeet-tdt-0.6b-v3", path=directory, providers=providers(device)
        )

    def transcribe(self, pcm: bytes) -> str | Failure:
        samples = to_samples(pcm)
        if samples.size == 0:
            return ""
        try:
            text = self._model.get().recognize(samples, sample_rate=SAMPLE_RATE)
        except Exception as error:  # noqa: BLE001 — onnxruntime's errors share no narrower base
            return Failure(f"speech to text failed: {error}")
        return text.strip()

    def warm_up(self) -> Failure | None:
        """Load the model and run it once: CUDA's first inference takes seconds."""
        result = self.transcribe(bytes(int(SAMPLE_RATE * WARM_UP_SECONDS) * SAMPLE_WIDTH))
        return result if isinstance(result, Failure) else None


class SileroDetector:
    """A `SpeechDetector`. Always on the CPU: the model is 2 MB, and moving each 32 ms
    frame to the GPU would cost more than running it."""

    def __init__(self, directory: Path) -> None:
        require(SILERO, directory)
        self._vad: _Lazy[BaseVad] = _Lazy(lambda: self._load(directory))

    @staticmethod
    def _load(directory: Path) -> BaseVad:
        prepare(Device.CPU)
        vad = onnx_asr.load_vad(  # pyright: ignore[reportUnknownMemberType]
            "silero", path=directory, providers=providers(Device.CPU)
        )
        # `load_vad` promises only `recognize_batch`; the segments alone need `BaseVad`.
        if not isinstance(vad, BaseVad):
            msg = f"onnx-asr returned an unexpected VAD type: {type(vad).__name__}"
            raise TypeError(msg)
        return vad

    def speech(self, pcm: bytes) -> Sequence[Span]:
        samples = to_samples(pcm)
        if samples.size == 0:
            return []
        batch = self._vad.get().segment_batch(
            samples[np.newaxis, :], np.array([samples.size], dtype=np.int64), SAMPLE_RATE
        )
        return [span for segments in batch for span in to_spans(segments, samples.size)]

    def warm_up(self) -> None:
        self.speech(bytes(int(SAMPLE_RATE * WARM_UP_SECONDS) * SAMPLE_WIDTH))
