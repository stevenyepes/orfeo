"""Push-to-talk clip arithmetic (D-051): pre-roll, the press limit, trimming to speech."""

from collections.abc import Sequence

from orfeo.domain.audio import BYTES_PER_SECOND, SAMPLE_RATE, SAMPLE_WIDTH, Span

PRE_ROLL_SECONDS = 0.3
"""How far back a press reaches, so key latency never clips the first syllable."""
MAX_PRESS_SECONDS = 30.0
"""A press longer than this is released for the user: a stuck key cannot grow memory."""
SPEECH_PAD_SECONDS = 0.15
"""Kept around the speech VAD found: detectors cut soft onsets and trailing consonants."""


def sample_count(seconds: float) -> int:
    return round(seconds * SAMPLE_RATE)


def byte_count(seconds: float) -> int:
    return sample_count(seconds) * SAMPLE_WIDTH


PRE_ROLL_BYTES = byte_count(PRE_ROLL_SECONDS)
MAX_CLIP_BYTES = byte_count(PRE_ROLL_SECONDS + MAX_PRESS_SECONDS)
SPEECH_PAD = sample_count(SPEECH_PAD_SECONDS)


def duration(pcm: bytes) -> float:
    return len(pcm) / BYTES_PER_SECOND


def whole_samples(pcm: bytes) -> bytes:
    """`pcm` without a trailing half sample."""
    return pcm[: len(pcm) - len(pcm) % SAMPLE_WIDTH]


def front_cut(buffered: int, offset: int, keep: int) -> int:
    """How many bytes to drop from the front of a buffer so at most `keep` remain and
    what remains starts on a sample.

    `offset` is where the buffer starts in the stream: the microphone may hand over
    chunks of any length, so the buffer need not start on a sample boundary.
    """
    cut = max(0, buffered - keep)
    cut += -(offset + cut) % SAMPLE_WIDTH
    return min(cut, buffered)


def speech_window(spans: Sequence[Span], samples: int, pad: int = SPEECH_PAD) -> Span | None:
    """The part of a `samples`-long clip worth transcribing: from the first speech to the
    last, widened by `pad` on each side. None when there is no speech inside the clip."""
    inside = [s for s in spans if s.start < samples]
    if not inside:
        return None
    start = max(0, min(s.start for s in inside) - pad)
    end = min(samples, max(s.end for s in inside) + pad)
    return Span(start, end)


def cut(pcm: bytes, span: Span) -> bytes:
    return pcm[span.start * SAMPLE_WIDTH : span.end * SAMPLE_WIDTH]
