import pytest

from orfeo.domain.catalog import MAX_INTENTS, Catalog, Choice, Match
from orfeo.domain.errors import CatalogError
from orfeo.domain.intent import Command
from tests.factories import make_intent


def test_lookup_by_id() -> None:
    catalog = Catalog([make_intent("a"), make_intent("b")])
    assert len(catalog) == 2
    assert "a" in catalog
    assert catalog.get("b").id == "b"
    assert [i.id for i in catalog] == ["a", "b"]


def test_duplicate_ids_are_rejected() -> None:
    with pytest.raises(CatalogError, match="duplicate intent ids: a"):
        Catalog([make_intent("a"), make_intent("a")])


def test_decision_model_label_limit() -> None:
    Catalog(make_intent(f"i{n}") for n in range(MAX_INTENTS))
    with pytest.raises(CatalogError, match="exceed the limit"):
        Catalog(make_intent(f"i{n}") for n in range(MAX_INTENTS + 1))


LOCK = make_intent("lock", action=Command(("loginctl", "lock-session")), slots={}, templates={})
MOVE = make_intent()


def test_a_choice_names_its_options_by_number() -> None:
    first, second = Match(MOVE, {"ws": 2}, "es"), Match(LOCK, {}, "es")
    choice = Choice((first, second))
    assert (choice.option("1"), choice.option("2"), choice.option("3")) == (first, second, None)
    assert (choice.other(first), choice.other(second)) == (second, first)


def test_a_choice_is_between_two_intents() -> None:
    with pytest.raises(CatalogError, match="a choice needs two intents, not window_move_ws twice"):
        Choice((Match(MOVE, {"ws": 2}, "es"), Match(MOVE, {"ws": 3}, "es")))


def test_idle_given_with_reasons_keeps_why_each_is_idle() -> None:
    intent = make_intent()
    assert Catalog([intent], idle={intent.id: "off"}).why_idle == {intent.id: "off"}
    plain = Catalog([intent], idle=[intent.id])
    assert (plain.idle, plain.why_idle) == (frozenset({intent.id}), {intent.id: ""})
