from orfeo.application.wake import (
    FollowUp,
    FollowUpEnded,
    GaveUp,
    Utterance,
    WakeEvent,
    WakeListener,
    Woke,
)
from orfeo.domain.clip import sample_count
from orfeo.domain.endpoint import Endpointing
from orfeo.domain.wake import Asleep, Following, Hearing, Listening, Pressed, Wake
from tests.fakes import LoudDetector, TriggerDetector, silence, word

CHUNK = 3_200
"""0.1 s, the default VAD cadence."""
ORFEO = word(200, 0.4) + word(201, 0.1)
"""The detector fires on its last 0.1 s, as a real one does once the word is over."""
COMMAND = word(7, 0.6)


class Harness:
    def __init__(self, wake: Wake | None = None, rules: Endpointing | None = None) -> None:
        self.detector: TriggerDetector = TriggerDetector()
        self.vad: LoudDetector = LoudDetector()
        self.events: list[WakeEvent] = []
        self.listener: WakeListener = WakeListener(
            self.detector,
            self.vad,
            self.events.append,
            wake=wake or Wake(),
            rules=rules or Endpointing(),
        )

    def say(self, pcm: bytes, chunk: int = CHUNK) -> None:
        for start in range(0, len(pcm), chunk):
            self.listener.feed(pcm[start : start + chunk])


def padded(pcm: bytes) -> bytes:
    return silence(0.15) + pcm + silence(0.15)


def test_after_the_wake_word_the_utterance_is_recorded_with_it() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO)
    assert h.events == [Woke()]
    assert isinstance(h.listener.phase, Listening)
    h.say(COMMAND + silence(0.8))
    assert h.events == [Woke(), Utterance(padded(ORFEO + COMMAND), needs_wake_phrase=True)]
    assert isinstance(h.listener.phase, Hearing)


def test_the_detector_is_fed_only_while_waiting_for_the_wake_word() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + COMMAND + silence(0.8))
    assert (len(h.detector.fed), h.detector.resets) == (25, 1)
    h.listener.heard(addressed=False)
    h.say(silence(0.1))
    assert (len(h.detector.fed), h.detector.resets) == (26, 2)


def test_a_pause_after_the_wake_word_waits_for_the_command() -> None:
    """The wake fires before the word is quite over; that tail is not the command."""
    h = Harness()
    h.say(silence(2) + ORFEO + word(200, 0.1) + silence(1.0) + COMMAND + silence(0.7))
    expected = ORFEO + word(200, 0.1) + silence(1.0) + COMMAND
    assert h.events == [Woke(), Utterance(padded(expected), needs_wake_phrase=True)]


def test_nothing_said_after_the_wake_word_gives_up_and_listens_again() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + silence(3.2))
    assert h.events == [Woke()]
    h.say(silence(0.1))
    assert h.events == [Woke(), GaveUp()]
    assert h.listener.phase == Asleep()
    h.say(ORFEO)
    assert h.events == [Woke(), GaveUp(), Woke()]


def test_a_false_trigger_goes_back_to_sleep_without_a_word() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + COMMAND + silence(0.7))
    h.listener.heard(addressed=False)
    assert h.listener.phase == Asleep()
    h.say(silence(5))
    assert len(h.events) == 2


def test_after_a_command_the_next_utterance_needs_no_wake_word() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + COMMAND + silence(0.7))
    h.listener.heard(addressed=True)
    assert h.events[-1] == FollowUp(4.0)
    assert isinstance(h.listener.phase, Following)
    h.say(silence(1) + word(9, 0.3) + silence(0.7))
    assert h.events[-1] == Utterance(padded(word(9, 0.3)), needs_wake_phrase=False)
    assert len(h.detector.fed) == 25


def test_a_silent_follow_up_window_ends_and_listens_again() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + COMMAND + silence(0.7))
    h.listener.heard(addressed=True)
    h.say(silence(3.9))
    assert h.events[-1] == FollowUp(4.0)
    h.say(silence(0.1))
    assert h.events[-1] == FollowUpEnded()
    assert h.listener.phase == Asleep()


