import math

import pytest

from orfeo.domain.audio import Span
from orfeo.domain.endpoint import Capped, Continue, Ended, NoSpeech
from orfeo.domain.latch import (
    Checked,
    Cut,
    Latch,
    Off,
    On,
    Reason,
    Start,
    Stop,
    Tick,
    Unlatch,
    ends_latch,
    is_double_tap,
    is_tap,
)

WINDOW = Span(800, 16_000)


def latched(at: float = 10.0, idle: float = 8.0, limit: float = 300.0) -> Latch:
    latch, effect = Latch(idle=idle, limit=limit).step(Start(at))
    assert effect is None
    assert latch.phase == On(at, at)
    return latch


# --- taps -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("down", "up", "tap"), [(1.0, 1.0, True), (1.0, 1.29, True), (1.0, 1.3, False)]
)
def test_a_press_let_go_within_the_threshold_is_a_tap(down: float, up: float, tap: bool) -> None:
    assert is_tap(down, up) is tap


@pytest.mark.parametrize(
    ("tapped", "down", "double"),
    [
        (None, 5.0, False),
        (5.0, 5.0, True),
        (5.0, 5.39, True),
        (5.0, 5.41, False),
        (5.0, 4.9, False),
    ],
)
def test_a_press_soon_after_a_tap_is_a_double_tap(
    tapped: float | None,
    down: float,
    double: bool,
) -> None:
    assert is_double_tap(tapped, down) is double


@pytest.mark.parametrize(
    "text",
    [
        "Fin del dictado.",
        "fin del dictado",
        "Termina el dictado",
        "End dictation.",
        "STOP DICTATION!",
    ],
)
def test_an_end_phrase_ends_the_latch(text: str) -> None:
    assert ends_latch(text)


@pytest.mark.parametrize(
    "text", ["Esto es el fin del dictado de hoy.", "dictado", "end", "Fin del dictado, y algo más."]
)
def test_only_a_whole_end_phrase_ends_it(text: str) -> None:
    assert not ends_latch(text)


@pytest.mark.parametrize(
    ("reason", "kept"),
    [
        (Reason.TAP, True),
        (Reason.COMMAND, True),
        (Reason.IDLE, True),
        (Reason.LIMIT, True),
        (Reason.CANCEL, False),
        (Reason.PHRASE, False),
        (Reason.ERROR, False),
    ],
)
def test_only_a_cancel_an_end_phrase_or_a_failure_drop_speech_not_yet_cut(
    reason: Reason,
    kept: bool,
) -> None:
    assert reason.keeps_speech is kept


# --- the state machine ------------------------------------------------------------------


def test_off_it_ignores_everything_but_a_start() -> None:
    latch = Latch()
    for event in (
        Tick(500.0),
        Checked(500.0, Ended(WINDOW), 499.0),
        Stop(500.0, Reason.TAP),
    ):
        assert latch.step(event) == (latch, None)
    assert not latch.on


def test_a_second_start_changes_nothing() -> None:
    latch = latched()
    assert latch.step(Start(12.0)) == (latch, None)


def test_a_segment_is_cut_where_endpointing_ends_it() -> None:
    latch, effect = latched().step(Checked(12.0, Ended(WINDOW), 11.3))
    assert effect == Cut(WINDOW)
    assert latch.phase == On(10.0, 11.3)


def test_a_capped_segment_with_speech_is_cut_too() -> None:
    assert latched().step(Checked(40.0, Capped(WINDOW), 40.0))[1] == Cut(WINDOW)


@pytest.mark.parametrize("decision", [Continue(), NoSpeech(), Capped(None)])
def test_nothing_else_cuts_a_segment(decision: Continue | NoSpeech | Capped) -> None:
    latch, effect = latched().step(Checked(12.0, decision, None))
    assert effect is None
    assert latch.phase == On(10.0, 10.0)


def test_it_ends_after_idle_seconds_without_speech() -> None:
    latch = latched(idle=8.0)
    assert latch.step(Tick(17.9)) == (latch, None)
    off, effect = latch.step(Tick(18.0))
    assert effect == Unlatch(Reason.IDLE)
    assert off.phase == Off()


def test_speech_puts_off_the_idle_end() -> None:
    latch, _ = latched(idle=8.0).step(Checked(15.0, Continue(), 14.5))
    assert latch.step(Tick(22.4)) == (latch, None)
    assert latch.step(Tick(22.5))[1] == Unlatch(Reason.IDLE)


def test_speech_heard_earlier_does_not_bring_the_idle_end_forward() -> None:
    latch, _ = latched().step(Checked(15.0, Continue(), 14.5))
    latch, _ = latch.step(Checked(15.1, Continue(), 13.0))
    assert latch.phase == On(10.0, 14.5)


def test_it_ends_at_the_limit_even_while_speaking() -> None:
    latch, _ = latched(limit=300.0).step(Checked(309.0, Continue(), 309.0))
    assert latch.step(Tick(309.9)) == (latch, None)
    assert latch.step(Tick(310.0))[1] == Unlatch(Reason.LIMIT)


@pytest.mark.parametrize("reason", list(Reason))
def test_a_stop_ends_it_with_its_reason(reason: Reason) -> None:
    latch, effect = latched().step(Stop(11.0, reason))
    assert effect == Unlatch(reason)
    assert not latch.on


def test_it_starts_again_after_ending() -> None:
    off, _ = latched().step(Stop(11.0, Reason.TAP))
    again, _ = off.step(Start(20.0))
    assert again.phase == On(20.0, 20.0)


@pytest.mark.parametrize(("idle", "limit"), [(0.0, 300.0), (8.0, -1.0), (math.inf, 300.0)])
def test_waits_must_be_positive_and_finite(idle: float, limit: float) -> None:
    with pytest.raises(ValueError, match="must be > 0 and finite"):
        _ = Latch(idle=idle, limit=limit)
