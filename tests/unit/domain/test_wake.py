from dataclasses import replace

import pytest

from orfeo.domain.audio import Span
from orfeo.domain.endpoint import Capped, Continue, Ended, NoSpeech
from orfeo.domain.wake import (
    Asleep,
    Checked,
    CloseFollowUp,
    Finish,
    Following,
    GiveUp,
    Hearing,
    Invite,
    Listening,
    OpenFollowUp,
    Outcome,
    Pressed,
    Release,
    Score,
    Tick,
    Toggle,
    VoiceEnded,
    Voicing,
    Wake,
    WakeUp,
)
from orfeo.domain.wake import Press as PressEvent

WINDOW = Span(0, 16_000)


def woken(at: float = 10.0, refractory: float = 1.0) -> Wake:
    wake, effect = Wake(refractory=refractory).step(Score(at, 0.9))
    assert effect == WakeUp(at)
    return wake


def hearing(at: float = 12.0) -> Wake:
    wake, effect = woken().step(Checked(at, Ended(WINDOW)))
    assert effect == Finish(WINDOW, needs_wake_phrase=True)
    return wake


def voicing(at: float = 13.0) -> Wake:
    wake, effect = hearing().step(Outcome(at, addressed=True, voiced=True))
    assert effect is None
    return wake


def following(at: float = 13.0) -> Wake:
    wake, effect = hearing().step(Outcome(at, addressed=True))
    assert effect == OpenFollowUp(at + 4.0)
    return wake


# --- waking ---------------------------------------------------------------------------


def test_a_score_at_the_threshold_wakes_and_starts_listening() -> None:
    wake, effect = Wake(threshold=0.6).step(Score(10.0, 0.6))
    assert effect == WakeUp(10.0)
    assert wake.phase == Listening(10.0)


def test_a_score_below_the_threshold_does_nothing() -> None:
    wake = Wake(threshold=0.6)
    assert wake.step(Score(10.0, 0.59)) == (wake, None)


def test_scores_are_ignored_while_listening() -> None:
    wake = woken()
    assert wake.step(Score(10.08, 1.0)) == (wake, None)


def test_one_wake_word_cannot_wake_twice() -> None:
    """Back asleep at once (a press came and went), the same "Orfeo" scores on."""
    wake, _ = woken(10.0).step(PressEvent(10.2))
    wake, _ = wake.step(Release(10.4))
    assert wake.phase == Asleep()
    assert wake.step(Score(10.99, 1.0)) == (wake, None)
    _, effect = wake.step(Score(11.0, 1.0))
    assert effect == WakeUp(11.0)


def test_the_refractory_period_is_a_parameter() -> None:
    wake, _ = woken(10.0, refractory=0.0).step(PressEvent(10.1))
    wake, _ = wake.step(Release(10.1))
    assert wake.step(Score(10.1, 1.0))[1] == WakeUp(10.1)


# --- the utterance --------------------------------------------------------------------


def test_listening_continues_until_endpointing_decides() -> None:
    wake = woken()
    assert wake.step(Checked(11.0, Continue())) == (wake, None)


@pytest.mark.parametrize("decision", [Ended(WINDOW), Capped(WINDOW)])
def test_an_utterance_after_the_wake_word_is_handed_over_needing_it(
    decision: Ended | Capped,
) -> None:
    wake, effect = woken().step(Checked(12.0, decision))
    assert effect == Finish(WINDOW, needs_wake_phrase=True)
    assert wake.phase == Hearing(12.0)


@pytest.mark.parametrize("decision", [NoSpeech(), Capped(None)])
def test_nothing_said_after_the_wake_word_gives_up(decision: NoSpeech | Capped) -> None:
    wake, effect = woken().step(Checked(13.0, decision))
    assert effect == GiveUp()
    assert wake.phase == Asleep()


@pytest.mark.parametrize("phase", [Asleep(), Hearing(1.0), Pressed()])
def test_a_late_endpoint_is_ignored_when_not_recording(phase: Asleep | Hearing | Pressed) -> None:
    wake = Wake(phase=phase)
    assert wake.step(Checked(13.0, Ended(WINDOW))) == (wake, None)


# --- what came of it, and the follow-up window ---------------------------------------


def test_an_addressed_utterance_opens_the_follow_up_window() -> None:
    wake, effect = hearing().step(Outcome(13.0, addressed=True))
    assert effect == OpenFollowUp(17.0)
    assert wake.phase == Following(13.0, 17.0)


def test_the_follow_up_window_is_a_parameter() -> None:
    wake, _ = Wake(follow_up=2.5).step(Score(10.0, 1.0))
    wake, _ = wake.step(Checked(11.0, Ended(WINDOW)))
    _, effect = wake.step(Outcome(12.0, addressed=True))
    assert effect == OpenFollowUp(14.5)


