"""The wake word detector on the real downloaded models (stock "hey jarvis"). Not in the
default run: `mise run check-models`, after `orfeo models pull`."""

import io
import shutil
import subprocess
import time
import wave
from pathlib import Path

import numpy as np
import pytest

from orfeo.adapters.speech.models import HEY_JARVIS
from orfeo.adapters.speech.wakeword import FRAME_BYTES
from orfeo.application.ports import WakeWordDetector
from orfeo.domain.audio import BYTES_PER_SECOND, SAMPLE_RATE
from orfeo.entrypoints.bootstrap import build_model_store, build_wakeword

pytestmark = pytest.mark.models

SILENCE = bytes(3 * BYTES_PER_SECOND)
# A spoken "front center", shipped with alsa-utils at 48 kHz.
FRONT_CENTER = Path("/usr/share/sounds/alsa/Front_Center.wav")


def resampled(wav_bytes: bytes) -> bytes:
    """A mono 16-bit WAV at any rate as 16 kHz PCM, by linear interpolation: crude, but
    enough for a synthetic voice."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth()) == (1, 2)
        rate = wav.getframerate()
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    times = np.arange(int(samples.size * SAMPLE_RATE / rate)) * rate / SAMPLE_RATE
    return np.interp(times, np.arange(samples.size), samples).astype("<i2").tobytes()


@pytest.fixture(scope="module")
def hey_jarvis() -> bytes:
    """Hey Jarvis, from espeak-ng, with a second of silence on each side."""
    if shutil.which("espeak-ng") is None:
        pytest.fail("espeak-ng is missing: install it for this check")
    spoken = subprocess.run(
        ["espeak-ng", "-v", "en-us", "-s", "140", "--stdout", "hey jarvis"],  # noqa: S607
        capture_output=True,
        check=True,
    ).stdout
    second = bytes(BYTES_PER_SECOND)
    return second + resampled(spoken) + second


@pytest.fixture(scope="module")
def front_center() -> bytes:
    if not FRONT_CENTER.is_file():
        pytest.fail(f"{FRONT_CENTER} is missing: install alsa-utils for this check")
    return resampled(FRONT_CENTER.read_bytes())


def fresh() -> WakeWordDetector:
    return build_wakeword()


def scores(pcm: bytes, chunk: int = FRAME_BYTES) -> list[float]:
    detector = fresh()
    return [s for i in range(0, len(pcm), chunk) for s in detector.feed(pcm[i : i + chunk])]


def test_silence_scores_low() -> None:
    assert max(scores(SILENCE)) < 0.05


def test_other_words_score_low(front_center: bytes) -> None:
    assert max(scores(front_center)) < 0.2


def test_the_wake_word_scores_high_where_it_is_said(hey_jarvis: bytes) -> None:
    result = scores(hey_jarvis)
    peak = int(np.argmax(result))
    assert result[peak] > 0.8
    peak_seconds = (peak + 1) * FRAME_BYTES / BYTES_PER_SECOND
    assert 1.0 < peak_seconds < len(hey_jarvis) / BYTES_PER_SECOND - 0.5


def test_one_score_per_frame_however_the_audio_arrives(hey_jarvis: bytes) -> None:
    whole = scores(hey_jarvis)
    assert len(whole) == len(hey_jarvis) // FRAME_BYTES
    assert scores(hey_jarvis, chunk=777) == whole
    assert scores(hey_jarvis, chunk=SAMPLE_RATE) == whole


def test_reset_starts_over(hey_jarvis: bytes) -> None:
    detector = fresh()
    first = list(detector.feed(hey_jarvis))
    detector.reset()
    assert list(detector.feed(hey_jarvis)) == first


def test_a_custom_classifier_is_given_by_path(hey_jarvis: bytes) -> None:
    classifier = build_model_store().require(HEY_JARVIS) / HEY_JARVIS.files[0]
    custom = build_wakeword(classifier)
    assert list(custom.feed(hey_jarvis)) == scores(hey_jarvis)


def test_a_frame_costs_little_cpu(hey_jarvis: bytes) -> None:
    detector = fresh()
    started = time.perf_counter()
    result = detector.feed(hey_jarvis)
    per_frame = (time.perf_counter() - started) / len(result)
    assert per_frame < 0.01, f"{per_frame * 1000:.2f} ms per 80 ms frame"
