"""The speech adapters on the real downloaded models (D-052). Not in the default run:
`mise run check-models`, after `orfeo models pull`."""

import math
import os
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from orfeo.application.ports import Failure
from orfeo.domain.audio import BYTES_PER_SECOND, SAMPLE_RATE, Device
from orfeo.domain.language import Language
from orfeo.domain.voice import Engine, Sound
from orfeo.entrypoints.bootstrap import SpeechModels, build_local_voice, build_speech_models

pytestmark = pytest.mark.models

# A spoken "front center", shipped with alsa-utils at 48 kHz.
SPOKEN = Path("/usr/share/sounds/alsa/Front_Center.wav")
SILENCE = bytes(BYTES_PER_SECOND)


@pytest.fixture(scope="module")
def cuda() -> SpeechModels:
    speech = build_speech_models(Device.CUDA)
    assert speech.warm_up() is None
    return speech


@pytest.fixture(scope="module")
def spoken() -> bytes:
    """`SPOKEN` at 16 kHz: every three samples averaged, a crude but adequate low-pass."""
    if not SPOKEN.is_file():
        pytest.fail(f"{SPOKEN} is missing: install alsa-utils for this check")
    with wave.open(str(SPOKEN), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 48_000)
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    usable = samples[: samples.size - samples.size % 3]
    return usable.reshape(-1, 3).mean(axis=1).astype("<i2").tobytes()


def test_silence_has_no_speech_and_no_words(cuda: SpeechModels) -> None:
    assert cuda.detector.speech(SILENCE) == []
    assert cuda.transcriber.transcribe(SILENCE) == ""


def test_hears_a_spoken_phrase(cuda: SpeechModels, spoken: bytes) -> None:
    text = cuda.transcriber.transcribe(spoken)
    assert isinstance(text, str)
    assert "front" in text.lower()
    assert "center" in text.lower()


def test_finds_the_speech_in_a_clip(cuda: SpeechModels, spoken: bytes) -> None:
    spans = cuda.detector.speech(SILENCE + spoken + SILENCE)
    seconds = [(span.start / SAMPLE_RATE, span.end / SAMPLE_RATE) for span in spans]
    assert seconds, "no speech found"
    # One second of silence on each side; Silero pads each span by 30 ms.
    assert seconds[0][0] >= 0.95, seconds
    assert seconds[-1][1] <= 1 + len(spoken) / BYTES_PER_SECOND + 0.05, seconds


@pytest.mark.usefixtures("cuda")
def test_cuda_runs_on_the_gpu() -> None:
    # onnxruntime falls back to the CPU when it cannot load CUDA; only the driver can
    # tell whether this process really holds GPU memory.
    apps = subprocess.run(
        ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert str(os.getpid()) in apps


def test_cpu_works_too(spoken: bytes) -> None:
    speech = build_speech_models(Device.CPU)
    text = speech.transcriber.transcribe(spoken)
    assert isinstance(text, str)
    assert "front" in text.lower()


@pytest.mark.parametrize(
    ("text", "language", "voice"),
    [
        ("La capital de Australia es Canberra, no Sídney.", Language.ES, "ef_dora"),
        ("The capital of Australia is Canberra, not Sydney.", Language.EN, "af_heart"),
    ],
)
def test_kokoro_says_a_sentence(text: str, language: Language, voice: str) -> None:
    kokoro = build_local_voice(Engine.KOKORO, Device.CUDA)
    assert not isinstance(kokoro, Failure)
    sound = kokoro.synthesize(text, language, voice)
    assert isinstance(sound, Sound), sound
    # ~3 s of voice: neither silence nor a clipped roar.
    assert 2.0 < sound.seconds < 5.0, sound.seconds
    samples = np.frombuffer(sound.pcm, dtype="<i2").astype(np.float32)
    level = math.sqrt(float(np.mean(np.square(samples)))) / 32768
    assert 0.02 < level < 0.5, level


@pytest.mark.parametrize(
    "text",
    [
        "La capital de Australia es Canberra, no Sídney.",
        "Tienes una reunión con Michael Johnson a las cinco.",
    ],
)
def test_phonon_says_a_sentence_in_nico_s_voice(text: str) -> None:
    phonon = build_local_voice(Engine.PHONON, Device.CPU)
    assert not isinstance(phonon, Failure)
    sound = phonon.synthesize(text, Language.ES, "Nico")
    assert isinstance(sound, Sound), sound
    assert sound.rate == 24_000
    assert 2.0 < sound.seconds < 6.0, sound.seconds
    samples = np.frombuffer(sound.pcm, dtype="<i2").astype(np.float32)
    level = math.sqrt(float(np.mean(np.square(samples)))) / 32768
    assert 0.02 < level < 0.5, level


def test_phonon_names_the_pulled_voices_for_one_it_lacks() -> None:
    phonon = build_local_voice(Engine.PHONON, Device.CPU)
    assert not isinstance(phonon, Failure)
    failure = phonon.synthesize("Hola.", Language.ES, "Zoey")
    assert isinstance(failure, Failure)
    assert str(failure).startswith("phonon: no voice 'Zoey' (pulled: Nico, ")