def test_no_follow_up_window_goes_back_to_sleep() -> None:
    wake, _ = Wake(follow_up=0.0).step(Score(10.0, 1.0))
    wake, _ = wake.step(Checked(11.0, Ended(WINDOW)))
    wake, effect = wake.step(Outcome(12.0, addressed=True))
    assert (wake.phase, effect) == (Asleep(), None)


def test_a_false_trigger_goes_back_to_sleep_without_a_word() -> None:
    wake, effect = hearing().step(Outcome(13.0, addressed=False))
    assert (wake.phase, effect) == (Asleep(), None)


@pytest.mark.parametrize("phase", [Asleep(), Listening(1.0), Following(1.0, 5.0), Pressed()])
def test_an_outcome_is_ignored_unless_hearing(
    phase: Asleep | Listening | Following | Pressed,
) -> None:
    wake = Wake(phase=phase)
    assert wake.step(Outcome(13.0, addressed=True)) == (wake, None)


# --- an answer said aloud (D-106) -------------------------------------------------------


def test_an_answer_said_aloud_holds_the_follow_up_window_back() -> None:
    wake = voicing(13.0)
    assert wake.phase == Voicing(13.0)


def test_the_follow_up_window_opens_when_the_voice_ends() -> None:
    wake, effect = voicing(13.0).step(VoiceEnded(13.5))
    assert effect == OpenFollowUp(17.5)
    assert wake.phase == Following(13.5, 17.5)


def test_an_unaddressed_utterance_sleeps_even_while_orfeo_speaks() -> None:
    wake, effect = hearing().step(Outcome(13.0, addressed=False, voiced=True))
    assert (wake.phase, effect) == (Asleep(), None)


def test_without_a_follow_up_window_a_voice_changes_nothing() -> None:
    wake, _ = Wake(follow_up=0.0).step(Score(10.0, 1.0))
    wake, _ = wake.step(Checked(11.0, Ended(WINDOW)))
    wake, effect = wake.step(Outcome(12.0, addressed=True, voiced=True))
    assert (wake.phase, effect) == (Asleep(), None)


@pytest.mark.parametrize(
    "phase", [Asleep(), Listening(1.0), Hearing(1.0), Following(1.0, 5.0), Pressed()]
)
def test_a_voice_ending_opens_nothing_unless_waited_for(
    phase: Asleep | Listening | Hearing | Following | Pressed,
) -> None:
    """A press that cut the voice off holds the microphone; a timer said in an open
    window leaves it as it was."""
    wake = Wake(phase=phase)
    assert wake.step(VoiceEnded(13.0)) == (wake, None)


def test_a_press_cutting_the_voice_off_leaves_no_window_to_open() -> None:
    pressed, _ = voicing().step(PressEvent(14.0))
    assert pressed.step(VoiceEnded(14.1)) == (pressed, None)
    released, _ = pressed.step(Release(15.0))
    assert released.step(VoiceEnded(15.1)) == (released, None)


def test_scores_and_endpoints_are_ignored_while_orfeo_speaks() -> None:
    wake = voicing()
    assert wake.step(Score(14.0, 1.0)) == (wake, None)
    assert wake.step(Checked(14.0, Ended(WINDOW))) == (wake, None)


def test_a_voice_that_never_ends_stops_blocking_the_wake_word() -> None:
    wake = voicing(13.0)
    assert wake.step(Tick(42.9)) == (wake, None)
    wake, effect = wake.step(Tick(43.0))
    assert (wake.phase, effect) == (Asleep(), None)


def test_an_utterance_in_the_follow_up_window_needs_no_wake_phrase() -> None:
    wake, effect = following().step(Checked(15.0, Ended(WINDOW)))
    assert effect == Finish(WINDOW, needs_wake_phrase=False)
    assert wake.phase == Hearing(15.0)


def test_follow_ups_chain() -> None:
    wake, _ = following().step(Checked(15.0, Ended(WINDOW)))
    wake, effect = wake.step(Outcome(16.0, addressed=True))
    assert effect == OpenFollowUp(20.0)
    assert wake.phase == Following(16.0, 20.0)


@pytest.mark.parametrize("decision", [NoSpeech(), Capped(None)])
def test_a_silent_follow_up_window_closes(decision: NoSpeech | Capped) -> None:
    wake, effect = following().step(Checked(17.0, decision))
    assert effect == CloseFollowUp()
    assert wake.phase == Asleep()


def test_scores_are_ignored_in_the_follow_up_window() -> None:
    wake = following()
    assert wake.step(Score(14.0, 1.0)) == (wake, None)


