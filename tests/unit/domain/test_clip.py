import pytest

from orfeo.domain.audio import Span
from orfeo.domain.clip import (
    MAX_CLIP_BYTES,
    PRE_ROLL_BYTES,
    SPEECH_PAD,
    byte_count,
    cut,
    duration,
    front_cut,
    speech_window,
    whole_samples,
)


def test_the_limits_are_whole_samples_of_the_decided_length() -> None:
    assert PRE_ROLL_BYTES == 9_600  # 0.3 s
    assert MAX_CLIP_BYTES == 969_600  # 0.3 s + 30 s
    assert SPEECH_PAD == 2_400  # 0.15 s
    assert byte_count(1) == 32_000
    assert duration(bytes(16_000)) == 0.5


def test_speech_is_padded_and_spans_every_detected_part() -> None:
    spans = [Span(10_000, 12_000), Span(20_000, 21_000)]
    assert speech_window(spans, 40_000, pad=100) == Span(9_900, 21_100)


def test_the_padding_stops_at_the_clip_edges() -> None:
    assert speech_window([Span(50, 900)], 1_000, pad=100) == Span(0, 1_000)


def test_no_speech_is_no_window() -> None:
    assert speech_window([], 1_000) is None


def test_a_span_beyond_the_clip_is_ignored_and_one_overhanging_is_clamped() -> None:
    assert speech_window([Span(1_000, 1_200)], 1_000, pad=0) is None
    assert speech_window([Span(900, 1_200)], 1_000, pad=0) == Span(900, 1_000)


def test_cut_takes_samples_not_bytes() -> None:
    pcm = bytes(range(10))
    assert cut(pcm, Span(1, 3)) == bytes([2, 3, 4, 5])


def test_whole_samples_drops_a_trailing_half_sample() -> None:
    assert whole_samples(b"abcde") == b"abcd"
    assert whole_samples(b"abcd") == b"abcd"


@pytest.mark.parametrize(
    ("buffered", "offset", "keep", "cut_bytes"),
    [
        (10, 0, 20, 0),  # under the limit: keep all
        (30, 0, 20, 10),  # over: drop the oldest
        (31, 0, 20, 12),  # the rest would start mid-sample: drop one more byte
        (31, 1, 20, 11),  # the buffer itself starts mid-sample
        (9, 1, 20, 1),  # under the limit, but starting mid-sample
        (1, 1, 20, 1),  # never more than there is
    ],
)
def test_the_pre_roll_keeps_the_newest_bytes_on_a_sample_boundary(
    buffered: int, offset: int, keep: int, cut_bytes: int
) -> None:
    assert front_cut(buffered, offset, keep) == cut_bytes
    assert (offset + cut_bytes) % 2 == 0 or cut_bytes == buffered
