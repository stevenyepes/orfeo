"""The held form in the executor (D-226, F1b): a fill or a press holds the form of its
app's window, which then takes "asunto prueba" before the slot LLM, lists the fields
filled on "¿qué he puesto?", and sends on "envíalo" once confirmed."""

from collections.abc import Mapping

import pytest

from orfeo.application.controls import FillField, PressControl
from orfeo.application.execute import Answered, Asked, Executor, Failed, Handled
from orfeo.application.ports import Failure
from orfeo.domain.catalog import Catalog, Layer, Match
from orfeo.domain.controls import Control, ControlRole, Pressable, Seen
from orfeo.domain.forms import FORM_WINDOW, OFFERED_WINDOW, HeldForm
from orfeo.domain.intent import OPTION_SLOT, Handler, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.screen import Region
from orfeo.domain.session import Session
from orfeo.domain.slots import ChoiceSlot, TextSlot
from orfeo.domain.window import WindowFields
from tests.factories import OPTION_VALUES, make_intent
from tests.fakes import (
    ManualClock,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    ScriptedFiller,
    ScriptedNotifier,
    ScriptedPresser,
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
PRESS_CONTROL = make_intent(
    "press_control",
    risk=Risk.YELLOW,
    action=Handler("orfeo.screen:press"),
    slots={"target": TextSlot(name="target")},
    templates={},
)


def meta(intent_id: str, kind: MetaKind, phrase: str) -> Match:
    intent = make_intent(
        intent_id,
        action=Meta(kind),
        slots={},
        templates={Language.ES: (phrase,), Language.EN: (intent_id,)},
    )
    return Match(intent, {}, "es")


UNDO = meta("undo", MetaKind.UNDO, "deshaz")
CONFIRM = meta("confirm", MetaKind.CONFIRM, "confirmo")
FILLED = meta("form_filled", MetaKind.FORM_FILLED, "qué he puesto")
SUBMIT = meta("form_submit", MetaKind.FORM_SUBMIT, "envía el correo")
ENTER = meta("press_enter", MetaKind.PRESS_ENTER, "envíalo")
CHOOSE = Match(
    make_intent(
        "choose_option",
        action=Meta(MetaKind.CHOOSE_OPTION),
        slots={OPTION_SLOT: ChoiceSlot(name=OPTION_SLOT, values=OPTION_VALUES)},
        templates={Language.ES: ("uno",), Language.EN: ("one",)},
    ),
    {},
    "es",
)
TABLE: Mapping[str, Match] = {
    "en el asunto pon secreto": Match(FILL_FIELD, {"field": "asunto", "value": "secreto"}, "es"),
    "pulsa Redactar": Match(PRESS_CONTROL, {"target": "Redactar"}, "es"),
    "deshaz": UNDO,
    "confirmo": CONFIRM,
    "qué he puesto": FILLED,
    "envía el correo": SUBMIT,
    "envíalo": ENTER,
    "pulsa enter": ENTER,
    "uno": Match(CHOOSE.intent, {"option": "1"}, "es"),
    "dos": Match(CHOOSE.intent, {"option": "2"}, "es"),
    "tres": Match(CHOOSE.intent, {"option": "3"}, "es"),
    "en el mensaje pon secreto": Match(FILL_FIELD, {"field": "mensaje", "value": "secreto"}, "es"),
    "en destinatarios pon ana": Match(FILL_FIELD, {"field": "destinatarios", "value": "ana"}, "es"),
    "pulsa destinatarios": Match(PRESS_CONTROL, {"target": "destinatarios"}, "es"),
}

GMAIL = 42
WINDOW = Region(0, 0, 800, 600)
SUBJECT = Control("Asunto", ControlRole.ENTRY, path=(0, 1), editable=True)
BODY = Control("Cuerpo del mensaje", ControlRole.TEXT, path=(0, 2), editable=True)
SEND = Control("Enviar", ControlRole.BUTTON, path=(0, 3), actions=1)
COMPOSE = Control("Redactar", ControlRole.BUTTON, path=(0, 4), actions=1)
FORM = (SUBJECT, BODY, SEND, COMPOSE)
FOLDED = Control("Destinatarios", ControlRole.FOLDED, path=(0, 6), actions=1)
RECIPIENTS = Control("Destinatarios", ControlRole.COMBO_BOX, path=(0, 6), editable=True)
PROMPT = Control("Describe tu mensaje", ControlRole.ENTRY, path=(0, 5), editable=True)


def held(control: Control, pid: int = GMAIL) -> Pressable:
    return Pressable(pid, control.path, control.name, control.role, window="Gmail")


class Screen:
    """The focused window as `seen`, read any number of times, or none when `None`: then
    a read fails the test. `then` are what later reads see, one each, the last kept."""

    def __init__(self, seen: Seen | None, *then: Seen) -> None:
        self.seen: Seen | None = seen
        self.then: list[Seen] = list(then)
        self.reads: int = 0

    def read(self) -> Seen | Failure:
        if self.seen is None:
            pytest.fail("the screen was read")
        self.reads += 1
        seen = self.seen
        if self.then:
            self.seen = self.then.pop(0)
        return seen


def gmail(pid: int = GMAIL, *more: Control) -> Seen:
    return Seen(WINDOW, "Gmail", (*FORM, *more), pid=pid)


class Slot:
    """The slot LLM: keeps what it was asked, with the window it was told, and answers
    each with `answer`."""

    def __init__(self, answer: Match | None = None) -> None:
        self.answer: Match | None = answer
        self.asked: list[tuple[str, WindowFields | None]] = []

    def ask(self, text: str, window: WindowFields | None = None) -> Match | None:
        self.asked.append((text, window))
        return self.answer

    def prime(self) -> None:
        pytest.fail("primed by an utterance")


def executor(
    screen: Screen,
    *,
    slot: Slot | None = None,
    filler: ScriptedFiller | None = None,
    presser: ScriptedPresser | None = None,
    notifier: ScriptedNotifier | None = None,
    clock: ManualClock | None = None,
    history: MemoryHistory | None = None,
) -> Executor:
    metas = (UNDO, CONFIRM, FILLED, SUBMIT, ENTER, CHOOSE)
    intents = (FILL_FIELD, PRESS_CONTROL, *(m.intent for m in metas))
    return Executor(
        catalog=Catalog(intents),
        matcher=TableMatcher(TABLE),
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(*[None] * 8) if notifier is None else notifier,
        history=MemoryHistory() if history is None else history,
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=ManualClock() if clock is None else clock,
        handlers={
            "orfeo.screen:fill": FillField(screen),
            "orfeo.screen:press": PressControl(screen),
        },
        filler=filler,
        presser=presser,
        fields=screen,
        confirms=True,
        slot=slot,
    )


def test_a_field_named_then_its_value_fills_it_once_a_form_is_held() -> None:
    history = MemoryHistory()
    filler = ScriptedFiller(fills=("", ""))
    orfeo = executor(Screen(gmail()), filler=filler, history=history)
    first = orfeo.run("en el asunto pon secreto", Session())
    report = orfeo.run("Mensaje: hola, llego tarde.", first.session)
    assert isinstance(report.execution, Handled)
    assert report.execution.match == Match(
        FILL_FIELD, {"field": "Mensaje", "value": "hola, llego tarde"}, "es", Layer.FORM
    )
    assert filler.filled[-1] == (held(BODY), "hola, llego tarde", False)
    entry = history.entries[-1]
    assert entry.layer is Layer.FORM
    assert "llego" not in repr(entry)


def test_a_press_holds_the_form_it_opens() -> None:
    filler = ScriptedFiller(fills=("",))
    orfeo = executor(Screen(gmail()), filler=filler, presser=ScriptedPresser(None))
    pressed = orfeo.run("pulsa Redactar", Session())
    assert pressed.session.form == HeldForm(GMAIL, ManualClock().now(), Language.ES)
    orfeo.run("asunto prueba desde Orfeo", pressed.session)
    assert filler.filled == [(held(SUBJECT), "prueba desde Orfeo", False)]


def test_without_a_form_held_the_screen_is_not_read_and_nothing_is_filled() -> None:
    report = executor(Screen(None)).run("asunto prueba", Session())
    assert report.execution is None


def test_words_that_name_no_field_first_are_not_taken() -> None:
    form = Session().formed(HeldForm(GMAIL, ManualClock().now(), Language.ES))
    screen = Screen(gmail())
    report = executor(screen).run("prueba en el asunto", form)
    assert report.execution is None
    assert screen.reads == 1


def test_a_form_whose_app_lost_the_focus_takes_nothing() -> None:
    form = Session().formed(HeldForm(GMAIL, ManualClock().now(), Language.ES))
    report = executor(Screen(gmail(pid=7))).run("asunto prueba", form)
    assert report.execution is None


def test_a_form_unused_for_its_window_is_let_go() -> None:
    clock = ManualClock()
    form = Session().formed(HeldForm(GMAIL, clock.now(), Language.ES))
    clock.advance(FORM_WINDOW.total_seconds())
    report = executor(Screen(None), clock=clock).run("asunto prueba", form)
    assert report.execution is None


def test_que_he_puesto_names_the_fields_filled_never_their_values() -> None:
    orfeo = executor(Screen(gmail()), filler=ScriptedFiller(fills=("", "")))
    session = orfeo.run("en el asunto pon secreto", Session()).session
    session = orfeo.run("mensaje otro secreto", session).session
    report = orfeo.run("qué he puesto", session)
    assert isinstance(report.execution, Handled)
    assert report.execution.told == "Has rellenado «Asunto» y «Cuerpo del mensaje»."


def test_que_he_puesto_without_a_form_says_so() -> None:
    report = executor(Screen(None)).run("qué he puesto", Session())
    assert isinstance(report.execution, Handled)
    assert report.execution.told == "No estás rellenando ningún formulario."


def test_undoing_a_fill_of_an_empty_field_takes_its_name_off() -> None:
    orfeo = executor(Screen(gmail()), filler=ScriptedFiller(fills=("",), restores=(None,)))
    filled = orfeo.run("en el asunto pon secreto", Session())
    undone = orfeo.run("deshaz", filled.session)
    assert undone.session.form is not None
    assert undone.session.form.filled == ()


def test_envialo_with_a_form_held_sends_it_once_confirmed_and_lets_it_go() -> None:
    presser = ScriptedPresser(None)
    orfeo = executor(Screen(gmail()), filler=ScriptedFiller(fills=("",)), presser=presser)
    filled = orfeo.run("en el asunto pon secreto", Session())
    asked = orfeo.run("envíalo", filled.session)
    assert isinstance(asked.execution, Asked)
    assert asked.execution.match.intent.id == "form_submit"
    assert asked.execution.ask == "¿Pulso el botón «Enviar» en «Gmail»? Has rellenado «Asunto»."
    assert presser.calls == []
    sent = orfeo.run("confirmo", asked.session)
    assert isinstance(sent.execution, Handled)
    assert presser.calls == [held(SEND)]
    assert sent.session.form is None


def test_pulsa_enter_with_a_form_held_still_presses_return() -> None:
    form = Session().formed(HeldForm(GMAIL, ManualClock().now(), Language.ES))
    report = executor(Screen(None)).run("pulsa enter", form)
    assert report.execution is not None
    assert report.execution.match is not None
    assert report.execution.match.intent.id == "press_enter"


def test_envialo_without_a_form_presses_return_as_before() -> None:
    report = executor(Screen(None)).run("envíalo", Session())
    assert report.execution is not None
    assert report.execution.match is not None
    assert report.execution.match.intent.id == "press_enter"


def test_sending_without_a_form_sends_nothing() -> None:
    report = executor(Screen(None)).run("envía el correo", Session())
    assert isinstance(report.execution, Failed)
    assert report.execution.failure.said == (
        "No estás rellenando ningún formulario; no envié nada."
    )


def test_sending_once_another_app_has_the_focus_sends_nothing() -> None:
    form = Session().formed(HeldForm(GMAIL, ManualClock().now(), Language.ES))
    report = executor(Screen(gmail(pid=7)), presser=ScriptedPresser()).run("envía el correo", form)
    assert isinstance(report.execution, Failed)
    assert report.execution.failure.message == "the form's window lost the focus"


def test_a_name_that_fits_two_fields_fills_the_one_picked_by_number() -> None:
    history = MemoryHistory()
    filler = ScriptedFiller(fills=("",))
    orfeo = executor(Screen(gmail(GMAIL, PROMPT)), filler=filler, history=history)
    asked = orfeo.run("en el mensaje pon secreto", Session())
    assert isinstance(asked.execution, Answered)
    assert asked.execution.answer == (
        "Hay 2: 1 Cuerpo del mensaje, 2 Describe tu mensaje. No escribí nada; dime cuál:"
        + " uno, dos…"
    )
    assert filler.filled == []
    assert "secreto" not in repr(asked.session)
    picked = orfeo.run("dos", asked.session)
    assert isinstance(picked.execution, Handled)
    assert filler.filled == [(held(PROMPT), "secreto", False)]
    assert picked.session.fields is None
    assert picked.session.form is not None
    assert picked.session.form.filled == ("Describe tu mensaje",)
    assert all("secreto" not in repr(entry) for entry in history.entries)


def test_a_number_past_the_fields_named_fills_nothing_and_another_utterance_drops_them() -> None:
    orfeo = executor(Screen(gmail(GMAIL, PROMPT)), presser=ScriptedPresser(None))
    asked = orfeo.run("en el mensaje pon secreto", Session())
    past = orfeo.run("tres", asked.session)
    assert isinstance(past.execution, Failed)
    assert past.execution.failure.message == "2 fields were named, not 3"
    other = orfeo.run("pulsa Redactar", asked.session)
    assert other.session.fields is None


def test_the_fields_named_are_offered_for_a_minute_only() -> None:
    clock = ManualClock()
    orfeo = executor(Screen(gmail(GMAIL, PROMPT)), clock=clock)
    asked = orfeo.run("en el mensaje pon secreto", Session())
    clock.advance(OFFERED_WINDOW.total_seconds())
    late = orfeo.run("uno", asked.session)
    assert isinstance(late.execution, Failed)
    assert late.execution.failure.message.startswith("no choice is open")


def test_a_field_shown_folded_is_pressed_open_then_filled() -> None:
    presser = ScriptedPresser(None)
    filler = ScriptedFiller(fills=("",))
    screen = Screen(gmail(GMAIL, FOLDED), gmail(GMAIL, FOLDED), gmail(GMAIL, RECIPIENTS))
    report = executor(screen, filler=filler, presser=presser).run(
        "en destinatarios pon ana", Session()
    )
    assert isinstance(report.execution, Handled)
    assert presser.calls == [held(FOLDED)]
    assert filler.filled == [(held(RECIPIENTS), "ana", False)]
    assert report.session.form is not None
    assert report.session.form.filled == ("Destinatarios",)


def test_a_folded_field_that_never_opens_is_a_failure_and_nothing_is_typed() -> None:
    presser = ScriptedPresser(None)
    report = executor(Screen(gmail(GMAIL, FOLDED)), filler=ScriptedFiller(), presser=presser).run(
        "en destinatarios pon ana", Session()
    )
    assert isinstance(report.execution, Failed)
    assert report.execution.failure.message == (
        "pressing folded field 'Destinatarios' opened no one field"
    )
    assert presser.calls == [held(FOLDED)]


def test_the_held_form_takes_a_folded_field_named_first() -> None:
    form = Session().formed(HeldForm(GMAIL, ManualClock().now(), Language.ES))
    screen = Screen(gmail(GMAIL, FOLDED), gmail(GMAIL, FOLDED), gmail(GMAIL, RECIPIENTS))
    filler = ScriptedFiller(fills=("",))
    orfeo = executor(screen, filler=filler, presser=ScriptedPresser(None))
    report = orfeo.run("Destinatarios ana@example.com", form)
    assert isinstance(report.execution, Handled)
    assert filler.filled == [(held(RECIPIENTS), "ana@example.com", False)]


def test_a_press_never_picks_a_folded_field() -> None:
    report = executor(Screen(gmail(GMAIL, FOLDED))).run("pulsa destinatarios", Session())
    assert isinstance(report.execution, Failed)
    assert report.execution.failure.message == "nothing on screen is called 'destinatarios'"


def test_para_and_an_address_said_aloud_fill_the_recipients_with_the_address() -> None:
    form = Session().formed(HeldForm(GMAIL, ManualClock().now(), Language.ES))
    filler = ScriptedFiller(fills=("",))
    orfeo = executor(Screen(gmail(GMAIL, RECIPIENTS)), filler=filler)
    report = orfeo.run("Para del campo arroba example punto com", form)
    assert isinstance(report.execution, Handled)
    assert report.execution.match.layer is Layer.FORM
    assert filler.filled == [(held(RECIPIENTS), "delcampo@example.com", False)]


def test_what_the_templates_miss_goes_to_the_slot_llm_with_the_windows_fields() -> None:
    to = Match(FILL_FIELD, {"field": "Destinatarios", "value": "ana"}, "es", Layer.LLM)
    slot = Slot(to)
    screen = Screen(gmail(GMAIL, RECIPIENTS))
    filler = ScriptedFiller(fills=("",))
    report = executor(screen, slot=slot, filler=filler).run("Para ana", Session())
    assert isinstance(report.execution, Handled)
    assert slot.asked == [
        (
            "Para ana",
            WindowFields("Gmail", ("Asunto", "Cuerpo del mensaje", "Destinatarios")),
        )
    ]
    assert screen.reads == 2
    assert filler.filled == [(held(RECIPIENTS), "ana", False)]


def test_a_window_without_fields_is_not_told_and_no_slot_llm_no_form_reads_nothing() -> None:
    slot = Slot()
    bare = Seen(WINDOW, "Kitty", (SEND,), pid=GMAIL)
    _ = executor(Screen(bare), slot=slot).run("hola", Session())
    assert slot.asked == [("hola", None)]
    assert executor(Screen(None)).run("hola", Session()).execution is None
