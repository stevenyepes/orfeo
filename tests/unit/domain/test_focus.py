from dataclasses import replace
from datetime import timedelta

import pytest

from orfeo.domain.catalog import Match
from orfeo.domain.focus import (
    FOCUS_ITEM_WINDOW,
    FocusError,
    acted_on,
    fill_ref,
    ref_slot,
    said_back,
)
from orfeo.domain.intent import Handler, Intent, Risk
from orfeo.domain.slots import RefSlot
from tests.factories import THREAD_KIND, make_focus_item, make_intent, make_item, make_reader
from tests.fakes import START

READER = make_reader()
FEATURE = "demeteo.feature@demeteo"


def _with_slots(intent: Intent, *refs: RefSlot, optional: tuple[str, ...] = ()) -> Intent:
    return replace(intent, slots={ref.name: ref for ref in refs}, optional=frozenset(optional))


def test_a_focus_item_lasts_its_window() -> None:
    focused = make_focus_item(at=START)
    assert focused.current(START + FOCUS_ITEM_WINDOW - timedelta(seconds=1))
    assert not focused.current(START + FOCUS_ITEM_WINDOW)


def test_a_focus_item_names_its_plugin() -> None:
    with pytest.raises(FocusError, match="qualified kind"):
        _ = make_focus_item(make_item(kind="mail.thread"))


def test_the_ref_slot_is_the_one_required_single_kinded_one() -> None:
    assert ref_slot(READER) == RefSlot(name="thread", kind=THREAD_KIND)


@pytest.mark.parametrize(
    "intent",
    [
        make_intent(),
        _with_slots(READER, RefSlot(name="thread")),
        _with_slots(READER, RefSlot(name="thread", kind=THREAD_KIND, multiple=True, maximum=2)),
        _with_slots(READER, RefSlot(name="thread", kind=THREAD_KIND), optional=("thread",)),
        _with_slots(
            READER, RefSlot(name="thread", kind=THREAD_KIND), RefSlot(name="other", kind=FEATURE)
        ),
    ],
    ids=["no ref", "no kind", "multiple", "optional", "two refs"],
)
def test_an_intent_without_one_single_ref_has_no_ref_slot(intent: Intent) -> None:
    assert ref_slot(intent) is None


def test_an_optional_ref_beside_the_required_one_is_left_aside() -> None:
    intent = _with_slots(
        READER,
        RefSlot(name="thread", kind=THREAD_KIND),
        RefSlot(name="label", kind=FEATURE),
        optional=("label",),
    )
    assert ref_slot(intent) == RefSlot(name="thread", kind=THREAD_KIND)


def test_an_item_of_the_kind_fills_the_ref_slot() -> None:
    assert fill_ref(READER, make_item("t9")) == {"thread": "t9"}


def test_an_item_of_another_kind_or_plugin_fills_nothing() -> None:
    assert fill_ref(READER, make_item(kind=FEATURE)) == (
        "mail_read acts on a mail.thread, not a demeteo.feature"
    )
    assert fill_ref(READER, make_item(kind="mail.thread@gmail")) == (
        "mail_read acts on a mail.thread mailspring listed, not one gmail did"
    )


def test_an_intent_without_a_ref_slot_takes_no_item() -> None:
    assert fill_ref(make_intent(), make_item()) == "window_move_ws acts on no single item"


def test_the_item_acted_on_is_found_by_id_and_kind() -> None:
    wanted = make_item("t2", "Reunión")
    pool = [make_item("t1"), make_item("t2", kind=FEATURE), wanted]
    assert acted_on(Match(READER, {"thread": "t2"}, "es"), pool) == wanted


def test_a_match_naming_no_item_of_the_pool_acted_on_none() -> None:
    pool = [make_item("t1")]
    assert acted_on(Match(READER, {"thread": "t3"}, "es"), pool) is None
    assert acted_on(Match(READER, {}, "es"), pool) is None
    batch = Intent(
        id="mail_archive",
        risk=Risk.YELLOW,
        action=Handler("mail:archive"),
        slots={"ids": RefSlot(name="ids", kind=THREAD_KIND, multiple=True, maximum=3)},
        examples=READER.examples,
    )
    assert acted_on(Match(batch, {"ids": ("t1",)}, "es"), pool) is None


def test_the_item_is_said_back_first() -> None:
    item = make_item(label="Factura\n de  octubre")
    assert said_back("Te pagaron.", item) == "«Factura de octubre». Te pagaron."
