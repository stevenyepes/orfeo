import pytest

from orfeo.domain.audio import Span
from orfeo.domain.endpoint import (
    ENDPOINTING,
    Capped,
    Continue,
    Ended,
    Endpointing,
    NoSpeech,
    endpoint,
    splice,
)

RULES = Endpointing(end_silence=700, no_speech=3_000, limit=30_000, pad=150, every=100, tail=1_000)


def test_the_defaults_are_the_decided_lengths() -> None:
    assert ENDPOINTING.end_silence == 11_200  # 0.7 s
    assert ENDPOINTING.no_speech == 48_000  # 3 s
    assert ENDPOINTING.limit == 480_000  # 30 s, as a press
    assert ENDPOINTING.pad == 2_400  # 0.15 s, as a press
    assert ENDPOINTING.every == 1_600  # 0.1 s
    assert ENDPOINTING.tail == 16_000  # 1 s


def test_speech_still_going_continues() -> None:
    assert endpoint([Span(1_000, 2_000)], 2_000, rules=RULES) == Continue()


def test_a_pause_shorter_than_the_end_silence_continues() -> None:
    assert endpoint([Span(1_000, 2_000)], 2_699, rules=RULES) == Continue()


def test_enough_silence_after_speech_ends_it_with_the_padded_window() -> None:
    spans = [Span(1_000, 2_000), Span(2_400, 3_000)]
    assert endpoint(spans, 3_700, rules=RULES) == Ended(Span(850, 3_150))


def test_the_silence_is_counted_from_the_last_speech() -> None:
    spans = [Span(1_000, 2_000), Span(2_600, 3_000)]
    assert endpoint(spans, 3_000 + 699, rules=RULES) == Continue()


def test_no_speech_by_the_deadline_gives_up() -> None:
    assert endpoint([], 2_999, rules=RULES) == Continue()
    assert endpoint([], 3_000, rules=RULES) == NoSpeech()


def test_speech_before_since_is_lead_in() -> None:
    lead_in = [Span(100, 900)]
    assert endpoint(lead_in, 1_900, since=1_000, rules=RULES) == Continue()
    assert endpoint(lead_in, 4_000, since=1_000, rules=RULES) == NoSpeech()


def test_lead_in_is_kept_in_the_window_once_speech_follows() -> None:
    spans = [Span(100, 900), Span(2_000, 2_500)]
    assert endpoint(spans, 3_200, since=1_000, rules=RULES) == Ended(Span(0, 2_650))


def test_speech_running_through_since_belongs_to_the_utterance() -> None:
    spans = [Span(100, 1_200)]
    assert endpoint(spans, 1_900, since=1_000, rules=RULES) == Ended(Span(0, 1_350))


def test_the_limit_caps_an_utterance_that_never_pauses() -> None:
    spans = [Span(0, 30_000)]
    assert endpoint([Span(0, 29_999)], 29_999, rules=RULES) == Continue()
    assert endpoint(spans, 30_000, rules=RULES) == Capped(Span(0, 30_000))


def test_the_limit_runs_from_since() -> None:
    spans = [Span(5_000, 35_000)]
    assert endpoint(spans, 35_000, since=5_000, rules=RULES) == Capped(Span(4_850, 35_000))


def test_a_cap_with_only_lead_in_has_no_window() -> None:
    rules = Endpointing(no_speech=50_000, limit=2_000)
    assert endpoint([Span(0, 500)], 3_000, since=1_000, rules=rules) == Capped(None)


def test_speech_reported_past_the_clip_is_ignored() -> None:
    assert endpoint([Span(2_000, 2_500)], 1_000, rules=RULES) == Continue()


def test_a_later_segment_waits_for_its_own_speech() -> None:
    """Latched dictation: the stream goes on past each end, and the next segment's waits
    run from where the last one was cut."""
    spans = [Span(5_000, 5_500)]
    assert endpoint(spans, 6_000, since=4_000, rules=RULES) == Continue()
    assert endpoint(spans, 6_200, since=4_000, rules=RULES) == Ended(Span(4_850, 5_650))
    assert endpoint([], 6_999, since=4_000, rules=RULES) == Continue()
    assert endpoint([], 7_000, since=4_000, rules=RULES) == NoSpeech()


@pytest.mark.parametrize(
    ("field", "value"),
    [("end_silence", 0), ("no_speech", 0), ("limit", -1), ("every", 0), ("tail", 0), ("pad", -1)],
)
def test_rules_reject_impossible_lengths(field: str, value: int) -> None:
    with pytest.raises(ValueError, match=field):
        _ = Endpointing(**{field: value})


def test_every_bad_rule_is_reported() -> None:
    with pytest.raises(ValueError, match=r"end_silence.*; pad"):
        _ = Endpointing(end_silence=0, pad=-1)


def test_splice_keeps_what_came_before_and_shifts_the_fresh_analysis() -> None:
    known = [Span(0, 100), Span(800, 1_200), Span(1_500, 1_600)]
    fresh = [Span(10, 50)]
    assert splice(known, fresh, 1_000) == [Span(0, 100), Span(800, 1_000), Span(1_010, 1_050)]


def test_splice_of_nothing_new_is_what_was_known() -> None:
    assert splice([Span(0, 100)], [], 500) == [Span(0, 100)]
    assert splice([], [Span(0, 10)], 0) == [Span(0, 10)]
