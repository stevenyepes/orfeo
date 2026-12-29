from collections.abc import Sequence
from datetime import UTC, datetime

from orfeo.application.dataset import export_dataset, predicted, replay
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.dataset import NONE, Example, Recorded, Source, Tally
from orfeo.domain.history import KEPT_OUT, HistoryEntry, Outcome
from orfeo.domain.language import Language
from tests.factories import make_intent
from tests.fakes import TableMatcher

AT = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
NEXT = Match(make_intent("next"), {}, "es")
PREV = Match(make_intent("prev"), {}, "es")


class FixedRecords:
    def __init__(self, recorded: Recorded) -> None:
        self._recorded: Recorded = recorded

    def read(self) -> Recorded:
        return self._recorded


class KeptExamples:
    def __init__(self) -> None:
        self.written: list[Example] | None = None

    def write(self, examples: Sequence[Example]) -> None:
        if self.written is not None:
            raise AssertionError("the dataset is written once")
        self.written = list(examples)


def example(text: str, label: str | None, source: Source = Source.TEMPLATE) -> Example:
    rejected = "prev" if source is Source.MISROUTE else None
    return Example(
        text=text, language=Language.ES, label=label, mode=None, source=source, rejected=rejected
    )


def test_export_writes_every_example_and_reports_what_was_left_out() -> None:
    history = (
        HistoryEntry(at=AT, text="abre la puerta", outcome=Outcome.NO_MATCH),
        HistoryEntry(at=AT, text=KEPT_OUT, outcome=Outcome.RAN, intent_id="web_search"),
    )
    sink = KeptExamples()
    found = export_dataset(FixedRecords(Recorded(history=history, unreadable=1)), sink)
    assert sink.written == [
        Example(text="abre la puerta", language=None, label=NONE, mode=None, source=Source.NO_MATCH)
    ]
    assert (found.withheld, found.unreadable) == (1, 1)


def test_a_transcript_is_heard_as_the_executor_hears_it() -> None:
    matcher = TableMatcher({"siguiente": NEXT})
    assert predicted("Orfeo, siguiente, por favor", matcher) == "next"
    assert predicted("otra cosa", matcher) == NONE


def test_of_two_readings_the_first_is_what_the_router_answered() -> None:
    assert predicted("pasa", TableMatcher({"pasa": Choice((PREV, NEXT))})) == "prev"


def test_replay_measures_the_router_against_each_label() -> None:
    matcher = TableMatcher({"siguiente": NEXT, "anterior": NEXT})
    result = replay(
        [
            example("siguiente", "next"),
            example("anterior", "prev"),
            example("anterior", None, Source.MISROUTE),
            example("hola", NONE, Source.NO_MATCH),
        ],
        matcher,
    )
    assert result.overall == Tally(4, 3)
    assert result.confusions == (("prev", "next", 1),)
    assert result.by_label["not prev"] == Tally(1, 1)


class HeardOnly:
    """Fails a test on any text but the ones given."""

    def __init__(self, *texts: str) -> None:
        self._texts: tuple[str, ...] = texts

    def match(self, text: str) -> Match | Choice | None:
        if text not in self._texts:
            raise AssertionError(f"{text!r} was not to be replayed")
        return None


def test_a_text_that_lost_its_dictated_words_is_not_replayed() -> None:
    examples = [example("hola", NONE, Source.NO_MATCH), example(f"traduce {KEPT_OUT}", "next")]
    result = replay(examples, HeardOnly("hola"))
    assert (result.overall, result.kept_out) == (Tally(1, 1), 1)
