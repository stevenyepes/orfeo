from collections.abc import Mapping

import pytest

from orfeo.domain.errors import ManifestError
from orfeo.domain.intent import Handler, Intent, Risk, ask_text, with_plugin
from orfeo.domain.language import Language
from orfeo.domain.slots import ChoiceSlot, RefSlot, SlotSpec, TextSlot
from tests.factories import make_item

ES, EN = Language.ES, Language.EN
TRASH_ASK = {ES: "¿Mandar «{thread}» a la papelera?", EN: "Move «{thread}» to the trash?"}


def asking(
    ask: Mapping[Language, str],
    *,
    risk: Risk = Risk.RED,
    slots: Mapping[str, SlotSpec] | None = None,
    optional: tuple[str, ...] = (),
) -> Intent:
    intent = Intent(
        id="mail_trash",
        risk=risk,
        action=Handler("orfeo.mail:trash"),
        slots={"thread": RefSlot(name="thread", kind="mail.thread")} if slots is None else slots,
        optional=frozenset(optional),
        ask=ask,
    )
    return with_plugin(intent, "mailspring")


def test_a_question_names_the_item_by_its_label_in_each_language() -> None:
    trash = asking(TRASH_ASK)
    items = (make_item("t0", "Otro"), make_item("t1", "Contrato  de\ndiciembre"))
    assert ask_text(trash, ES, {"thread": "t1"}, items) == (
        "¿Mandar «Contrato de diciembre» a la papelera?"
    )
    assert ask_text(trash, EN, {"thread": "t1"}, items) == (
        "Move «Contrato de diciembre» to the trash?"
    )


def test_a_question_whose_item_is_unknown_is_not_asked_by_its_id() -> None:
    trash = asking(TRASH_ASK)
    assert ask_text(trash, ES, {"thread": "t1"}, ()) is None
    assert ask_text(trash, ES, {"thread": "t1"}, (make_item("t2"),)) is None
    other = make_item("t1", kind="mail.thread@gmail")
    assert ask_text(trash, ES, {"thread": "t1"}, (other,)) is None
    assert ask_text(trash, ES, {}, (make_item("t1"),)) is None


def test_an_intent_without_a_question_has_none() -> None:
    plain = asking({})
    assert ask_text(plain, ES, {"thread": "t1"}, (make_item("t1"),)) is None


def test_a_label_is_never_read_as_a_format_field() -> None:
    trash = asking(TRASH_ASK)
    tricky = make_item("t1", "{thread.__class__} {0}")
    assert ask_text(trash, EN, {"thread": "t1"}, (tricky,)) == (
        "Move «{thread.__class__} {0}» to the trash?"
    )


def test_a_choice_is_said_as_its_phrase_and_text_as_said() -> None:
    slots: dict[str, SlotSpec] = {
        "kind": ChoiceSlot(name="kind", phrases={ES: {"arreglo": "bugfix"}, EN: {"fix": "bugfix"}}),
        "title": TextSlot(name="title"),
    }
    start = asking(
        {ES: "¿Arrancar un {kind}: «{title}»?", EN: "Start a {kind}: «{title}»?"}, slots=slots
    )
    values = {"kind": "bugfix", "title": "el  wake word"}
    assert ask_text(start, ES, values) == "¿Arrancar un arreglo: «el wake word»?"
    assert ask_text(start, EN, values) == "Start a fix: «el wake word»?"


def test_every_problem_of_a_question_is_reported() -> None:
    slots: dict[str, SlotSpec] = {
        "thread": RefSlot(name="thread", kind="mail.thread"),
        "threads": RefSlot(name="threads", kind="mail.thread", multiple=True, maximum=5),
        "body": TextSlot(name="body", private=True),
        "note": TextSlot(name="note"),
    }
    ask = {ES: " ¿Borrar {thread}, {threads}, {body}, {note}, {nope} y } ?"}
    with pytest.raises(ManifestError) as raised:
        _ = asking(ask, risk=Risk.YELLOW, slots=slots, optional=("note",))
    assert list(raised.value.problems) == [
        "ask: only a red intent is asked before it runs",
        "ask missing for en",
        "ask.es: one line, no spaces around it",
        "ask.es: a brace outside a {slot} placeholder",
        "ask.es: names {threads}, a list; a question names one item",
        "ask.es: names private slot {body}, kept out of it",
        "ask.es: names optional slot {note}, which may be empty",
        "ask.es: names undeclared slot {nope}",
    ]
