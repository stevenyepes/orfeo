"""Episodes (D-230): what a plan's episode may hold, and what it never does."""

from collections.abc import Callable
from datetime import datetime, timedelta

import pytest

from orfeo.domain.agent import (
    OBSERVATION_LIMIT,
    Course,
    EpisodeSlot,
    EpisodeStep,
    PlanEnd,
    StepKind,
    StepOutcome,
    Target,
)
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.errors import EpisodeError
from orfeo.domain.intent import Handler, Meta, MetaKind
from orfeo.domain.language import Language
from orfeo.domain.memory import Episode, action_step, episode, kept_slots, look_step
from orfeo.domain.providers import Trust
from orfeo.domain.slots import ChoiceSlot, IntSlot, TextSlot
from tests.factories import make_intent
from tests.fakes import START

WORDS = "querida Ana, te escribo"
FILL = make_intent(
    "fill_field",
    action=Handler("orfeo.screen:fill"),
    slots={
        "field": TextSlot(name="field"),
        "value": TextSlot(name="value", private=True),
        "mode": ChoiceSlot(name="mode", values={"añade": "append"}),
    },
    templates={},
)
TRANSLATE = make_intent(
    "translate_type",
    action=Meta(MetaKind.TRANSLATE_TYPE),
    slots={
        "lang": ChoiceSlot(name="lang", values={"inglés": "en"}),
        "text": TextSlot(name="text"),
    },
    templates={},
)
TIMER = make_intent(
    "timer_set",
    action=Handler("orfeo.timers:set"),
    slots={
        "amount": IntSlot(name="amount", minimum=1, maximum=60),
        "note": TextSlot(name="note"),
    },
    templates={},
)


def found(intent_id: str, **slots: int | str) -> Match:
    intent = {i.id: i for i in (FILL, TRANSLATE, TIMER)}[intent_id]
    return Match(intent, slots, "es", Layer.AGENT)


def test_a_choice_or_number_is_kept_and_text_only_by_its_length() -> None:
    assert kept_slots(found("timer_set", amount=5, note=WORDS)) == (
        EpisodeSlot("amount", 5),
        EpisodeSlot("note", length=len(WORDS)),
    )


def test_no_value_of_a_dictation_is_kept_not_even_its_language() -> None:
    assert kept_slots(found("translate_type", lang="en", text=WORDS)) == (
        EpisodeSlot("lang", length=2),
        EpisodeSlot("text", length=len(WORDS)),
    )


def test_a_fill_keeps_no_field_name_nor_value_and_no_failure_naming_them() -> None:
    kept = action_step(
        found("fill_field", field="asunto", value=WORDS, mode="append"),
        StepOutcome.FAILED,
        f"no field named 'asunto' for {WORDS}",
    )
    assert kept.slots == (
        EpisodeSlot("field", length=6),
        EpisodeSlot("value", length=len(WORDS)),
        EpisodeSlot("mode", "append"),
    )
    assert kept.reason is None
    assert WORDS not in repr(kept)


def test_a_reason_is_clipped_and_its_whitespace_folded() -> None:
    kept = action_step(found("timer_set", amount=5), StepOutcome.FAILED, "no\n  " + "x" * 500)
    assert kept.reason is not None
    assert kept.reason.startswith("no x")
    assert len(kept.reason) == OBSERVATION_LIMIT


def test_a_look_keeps_its_source_and_how_much_it_read() -> None:
    assert look_step(Target.WEB, StepOutcome.LOOKED, read=120) == EpisodeStep(
        StepKind.LOOKUP, "web_lookup", StepOutcome.LOOKED, read=120
    )
    assert look_step(Target.SCREEN, StepOutcome.REFUSED, reason="no vision model").kind is (
        StepKind.LOOK
    )


def test_an_episode_lasts_from_the_request_to_its_end() -> None:
    course = Course(
        act=found("timer_set"),
        request="pon un temporizador",
        left=30.0,
        trust=Trust.LOCAL,
        began=START,
    ).traced(look_step(Target.SELECTION, StepOutcome.LOOKED, read=3))
    kept = episode(course, PlanEnd.DONE, START + timedelta(seconds=4))
    assert kept == Episode(
        START,
        Language.ES,
        "pon un temporizador",
        PlanEnd.DONE,
        4.0,
        course.trail,
        Trust.LOCAL,
    )


@pytest.mark.parametrize(
    ("make", "problem"),
    [
        (lambda: EpisodeSlot("ws"), "a value or a length"),
        (lambda: EpisodeSlot("ws", 3, length=1), "a value or a length"),
        (lambda: EpisodeSlot("ws", length=-1), "negative length"),
        (lambda: EpisodeSlot("", 3), "needs a name"),
        (lambda: EpisodeStep(StepKind.ACTION, "", StepOutcome.RAN), "needs a name"),
        (lambda: EpisodeStep(StepKind.ACTION, "play", StepOutcome.RAN, "x"), "only a failed"),
        (
            lambda: EpisodeStep(StepKind.ACTION, "play", StepOutcome.FAILED, "x" * 241),
            "at most 240",
        ),
        (lambda: EpisodeStep(StepKind.ACTION, "play", StepOutcome.LOOKED), "not looked"),
        (lambda: EpisodeStep(StepKind.ACTION, "play", StepOutcome.RAN, read=3), "has read"),
        (
            lambda: EpisodeStep(
                StepKind.ACTION,
                "play",
                StepOutcome.RAN,
                slots=(EpisodeSlot("ws", 1), EpisodeSlot("ws", 2)),
            ),
            "kept twice",
        ),
        (lambda: EpisodeStep(StepKind.LOOK, "web_lookup", StepOutcome.LOOKED), "not a look"),
        (lambda: EpisodeStep(StepKind.LOOKUP, "look_screen", StepOutcome.LOOKED), "not a lookup"),
        (lambda: EpisodeStep(StepKind.LOOK, "look_screen", StepOutcome.RAN), "a look is looked"),
        (
            lambda: EpisodeStep(
                StepKind.LOOK, "look_screen", StepOutcome.DENIED, slots=(EpisodeSlot("q", 1),)
            ),
            "keeps no slots",
        ),
        (
            lambda: EpisodeStep(StepKind.LOOK, "look_screen", StepOutcome.LOOKED, read=-1),
            "has read",
        ),
        (
            lambda: Episode(datetime(2026, 12, 17), Language.ES, "x", PlanEnd.DONE, 1.0),
            "time zone",
        ),
        (lambda: Episode(START, Language.ES, "  ", PlanEnd.DONE, 1.0), "its request"),
        (lambda: Episode(START, Language.ES, "x", PlanEnd.DONE, -1.0), "cannot last"),
        (lambda: Episode(START, Language.ES, "x", PlanEnd.DONE, float("nan")), "cannot last"),
    ],
)
def test_what_breaks_an_invariant_is_refused(make: Callable[[], object], problem: str) -> None:
    with pytest.raises(EpisodeError, match=problem):
        _ = make()


def test_every_problem_is_reported_not_the_first() -> None:
    with pytest.raises(EpisodeError) as raised:
        _ = EpisodeStep(StepKind.LOOK, "play", StepOutcome.RAN, "x", (EpisodeSlot("q", 1),))
    assert len(raised.value.problems) == 4
