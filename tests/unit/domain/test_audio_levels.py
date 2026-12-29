import struct

import pytest

from orfeo.domain.audio import levels


def tone(amplitude: int, samples: int) -> bytes:
    """A square wave at `amplitude`: its RMS is the amplitude itself."""
    return struct.pack(
        f"<{samples}h", *(amplitude if i % 2 else -amplitude for i in range(samples))
    )


def test_silence_is_zero_and_full_scale_is_one() -> None:
    assert levels(bytes(800 * 2)) == (0.0,)
    assert levels(tone(32767, 800)) == (1.0,)


def test_levels_follow_decibels_and_the_floor_is_zero() -> None:
    # 20·log10(328/32768) ≈ -40 dB: two thirds of the way up from the -60 dB floor.
    assert levels(tone(328, 800)) == (pytest.approx(0.333, abs=0.002),)
    assert levels(tone(3, 800)) == (0.0,)


def test_one_level_per_50_ms_a_short_tail_counting_as_one() -> None:
    pcm = tone(32767, 800) + bytes(800 * 2) + tone(32767, 100) + b"\x01"
    assert levels(pcm) == (1.0, 0.0, 1.0)
    assert levels(b"") == ()
