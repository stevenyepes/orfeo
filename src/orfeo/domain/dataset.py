"""Labelled examples for the decision model (D-019, D-114), drawn from what Orfeo
recorded, and how well a router agrees with them."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from orfeo.domain.catalog import Layer
from orfeo.domain.errors import OrfeoError
from orfeo.domain.history import (
    KEPT_OUT,
    HistoryEntry,
    Misroute,
    Outcome,
    Pick,
    was_offered,
)
from orfeo.domain.intent import ANSWERING, MetaKind
from orfeo.domain.language import Language
from orfeo.domain.offers import OffersMade, Taken
from orfeo.domain.transcript import dictated

NONE = "none"
"""The label of a transcript no intent was found for, as the slot LLM says it."""


class ExampleError(OrfeoError):
    """A labelled example is internally inconsistent."""


class Source(StrEnum):
    """Where an example's label comes from; a fine-tune weighs them differently."""

    TEMPLATE = "template"
    """A template hit that was not called a misroute."""
    LLM = "llm"
    """A slot-LLM hit that was not called a misroute."""
    PICK = "pick"
    """One of two readings, chosen by the user (D-069): the strongest label."""
    MISROUTE = "misroute"
    """"Eso no" (D-040): only what the text is not."""
    NO_MATCH = "no_match"
    """Nothing matched; before v0.2, or with no slot LLM, only the templates looked."""


class Mode(StrEnum):
    """The decision model's first question (design, *Router*). The history holds only
    commands and questions: dictation is never recorded, and nothing asks the screen."""

    COMMAND = "command"
    DICTATION = "dictation"
    ASK_SCREEN = "ask_screen"
    ASK_GENERAL = "ask_general"


@dataclass(frozen=True, slots=True, kw_only=True)
class Example:
    """One transcript and what it should route to.

    `label` is an intent id, or `NONE`; None for a misroute, which tells only that
    `rejected` was wrong. A pick names `rejected` too: the reading the user turned down.
    """

    text: str
    language: Language | None
    label: str | None
    mode: Mode | None
    source: Source
    rejected: str | None = None

    def __post_init__(self) -> None:
        problems: list[str] = []
        negative = self.source in {Source.PICK, Source.MISROUTE}
        if negative and self.rejected is None:
            problems.append(f"a {self.source} example names the intent rejected")
        if not negative and self.rejected is not None:
            problems.append(f"a {self.source} example rejects nothing")
        if (self.source is Source.MISROUTE) != (self.label is None):
            problems.append("only a misroute leaves the label unknown")
        if (self.source is Source.NO_MATCH) != (self.label == NONE):
            problems.append(f"only a no_match example is labelled {NONE}")
        if self.label is not None and self.label == self.rejected:
            problems.append(f"{self.label} cannot be both the label and rejected")
        if problems:
            raise ExampleError("; ".join(problems))


