"""Wake word detection: a port of openWakeWord's streaming inference (v0.6.0,
`openwakeword/utils.py` `AudioFeatures` and `model.py` `Model.predict`) onto onnxruntime
and numpy, so any openWakeWord classifier runs unchanged.

Per 80 ms frame: a melspectrogram of the frame plus the 480 samples before it (8 new
32-bin rows), the embedding of the last 76 rows, and the classifier over the last N
embeddings. The scores equal openWakeWord's when it is fed 80 ms chunks, its
recommended use, however the bytes arrive here: the melspectrogram model's output
depends on how much audio it is given at once, so a larger chunk upstream changes the
scores, while this always runs it one frame at a time.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
import numpy.typing as npt
import onnxruntime  # pyright: ignore[reportMissingTypeStubs]

from orfeo.adapters.speech.device import providers
from orfeo.adapters.speech.models import OPENWAKEWORD_FEATURES, WakeModelError, require
from orfeo.domain.audio import SAMPLE_RATE, SAMPLE_WIDTH, WAKE_FRAME_SAMPLES, Device

type Floats = npt.NDArray[np.float32]
type Net = Callable[[Floats], Floats]

FRAME_SAMPLES = WAKE_FRAME_SAMPLES
FRAME_BYTES = FRAME_SAMPLES * SAMPLE_WIDTH
# Three melspectrogram hops of context before each frame.
CONTEXT_SAMPLES = 160 * 3
MEL_BINS = 32
EMBEDDING_WINDOW = 76
EMBEDDING_STEP = 8
# openWakeWord scores its first five predictions 0 while the buffers fill.
WARM_UP_FRAMES = 5
# The embedding history starts as embeddings of 4 s of quiet noise, as in openWakeWord,
# but from a fixed seed so that the same audio always gets the same scores.
SEED_SAMPLES = SAMPLE_RATE * 4


class FrameBuffer:
    """Cuts a byte stream into whole frames; the rest, even half a sample, waits."""

    def __init__(self, size: int = FRAME_BYTES) -> None:
        self._size: int = size
        self._pending: bytearray = bytearray()

    def push(self, pcm: bytes) -> list[bytes]:
        self._pending += pcm
        whole = len(self._pending) - len(self._pending) % self._size
        frames = [bytes(self._pending[i : i + self._size]) for i in range(0, whole, self._size)]
        del self._pending[:whole]
        return frames

    def clear(self) -> None:
        self._pending.clear()


@dataclass(frozen=True, slots=True)
class WakeNets:
    """The three models as functions on arrays, so the streaming logic is testable.

    `melspectrogram`: (1, samples) raw int16 values as float32 → (rows, 32).
    `embedding`: (batch, 76, 32, 1) → (batch, 96).
    `classifier`: (1, window, 96) → a single score.
    """

    melspectrogram: Net
    embedding: Net
    classifier: Net
    window: int


def scale_mel(rows: Floats) -> Floats:
    # openWakeWord's fixed transform; its embedding model was trained on this scale.
    return rows / np.float32(10) + np.float32(2)


class WakeWordPipeline:
    """openWakeWord's streaming state over int16 frames of exactly `FRAME_SAMPLES`."""

    def __init__(self, nets: WakeNets) -> None:
        self._nets: WakeNets = nets
        self._seed: Floats = self._seed_features()
        if self._seed.shape[0] < nets.window:
            msg = f"classifier wants {nets.window} embeddings; at most {self._seed.shape[0]}"
            raise ValueError(msg)
        self._context: npt.NDArray[np.int16] = np.empty(0, dtype=np.int16)
        self._mel: Floats = np.ones((EMBEDDING_WINDOW, MEL_BINS), dtype=np.float32)
        self._features: Floats = self._seed[-nets.window :]
        self._frames: int = 0

    def _seed_features(self) -> Floats:
        noise = np.random.default_rng(0).integers(-1000, 1000, SEED_SAMPLES, dtype=np.int16)
        mel = scale_mel(self._nets.melspectrogram(noise.astype(np.float32)[np.newaxis]))
        starts = range(0, len(mel) - EMBEDDING_WINDOW + 1, EMBEDDING_STEP)
        windows = np.stack([mel[i : i + EMBEDDING_WINDOW] for i in starts])
        return self._nets.embedding(windows[..., np.newaxis])

    def reset(self) -> None:
        self._context = np.empty(0, dtype=np.int16)
        self._mel = np.ones((EMBEDDING_WINDOW, MEL_BINS), dtype=np.float32)
        self._features = self._seed[-self._nets.window :]
        self._frames = 0

    def score(self, frame: npt.NDArray[np.int16]) -> float:
        if frame.shape != (FRAME_SAMPLES,):
            msg = f"a frame is {FRAME_SAMPLES} samples, got {frame.shape}"
            raise ValueError(msg)
        audio = np.concatenate((self._context, frame))
        self._context = audio[-CONTEXT_SAMPLES:]
        rows = scale_mel(self._nets.melspectrogram(audio.astype(np.float32)[np.newaxis]))
        self._mel = np.vstack((self._mel, rows))[-EMBEDDING_WINDOW:]
        embedding = self._nets.embedding(self._mel[np.newaxis, :, :, np.newaxis])
        self._features = np.vstack((self._features, embedding))[-self._nets.window :]
        score = self._nets.classifier(self._features[np.newaxis])
        self._frames += 1
        if self._frames <= WARM_UP_FRAMES:
            return 0.0
        return float(score.max())