def test_while_orfeo_answers_aloud_the_window_waits_for_the_voice_to_end() -> None:
    """Making the voice takes stream time (the microphone is fed until it plays): none
    of it counts against the window (D-106)."""
    h = Harness()
    h.say(silence(2) + ORFEO + COMMAND + silence(0.7))
    h.listener.heard(addressed=True, voiced=True)
    h.say(silence(5))
    assert len(h.events) == 2
    h.listener.voice_ended()
    assert h.events[-1] == FollowUp(4.0)
    h.say(silence(1) + word(9, 0.3) + silence(0.7))
    assert h.events[-1] == Utterance(padded(word(9, 0.3)), needs_wake_phrase=False)


def test_speech_starting_in_the_follow_up_window_may_run_past_it() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + COMMAND + silence(0.7))
    h.listener.heard(addressed=True)
    h.say(silence(3.5) + word(9, 1.5) + silence(0.7))
    assert h.events[-1] == Utterance(padded(word(9, 1.5)), needs_wake_phrase=False)


def test_one_wake_word_scoring_on_several_frames_wakes_once() -> None:
    h = Harness()
    h.detector = TriggerDetector(frames=3)
    h.listener = WakeListener(h.detector, h.vad, h.events.append)
    h.say(silence(2) + ORFEO + word(201, 0.2))
    assert h.events == [Woke()]


def test_a_press_drops_the_utterance_and_listening_resumes_on_release() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + COMMAND)
    h.listener.press()
    assert h.listener.phase == Pressed()
    h.say(silence(1) + ORFEO + silence(1))
    assert h.events == [Woke()]
    assert len(h.detector.fed) == 25
    h.listener.release()
    h.say(silence(1) + ORFEO)
    assert h.events == [Woke(), Woke()]
    assert h.detector.resets == 2


def test_a_press_during_the_follow_up_window_closes_it_silently() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + COMMAND + silence(0.7))
    h.listener.heard(addressed=True)
    h.listener.press()
    h.say(word(9, 0.3) + silence(5))
    h.listener.release()
    assert h.events[-1] == FollowUp(4.0)


def test_disabled_it_never_listens() -> None:
    h = Harness(wake=Wake(enabled=False))
    h.say(silence(1) + ORFEO + COMMAND + silence(1))
    assert h.events == []
    assert (h.detector.fed, h.detector.resets) == ([], 0)
    assert not h.listener.enabled
    h.listener.enable()
    h.say(silence(1) + ORFEO)
    assert h.events == [Woke()]


def test_disabling_drops_the_utterance() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + COMMAND)
    h.listener.disable()
    h.say(silence(1))
    assert h.events == [Woke()]
    assert (h.listener.phase, h.listener.enabled) == (Asleep(), False)


def test_an_utterance_that_never_pauses_is_capped() -> None:
    h = Harness(rules=Endpointing(limit=sample_count(2.0)))
    h.say(silence(2) + ORFEO + word(7, 3.0))
    assert h.events == [Woke(), Utterance(silence(0.15) + ORFEO + word(7, 2.3), True)]


def test_vad_runs_on_the_tail_at_its_cadence() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + word(7, 2.0))
    assert len(h.vad.calls) == 20
    assert {len(call) for call in h.vad.calls[10:]} == {32_000}


def test_odd_chunks_never_shift_the_samples() -> None:
    h = Harness()
    h.say(silence(2) + ORFEO + COMMAND + silence(1), chunk=3_333)
    assert h.events == [Woke(), Utterance(padded(ORFEO + COMMAND), needs_wake_phrase=True)]


def test_an_invitation_opens_the_follow_up_window_without_a_wake() -> None:
    """D-171: a background session's tool call asked aloud is answered by a word."""
    h = Harness()
    h.say(silence(1))
    h.listener.invite(voiced=True)
    h.say(silence(5))
    assert h.events == []
    h.listener.voice_ended()
    assert h.events[-1] == FollowUp(4.0)
    h.say(silence(1) + word(9, 0.3) + silence(0.7))
    assert h.events[-1] == Utterance(padded(word(9, 0.3)), needs_wake_phrase=False)