# --- ticks ----------------------------------------------------------------------------


def test_an_outcome_that_never_comes_stops_blocking_the_wake_word() -> None:
    wake = hearing(12.0)
    assert wake.step(Tick(41.9)) == (wake, None)
    wake, effect = wake.step(Tick(42.0))
    assert (wake.phase, effect) == (Asleep(), None)


@pytest.mark.parametrize("phase", [Asleep(), Listening(1.0), Following(1.0, 5.0), Pressed()])
def test_a_tick_changes_nothing_else(phase: Asleep | Listening | Following | Pressed) -> None:
    wake = Wake(phase=phase)
    assert wake.step(Tick(1_000.0)) == (wake, None)


# --- push-to-talk ---------------------------------------------------------------------


@pytest.mark.parametrize("wake", [Wake(), woken(), hearing(), voicing(), following()])
def test_a_press_pre_empts_whatever_was_happening(wake: Wake) -> None:
    pressed, effect = wake.step(PressEvent(20.0))
    assert (pressed.phase, effect) == (Pressed(), None)
    assert pressed.step(Score(20.5, 1.0)) == (pressed, None)
    assert pressed.step(Outcome(20.5, addressed=True)) == (pressed, None)


def test_a_release_goes_back_to_sleep() -> None:
    pressed, _ = following().step(PressEvent(20.0))
    wake, effect = pressed.step(Release(21.0))
    assert (wake.phase, effect) == (Asleep(), None)


def test_a_release_without_a_press_changes_nothing() -> None:
    wake = woken()
    assert wake.step(Release(11.0)) == (wake, None)


# --- disabled -------------------------------------------------------------------------


def test_disabled_it_never_wakes() -> None:
    wake = Wake(enabled=False)
    assert wake.step(Score(10.0, 1.0)) == (wake, None)


@pytest.mark.parametrize("wake", [woken(), hearing(), voicing(), following()])
def test_disabling_drops_what_was_happening(wake: Wake) -> None:
    off, effect = wake.step(Toggle(20.0, enabled=False))
    assert (off.phase, off.enabled, effect) == (Asleep(), False, None)
    assert off.step(Outcome(20.5, addressed=True)) == (off, None)


def test_enabling_wakes_again() -> None:
    wake, _ = Wake(enabled=False).step(Toggle(5.0, enabled=True))
    assert wake.enabled
    assert wake.step(Score(10.0, 1.0))[1] == WakeUp(10.0)


def test_toggling_during_a_press_waits_for_the_release() -> None:
    pressed, _ = Wake().step(PressEvent(1.0))
    off, _ = pressed.step(Toggle(1.5, enabled=False))
    assert (off.phase, off.enabled) == (Pressed(), False)
    released, _ = off.step(Release(2.0))
    assert released.step(Score(5.0, 1.0)) == (released, None)


# --- settings -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("threshold", 0.0),
        ("threshold", 1.1),
        ("follow_up", -1.0),
        ("refractory", -0.1),
        ("hearing_timeout", 0.0),
        ("pre_roll", -1.0),
        ("wake_tail", -1.0),
    ],
)
def test_impossible_settings_are_rejected(field: str, value: float) -> None:
    with pytest.raises(ValueError, match=field):
        _ = replace(Wake(), **{field: value})


def test_every_bad_setting_is_reported() -> None:
    with pytest.raises(ValueError, match=r"threshold.*; follow_up"):
        _ = Wake(threshold=2.0, follow_up=-1.0)


# --- an invitation to answer (D-171) ------------------------------------------------------


def test_an_invitation_opens_the_follow_up_window_while_asleep() -> None:
    wake, effect = Wake().step(Invite(20.0))
    assert effect == OpenFollowUp(24.0)
    assert wake.phase == Following(20.0, 24.0)


def test_an_invitation_said_aloud_waits_for_the_voice_to_end() -> None:
    wake, effect = Wake().step(Invite(20.0, voiced=True))
    assert (wake.phase, effect) == (Voicing(20.0), None)
    wake, effect = wake.step(VoiceEnded(21.0))
    assert effect == OpenFollowUp(25.0)


@pytest.mark.parametrize(
    "wake",
    [
        Wake(phase=Listening(1.0)),
        Wake(phase=Hearing(1.0)),
        Wake(phase=Following(1.0, 5.0)),
        Wake(phase=Pressed()),
        Wake(enabled=False),
        Wake(follow_up=0.0),
    ],
)
def test_an_invitation_is_ignored_unless_asleep_with_a_window(wake: Wake) -> None:
    assert wake.step(Invite(20.0)) == (wake, None)
