"""`fill_field` in the executor (D-226): a field is filled at once and said by its name,
never its text; "deshaz" puts back what it held; nothing of the value is recorded."""

from collections.abc import Mapping

from orfeo.application.execute import Executor, Failed, Handled
from orfeo.application.ports import Failure, Fill
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.controls import ControlRole, Pressable
from orfeo.domain.intent import Handler, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.session import Refill, Session
from orfeo.domain.slots import TextSlot
from tests.factories import make_intent
from tests.fakes import (
    ManualClock,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    ScriptedFiller,
    ScriptedHandler,
    ScriptedNotifier,
    ScriptedRunner,
    TableMatcher,
)

FILL_FIELD = make_intent(
    "fill_field",
    risk=Risk.YELLOW,
    action=Handler("orfeo.screen:fill"),
    slots={
        "field": TextSlot(name="field"),
        "value": TextSlot(name="value", private=True),
    },
    templates={},
)
UNDO = make_intent(
    "undo",
    action=Meta(MetaKind.UNDO),
    slots={},
    templates={Language.ES: ("deshaz",), Language.EN: ("undo",)},
)
SUBJECT = Pressable(42, (0, 2, 1), "Asunto", ControlRole.TEXT, window="Correo: hola")
TABLE: Mapping[str, Match] = {
    "en el asunto pon secreto": Match(FILL_FIELD, {"field": "asunto", "value": "secreto"}, "es"),
    "deshaz": Match(UNDO, {}, "es"),
}


def executor(
    fill: Fill | Failure, filler: ScriptedFiller | None, history: MemoryHistory
) -> Executor:
    return Executor(
        catalog=Catalog((FILL_FIELD, UNDO)),
        matcher=TableMatcher(TABLE),
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None),
        history=history,
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=ManualClock(),
        handlers={"orfeo.screen:fill": ScriptedHandler(fill)},
        filler=filler,
    )


def test_a_field_is_filled_at_once_said_by_name_and_its_text_is_kept_out() -> None:
    filler, history = ScriptedFiller(fills=("Borrador",)), MemoryHistory()
    orfeo = executor(Fill(SUBJECT, "secreto"), filler, history)
    report = orfeo.run("en el asunto pon secreto", Session())
    assert report.execution == Handled(
        TABLE["en el asunto pon secreto"],
        "filled text 'Asunto'",
        told="Escrito en «Asunto».",
        kept=Refill(SUBJECT, "Borrador"),
    )
    assert filler.filled == [(SUBJECT, "secreto", False)]
    entry = history.entries[-1]
    assert entry.detail == "filled text 'Asunto'"
    assert "secreto" not in repr(entry)
    assert "Borrador" not in repr(entry)
    assert "Borrador" not in repr(report.session)


def test_appending_is_said_so() -> None:
    filler = ScriptedFiller(fills=("Hola",))
    orfeo = executor(Fill(SUBJECT, "secreto", append=True), filler, MemoryHistory())
    report = orfeo.run("en el asunto pon secreto", Session())
    assert isinstance(report.execution, Handled)
    assert report.execution.told == "Añadido a «Asunto»."
    assert report.execution.detail == "appended to text 'Asunto'"
    assert filler.filled == [(SUBJECT, "secreto", True)]


def test_deshaz_puts_back_what_the_field_held() -> None:
    filler = ScriptedFiller(fills=("Borrador",), restores=(None,))
    orfeo = executor(Fill(SUBJECT, "secreto"), filler, MemoryHistory())
    filled = orfeo.run("en el asunto pon secreto", Session())
    undone = orfeo.run("deshaz", filled.session)
    assert isinstance(undone.execution, Handled)
    assert undone.execution.told == "Campo como estaba"
    assert undone.execution.detail == "undo of fill_field: put text 'Asunto' back as it was"
    assert filler.restored == [(SUBJECT, "Borrador")]
    assert undone.session.undoable is None


def test_a_field_that_cannot_be_put_back_says_why() -> None:
    filler = ScriptedFiller(
        fills=("",), restores=(Failure("the window changed: the field is gone"),)
    )
    orfeo = executor(Fill(SUBJECT, "secreto"), filler, MemoryHistory())
    filled = orfeo.run("en el asunto pon secreto", Session())
    undone = orfeo.run("deshaz", filled.session)
    assert isinstance(undone.execution, Failed)
    assert undone.execution.failure.message == "the window changed: the field is gone"


def test_a_fill_that_fails_keeps_nothing_to_undo() -> None:
    filler = ScriptedFiller(fills=(Failure("the field cannot be edited now"),))
    orfeo = executor(Fill(SUBJECT, "secreto"), filler, MemoryHistory())
    report = orfeo.run("en el asunto pon secreto", Session())
    assert isinstance(report.execution, Failed)
    assert report.execution.failure.message == "the field cannot be edited now"
    assert report.session.kept is None


def test_without_a_filler_nothing_is_typed() -> None:
    report = executor(Fill(SUBJECT, "secreto"), None, MemoryHistory()).run(
        "en el asunto pon secreto", Session()
    )
    assert isinstance(report.execution, Failed)
    assert report.execution.failure.message == "fill_field: nothing can type into fields"
