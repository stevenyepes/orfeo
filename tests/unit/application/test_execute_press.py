"""`press_control` in the executor (D-220 G1, D-223): a press runs at once, unless the
domain holds it as red; a held press is pressed as it was found, once confirmed."""

from collections.abc import Mapping
from dataclasses import replace

from orfeo.application.execute import Asked, Executor, Failed, Handled, Refused, Report
from orfeo.application.ports import Failure, Press
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.controls import ControlRole, Pressable
from orfeo.domain.execution import Refusal
from orfeo.domain.intent import Handler, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.session import Session
from orfeo.domain.slots import TextSlot
from tests.factories import make_intent
from tests.fakes import (
    ManualClock,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    ScriptedHandler,
    ScriptedNotifier,
    ScriptedPresser,
    ScriptedRunner,
    TableMatcher,
)

PRESS_CONTROL = make_intent(
    "press_control",
    risk=Risk.YELLOW,
    action=Handler("orfeo.screen:press"),
    slots={"target": TextSlot(name="target")},
    templates={},
)
CONFIRM = make_intent(
    "confirm",
    action=Meta(MetaKind.CONFIRM),
    slots={},
    templates={Language.ES: ("confirmo",), Language.EN: ("confirm",)},
)
SAVE = Pressable(42, (0, 3), "Guardar", ControlRole.BUTTON, window="Fixture")
SEND = Pressable(42, (0, 4), "Enviar", ControlRole.BUTTON, window="Correo: hola")
TABLE: Mapping[str, Match] = {
    "pulsa Guardar": Match(PRESS_CONTROL, {"target": "Guardar"}, "es"),
    "pulsa Enviar": Match(PRESS_CONTROL, {"target": "Enviar"}, "es"),
    "confirmo": Match(CONFIRM, {}, "es"),
}


def executor(
    handler: ScriptedHandler,
    presser: ScriptedPresser | None,
    notifier: ScriptedNotifier,
    history: MemoryHistory,
    *,
    confirms: bool = True,
    hands_free: bool = False,
) -> Executor:
    return Executor(
        catalog=Catalog((PRESS_CONTROL, CONFIRM)),
        matcher=TableMatcher(TABLE),
        runner=ScriptedRunner(),
        notifier=notifier,
        history=history,
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=ManualClock(),
        handlers={"orfeo.screen:press": handler},
        presser=presser,
        confirms=confirms,
        hands_free=hands_free,
    )


def test_a_plain_press_is_pressed_at_once_and_said() -> None:
    presser, notifier, history = ScriptedPresser(None), ScriptedNotifier(None), MemoryHistory()
    orfeo = executor(ScriptedHandler(Press(SAVE)), presser, notifier, history)
    report = orfeo.run("pulsa Guardar", Session())
    assert report.execution == Handled(
        TABLE["pulsa Guardar"], "pressed button 'Guardar'", told="Pulsé «Guardar».", pressed=SAVE
    )
    assert presser.calls == [SAVE]
    assert notifier.calls == [("Orfeo", "Pulsé «Guardar».")]
    assert history.entries[-1].detail == "pressed button 'Guardar'"


def test_a_press_the_lexicon_names_is_held_and_pressed_as_found_once_confirmed() -> None:
    presser, history = ScriptedPresser(None), MemoryHistory()
    notifier = ScriptedNotifier(None, None)
    orfeo = executor(ScriptedHandler(Press(SEND)), presser, notifier, history)
    held = orfeo.run("pulsa Enviar", Session())
    assert isinstance(held.execution, Asked)
    assert held.execution.pressing == SEND
    assert held.execution.ask == "¿Pulso el botón «Enviar» en «Correo: hola»?"
    assert presser.calls == []
    assert held.session.pending is not None
    assert held.session.pending.pressing == SEND
    assert "Correo" not in (history.entries[-1].detail or "")
    done = orfeo.run("confirmo", held.session)
    assert isinstance(done.execution, Handled)
    assert done.execution.told == "Pulsé «Enviar»."
    assert presser.calls == [SEND]


def test_the_wake_word_holds_even_a_plain_press() -> None:
    orfeo = executor(
        ScriptedHandler(Press(SAVE)),
        ScriptedPresser(),
        ScriptedNotifier(None),
        MemoryHistory(),
        hands_free=True,
    )
    report = orfeo.run("pulsa Guardar", Session())
    assert isinstance(report.execution, Asked)
    assert report.execution.pressing == SAVE


def test_a_held_press_is_refused_where_nobody_can_be_asked() -> None:
    orfeo = executor(
        ScriptedHandler(Press(SEND)),
        ScriptedPresser(),
        ScriptedNotifier(),
        MemoryHistory(),
        confirms=False,
    )
    report = orfeo.run("pulsa Enviar", Session())
    assert report.execution == Refused(TABLE["pulsa Enviar"], Refusal.NEEDS_CONFIRMATION)


def test_a_control_that_changed_before_the_press_is_said_and_nothing_pressed() -> None:
    gone = Failure("the window changed: the control is gone")
    orfeo = executor(
        ScriptedHandler(Press(SAVE)), ScriptedPresser(gone), ScriptedNotifier(), MemoryHistory()
    )
    report = orfeo.run("pulsa Guardar", Session())
    assert isinstance(report.execution, Failed)
    assert report.execution.failure == gone
    assert report.execution.failure.said == "«Guardar» ya no está donde estaba; no lo pulsé."


def test_with_nothing_to_press_with_it_fails() -> None:
    orfeo = executor(ScriptedHandler(Press(SAVE)), None, ScriptedNotifier(), MemoryHistory())
    report: Report = orfeo.run("pulsa Guardar", Session())
    assert isinstance(report.execution, Failed)
    assert report.execution.failure.message == "press_control: nothing can press controls"


def test_a_red_manifest_holds_the_press_before_any_lexicon() -> None:
    red = replace(PRESS_CONTROL, risk=Risk.RED)
    orfeo = Executor(
        catalog=Catalog((red, CONFIRM)),
        matcher=TableMatcher({"pulsa Guardar": Match(red, {"target": "Guardar"}, "es")}),
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None),
        history=MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=ManualClock(),
        handlers={"orfeo.screen:press": ScriptedHandler(Press(SAVE))},
        presser=ScriptedPresser(),
        confirms=True,
    )
    report = orfeo.run("pulsa Guardar", Session())
    assert isinstance(report.execution, Asked)
    assert report.execution.pressing == SAVE
