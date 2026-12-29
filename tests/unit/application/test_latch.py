from orfeo.application.latch import LatchedDictation, LatchEvent, Segment, Stopped, Unlatched
from orfeo.domain.clip import sample_count
from orfeo.domain.endpoint import Endpointing
from orfeo.domain.latch import Reason
from tests.fakes import LoudDetector, silence, word

CHUNK = 3_200
"""0.1 s, the default VAD cadence."""
HELLO = word(1, 0.5)
WORLD = word(2, 0.6)


class Harness:
    def __init__(self, rules: Endpointing | None = None, limit: float = 300.0) -> None:
        self.vad: LoudDetector = LoudDetector()
        self.events: list[LatchEvent] = []
        self.latch: LatchedDictation = LatchedDictation(
            self.vad, self.events.append, rules=rules or Endpointing(), limit=limit
        )

    def say(self, pcm: bytes, chunk: int = CHUNK) -> None:
        for start in range(0, len(pcm), chunk):
            self.latch.feed(pcm[start : start + chunk])


def padded(pcm: bytes) -> bytes:
    return silence(0.15) + pcm + silence(0.15)


def test_unlatched_the_stream_is_not_listened_to() -> None:
    h = Harness()
    h.say(HELLO + silence(1.0))
    assert (h.events, h.vad.calls) == ([], [])
    assert not h.latch.active


def test_each_stretch_of_speech_is_a_segment_in_order() -> None:
    h = Harness()
    h.say(silence(1.0))
    assert h.latch.start(idle=8.0) == 1
    assert h.latch.active
    h.say(silence(0.5) + HELLO + silence(0.8) + WORLD + silence(0.4))
    assert h.events == [Segment(1, padded(HELLO))]
    h.say(silence(0.4))
    assert h.events == [Segment(1, padded(HELLO)), Segment(1, padded(WORLD))]
    assert h.latch.active


def test_a_pause_shorter_than_the_end_silence_stays_in_one_segment() -> None:
    h = Harness()
    _ = h.latch.start(idle=8.0)
    h.say(silence(0.5) + HELLO + silence(0.5) + WORLD + silence(0.8))
    assert h.events == [Segment(1, padded(HELLO + silence(0.5) + WORLD))]


def test_long_speech_is_cut_at_the_utterance_limit() -> None:
    h = Harness(Endpointing(limit=sample_count(2.0)))
    _ = h.latch.start(idle=8.0)
    h.say(word(3, 3.0) + silence(0.8))
    assert h.events == [Segment(1, word(3, 2.0)), Segment(1, word(3, 1.0) + silence(0.15))]


def test_silence_before_speech_does_not_count_against_the_limit() -> None:
    h = Harness(Endpointing(limit=sample_count(2.0)))
    _ = h.latch.start(idle=60.0)
    h.say(silence(5.0) + HELLO + silence(0.8))
    assert h.events == [Segment(1, padded(HELLO))]


def test_it_ends_by_itself_after_the_idle_wait() -> None:
    h = Harness()
    _ = h.latch.start(idle=2.0)
    h.say(silence(1.9))
    assert h.events == []
    h.say(silence(0.1))
    assert h.events == [Unlatched(1, Reason.IDLE)]
    assert not h.latch.active


def test_speech_puts_off_the_idle_end() -> None:
    h = Harness()
    _ = h.latch.start(idle=2.0)
    h.say(silence(1.5) + HELLO + silence(1.5))
    assert h.events == [Segment(1, padded(HELLO))]
    h.say(silence(0.5))
    assert h.events == [Segment(1, padded(HELLO)), Unlatched(1, Reason.IDLE)]


def test_at_the_limit_it_ends_and_keeps_what_was_being_said() -> None:
    h = Harness(limit=2.0)
    _ = h.latch.start(idle=8.0)
    h.say(silence(1.0) + word(4, 1.0))
    assert h.events == [Unlatched(1, Reason.LIMIT), Segment(1, silence(0.15) + word(4, 1.0))]


def test_a_tap_ends_it_and_hands_back_what_was_being_said() -> None:
    h = Harness()
    _ = h.latch.start(idle=8.0)
    h.say(silence(0.5) + HELLO)
    assert h.latch.stop(Reason.TAP) == Stopped(1, silence(0.15) + HELLO)
    assert h.events == []
    assert not h.latch.active
    h.say(WORLD + silence(1.0))
    assert h.events == []


def test_a_cancel_drops_what_was_being_said() -> None:
    h = Harness()
    _ = h.latch.start(idle=8.0)
    h.say(HELLO)
    assert h.latch.stop(Reason.CANCEL) == Stopped(1, None)


def test_a_stop_after_silence_hands_back_nothing() -> None:
    h = Harness()
    _ = h.latch.start(idle=8.0)
    h.say(HELLO + silence(0.8))
    assert h.latch.stop(Reason.TAP) == Stopped(1, None)


def test_only_one_latch_at_a_time_and_each_is_a_new_session() -> None:
    h = Harness()
    assert h.latch.stop(Reason.TAP) is None
    assert h.latch.start(idle=8.0) == 1
    assert h.latch.start(idle=8.0) is None
    _ = h.latch.stop(Reason.TAP)
    assert h.latch.start(idle=8.0) == 2
    h.say(silence(0.5) + HELLO + silence(0.8))
    assert h.events == [Segment(2, padded(HELLO))]


def test_a_latch_started_mid_sample_keeps_the_samples_aligned() -> None:
    h = Harness()
    speech = bytes((1, 2)) * sample_count(0.5)
    stream = silence(0.5) + speech + silence(0.8)
    h.latch.feed(stream[:1])
    _ = h.latch.start(idle=8.0)
    h.say(stream[1:], chunk=3_201)
    assert h.events == [Segment(1, padded(speech))]
