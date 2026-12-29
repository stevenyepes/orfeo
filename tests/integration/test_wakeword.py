"""The openWakeWord port without its models: framing, and the streaming state over fake
networks that check every shape they are given. With the real models:
`test_wakeword_real_models.py` (`mise run check-models`)."""

from pathlib import Path

import numpy as np
import numpy.typing as npt
import pytest

from orfeo.adapters.speech.models import OPENWAKEWORD_FEATURES, ModelMissingError, WakeModelError
from orfeo.adapters.speech.wakeword import (
    FRAME_BYTES,
    FRAME_SAMPLES,
    FrameBuffer,
    OpenWakeWordDetector,
    WakeNets,
    WakeWordPipeline,
)

type Floats = npt.NDArray[np.float32]

WINDOW = 16


class FakeNets:
    """Arithmetic stand-ins with the real models' shapes. A melspectrogram row is the
    mean of its 512-sample window, an embedding the mean of its 76 rows, the score the
    mean of the last embedding; each refuses an input of the wrong shape."""

    def __init__(self) -> None:
        self.mel_inputs: list[Floats] = []
        self.embedding_inputs: list[Floats] = []
        self.classifier_inputs: list[Floats] = []

    def melspectrogram(self, x: Floats) -> Floats:
        assert x.dtype == np.float32
        assert x.ndim == 2
        assert x.shape[0] == 1
        self.mel_inputs.append(x)
        starts = range(0, len(x.reshape(-1)) - 512 + 1, 160)
        means = np.array([x[0, i : i + 512].mean() for i in starts], dtype=np.float32)
        return np.repeat(means[:, np.newaxis], 32, axis=1)

    def embedding(self, x: Floats) -> Floats:
        assert x.dtype == np.float32
        assert x.shape[1:] == (76, 32, 1)
        self.embedding_inputs.append(x)
        return np.repeat(x.mean(axis=(1, 2, 3))[:, np.newaxis], 96, axis=1).astype(np.float32)

    def classifier(self, x: Floats) -> Floats:
        assert x.dtype == np.float32
        assert x.shape == (1, WINDOW, 96)
        self.classifier_inputs.append(x)
        return np.array([[x[0, -1, 0]]], dtype=np.float32)

    def nets(self, window: int = WINDOW) -> WakeNets:
        return WakeNets(self.melspectrogram, self.embedding, self.classifier, window)


def frame(value: int) -> npt.NDArray[np.int16]:
    return np.full(FRAME_SAMPLES, value, dtype=np.int16)


@pytest.fixture
def fake() -> FakeNets:
    return FakeNets()


# --- framing ---------------------------------------------------------------------------


def test_a_frame_is_80_ms() -> None:
    assert FRAME_SAMPLES == 1280
    assert FRAME_BYTES == 2560


def test_whole_frames_come_out_in_order() -> None:
    pcm = bytes(range(256)) * 30
    buffer = FrameBuffer()
    assert buffer.push(pcm[:7000]) == [pcm[:2560], pcm[2560:5120]]
    assert buffer.push(pcm[7000:]) == [pcm[5120:7680]]


def test_a_partial_frame_waits_even_split_mid_sample() -> None:
    buffer = FrameBuffer(size=4)
    assert buffer.push(b"\x01") == []
    assert buffer.push(b"\x02\x03") == []
    assert buffer.push(b"\x04\x05") == [b"\x01\x02\x03\x04"]
    assert buffer.push(b"\x06\x07\x08\x09\x0a\x0b\x0c\x0d") == [
        b"\x05\x06\x07\x08",
        b"\x09\x0a\x0b\x0c",
    ]


def test_clear_drops_the_partial_frame() -> None:
    buffer = FrameBuffer(size=4)
    buffer.push(b"\x01\x02\x03")
    buffer.clear()
    assert buffer.push(b"\x04\x05\x06\x07") == [b"\x04\x05\x06\x07"]


# --- streaming state -------------------------------------------------------------------


