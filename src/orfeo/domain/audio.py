import math
import sys
from array import array
from dataclasses import dataclass
from enum import StrEnum

# Every clip inside Orfeo is 16 kHz mono signed 16-bit little-endian PCM (D-051): what
# Parakeet and Silero take, and what pw-record is asked for, so nothing is resampled.
SAMPLE_RATE = 16_000
SAMPLE_WIDTH = 2
BYTES_PER_SECOND = SAMPLE_RATE * SAMPLE_WIDTH
# The wake word scores 80 ms frames, openWakeWord's unit.
WAKE_FRAME_SAMPLES = 1280


class Device(StrEnum):
    """Where a speech model runs."""

    CUDA = "cuda"
    CPU = "cpu"


class Mode(StrEnum):
    """What a push-to-talk press is for. Separate triggers, never an inferred mode."""

    COMMAND = "command"
    DICTATION = "dictation"


@dataclass(frozen=True, slots=True)
class Span:
    """Speech found by voice activity detection, in samples from the clip's start."""

    start: int
    end: int

    def __post_init__(self) -> None:
        if not 0 <= self.start < self.end:
            msg = f"a span needs 0 <= start < end, got {self.start}..{self.end}"
            raise ValueError(msg)


LEVEL_SECONDS = 0.05
"""How much audio one microphone level stands for: a UI draws one bar per level (D-139)."""
LEVEL_FLOOR_DB = -60.0
"""The quietest level above zero: room noise sits near it, speech well above."""


def levels(pcm: bytes) -> tuple[float, ...]:
    """The loudness of each `LEVEL_SECONDS` of `pcm`, from 0 (silence, or at most
    `LEVEL_FLOOR_DB` below full scale) to 1 (full scale): RMS on a decibel scale, which
    follows how loud speech sounds better than the raw amplitude. A trailing part
    shorter than a level counts as one; an odd byte at the end is ignored."""
    samples = array("h", pcm[: len(pcm) - len(pcm) % SAMPLE_WIDTH])
    if sys.byteorder == "big":
        samples.byteswap()
    size = round(LEVEL_SECONDS * SAMPLE_RATE)
    return tuple(_level(samples[at : at + size]) for at in range(0, len(samples), size))


def _level(samples: array[int]) -> float:
    power = sum(sample * sample for sample in samples) / len(samples)
    if power == 0:
        return 0.0
    decibels = 10 * math.log10(power / 32768**2)
    return round(max(0.0, min(1.0, 1 - decibels / LEVEL_FLOOR_DB)), 3)
