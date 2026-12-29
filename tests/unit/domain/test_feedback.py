import pytest

from orfeo.domain.feedback import (
    EARCON_RATE,
    PEAK,
    TONES,
    Earcon,
    Note,
    earcon_for,
    render,
    seconds,
)


@pytest.mark.parametrize(
    ("event", "outcome", "earcon"),
    [
        ("listening", None, Earcon.LISTEN),
        ("transcribing", None, Earcon.RELEASE),
        ("ran", "ran", Earcon.SUCCESS),
        ("handled", "handled", Earcon.SUCCESS),
        ("confirmed", "ran", Earcon.SUCCESS),
        ("undone", "ran", Earcon.SUCCESS),
        ("answered", "answered", Earcon.SUCCESS),
        ("no_match", "no_match", Earcon.TROUBLE),
        ("failed", "failed", Earcon.TROUBLE),
        ("refused", "refused", Earcon.TROUBLE),
        ("unheard", None, Earcon.TROUBLE),
        ("error", None, Earcon.TROUBLE),
        ("pending", "pending", Earcon.QUESTION),
        ("cancelled", "cancelled", Earcon.DROP),
        ("expired", "expired", Earcon.DROP),
        ("discarded", None, Earcon.DROP),
        ("typed", "typed", Earcon.SUCCESS),
        ("typed", "copied", Earcon.TROUBLE),
        ("typed", "failed", Earcon.TROUBLE),
        ("typed", "nothing_to_erase", Earcon.TROUBLE),
        ("audio", "failed", Earcon.TROUBLE),
        ("wake", None, Earcon.WAKE),
        ("gave_up", None, Earcon.DROP),
        ("wake_word", "failed", Earcon.TROUBLE),
        ("voice", "failed", Earcon.TROUBLE),
        ("latched", None, Earcon.LATCH),
        ("unlatched", None, Earcon.UNLATCH),
        ("timer_fired", None, Earcon.ALARM),
        ("plan_done", "done", Earcon.SUCCESS),
        ("plan_done", "failed", Earcon.TROUBLE),
        ("plan_done", "stuck", Earcon.TROUBLE),
        ("plan_done", "cannot", Earcon.TROUBLE),
        ("plan_done", "cancelled", Earcon.DROP),
        ("plan_done", "denied", Earcon.DROP),
    ],
)
def test_each_event_the_user_acts_on_has_its_earcon(
    event: str, outcome: str | None, earcon: Earcon
) -> None:
    assert earcon_for(event, outcome) is earcon


def test_a_background_sessions_answer_has_a_sound_of_its_own() -> None:
    """D-171: it comes unasked, so it does not sound like the reply to a press."""
    assert earcon_for("answered", background=True) is Earcon.NOTICE
    assert earcon_for("answered") is Earcon.SUCCESS
    assert earcon_for("approving", background=True) is None


@pytest.mark.parametrize(
    ("event", "outcome"),
    [
        ("heard", None),
        ("reloaded", None),
        ("silence", None),
        ("audio", "ready"),
        ("typed", None),
        ("typed", "something new"),
        ("profile_set", None),
        ("profile", None),
        ("follow_up", None),
        ("unaddressed", None),
        ("wake_word", "asleep"),
        ("wake_word", "off"),
        ("voice", None),
        ("sounds", None),
        ("planning", None),
        ("step", "ran"),
        ("step", "failed"),
        ("plan_done", None),
    ],
)
def test_other_events_are_quiet(event: str, outcome: str | None) -> None:
    assert earcon_for(event, outcome) is None


@pytest.mark.parametrize(
    ("event", "outcome", "earcon"),
    [
        ("transcribing", None, None),
        ("typed", "typed", None),
        ("typed", "copied", Earcon.TROUBLE),
        ("typed", "failed", Earcon.TROUBLE),
        ("typed", "nothing_to_erase", Earcon.TROUBLE),
        ("unheard", None, Earcon.TROUBLE),
        ("error", None, Earcon.TROUBLE),
        ("discarded", None, Earcon.DROP),
    ],
)
def test_a_latched_segment_sounds_only_when_it_goes_wrong(
    event: str, outcome: str | None, earcon: Earcon | None
) -> None:
    assert earcon_for(event, outcome, "latched") is earcon


def test_every_earcon_but_the_alarm_has_a_short_tone() -> None:
    assert set(TONES) == set(Earcon)
    for earcon, notes in TONES.items():
        if earcon is not Earcon.ALARM:
            assert 0.06 <= seconds(notes) <= 0.2, earcon


def test_a_timer_going_off_rings_for_about_a_second() -> None:
    assert 0.6 <= seconds(TONES[Earcon.ALARM]) <= 1.2


def test_the_earcons_sound_different() -> None:
    assert len({TONES[e] for e in Earcon}) == len(Earcon)


@pytest.mark.parametrize("earcon", list(Earcon))
def test_a_rendered_earcon_is_modest_and_starts_and_ends_softly(earcon: Earcon) -> None:
    pcm = render(TONES[earcon])
    samples = [int.from_bytes(pcm[i : i + 2], "little", signed=True) for i in range(0, len(pcm), 2)]
    assert len(samples) == sum(round(n.seconds * EARCON_RATE) for n in TONES[earcon])
    assert max(abs(s) for s in samples) <= round(32767 * PEAK)
    assert max(abs(s) for s in samples) > 32767 * PEAK / 2
    assert abs(samples[0]) == 0
    assert abs(samples[-1]) < 32767 * PEAK * 0.01


def test_a_rest_is_silent() -> None:
    assert render([Note(0, 0.01)]) == bytes(2 * 480)


@pytest.mark.parametrize(("hz", "secs"), [(440, 0), (440, -1), (-1, 0.1), (24_000, 0.1)])
def test_a_note_is_audible_and_lasts(hz: float, secs: float) -> None:
    with pytest.raises(ValueError, match="note"):
        _ = Note(hz, secs)
