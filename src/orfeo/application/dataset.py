"""The decision model's dataset (D-114): exported from the private logs, and replayed
through a router to measure it."""

from collections.abc import Iterable
from dataclasses import replace

from orfeo.application.ports import DatasetSink, IntentMatcher, LabelRecords
from orfeo.domain.catalog import Choice
from orfeo.domain.dataset import (
    NONE,
    Evaluation,
    Example,
    Labelled,
    evaluate,
    labelled,
    replayable,
)
from orfeo.domain.transcript import command_text


def export_dataset(records: LabelRecords, sink: DatasetSink) -> Labelled:
    found = labelled(records.read())
    sink.write(found.examples)
    return found


def predicted(text: str, matcher: IntentMatcher) -> str:
    """The intent `matcher` routes `text` to, as the executor hears it, or `NONE`. Of
    two readings, the first: the one the router would have run had it not asked."""
    found = matcher.match(command_text(text))
    if found is None:
        return NONE
    if isinstance(found, Choice):
        return found.options[0].intent.id
    return found.intent.id


def replay(examples: Iterable[Example], matcher: IntentMatcher) -> Evaluation:
    """How `matcher` agrees with every example it can hear as it was said."""
    heard: list[Example] = []
    kept_out = 0
    for example in examples:
        if replayable(example):
            heard.append(example)
        else:
            kept_out += 1
    result = evaluate((example, predicted(example.text, matcher)) for example in heard)
    return replace(result, kept_out=kept_out)