class OpenWakeWordDetector:
    """A `WakeWordDetector` on the CPU, one thread per model: the models are ~1 MB each
    and run every 80 ms, where a GPU round trip would cost more than the work.

    `features` is the directory of `OPENWAKEWORD_FEATURES`; `classifier` is any
    openWakeWord ONNX classifier, a stock one from the store or one trained by the user.
    The models load here; nothing is downloaded.
    """

    def __init__(self, features: Path, classifier: Path) -> None:
        require(OPENWAKEWORD_FEATURES, features)
        if not classifier.is_file():
            msg = f"wake word model {classifier} is not a file"
            raise WakeModelError(msg)
        self._frames: FrameBuffer = FrameBuffer()
        self._pipeline: WakeWordPipeline = WakeWordPipeline(load_nets(features, classifier))

    def feed(self, pcm: bytes) -> Sequence[float]:
        return [
            self._pipeline.score(np.frombuffer(frame, dtype="<i2").astype(np.int16))
            for frame in self._frames.push(pcm)
        ]

    def reset(self) -> None:
        self._frames.clear()
        self._pipeline.reset()


class _Input(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def shape(self) -> Sequence[int | str | None]: ...


class _Session(Protocol):
    """The part of `onnxruntime.InferenceSession` used here, typed."""

    def get_inputs(self) -> Sequence[_Input]: ...
    def run(self, output_names: None, input_feed: Mapping[str, Floats]) -> Sequence[object]: ...


def _session(path: Path) -> _Session:
    options = onnxruntime.SessionOptions()  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    options.inter_op_num_threads = 1
    options.intra_op_num_threads = 1
    return onnxruntime.InferenceSession(
        str(path),
        sess_options=options,  # pyright: ignore[reportUnknownArgumentType]
        providers=providers(Device.CPU),
    )


def _net(session: _Session, shape: Callable[[Floats], Floats]) -> Net:
    name = session.get_inputs()[0].name

    def run(x: Floats) -> Floats:
        return shape(np.asarray(session.run(None, {name: x})[0], dtype=np.float32))

    return run


def load_nets(features: Path, classifier: Path) -> WakeNets:
    try:
        model = _session(classifier)
    except Exception as error:
        msg = f"wake word model {classifier} does not load: {error}"
        raise WakeModelError(msg) from error
    window = model.get_inputs()[0].shape[1]
    if not isinstance(window, int):
        msg = f"wake word model {classifier} has no fixed embedding window"
        raise WakeModelError(msg)
    return WakeNets(
        melspectrogram=_net(
            _session(features / "melspectrogram.onnx"), lambda x: x.reshape(-1, MEL_BINS)
        ),
        embedding=_net(
            _session(features / "embedding_model.onnx"), lambda x: x.reshape(len(x), -1)
        ),
        classifier=_net(model, lambda x: x),
        window=window,
    )