@dataclass(frozen=True, slots=True, kw_only=True)
class Recorded:
    """What the private logs hold: the history, the picks and the misroutes, and the
    offers made and taken (D-194), which the decision model ranks offers from (P4)."""

    history: tuple[HistoryEntry, ...] = ()
    picks: tuple[Pick, ...] = ()
    misroutes: tuple[Misroute, ...] = ()
    offered: tuple[OffersMade, ...] = ()
    taken: tuple[Taken, ...] = ()
    unreadable: int = 0
    """Lines that were truncated, corrupt or inconsistent, and skipped."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Labelled:
    examples: tuple[Example, ...]
    withheld: int = 0
    """Utterances left out because their text may hold what the user dictated."""
    offered: int = 0
    """Utterances offered as two readings: a pick labels them, if the user made one."""
    unreadable: int = 0
    """Lines of the logs that could not be read (`Recorded.unreadable`)."""

    def by_source(self) -> dict[Source, int]:
        counts = Counter(example.source for example in self.examples)
        return {source: counts[source] for source in Source}


def labelled(recorded: Recorded) -> Labelled:
    """Every labelled example in `recorded`, in the order the utterances were heard.

    A hit later called a misroute is no positive label; its misroute is the negative
    one. An utterance whose text may still hold dictated words is withheld: a
    translation recorded before D-091 kept them, so its text without "…" is suspect,
    and before D-104 "escribe …" on the command key reached the router, words and all.
    """
    misrouted = {_key(misroute.entry) for misroute in recorded.misroutes}
    heard: list[tuple[datetime, Example]] = []
    withheld = offered = 0
    for entry in recorded.history:
        if entry.layer is Layer.AGENT:
            # A step of the agent's plan (D-116): no router heard it, so it labels none.
            continue
        if _private(entry):
            withheld += 1
        elif was_offered(entry):
            offered += 1
        elif _key(entry) not in misrouted:
            heard.append((entry.at, _from_history(entry)))
    for pick in recorded.picks:
        if _private(pick.chosen):
            withheld += 1
        else:
            heard.append((pick.chosen.at, _from_pick(pick)))
    for misroute in recorded.misroutes:
        if _private(misroute.entry):
            withheld += 1
        else:
            heard.append((misroute.entry.at, _from_misroute(misroute)))
    heard.sort(key=lambda pair: pair[0])
    return Labelled(
        examples=tuple(example for _, example in heard),
        withheld=withheld,
        offered=offered,
        unreadable=recorded.unreadable,
    )


def mode_of(meta: MetaKind | None) -> Mode:
    return Mode.ASK_GENERAL if meta in ANSWERING else Mode.COMMAND


def _key(entry: HistoryEntry) -> tuple[datetime, str, str | None]:
    return entry.at, entry.text, entry.intent_id


def _private(entry: HistoryEntry) -> bool:
    text = entry.text.strip()
    return (
        text == KEPT_OUT
        or (entry.meta is MetaKind.TRANSLATE_TYPE and KEPT_OUT not in text)
        or bool(dictated(text))
    )


def _from_history(entry: HistoryEntry) -> Example:
    if entry.outcome is Outcome.NO_MATCH or entry.intent_id is None:
        return Example(
            text=entry.text, language=None, label=NONE, mode=None, source=Source.NO_MATCH
        )
    return Example(
        text=entry.text,
        language=entry.language,
        label=entry.intent_id,
        mode=mode_of(entry.meta),
        source=Source.LLM if entry.layer is Layer.LLM else Source.TEMPLATE,
    )


def _from_pick(pick: Pick) -> Example:
    chosen = pick.chosen
    return Example(
        text=chosen.text,
        language=chosen.language,
        label=chosen.intent_id,
        mode=mode_of(chosen.meta),
        source=Source.PICK,
        rejected=pick.rejected,
    )


def _from_misroute(misroute: Misroute) -> Example:
    entry = misroute.entry
    return Example(
        text=entry.text,
        language=entry.language,
        label=None,
        mode=None,
        source=Source.MISROUTE,
        rejected=entry.intent_id,
    )


# --- agreement --------------------------------------------------------------------------


def agrees(example: Example, predicted: str) -> bool:
    """Whether a router that answered `predicted` (an intent id or `NONE`) agrees: with
    the label, or, for a misroute, by not repeating the intent rejected."""
    if example.label is None:
        return predicted != example.rejected
    return predicted == example.label


@dataclass(frozen=True, slots=True)
class Tally:
    examples: int = 0
    agreed: int = 0

    def add(self, agreed: bool) -> Tally:  # noqa: FBT001 - a tally of yes and no
        return Tally(self.examples + 1, self.agreed + int(agreed))

    @property
    def share(self) -> float:
        return self.agreed / self.examples if self.examples else 0.0


@dataclass(frozen=True, slots=True, kw_only=True)
class Evaluation:
    """How a router's answers agree with the labels, overall, per source and per label
    (a misroute's is "not <intent>"), and the commonest disagreements."""

    overall: Tally = Tally()
    by_source: Mapping[Source, Tally] = field(default_factory=dict[Source, Tally])
    by_label: Mapping[str, Tally] = field(default_factory=dict[str, Tally])
    confusions: tuple[tuple[str, str, int], ...] = ()
    """(expected, predicted, how often), commonest first."""
    kept_out: int = 0
    """Examples not replayed: their text lost the words dictated in it (D-091), so no
    router could hear it as it was said."""


def replayable(example: Example) -> bool:
    return KEPT_OUT not in example.text


def evaluate(answers: Iterable[tuple[Example, str]], *, confusions: int = 10) -> Evaluation:
    overall = Tally()
    by_source: dict[Source, Tally] = {}
    by_label: dict[str, Tally] = {}
    wrong: Counter[tuple[str, str]] = Counter()
    for example, predicted in answers:
        agreed = agrees(example, predicted)
        expected = example.label or f"not {example.rejected}"
        overall = overall.add(agreed)
        by_source[example.source] = by_source.get(example.source, Tally()).add(agreed)
        by_label[expected] = by_label.get(expected, Tally()).add(agreed)
        if not agreed:
            wrong[expected, predicted] += 1
    return Evaluation(
        overall=overall,
        by_source={source: by_source[source] for source in Source if source in by_source},
        by_label=dict(sorted(by_label.items())),
        confusions=tuple(
            (expected, predicted, n) for (expected, predicted), n in wrong.most_common(confusions)
        ),
    )
