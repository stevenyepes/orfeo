"""The plan evaluator's distractors (D-177): fixed, in a fixed order, each a fake tool a
planner could be offered."""

import pytest

from orfeo.domain.distractors import DISTRACTORS, distractors
from orfeo.domain.language import Language
from orfeo.domain.plan_eval import is_fake
from orfeo.domain.slots import DynamicSlot

CATEGORIES = ("mail", "calendar", "notes", "music", "files", "home", "dev", "shop")


def test_there_are_160_each_once() -> None:
    assert len(DISTRACTORS) == 160
    assert len({tool.id for tool in DISTRACTORS}) == 160


def test_each_is_a_fake_tool_with_examples_in_both_languages_and_no_dynamic_slot() -> None:
    for tool in DISTRACTORS:
        assert is_fake(tool), tool.id
        assert all(tool.examples.get(lang) for lang in Language), tool.id
        assert not any(isinstance(spec, DynamicSlot) for spec in tool.slots.values()), tool.id


def test_any_first_few_spread_across_the_categories() -> None:
    first = [tool.id.split("_")[0] for tool in distractors(8)]
    assert tuple(first) == CATEGORIES
    assert sum(1 for tool in DISTRACTORS if tool.id.startswith("home_")) == 20


def test_the_same_count_is_the_same_tools_every_time() -> None:
    assert distractors(0) == ()
    assert distractors(3) == DISTRACTORS[:3]
    assert [tool.id for tool in distractors(3)] == [
        "mail_send",
        "calendar_add_event",
        "notes_create",
    ]
    assert distractors(160) == DISTRACTORS


@pytest.mark.parametrize("count", [-1, 161])
def test_a_count_outside_the_list_is_refused(count: int) -> None:
    with pytest.raises(ValueError, match=f"distractors: from 0 to 160, not {count}"):
        _ = distractors(count)


def test_they_carry_realistic_slots() -> None:
    with_slots = [tool for tool in DISTRACTORS if tool.slots]
    assert len(with_slots) > 80
    assert {type(spec).__name__ for tool in with_slots for spec in tool.slots.values()} == {
        "TextSlot",
        "IntSlot",
        "ChoiceSlot",
    }