def test_the_first_five_frames_score_zero_while_the_buffers_fill(fake: FakeNets) -> None:
    pipeline = WakeWordPipeline(fake.nets())
    scores = [pipeline.score(frame(1000)) for _ in range(7)]
    assert scores[:5] == [0.0] * 5
    assert scores[5] != 0.0
    assert len(fake.classifier_inputs) == 7


def test_each_frame_carries_480_samples_of_context(fake: FakeNets) -> None:
    pipeline = WakeWordPipeline(fake.nets())
    fake.mel_inputs.clear()
    pipeline.score(frame(1))
    pipeline.score(frame(2))
    first, second = fake.mel_inputs
    assert first.tolist() == [[1.0] * 1280]
    assert second.tolist() == [[1.0] * 480 + [2.0] * 1280]


def test_samples_reach_the_melspectrogram_as_raw_int16_values(fake: FakeNets) -> None:
    pipeline = WakeWordPipeline(fake.nets())
    fake.mel_inputs.clear()
    pipeline.score(frame(-32768))
    assert fake.mel_inputs[0].min() == -32768.0


def test_the_embedding_sees_the_last_76_rows_scaled(fake: FakeNets) -> None:
    pipeline = WakeWordPipeline(fake.nets())
    fake.embedding_inputs.clear()
    pipeline.score(frame(30))
    window = fake.embedding_inputs[0][0, :, 0, 0]
    # 76 rows: the initial ones, then the frame's 5 rows as x/10 + 2 = 5.
    assert window.tolist() == [1.0] * 71 + [5.0] * 5
    for _ in range(9):
        pipeline.score(frame(30))
    assert fake.embedding_inputs[-1][0, :, 0, 0].tolist() == [5.0] * 76


def test_the_classifier_sees_the_last_window_of_embeddings(fake: FakeNets) -> None:
    pipeline = WakeWordPipeline(fake.nets())
    for value in (10, 20, 30, 40, 50, 60):
        pipeline.score(frame(value))
    features = fake.classifier_inputs[-1][0, :, 0]
    newest = fake.embedding_inputs[-1].mean()
    assert features[-1] == pytest.approx(newest)
    assert features[-2] == pytest.approx(fake.embedding_inputs[-2].mean())


def test_reset_forgets_everything(fake: FakeNets) -> None:
    pipeline = WakeWordPipeline(fake.nets())
    frames = [frame(v) for v in (100, -200, 300, -400, 500, -600, 700, 800)]
    first = [pipeline.score(f) for f in frames]
    pipeline.reset()
    assert [pipeline.score(f) for f in frames] == first


def test_a_frame_of_another_size_is_refused(fake: FakeNets) -> None:
    with pytest.raises(ValueError, match="1280 samples"):
        WakeWordPipeline(fake.nets()).score(np.zeros(1000, dtype=np.int16))


def test_a_window_longer_than_the_seeded_history_is_refused(fake: FakeNets) -> None:
    with pytest.raises(ValueError, match="classifier wants 64 embeddings"):
        WakeWordPipeline(fake.nets(window=64))


# --- files -----------------------------------------------------------------------------


def write_features(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name in OPENWAKEWORD_FEATURES.files:
        (directory / name).write_bytes(b"not a model")
    return directory


def test_without_the_feature_models_names_the_pull_command(tmp_path: Path) -> None:
    with pytest.raises(ModelMissingError, match="openwakeword-features is missing"):
        OpenWakeWordDetector(tmp_path, tmp_path / "orfeo.onnx")


def test_a_classifier_that_is_not_there_is_refused(tmp_path: Path) -> None:
    features = write_features(tmp_path / "features")
    with pytest.raises(WakeModelError, match=r"orfeo\.onnx is not a file"):
        OpenWakeWordDetector(features, tmp_path / "orfeo.onnx")


def test_a_classifier_that_is_not_a_model_is_refused(tmp_path: Path) -> None:
    features = write_features(tmp_path / "features")
    classifier = tmp_path / "orfeo.onnx"
    classifier.write_bytes(b"not a model")
    with pytest.raises(WakeModelError, match=r"orfeo\.onnx does not load"):
        OpenWakeWordDetector(features, classifier)
