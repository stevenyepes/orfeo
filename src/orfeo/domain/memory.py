"""What Orfeo keeps of its plans to learn from (D-230): each plan, once it ends, as an
episode. Written by code, never by a model; nothing reads it into a prompt yet.

An episode never holds what the user dictated, the words of a text slot (only their
length), a value a manifest marks private, or what a look read (only its source and
length). Pure: the time is passed in."""

import math
from dataclasses import dataclass
from datetime import datetime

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
from orfeo.domain.catalog import Match
from orfeo.domain.errors import EpisodeError
from orfeo.domain.intent import Meta, MetaKind
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.slots import SlotValue, TextSlot

EPISODE_LIMIT = 1000
"""Episodes kept, the newest: as many as the history keeps utterances (D-039)."""

_DICTATED = frozenset({MetaKind.TRANSLATE_TYPE, MetaKind.DICTATE_EDIT, MetaKind.DICTATE_START})


@dataclass(frozen=True, slots=True)
class Episode:
    """One plan, from the request to how it ended (D-230)."""

    at: datetime
    """When it was asked for."""
    language: Language
    request: str
    end: PlanEnd
    seconds: float
    """From the request to the end, a wait for "confirmo" included."""
    steps: tuple[EpisodeStep, ...] = ()
    trust: Trust | None = None
    """The farthest provider any turn went to."""

    def __post_init__(self) -> None:
        problems: list[str] = []
        if self.at.tzinfo is None:
            problems.append("an episode's time must carry a time zone")
        if not self.request.strip():
            problems.append("an episode needs its request")
        if not math.isfinite(self.seconds) or self.seconds < 0:
            problems.append(f"an episode cannot last {self.seconds} seconds")
        if problems:
            raise EpisodeError(problems)


def episode(course: Course, end: PlanEnd, now: datetime) -> Episode:
    """The episode of the plan `course` is, ended at `now` for `end`."""
    began = course.began or now
    return Episode(
        at=began,
        language=course.language,
        request=course.request,
        end=end,
        seconds=max((now - began).total_seconds(), 0.0),
        steps=course.trail,
        trust=course.trust,
    )


def action_step(
    step: Match, outcome: StepOutcome, reason: str | None = None, *, held: bool = False
) -> EpisodeStep:
    """`step` as its episode keeps it. Why it failed is clipped, and dropped for a step
    that holds the user's words: a failure may name them."""
    private = _dictated(step) or bool(step.intent.private_slots)
    why = None if reason is None or private else " ".join(reason.split())[:OBSERVATION_LIMIT]
    return EpisodeStep(
        StepKind.ACTION, step.intent.id, outcome, why or None, kept_slots(step), held=held
    )


def look_step(
    target: Target, outcome: StepOutcome, *, read: int | None = None, reason: str | None = None
) -> EpisodeStep:
    """A look or a lookup as its episode keeps it: its source, and how much it read."""
    kind = StepKind.LOOKUP if target is Target.WEB else StepKind.LOOK
    why = None if reason is None else " ".join(reason.split())[:OBSERVATION_LIMIT]
    return EpisodeStep(kind, target.value, outcome, why or None, read=read)


def kept_slots(step: Match) -> tuple[EpisodeSlot, ...]:
    """Each slot's value, but only the length of a text slot's words, a private one's,
    or any of a dictation's (D-091, D-125)."""
    dictated = _dictated(step)
    private = step.intent.private_slots
    kept: list[EpisodeSlot] = []
    for name, value in step.slots.items():
        spec = step.intent.slots.get(name)
        if dictated or name in private or spec is None or isinstance(spec, TextSlot):
            kept.append(EpisodeSlot(name, length=_length(value)))
        else:
            kept.append(EpisodeSlot(name, value))
    return tuple(kept)


def _dictated(step: Match) -> bool:
    action = step.intent.action
    return isinstance(action, Meta) and action.kind in _DICTATED


def _length(value: SlotValue) -> int:
    match value:
        case str() | tuple():
            return len(value)
        case _:
            return len(str(value))
